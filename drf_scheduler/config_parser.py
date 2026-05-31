from __future__ import annotations
import json
from pathlib import Path
from typing import List, Tuple, Dict, Any
from .models import Task, ComputeNode, Priority, FailureEvent

_PRIORITY_MAP = {
    "low": Priority.LOW,
    "medium": Priority.MEDIUM,
    "high": Priority.HIGH,
    "critical": Priority.CRITICAL,
    "1": Priority.LOW,
    "2": Priority.MEDIUM,
    "3": Priority.HIGH,
    "4": Priority.CRITICAL,
}


class ChaosConfig:
    def __init__(self, failures: List[Dict[str, Any]]):
        self.failures = failures

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "ChaosConfig":
        failures = []
        for fd in config.get("failures", []):
            failure = {
                "node_id": fd["node_id"],
                "failure_time": float(fd["failure_time"]),
                "recover_time": float(fd["recover_time"]) if fd.get("recover_time") is not None else None,
                "failure_type": fd.get("type", "hardware"),
                "description": fd.get("description", ""),
                "permanent": fd.get("permanent", False),
            }
            if failure["recover_time"] is None and not failure["permanent"]:
                failure["permanent"] = True
            failures.append(failure)
        return cls(failures=failures)

    def get_events_up_to(self, time: float) -> List[Dict[str, Any]]:
        return [f for f in self.failures if f["failure_time"] <= time]

    def get_recoveries_up_to(self, time: float) -> List[Dict[str, Any]]:
        return [
            f for f in self.failures
            if f["recover_time"] is not None and f["recover_time"] <= time
        ]


class ConfigParser:
    @staticmethod
    def parse_cluster(config: dict) -> List[ComputeNode]:
        nodes = []
        for nd in config.get("nodes", []):
            count = nd.get("count", 1)
            for i in range(count):
                node = ComputeNode(
                    node_id=f"{nd['id']}-{i}" if count > 1 else nd["id"],
                    cpu_total=float(nd["cpu"]),
                    gpu_memory_total=float(nd.get("gpu_memory", 0)),
                    type=nd.get("type", "heterogeneous"),
                    heartbeat_interval=float(nd.get("heartbeat_interval", 1.0)),
                )
                nodes.append(node)
        return nodes

    @staticmethod
    def parse_tasks(config: dict) -> List[Task]:
        tasks = []
        for td in config.get("tasks", []):
            prio_str = str(td.get("priority", "medium")).lower()
            priority = _PRIORITY_MAP.get(prio_str, Priority.MEDIUM)
            task = Task(
                task_id=td["id"],
                cpu=float(td["cpu"]),
                gpu_memory=float(td.get("gpu_memory", 0)),
                duration=float(td["duration"]),
                priority=priority,
                user=td.get("user", "default"),
                submit_time=float(td.get("submit_time", 0)),
            )
            tasks.append(task)
        return tasks

    @staticmethod
    def parse_chaos(config: dict) -> ChaosConfig:
        return ChaosConfig.from_dict(config)

    @classmethod
    def load(cls, cluster_path: str, tasks_path: str, chaos_path: str | None = None) -> Tuple[List[ComputeNode], List[Task], ChaosConfig | None]:
        cluster_data = cls._load_file(cluster_path)
        tasks_data = cls._load_file(tasks_path)
        nodes = cls.parse_cluster(cluster_data)
        tasks = cls.parse_tasks(tasks_data)
        chaos = None
        if chaos_path is not None and Path(chaos_path).exists():
            chaos_data = cls._load_file(chaos_path)
            chaos = cls.parse_chaos(chaos_data)
        return nodes, tasks, chaos

    @staticmethod
    def _load_file(path: str) -> dict:
        p = Path(path)
        content = p.read_text(encoding="utf-8")
        if p.suffix in (".yaml", ".yml"):
            try:
                import yaml
                return yaml.safe_load(content)
            except ImportError:
                raise RuntimeError("PyYAML is required for YAML config files. Install with: pip install pyyaml")
        elif p.suffix == ".json":
            return json.loads(content)
        else:
            raise ValueError(f"Unsupported config file format: {p.suffix}. Use .yaml, .yml, or .json")
