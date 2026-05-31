from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from enum import IntEnum, Enum


class Priority(IntEnum):
    LOW = 1
    MEDIUM = 2
    HIGH = 3
    CRITICAL = 4


class NodeStatus(str, Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    FAILED = "failed"


@dataclass
class FailureEvent:
    node_id: str
    failure_time: float
    recover_time: Optional[float] = None
    failure_type: str = "hardware"
    description: str = ""
    recovered: bool = False


@dataclass
class Heartbeat:
    node_id: str
    timestamp: float
    healthy: bool
    cpu_temp: Optional[float] = None
    gpu_temp: Optional[float] = None
    response_time_ms: float = 0.0


@dataclass
class RunningTaskInstance:
    task: Task
    node: ComputeNode
    start_time: float
    allocated_cpu: float
    allocated_gpu: float
    remaining_duration: float
    seq: int = 0


@dataclass
class Task:
    task_id: str
    cpu: float
    gpu_memory: float
    duration: float
    priority: Priority = Priority.MEDIUM
    user: str = "default"
    submit_time: float = 0.0
    migration_count: int = 0
    original_task_id: Optional[str] = None

    @property
    def resource_vector(self) -> Dict[str, float]:
        return {"cpu": self.cpu, "gpu_memory": self.gpu_memory}

    def create_migration_copy(self, new_start_time: float) -> "Task":
        import copy
        new_task = copy.copy(self)
        new_task.migration_count = self.migration_count + 1
        new_task.submit_time = new_start_time
        new_task.original_task_id = self.original_task_id or self.task_id
        return new_task


@dataclass
class ComputeNode:
    node_id: str
    cpu_total: float
    gpu_memory_total: float
    cpu_available: float = 0.0
    gpu_memory_available: float = 0.0
    type: str = "heterogeneous"
    status: NodeStatus = NodeStatus.ONLINE
    last_heartbeat: float = 0.0
    heartbeat_interval: float = 1.0
    failure_events: List[FailureEvent] = field(default_factory=list)
    heartbeats: List[Heartbeat] = field(default_factory=list)

    def __post_init__(self):
        self.cpu_available = self.cpu_total
        self.gpu_memory_available = self.gpu_memory_total

    @property
    def is_online(self) -> bool:
        return self.status == NodeStatus.ONLINE

    @property
    def total_resources(self) -> Dict[str, float]:
        return {"cpu": self.cpu_total, "gpu_memory": self.gpu_memory_total}

    @property
    def available_resources(self) -> Dict[str, float]:
        if not self.is_online:
            return {"cpu": 0.0, "gpu_memory": 0.0}
        return {"cpu": self.cpu_available, "gpu_memory": self.gpu_memory_available}

    @property
    def utilization(self) -> Dict[str, float]:
        return {
            "cpu": 1.0 - (self.cpu_available / self.cpu_total) if self.cpu_total > 0 else 0.0,
            "gpu_memory": 1.0 - (self.gpu_memory_available / self.gpu_memory_total) if self.gpu_memory_total > 0 else 0.0,
        }

    def can_fit(self, task: Task) -> bool:
        if not self.is_online:
            return False
        return self.cpu_available >= task.cpu and self.gpu_memory_available >= task.gpu_memory

    def allocate(self, task: Task):
        if not self.is_online:
            raise RuntimeError(f"Cannot allocate to offline node {self.node_id}")
        self.cpu_available -= task.cpu
        self.gpu_memory_available -= task.gpu_memory

    def release(self, task: Task):
        self.cpu_available = min(self.cpu_total, self.cpu_available + task.cpu)
        self.gpu_memory_available = min(self.gpu_memory_total, self.gpu_memory_available + task.gpu_memory)

    def send_heartbeat(self, timestamp: float, healthy: bool = True, **kwargs):
        hb = Heartbeat(
            node_id=self.node_id,
            timestamp=timestamp,
            healthy=healthy,
            **kwargs
        )
        self.heartbeats.append(hb)
        if healthy:
            self.last_heartbeat = timestamp

    def mark_failed(self, failure_time: float, failure_type: str = "hardware", description: str = "") -> FailureEvent:
        self.status = NodeStatus.FAILED
        event = FailureEvent(
            node_id=self.node_id,
            failure_time=failure_time,
            failure_type=failure_type,
            description=description,
            recovered=False,
        )
        self.failure_events.append(event)
        self.cpu_available = 0.0
        self.gpu_memory_available = 0.0
        return event

    def mark_recovered(self, recover_time: float):
        self.status = NodeStatus.ONLINE
        self.cpu_available = self.cpu_total
        self.gpu_memory_available = self.gpu_memory_total
        self.last_heartbeat = recover_time
        if self.failure_events and not self.failure_events[-1].recovered:
            self.failure_events[-1].recover_time = recover_time
            self.failure_events[-1].recovered = True


@dataclass
class ScheduleSlot:
    task_id: str
    node_id: str
    start_time: float
    end_time: float
    cpu_allocated: float
    gpu_memory_allocated: float
    is_migrated: bool = False
    interrupted_by_failure: bool = False
    original_node_id: Optional[str] = None

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


@dataclass
class ScheduleResult:
    slots: List[ScheduleSlot] = field(default_factory=list)
    makespan: float = 0.0
    total_cpu_time: float = 0.0
    total_gpu_time: float = 0.0
    max_cpu_time: float = 0.0
    max_gpu_time: float = 0.0
    avg_cpu_utilization: float = 0.0
    avg_gpu_utilization: float = 0.0
    per_node_utilization: Dict[str, Dict[str, float]] = field(default_factory=dict)
    preempted_tasks: List[str] = field(default_factory=list)
    unscheduled_tasks: List[str] = field(default_factory=list)
    migrated_tasks: List[str] = field(default_factory=list)
    failed_nodes: List[str] = field(default_factory=list)
    failure_events: List[FailureEvent] = field(default_factory=list)
    total_downtime: float = 0.0
    total_migrations: int = 0
    tasks_lost_to_failure: List[str] = field(default_factory=list)

    def compute_metrics(self, nodes: List[ComputeNode]):
        if self.makespan <= 0:
            return
        total_online_cpu_time = 0.0
        total_online_gpu_time = 0.0
        for node in nodes:
            node_cpu_time = 0.0
            node_gpu_time = 0.0
            current_time = 0.0
            current_online = True
            for event in sorted(node.failure_events, key=lambda e: e.failure_time):
                if current_online and event.failure_time > current_time:
                    dt = event.failure_time - current_time
                    node_cpu_time += node.cpu_total * dt
                    node_gpu_time += node.gpu_memory_total * dt
                if event.recovered and event.recover_time is not None:
                    current_time = event.recover_time
                    current_online = True
                else:
                    current_time = event.failure_time
                    current_online = False
            if current_online and self.makespan > current_time:
                dt = self.makespan - current_time
                node_cpu_time += node.cpu_total * dt
                node_gpu_time += node.gpu_memory_total * dt
            total_online_cpu_time += node_cpu_time
            total_online_gpu_time += node_gpu_time

        self.total_cpu_time = sum(
            s.cpu_allocated * s.duration for s in self.slots
        )
        self.total_gpu_time = sum(
            s.gpu_memory_allocated * s.duration for s in self.slots
        )
        self.max_cpu_time = total_online_cpu_time
        self.max_gpu_time = total_online_gpu_time
        self.avg_cpu_utilization = (
            self.total_cpu_time / self.max_cpu_time if self.max_cpu_time > 0 else 0.0
        )
        self.avg_gpu_utilization = (
            self.total_gpu_time / self.max_gpu_time if self.max_gpu_time > 0 else 0.0
        )
        for node in nodes:
            node_slots = [s for s in self.slots if s.node_id == node.node_id]
            node_cpu_time = sum(s.cpu_allocated * s.duration for s in node_slots)
            node_gpu_time = sum(s.gpu_memory_allocated * s.duration for s in node_slots)
            self.per_node_utilization[node.node_id] = {
                "cpu": node_cpu_time / (node.cpu_total * self.makespan) if self.makespan > 0 and node.cpu_total > 0 else 0.0,
                "gpu_memory": node_gpu_time / (node.gpu_memory_total * self.makespan) if self.makespan > 0 and node.gpu_memory_total > 0 else 0.0,
            }
        total_downtime = 0.0
        for event in self.failure_events:
            recover_t = event.recover_time if event.recovered and event.recover_time is not None else self.makespan
            total_downtime += recover_t - event.failure_time
        self.total_downtime = total_downtime
