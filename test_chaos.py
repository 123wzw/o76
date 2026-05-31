from drf_scheduler.config_parser import ConfigParser
from drf_scheduler.scheduler import ImprovedDRFScheduler
from drf_scheduler.models import Task, ComputeNode, Priority, NodeStatus

def test_basic_no_chaos():
    print("=" * 60)
    print("TEST 1: Basic scheduling without chaos (regression)")
    print("=" * 60)
    nodes, tasks, _ = ConfigParser.load(
        "configs/cluster.json", "configs/tasks.json"
    )
    scheduler = ImprovedDRFScheduler(
        nodes=nodes,
        tasks=tasks,
        enable_heartbeat=False,
    )
    result = scheduler.schedule()
    print(f"  Makespan: {result.makespan:.2f}")
    print(f"  Avg CPU Util: {result.avg_cpu_utilization * 100:.1f}%")
    print(f"  Avg GPU Util: {result.avg_gpu_utilization * 100:.1f}%")
    print(f"  Slots: {len(result.slots)} | Preempted: {len(result.preempted_tasks)} | Unscheduled: {len(result.unscheduled_tasks)}")
    print(f"  Failed nodes: {result.failed_nodes}")
    assert len(result.failed_nodes) == 0, "No failures expected without chaos"
    assert len(result.slots) > 0, "Should have scheduled slots"
    print("  PASSED\n")


def test_chaos_with_migration():
    print("=" * 60)
    print("TEST 2: Chaos injection with task migration")
    print("=" * 60)
    nodes, tasks, chaos = ConfigParser.load(
        "configs/cluster.json", "configs/tasks.json", "configs/chaos.json"
    )
    assert chaos is not None, "Chaos config should be loaded"
    print(f"  Chaos failures: {len(chaos.failures)}")
    for f in chaos.failures:
        print(f"    - {f['node_id']}: t={f['failure_time']} -> {f['recover_time']} [{f['failure_type']}]")

    scheduler = ImprovedDRFScheduler(
        nodes=nodes,
        tasks=tasks,
        chaos_config=chaos,
        enable_heartbeat=False,
        reschedule_on_failure=True,
    )
    result = scheduler.schedule()

    print(f"  Makespan: {result.makespan:.2f}")
    print(f"  Avg CPU Util: {result.avg_cpu_utilization * 100:.1f}%")
    print(f"  Avg GPU Util: {result.avg_gpu_utilization * 100:.1f}%")
    print(f"  Slots: {len(result.slots)} | Preempted: {len(result.preempted_tasks)} | Unscheduled: {len(result.unscheduled_tasks)}")
    print(f"  Failed nodes: {result.failed_nodes}")
    print(f"  Total migrations: {result.total_migrations}")
    print(f"  Tasks lost: {result.tasks_lost_to_failure}")
    print(f"  Total downtime: {result.total_downtime:.2f}")

    print("\n  Failure Events:")
    for fe in result.failure_events:
        recover = f"{fe.recover_time:.1f}" if fe.recovered else "permanent"
        print(f"    - {fe.node_id}: t={fe.failure_time:.1f} -> {recover} [{fe.failure_type}] {fe.description}")

    print("\n  Migrated Tasks:")
    for mt in result.migrated_tasks:
        print(f"    - {mt}")

    interrupted_slots = [s for s in result.slots if s.interrupted_by_failure]
    migrated_slots = [s for s in result.slots if s.is_migrated]
    print(f"\n  Interrupted slots: {len(interrupted_slots)}")
    for s in interrupted_slots:
        print(f"    - {s.task_id} on {s.node_id} [{s.start_time:.1f}-{s.end_time:.1f}]")
    print(f"  Migrated slots: {len(migrated_slots)}")
    for s in migrated_slots:
        print(f"    - {s.task_id} on {s.node_id} [{s.start_time:.1f}-{s.end_time:.1f}]")

    assert len(result.failed_nodes) > 0, "Should have failed nodes with chaos injection"
    assert len(result.failure_events) > 0, "Should have failure events"
    print("\n  PASSED\n")


