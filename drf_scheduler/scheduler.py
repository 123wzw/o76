from __future__ import annotations
import heapq
from copy import deepcopy
from typing import List, Dict, Optional, Tuple
from .models import Task, ComputeNode, ScheduleSlot, ScheduleResult, Priority, NodeStatus
from .config_parser import ChaosConfig


class ImprovedDRFScheduler:
    def __init__(
        self,
        nodes: List[ComputeNode],
        tasks: List[Task],
        preemption_enabled: bool = True,
        priority_weight_factor: float = 2.0,
        stranded_reclaim: bool = True,
        aging_factor: float = 0.05,
        job_size_aware: bool = True,
        job_size_weight: float = 0.5,
        cumulative_share_weight: float = 0.7,
        chaos_config: Optional[ChaosConfig] = None,
        heartbeat_timeout: float = 3.0,
        enable_heartbeat: bool = True,
        reschedule_on_failure: bool = True,
    ):
        self.nodes = deepcopy(nodes)
        self.tasks = list(tasks)
        self.preemption_enabled = preemption_enabled
        self.priority_weight_factor = priority_weight_factor
        self.stranded_reclaim = stranded_reclaim
        self.aging_factor = aging_factor
        self.job_size_aware = job_size_aware
        self.job_size_weight = job_size_weight
        self.cumulative_share_weight = cumulative_share_weight
        self.chaos_config = chaos_config
        self.heartbeat_timeout = heartbeat_timeout
        self.enable_heartbeat = enable_heartbeat
        self.reschedule_on_failure = reschedule_on_failure

        self.user_allocated: Dict[str, Dict[str, float]] = {}
        self.user_cumulative: Dict[str, Dict[str, float]] = {}
        self.current_time = 0.0
        self.running_heap: List[Tuple[float, int, Task, ComputeNode]] = []
        self._seq = 0
        self.result = ScheduleResult()

        self._total_cpu = sum(n.cpu_total for n in self.nodes)
        self._total_gpu = sum(n.gpu_memory_total for n in self.nodes)
        self._node_map: Dict[str, ComputeNode] = {n.node_id: n for n in self.nodes}

        self._processed_failures: set = set()
        self._processed_recoveries: set = set()

        all_task_sizes = []
        for t in self.tasks:
            cpu_share = t.cpu / self._total_cpu if self._total_cpu > 0 else 0
            gpu_share = t.gpu_memory / self._total_gpu if self._total_gpu > 0 else 0
            size = max(cpu_share, gpu_share) * t.duration
            all_task_sizes.append(size)
        self._max_task_size = max(all_task_sizes) if all_task_sizes else 1.0

    def _next_seq(self) -> int:
        s = self._seq
        self._seq += 1
        return s

    def _task_size(self, task: Task) -> float:
        cpu_share = task.cpu / self._total_cpu if self._total_cpu > 0 else 0
        gpu_share = task.gpu_memory / self._total_gpu if self._total_gpu > 0 else 0
        return max(cpu_share, gpu_share) * task.duration

    def _compute_dominant_share(self, user: str) -> float:
        allocated = self.user_allocated.get(user, {"cpu": 0.0, "gpu_memory": 0.0})
        cumulative = self.user_cumulative.get(user, {"cpu_time": 0.0, "gpu_time": 0.0})

        if self._total_cpu == 0 and self._total_gpu == 0:
            return 0.0

        current_shares = []
        cumulative_shares = []

        elapsed = max(self.current_time, 1e-9)
        if self._total_cpu > 0:
            current_shares.append(allocated.get("cpu", 0.0) / self._total_cpu)
            cumulative_shares.append(cumulative.get("cpu_time", 0.0) / (self._total_cpu * elapsed))
        if self._total_gpu > 0:
            current_shares.append(allocated.get("gpu_memory", 0.0) / self._total_gpu)
            cumulative_shares.append(cumulative.get("gpu_time", 0.0) / (self._total_gpu * elapsed))

        current_dom = max(current_shares) if current_shares else 0.0
        cumulative_dom = max(cumulative_shares) if cumulative_shares else 0.0

        blended = (1.0 - self.cumulative_share_weight) * current_dom + self.cumulative_share_weight * cumulative_dom
        return blended

    def _aging_multiplier(self, task: Task) -> float:
        wait_time = max(0.0, self.current_time - task.submit_time)
        return 1.0 / (1.0 + self.aging_factor * wait_time)

    def _size_compensation(self, task: Task) -> float:
        if not self.job_size_aware:
            return 1.0
        norm_size = min(
            1.0,
            self._task_size(task) / max(self._max_task_size, 1e-9),
        )
        compensation = 1.0 - self.job_size_weight * norm_size
        return max(compensation, 0.1)

    def _priority_multiplier(self, priority: Priority) -> float:
        return 1.0 / (1.0 + (priority - 1) * (self.priority_weight_factor - 1.0) / 3.0)

    def _effective_share(self, user: str, task: Task) -> float:
        base = self._compute_dominant_share(user)
        prio_mult = self._priority_multiplier(task.priority)
        aging_mult = self._aging_multiplier(task)
        size_mult = self._size_compensation(task)
        return base * prio_mult * aging_mult * size_mult

    def _select_user_and_task(self, pending: List[Task]) -> Optional[Task]:
        if not pending:
            return None
        by_user: Dict[str, List[Task]] = {}
        for t in pending:
            by_user.setdefault(t.user, []).append(t)
        best_task = None
        best_score = float("inf")
        for user, user_tasks in by_user.items():
            user_tasks.sort(key=lambda t: (-t.priority, t.submit_time))
            candidate = user_tasks[0]
            score = self._effective_share(user, candidate)
            if score < best_score:
                best_score = score
                best_task = candidate
        return best_task

    def _find_best_fit_node(self, task: Task) -> Optional[ComputeNode]:
        best_node = None
        best_fit_score = float("inf")
        for node in self.nodes:
            if not node.can_fit(task):
                continue
            remaining_cpu = node.cpu_available - task.cpu
            remaining_gpu = node.gpu_memory_available - task.gpu_memory
            cpu_ratio = remaining_cpu / node.cpu_total if node.cpu_total > 0 else 0.0
            gpu_ratio = remaining_gpu / node.gpu_memory_total if node.gpu_memory_total > 0 else 0.0
            fit_score = abs(cpu_ratio - gpu_ratio) + (cpu_ratio + gpu_ratio) * 0.01
            if fit_score < best_fit_score:
                best_fit_score = fit_score
                best_node = node
        return best_node

    def _update_cumulative(self, delta: float):
        if delta <= 0:
            return
        for user, cum in self.user_cumulative.items():
            alloc = self.user_allocated.get(user, {"cpu": 0.0, "gpu_memory": 0.0})
            cum["cpu_time"] = cum.get("cpu_time", 0.0) + alloc.get("cpu", 0.0) * delta
            cum["gpu_time"] = cum.get("gpu_time", 0.0) + alloc.get("gpu_memory", 0.0) * delta

    def _complete_finished_tasks(self, up_to_time: float) -> List[Task]:
        newly_free = []
        while self.running_heap and self.running_heap[0][0] <= up_to_time:
            end_time, _seq, task, node = heapq.heappop(self.running_heap)
            delta = max(0.0, end_time - self.current_time)
            if delta > 0:
                self._update_cumulative(delta)
                self.current_time = end_time
            node.release(task)
            if task.user not in self.user_allocated:
                self.user_allocated[task.user] = {"cpu": 0.0, "gpu_memory": 0.0}
            self.user_allocated[task.user]["cpu"] = max(
                0.0, self.user_allocated[task.user].get("cpu", 0.0) - task.cpu
            )
            self.user_allocated[task.user]["gpu_memory"] = max(
                0.0, self.user_allocated[task.user].get("gpu_memory", 0.0) - task.gpu_memory
            )
            newly_free.append(task)
        return newly_free

    def _process_chaos_injection(self) -> Tuple[List[ComputeNode], List[ComputeNode]]:
        failed_nodes = []
        recovered_nodes = []
        if self.chaos_config is None:
            return failed_nodes, recovered_nodes

        for failure in self.chaos_config.get_events_up_to(self.current_time):
            key = (failure["node_id"], failure["failure_time"])
            if key in self._processed_failures:
                continue
            self._processed_failures.add(key)
            node = self._node_map.get(failure["node_id"])
            if node is not None and node.status == NodeStatus.ONLINE:
                event = node.mark_failed(
                    failure_time=self.current_time,
                    failure_type=failure["failure_type"],
                    description=failure["description"],
                )
                self.result.failure_events.append(event)
                if node.node_id not in self.result.failed_nodes:
                    self.result.failed_nodes.append(node.node_id)
                failed_nodes.append(node)

        for failure in self.chaos_config.get_recoveries_up_to(self.current_time):
            key = (failure["node_id"], failure["recover_time"])
            if key in self._processed_recoveries:
                continue
            if failure.get("permanent", False):
                continue
            self._processed_recoveries.add(key)
            node = self._node_map.get(failure["node_id"])
            if node is not None and node.status == NodeStatus.FAILED:
                node.mark_recovered(recover_time=self.current_time)
                recovered_nodes.append(node)

        return failed_nodes, recovered_nodes

    def _migrate_tasks_from_failed_node(self, node: ComputeNode) -> List[Task]:
        migrated_tasks = []
        new_running = []
        for end_time, seq, task, rnode in self.running_heap:
            if rnode.node_id == node.node_id:
                orig_start = end_time - task.duration
                slot = ScheduleSlot(
                    task_id=task.task_id,
                    node_id=rnode.node_id,
                    start_time=orig_start,
                    end_time=self.current_time,
                    cpu_allocated=task.cpu,
                    gpu_memory_allocated=task.gpu_memory,
                    is_migrated=False,
                    interrupted_by_failure=True,
                    original_node_id=None,
                )
                self.result.slots.append(slot)
                rnode.release(task)
                if task.user not in self.user_allocated:
                    self.user_allocated[task.user] = {"cpu": 0.0, "gpu_memory": 0.0}
                self.user_allocated[task.user]["cpu"] = max(
                    0.0, self.user_allocated[task.user].get("cpu", 0.0) - task.cpu
                )
                self.user_allocated[task.user]["gpu_memory"] = max(
                    0.0, self.user_allocated[task.user].get("gpu_memory", 0.0) - task.gpu_memory
                )
                completed_fraction = (self.current_time - orig_start) / max(task.duration, 1e-9)
                remaining_duration = max(0.1, task.duration * (1.0 - min(1.0, completed_fraction)))

                if self.reschedule_on_failure:
                    migrated_task = Task(
                        task_id=f"{task.task_id}-mig{task.migration_count + 1}",
                        cpu=task.cpu,
                        gpu_memory=task.gpu_memory,
                        duration=remaining_duration,
                        priority=task.priority,
                        user=task.user,
                        submit_time=self.current_time,
                        migration_count=task.migration_count + 1,
                        original_task_id=task.original_task_id or task.task_id,
                    )
                    self.result.migrated_tasks.append(migrated_task.task_id)
                    self.result.total_migrations += 1
                    migrated_tasks.append(migrated_task)
                else:
                    self.result.tasks_lost_to_failure.append(task.task_id)
            else:
                new_running.append((end_time, seq, task, rnode))
        self.running_heap = new_running
        heapq.heapify(self.running_heap)
        return migrated_tasks

    def _advance_to(self, target_time: float) -> List[Task]:
        delta = max(0.0, target_time - self.current_time)
        if delta > 0:
            self._update_cumulative(delta)
            self.current_time = target_time

        self._complete_finished_tasks(self.current_time)

        chaos_failed, recovered = self._process_chaos_injection()

        new_pending: List[Task] = []
        for node in chaos_failed:
            migrated = self._migrate_tasks_from_failed_node(node)
            new_pending.extend(migrated)

        return new_pending

    def _try_preempt(self, task: Task) -> Tuple[Optional[ComputeNode], List[Task]]:
        if not self.preemption_enabled:
            return None, []
        if task.priority < Priority.HIGH:
            return None, []
        running_by_node: Dict[str, List[Tuple[float, int, Task, ComputeNode]]] = {}
        for entry in self.running_heap:
            _end, _seq, rtask, rnode = entry
            if rtask.priority >= task.priority:
                continue
            running_by_node.setdefault(rnode.node_id, []).append(entry)
        best_node = None
        best_preempt_cost = float("inf")
        for node_id, entries in running_by_node.items():
            node = entries[0][3]
            freed_cpu = sum(e[2].cpu for e in entries)
            freed_gpu = sum(e[2].gpu_memory for e in entries)
            would_have_cpu = node.cpu_available + freed_cpu
            would_have_gpu = node.gpu_memory_available + freed_gpu
            if would_have_cpu >= task.cpu and would_have_gpu >= task.gpu_memory:
                preempt_cost = max(e[0] for e in entries) - self.current_time
                if preempt_cost < best_preempt_cost:
                    best_preempt_cost = preempt_cost
                    best_node = node
        if best_node is not None:
            new_running = []
            newly_preempted: List[Task] = []
            for end_time, seq, rtask, rnode in self.running_heap:
                if rnode.node_id == best_node.node_id and rtask.priority < task.priority:
                    orig_start = end_time - rtask.duration
                    slot = ScheduleSlot(
                        task_id=rtask.task_id,
                        node_id=rnode.node_id,
                        start_time=orig_start,
                        end_time=self.current_time,
                        cpu_allocated=rtask.cpu,
                        gpu_memory_allocated=rtask.gpu_memory,
                    )
                    self.result.slots.append(slot)
                    rnode.release(rtask)
                    self.result.preempted_tasks.append(rtask.task_id)
                    if rtask.user not in self.user_allocated:
                        self.user_allocated[rtask.user] = {"cpu": 0.0, "gpu_memory": 0.0}
                    self.user_allocated[rtask.user]["cpu"] = max(
                        0.0, self.user_allocated[rtask.user].get("cpu", 0.0) - rtask.cpu
                    )
                    self.user_allocated[rtask.user]["gpu_memory"] = max(
                        0.0, self.user_allocated[rtask.user].get("gpu_memory", 0.0) - rtask.gpu_memory
                    )
                    completed_frac = (self.current_time - orig_start) / max(rtask.duration, 1e-9)
                    remaining = max(0.1, rtask.duration * (1.0 - min(1.0, completed_frac)))
                    preempt_task = Task(
                        task_id=f"{rtask.task_id}-p{rtask.migration_count + 1}",
                        cpu=rtask.cpu,
                        gpu_memory=rtask.gpu_memory,
                        duration=remaining,
                        priority=rtask.priority,
                        user=rtask.user,
                        submit_time=self.current_time,
                        migration_count=rtask.migration_count + 1,
                        original_task_id=rtask.original_task_id or rtask.task_id,
                    )
                    newly_preempted.append(preempt_task)
                else:
                    new_running.append((end_time, seq, rtask, rnode))
            self.running_heap = new_running
            heapq.heapify(self.running_heap)
            return best_node, newly_preempted
        return None, []

    def _place_task(self, task: Task, node: ComputeNode):
        node.allocate(task)
        start = self.current_time
        end = start + task.duration
        is_migrated = task.migration_count > 0
        slot = ScheduleSlot(
            task_id=task.task_id,
            node_id=node.node_id,
            start_time=start,
            end_time=end,
            cpu_allocated=task.cpu,
            gpu_memory_allocated=task.gpu_memory,
            is_migrated=is_migrated,
            original_node_id=None,
        )
        self.result.slots.append(slot)
        seq = self._next_seq()
        heapq.heappush(self.running_heap, (end, seq, task, node))
        if task.user not in self.user_allocated:
            self.user_allocated[task.user] = {"cpu": 0.0, "gpu_memory": 0.0}
        self.user_allocated[task.user]["cpu"] += task.cpu
        self.user_allocated[task.user]["gpu_memory"] += task.gpu_memory
        if task.user not in self.user_cumulative:
            self.user_cumulative[task.user] = {"cpu_time": 0.0, "gpu_time": 0.0}

    def _get_next_event_time(self) -> Optional[float]:
        candidates = []
        if self.running_heap:
            candidates.append(self.running_heap[0][0])
        if self.chaos_config is not None:
            for failure in self.chaos_config.failures:
                if failure["failure_time"] > self.current_time:
                    candidates.append(failure["failure_time"])
                if failure.get("recover_time") is not None and failure["recover_time"] > self.current_time:
                    candidates.append(failure["recover_time"])
        return min(candidates) if candidates else None

    def schedule(self) -> ScheduleResult:
        pending: List[Task] = sorted(self.tasks, key=lambda t: (-t.priority, t.submit_time))
        max_iterations = (len(self.tasks) + 100) * 10
        iteration = 0

        while (pending or self.running_heap) and iteration < max_iterations:
            iteration += 1

            placed_any = True
            while placed_any and pending:
                placed_any = False
                task = self._select_user_and_task(pending)
                if task is None:
                    break
                best_node = self._find_best_fit_node(task)
                if best_node is not None:
                    self._place_task(task, best_node)
                    pending.remove(task)
                    placed_any = True
                    continue
                if self.preemption_enabled and task.priority >= Priority.HIGH:
                    preempt_node, newly_preempted = self._try_preempt(task)
                    if preempt_node is not None:
                        self._place_task(task, preempt_node)
                        pending.remove(task)
                        pending.extend(newly_preempted)
                        placed_any = True
                        continue

            next_time = self._get_next_event_time()
            if next_time is not None and next_time > self.current_time:
                migrated = self._advance_to(next_time)
                pending.extend(migrated)
            elif pending and not self.running_heap:
                for t in list(pending):
                    if self._find_best_fit_node(t) is None:
                        self.result.unscheduled_tasks.append(t.task_id)
                        pending.remove(t)
                if not pending:
                    break
            elif not pending and self.running_heap:
                earliest_end = self.running_heap[0][0]
                migrated = self._advance_to(earliest_end)
                pending.extend(migrated)
            else:
                break

        if pending:
            remaining = [t.task_id for t in pending]
            self.result.unscheduled_tasks.extend(remaining)

        while self.running_heap:
            end_time, _seq, task, node = heapq.heappop(self.running_heap)
            self._advance_to(end_time)

        self.result.makespan = max(
            (s.end_time for s in self.result.slots), default=0.0
        )
        self.result.slots.sort(key=lambda s: (s.start_time, s.node_id))
        self.result.compute_metrics(self.nodes)
        return self.result
