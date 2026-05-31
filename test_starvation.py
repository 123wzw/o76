from drf_scheduler.config_parser import ConfigParser
from drf_scheduler.scheduler import ImprovedDRFScheduler

def run_test(scheduler_kwargs, label):
    nodes, tasks, _ = ConfigParser.load('configs/starvation_cluster.json', 'configs/starvation_tasks.json')
    scheduler = ImprovedDRFScheduler(nodes=nodes, tasks=tasks, **scheduler_kwargs)
    result = scheduler.schedule()
    for slot in result.slots:
        if slot.task_id == 'BIG-JOB-001':
            print(f'{label}: BIG-JOB starts at t={slot.start_time:.1f}, makespan={result.makespan:.1f}')
            return slot.start_time, result.makespan
    return None, None

print('='*60)
print('Comparison: Old DRF vs Improved DRF with Aging + Size-Aware')
print('='*60)

old_kwargs = {
    'preemption_enabled': False,
    'aging_factor': 0.0,
    'job_size_aware': False,
    'cumulative_share_weight': 0.0,
    'enable_heartbeat': False,
}

new_kwargs = {
    'preemption_enabled': False,
    'enable_heartbeat': False,
}

t_old, ms_old = run_test(old_kwargs, 'OLD (no fix)')
t_new, ms_new = run_test(new_kwargs, 'NEW (with fix)')

print('='*60)
if t_old is not None and t_new is not None:
    improvement = t_old - t_new
    print(f'Big job start time improved by {improvement:.1f} time units ({improvement/t_old*100:.0f}% reduction in wait)')
    print(f'Makespan improved by {ms_old - ms_new:.1f} time units ({(ms_old-ms_new)/ms_old*100:.1f}% reduction)')