def test_chaos_no_reschedule():
    print("=" * 60)
    print("TEST 3: Chaos injection WITHOUT reschedule (tasks lost)")
    print("=" * 60)
    nodes, tasks, chaos = ConfigParser.load(
        "configs/cluster.json", "configs/tasks.json", "configs/chaos.json"
    )
    scheduler = ImprovedDRFScheduler(
        nodes=nodes,
        tasks=tasks,
        chaos_config=chaos,
        enable_heartbeat=False,
        reschedule_on_failure=False,
    )
    result = scheduler.schedule()

    print(f"  Makespan: {result.makespan:.2f}")
    print(f"  Total migrations: {result.total_migrations}")
    print(f"  Tasks lost: {result.tasks_lost_to_failure}")
    print(f"  Migrated tasks: {result.migrated_tasks}")

    assert result.total_migrations == 0, "No migrations expected when reschedule disabled"
    assert len(result.tasks_lost_to_failure) > 0, "Tasks should be lost when no reschedule"
    print("  PASSED\n")


def test_heartbeat_detection():
    print("=" * 60)
    print("TEST 4: Heartbeat-based failure detection")
    print("=" * 60)
    node = ComputeNode(node_id="test-node", cpu_total=16, gpu_memory_total=80, heartbeat_interval=1.0)
    task1 = Task(task_id="hb-task-1", cpu=8, gpu_memory=40, duration=30, priority=Priority.HIGH, user="user-a")
    task2 = Task(task_id="hb-task-2", cpu=8, gpu_memory=20, duration=15, priority=Priority.MEDIUM, user="user-b")

    scheduler = ImprovedDRFScheduler(
        nodes=[node],
        tasks=[task1, task2],
        chaos_config=None,
        heartbeat_timeout=5.0,
        enable_heartbeat=True,
        reschedule_on_failure=True,
    )
    result = scheduler.schedule()

    print(f"  Makespan: {result.makespan:.2f}")
    print(f"  Slots: {len(result.slots)}")
    for s in result.slots:
        print(f"    - {s.task_id} on {s.node_id} [{s.start_time:.1f}-{s.end_time:.1f}] migrated={s.is_migrated} interrupted={s.interrupted_by_failure}")

    assert len(result.slots) > 0, "Should have scheduled slots"
    print("  PASSED\n")


def test_permanent_node_failure():
    print("=" * 60)
    print("TEST 5: Permanent node failure (no recovery)")
    print("=" * 60)
    node_a = ComputeNode(node_id="node-a", cpu_total=16, gpu_memory_total=80)
    node_b = ComputeNode(node_id="node-b", cpu_total=16, gpu_memory_total=80)
    task1 = Task(task_id="perm-task-1", cpu=8, gpu_memory=40, duration=30, priority=Priority.HIGH, user="user-a")
    task2 = Task(task_id="perm-task-2", cpu=8, gpu_memory=40, duration=20, priority=Priority.MEDIUM, user="user-b")
    task3 = Task(task_id="perm-task-3", cpu=8, gpu_memory=40, duration=10, priority=Priority.LOW, user="user-c")

    from drf_scheduler.config_parser import ChaosConfig
    chaos = ChaosConfig.from_dict({
        "failures": [
            {
                "node_id": "node-a",
                "failure_time": 10.0,
                "recover_time": None,
                "type": "hardware",
                "description": "Permanent GPU failure",
                "permanent": True,
            }
        ]
    })

    scheduler = ImprovedDRFScheduler(
        nodes=[node_a, node_b],
        tasks=[task1, task2, task3],
        chaos_config=chaos,
        enable_heartbeat=False,
        reschedule_on_failure=True,
    )
    result = scheduler.schedule()

    print(f"  Makespan: {result.makespan:.2f}")
    print(f"  Failed nodes: {result.failed_nodes}")
    print(f"  Migrations: {result.total_migrations}")
    print(f"  Tasks lost: {result.tasks_lost_to_failure}")
    print(f"  Total downtime: {result.total_downtime:.2f}")
    print(f"  Slots: {len(result.slots)}")
    for s in result.slots:
        tag = ""
        if s.is_migrated:
            tag += " [MIGRATED]"
        if s.interrupted_by_failure:
            tag += " [INTERRUPTED]"
        print(f"    - {s.task_id} on {s.node_id} [{s.start_time:.1f}-{s.end_time:.1f}]{tag}")

    for fe in result.failure_events:
        print(f"  Failure: {fe.node_id} at t={fe.failure_time:.1f}, recovered={fe.recovered}")

    assert "node-a" in result.failed_nodes, "node-a should be in failed nodes"
    assert result.total_migrations > 0, "Should have migrated tasks from failed node"
    print("  PASSED\n")


if __name__ == "__main__":
    test_basic_no_chaos()
    test_chaos_with_migration()
    test_chaos_no_reschedule()
    test_heartbeat_detection()
    test_permanent_node_failure()
    print("=" * 60)
    print("ALL TESTS PASSED!")
    print("=" * 60)
