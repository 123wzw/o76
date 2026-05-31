from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from .config_parser import ConfigParser
from .scheduler import ImprovedDRFScheduler
from .visualizer import Visualizer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drf-scheduler",
        description="Heterogeneous Resource Scheduling Simulator (Improved DRF)",
    )
    parser.add_argument(
        "--cluster", "-c",
        required=True,
        help="Path to cluster configuration file (YAML/JSON)",
    )
    parser.add_argument(
        "--tasks", "-t",
        required=True,
        help="Path to task queue configuration file (YAML/JSON)",
    )
    parser.add_argument(
        "--output", "-o",
        default="schedule_report.html",
        help="Output HTML report path (default: schedule_report.html)",
    )
    parser.add_argument(
        "--gantt-svg",
        default=None,
        help="Optional: output Gantt chart as standalone SVG",
    )
    parser.add_argument(
        "--util-svg",
        default=None,
        help="Optional: output utilization chart as standalone SVG",
    )
    parser.add_argument(
        "--no-preempt",
        action="store_true",
        help="Disable task preemption",
    )
    parser.add_argument(
        "--no-reclaim",
        action="store_true",
        help="Disable stranded resource reclamation",
    )
    parser.add_argument(
        "--priority-weight",
        type=float,
        default=2.0,
        help="Priority weight factor for improved DRF (default: 2.0)",
    )
    parser.add_argument(
        "--aging-factor",
        type=float,
        default=0.05,
        help="Aging factor for starvation prevention (default: 0.05, 0 = disable aging)",
    )
    parser.add_argument(
        "--no-size-aware",
        action="store_true",
        help="Disable job-size-aware weighting for large tasks",
    )
    parser.add_argument(
        "--job-size-weight",
        type=float,
        default=0.5,
        help="Job size compensation weight (default: 0.5, 0 = disable)",
    )
    parser.add_argument(
        "--cumulative-weight",
        type=float,
        default=0.7,
        help="Weight of cumulative resource time in dominant share (default: 0.7)",
    )
    parser.add_argument(
        "--chaos",
        default=None,
        help="Path to chaos injection configuration file (YAML/JSON)",
    )
    parser.add_argument(
        "--no-heartbeat",
        action="store_true",
        help="Disable heartbeat monitoring",
    )
    parser.add_argument(
        "--heartbeat-timeout",
        type=float,
        default=3.0,
        help="Heartbeat timeout in seconds (default: 3.0)",
    )
    parser.add_argument(
        "--no-reschedule",
        action="store_true",
        help="Disable task rescheduling on node failure (tasks are lost)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Also output scheduling result as JSON to stdout",
    )
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    cluster_path = Path(args.cluster)
    tasks_path = Path(args.tasks)

    if not cluster_path.exists():
        print(f"Error: Cluster config not found: {cluster_path}", file=sys.stderr)
        sys.exit(1)
    if not tasks_path.exists():
        print(f"Error: Tasks config not found: {tasks_path}", file=sys.stderr)
        sys.exit(1)

    chaos_path = Path(args.chaos) if args.chaos else None
    nodes, tasks, chaos = ConfigParser.load(
        str(cluster_path), str(tasks_path), str(chaos_path) if chaos_path else None
    )

    if not nodes:
        print("Error: No compute nodes defined in cluster config", file=sys.stderr)
        sys.exit(1)
    if not tasks:
        print("Error: No tasks defined in tasks config", file=sys.stderr)
        sys.exit(1)

    print(f"Cluster: {len(nodes)} nodes, {sum(n.cpu_total for n in nodes)} CPU cores, {sum(n.gpu_memory_total for n in nodes)} GB GPU memory")
    print(f"Task Queue: {len(tasks)} tasks")
    print(f"Algorithm: Improved DRF (preempt={'ON' if not args.no_preempt else 'OFF'}, reclaim={'ON' if not args.no_reclaim else 'OFF'})")
    print(f"  Priority weight: {args.priority_weight}, Aging factor: {args.aging_factor}")
    print(f"  Size-aware: {'OFF' if args.no_size_aware else 'ON'} (weight={args.job_size_weight}), Cumulative weight: {args.cumulative_weight}")
    if chaos:
        print(f"Chaos Injection: ENABLED ({len(chaos.failures)} failure events)")
        for f in chaos.failures:
            recover_str = f"→ {f['recover_time']}" if f["recover_time"] else "(permanent)"
            print(f"  - {f['node_id']}: t={f['failure_time']} fail {recover_str} [{f['failure_type']}]")
    else:
        print("Chaos Injection: DISABLED")
    print(f"Heartbeat: {'OFF' if args.no_heartbeat else 'ON'} (timeout={args.heartbeat_timeout}s)")
    print(f"Reschedule on failure: {'OFF' if args.no_reschedule else 'ON'}")
    print("Scheduling...")

    scheduler = ImprovedDRFScheduler(
        nodes=nodes,
        tasks=tasks,
        preemption_enabled=not args.no_preempt,
        priority_weight_factor=args.priority_weight,
        stranded_reclaim=not args.no_reclaim,
        aging_factor=args.aging_factor,
        job_size_aware=not args.no_size_aware,
        job_size_weight=args.job_size_weight,
        cumulative_share_weight=args.cumulative_weight,
        chaos_config=chaos,
        heartbeat_timeout=args.heartbeat_timeout,
        enable_heartbeat=not args.no_heartbeat,
        reschedule_on_failure=not args.no_reschedule,
    )
    result = scheduler.schedule()

    print(f"Makespan: {result.makespan:.2f}")
    print(f"Avg CPU Utilization: {result.avg_cpu_utilization * 100:.1f}%")
    print(f"Avg GPU Utilization: {result.avg_gpu_utilization * 100:.1f}%")
    print(f"Scheduled: {len(result.slots)} | Preempted: {len(result.preempted_tasks)} | Unscheduled: {len(result.unscheduled_tasks)}")
    if result.failed_nodes:
        print(f"Failed Nodes: {len(result.failed_nodes)} | Migrations: {result.total_migrations} | Tasks Lost: {len(result.tasks_lost_to_failure)}")
        print(f"Total Downtime: {result.total_downtime:.2f}")

    viz = Visualizer(result, nodes, tasks)
    viz.generate_html(args.output)
    print(f"HTML report: {Path(args.output).resolve()}")

    if args.gantt_svg:
        viz.generate_svg_gantt(args.gantt_svg)
        print(f"Gantt SVG: {Path(args.gantt_svg).resolve()}")

    if args.util_svg:
        viz.generate_svg_utilization(args.util_svg)
        print(f"Utilization SVG: {Path(args.util_svg).resolve()}")

    if args.json:
        json_result = {
            "makespan": result.makespan,
            "avg_cpu_utilization": result.avg_cpu_utilization,
            "avg_gpu_utilization": result.avg_gpu_utilization,
            "scheduled": len(result.slots),
            "preempted": result.preempted_tasks,
            "unscheduled": result.unscheduled_tasks,
            "failed_nodes": result.failed_nodes,
            "migrated_tasks": result.migrated_tasks,
            "total_migrations": result.total_migrations,
            "tasks_lost_to_failure": result.tasks_lost_to_failure,
            "total_downtime": result.total_downtime,
            "failure_events": [
                {
                    "node_id": fe.node_id,
                    "failure_time": fe.failure_time,
                    "recover_time": fe.recover_time,
                    "failure_type": fe.failure_type,
                    "description": fe.description,
                    "recovered": fe.recovered,
                }
                for fe in result.failure_events
            ],
            "slots": [
                {
                    "task_id": s.task_id,
                    "node_id": s.node_id,
                    "start_time": s.start_time,
                    "end_time": s.end_time,
                    "cpu_allocated": s.cpu_allocated,
                    "gpu_memory_allocated": s.gpu_memory_allocated,
                    "is_migrated": s.is_migrated,
                    "interrupted_by_failure": s.interrupted_by_failure,
                    "original_node_id": s.original_node_id,
                }
                for s in result.slots
            ],
            "per_node_utilization": result.per_node_utilization,
        }
        print(json.dumps(json_result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
