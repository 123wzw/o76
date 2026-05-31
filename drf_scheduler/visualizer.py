from __future__ import annotations
import html
from typing import List, Dict
from .models import ScheduleResult, ComputeNode, ScheduleSlot, Priority

_PALETTE = [
    "#4E79A7", "#F28E2B", "#E15759", "#76B7B2", "#59A14F",
    "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#BAB0AC",
]

_PRIORITY_COLORS = {
    Priority.LOW: "#8ecae6",
    Priority.MEDIUM: "#219ebc",
    Priority.HIGH: "#fb8500",
    Priority.CRITICAL: "#d62828",
}


class Visualizer:
    def __init__(self, result: ScheduleResult, nodes: List[ComputeNode], tasks: List):
        self.result = result
        self.nodes = nodes
        self.tasks = tasks
        self._task_map = {t.task_id: t for t in tasks}
        self._node_map = {n.node_id: n for n in nodes}
        self._task_color_map: Dict[str, str] = {}
        self._assign_colors()

    def _assign_colors(self):
        for i, task_id in enumerate(sorted(set(s.task_id for s in self.result.slots))):
            self._task_color_map[task_id] = _PALETTE[i % len(_PALETTE)]

    def _render_gantt_svg(self) -> str:
        if not self.result.slots:
            return '<text x="10" y="30" font-size="14">No scheduled tasks</text>'
        makespan = self.result.makespan if self.result.makespan > 0 else 1.0
        chart_width = 900
        margin_left = 120
        margin_right = 30
        margin_top = 50
        bar_height = 32
        row_gap = 8
        usable_width = chart_width - margin_left - margin_right
        node_ids = sorted(set(s.node_id for s in self.result.slots))
        if not node_ids:
            node_ids = [n.node_id for n in self.nodes]
        all_node_ids = sorted(set(n.node_id for n in self.nodes))
        chart_height = margin_top + len(all_node_ids) * (bar_height + row_gap) + 40
        parts = []
        parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{chart_width}" height="{chart_height}" viewBox="0 0 {chart_width} {chart_height}">')
        parts.append('<style>')
        parts.append('  .gantt-bg { fill: #f8f9fa; }')
        parts.append('  .gantt-bar { rx: 4; ry: 4; cursor: pointer; }')
        parts.append('  .gantt-bar:hover { opacity: 0.8; }')
        parts.append('  .gantt-bar.interrupted { stroke-dasharray: 4 2; }')
        parts.append('  .gantt-bar.migrated { stroke: #9c27b0 !important; stroke-width: 3 !important; }')
        parts.append('  .gantt-failure-zone { fill: #f44336; fill-opacity: 0.15; stroke: #f44336; stroke-width: 2; stroke-dasharray: 4 2; }')
        parts.append('  .gantt-failure-marker { fill: #f44336; }')
        parts.append('  .gantt-label { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 12px; fill: #333; }')
        parts.append('  .gantt-label.failed { fill: #f44336; font-weight: bold; }')
        parts.append('  .gantt-title { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 16px; font-weight: bold; fill: #212529; }')
        parts.append('  .gantt-axis { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 10px; fill: #868e96; }')
        parts.append('  .gantt-grid { stroke: #e9ecef; stroke-width: 1; }')
        parts.append('  .gantt-bar-text { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 10px; fill: white; pointer-events: none; }')
        parts.append('</style>')
        parts.append(f'<rect class="gantt-bg" x="0" y="0" width="{chart_width}" height="{chart_height}" rx="8"/>')
        parts.append(f'<text class="gantt-title" x="{margin_left}" y="30">Scheduling Gantt Chart (Makespan: {makespan:.1f})</text>')
        num_ticks = 10
        for i in range(num_ticks + 1):
            t = makespan * i / num_ticks
            x = margin_left + usable_width * i / num_ticks
            parts.append(f'<line class="gantt-grid" x1="{x:.1f}" y1="{margin_top}" x2="{x:.1f}" y2="{margin_top + len(all_node_ids) * (bar_height + row_gap)}"/>')
            parts.append(f'<text class="gantt-axis" x="{x:.1f}" y="{margin_top - 8}" text-anchor="middle">{t:.1f}</text>')
        failure_events_by_node: Dict[str, list] = {}
        for fe in self.result.failure_events:
            failure_events_by_node.setdefault(fe.node_id, []).append(fe)
        for row_idx, node_id in enumerate(all_node_ids):
            y = margin_top + row_idx * (bar_height + row_gap)
            node_obj = self._node_map.get(node_id)
            has_failed = node_id in self.result.failed_nodes
            label_class = "gantt-label failed" if has_failed else "gantt-label"
            label_suffix = " [FAILED]" if has_failed else ""
            parts.append(f'<text class="{label_class}" x="{margin_left - 10}" y="{y + bar_height / 2 + 4}" text-anchor="end">{html.escape(node_id)}{label_suffix}</text>')
            for fe in failure_events_by_node.get(node_id, []):
                fail_x = margin_left + (fe.failure_time / makespan) * usable_width
                recover_t = fe.recover_time if fe.recovered and fe.recover_time is not None else makespan
                fail_w = max(4, ((recover_t - fe.failure_time) / makespan) * usable_width)
                parts.append(f'<rect class="gantt-failure-zone" x="{fail_x:.1f}" y="{y - 2}" width="{fail_w:.1f}" height="{bar_height + 4}">')
                parts.append(f'  <title>Node Failure: {fe.failure_type} at t={fe.failure_time:.1f} | {"recovered" if fe.recovered else "permanent"}</title>')
                parts.append('</rect>')
            for slot in self.result.slots:
                if slot.node_id != node_id:
                    continue
                x = margin_left + (slot.start_time / makespan) * usable_width
                w = max(2, (slot.duration / makespan) * usable_width)
                color = self._task_color_map.get(slot.task_id, "#666")
                task_obj = self._task_map.get(slot.task_id)
                prio = task_obj.priority if task_obj else Priority.MEDIUM
                border_color = _PRIORITY_COLORS.get(prio, "#666")
                extra_class = ""
                if slot.interrupted_by_failure:
                    extra_class += " interrupted"
                if slot.is_migrated:
                    extra_class += " migrated"
                parts.append(f'<rect class="gantt-bar{extra_class}" x="{x:.1f}" y="{y}" width="{w:.1f}" height="{bar_height}" fill="{color}" stroke="{border_color}" stroke-width="2">')
                tooltip_parts = [f'{html.escape(slot.task_id)}', f'{html.escape(node_id)}', f'[{slot.start_time:.1f}-{slot.end_time:.1f}]', f'CPU:{slot.cpu_allocated} GPU:{slot.gpu_memory_allocated}']
                if slot.is_migrated:
                    tooltip_parts.append("[MIGRATED]")
                if slot.interrupted_by_failure:
                    tooltip_parts.append("[INTERRUPTED BY FAILURE]")
                parts.append(f'  <title>{" | ".join(tooltip_parts)}</title>')
                parts.append('</rect>')
                if w > 30:
                    label = slot.task_id if len(slot.task_id) <= 10 else slot.task_id[:8] + ".."
                    parts.append(f'<text class="gantt-bar-text" x="{x + w / 2:.1f}" y="{y + bar_height / 2 + 3}" text-anchor="middle">{html.escape(label)}</text>')
        parts.append('</svg>')
        return "\n".join(parts)

    def _render_utilization_svg(self) -> str:
        if not self.result.per_node_utilization:
            return '<text x="10" y="30" font-size="14">No utilization data</text>'
        chart_width = 500
        margin_left = 120
        margin_right = 30
        margin_top = 50
        bar_height = 24
        bar_gap = 6
        group_gap = 16
        node_ids = sorted(self.result.per_node_utilization.keys())
        num_bars = len(node_ids) * 2
        chart_height = margin_top + num_bars * (bar_height + bar_gap) + len(node_ids) * group_gap + 60
        usable_width = chart_width - margin_left - margin_right
        parts = []
        parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{chart_width}" height="{chart_height}" viewBox="0 0 {chart_width} {chart_height}">')
        parts.append('<style>')
        parts.append('  .util-bg { fill: #f8f9fa; }')
        parts.append('  .util-title { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 16px; font-weight: bold; fill: #212529; }')
        parts.append('  .util-label { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 11px; fill: #333; }')
        parts.append('  .util-value { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 10px; fill: #495057; }')
        parts.append('  .util-axis { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; font-size: 10px; fill: #868e96; }')
        parts.append('  .util-grid { stroke: #e9ecef; stroke-width: 1; }')
        parts.append('  .util-bar-bg { fill: #e9ecef; rx: 3; ry: 3; }')
        parts.append('  .util-bar { rx: 3; ry: 3; }')
        parts.append('</style>')
        parts.append(f'<rect class="util-bg" x="0" y="0" width="{chart_width}" height="{chart_height}" rx="8"/>')
        parts.append(f'<text class="util-title" x="{margin_left}" y="30">Resource Utilization Report</text>')
        for i in range(11):
            x = margin_left + usable_width * i / 10
            parts.append(f'<line class="util-grid" x1="{x:.1f}" y1="{margin_top}" x2="{x:.1f}" y2="{chart_height - 30}"/>')
            parts.append(f'<text class="util-axis" x="{x:.1f}" y="{chart_height - 16}" text-anchor="middle">{i * 10}%</text>')
        y_cursor = margin_top
        for node_id in node_ids:
            utils = self.result.per_node_utilization[node_id]
            cpu_pct = utils.get("cpu", 0.0) * 100
            gpu_pct = utils.get("gpu_memory", 0.0) * 100
            parts.append(f'<text class="util-label" x="{margin_left - 10}" y="{y_cursor + bar_height}" text-anchor="end">{html.escape(node_id)} CPU</text>')
            parts.append(f'<rect class="util-bar-bg" x="{margin_left}" y="{y_cursor}" width="{usable_width}" height="{bar_height}"/>')
            cpu_w = usable_width * cpu_pct / 100
            parts.append(f'<rect class="util-bar" x="{margin_left}" y="{y_cursor}" width="{cpu_w:.1f}" height="{bar_height}" fill="#4E79A7"/>')
            parts.append(f'<text class="util-value" x="{margin_left + cpu_w + 4:.1f}" y="{y_cursor + bar_height - 6}">{cpu_pct:.1f}%</text>')
            y_cursor += bar_height + bar_gap
            parts.append(f'<text class="util-label" x="{margin_left - 10}" y="{y_cursor + bar_height}" text-anchor="end">{html.escape(node_id)} GPU</text>')
            parts.append(f'<rect class="util-bar-bg" x="{margin_left}" y="{y_cursor}" width="{usable_width}" height="{bar_height}"/>')
            gpu_w = usable_width * gpu_pct / 100
            parts.append(f'<rect class="util-bar" x="{margin_left}" y="{y_cursor}" width="{gpu_w:.1f}" height="{bar_height}" fill="#E15759"/>')
            parts.append(f'<text class="util-value" x="{margin_left + gpu_w + 4:.1f}" y="{y_cursor + bar_height - 6}">{gpu_pct:.1f}%</text>')
            y_cursor += bar_height + group_gap
        parts.append('</svg>')
        return "\n".join(parts)

    def _render_summary_table(self) -> str:
        rows = []
        rows.append('<table class="summary-table">')
        rows.append('<thead><tr><th>Task</th><th>Node</th><th>Priority</th><th>User</th><th>CPU</th><th>GPU Mem</th><th>Start</th><th>End</th><th>Duration</th><th>Status</th></tr></thead>')
        rows.append('<tbody>')
        for slot in self.result.slots:
            task = self._task_map.get(slot.task_id)
            prio = task.priority.name if task else "N/A"
            user = task.user if task else "N/A"
            border_color = _PRIORITY_COLORS.get(task.priority if task else Priority.MEDIUM, "#666")
            if slot.is_migrated:
                border_color = "#9c27b0"
            border = f'border-left: 3px solid {border_color}'
            status_parts = []
            if slot.is_migrated:
                status_parts.append('<span style="color:#9c27b0; font-weight:bold;">MIGRATED</span>')
            if slot.interrupted_by_failure:
                status_parts.append('<span style="color:#dc3545; font-weight:bold;">INTERRUPTED</span>')
            status = ", ".join(status_parts) if status_parts else "OK"
            rows.append(f'<tr style="{border}">')
            rows.append(f'<td>{html.escape(slot.task_id)}</td>')
            rows.append(f'<td>{html.escape(slot.node_id)}</td>')
            rows.append(f'<td>{prio}</td>')
            rows.append(f'<td>{html.escape(user)}</td>')
            rows.append(f'<td>{slot.cpu_allocated:.1f}</td>')
            rows.append(f'<td>{slot.gpu_memory_allocated:.1f}</td>')
            rows.append(f'<td>{slot.start_time:.1f}</td>')
            rows.append(f'<td>{slot.end_time:.1f}</td>')
            rows.append(f'<td>{slot.duration:.1f}</td>')
            rows.append(f'<td>{status}</td>')
            rows.append('</tr>')
        rows.append('</tbody></table>')
        return "\n".join(rows)

    def _render_failure_table(self) -> str:
        if not self.result.failure_events:
            return ""
        rows = []
        rows.append('<h2>Chaos Injection & Failures</h2>')
        rows.append('<div style="background:white;border-radius:8px;padding:12px;box-shadow:0 1px 3px rgba(0,0,0,0.1);overflow-x:auto;">')
        rows.append('<table class="summary-table">')
        rows.append('<thead><tr><th>Node</th><th>Failure Time</th><th>Recover Time</th><th>Type</th><th>Status</th><th>Description</th></tr></thead>')
        rows.append('<tbody>')
        for fe in self.result.failure_events:
            recover_str = f"{fe.recover_time:.1f}" if fe.recovered and fe.recover_time is not None else "N/A"
            status = "Recovered" if fe.recovered else "Permanent"
            status_style = "color:#28a745;" if fe.recovered else "color:#dc3545; font-weight:bold;"
            rows.append(f'<tr style="border-left: 3px solid #dc3545;">')
            rows.append(f'<td><b>{html.escape(fe.node_id)}</b></td>')
            rows.append(f'<td>{fe.failure_time:.1f}</td>')
            rows.append(f'<td>{recover_str}</td>')
            rows.append(f'<td>{html.escape(fe.failure_type)}</td>')
            rows.append(f'<td style="{status_style}">{status}</td>')
            rows.append(f'<td>{html.escape(fe.description)}</td>')
            rows.append('</tr>')
        rows.append('</tbody></table></div>')
        return "\n".join(rows)

    def generate_html(self, output_path: str):
        gantt_svg = self._render_gantt_svg()
        util_svg = self._render_utilization_svg()
        summary_table = self._render_summary_table()
        failure_table = self._render_failure_table()
        preempted = ", ".join(self.result.preempted_tasks) if self.result.preempted_tasks else "None"
        unscheduled = ", ".join(self.result.unscheduled_tasks) if self.result.unscheduled_tasks else "None"
        migrated = ", ".join(self.result.migrated_tasks) if self.result.migrated_tasks else "None"
        lost = ", ".join(self.result.tasks_lost_to_failure) if self.result.tasks_lost_to_failure else "None"
        has_chaos = len(self.result.failure_events) > 0
        chaos_flag = " [WITH CHAOS INJECTION]" if has_chaos else ""
        html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Heterogeneous Resource Scheduling Report</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; background: #f0f2f5; color: #212529; padding: 20px; }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{ font-size: 24px; margin-bottom: 8px; color: #1a1a2e; }}
  h2 {{ font-size: 18px; margin: 24px 0 12px; color: #16213e; border-bottom: 2px solid #0f3460; padding-bottom: 4px; }}
  .metrics {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 16px 0; }}
  .metric-card {{ background: white; border-radius: 8px; padding: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }}
  .metric-card .label {{ font-size: 12px; color: #868e96; text-transform: uppercase; letter-spacing: 0.5px; }}
  .metric-card .value {{ font-size: 28px; font-weight: 700; color: #1a1a2e; margin-top: 4px; }}
  .metric-card.warning {{ border-left: 4px solid #ff9800; }}
  .metric-card.danger {{ border-left: 4px solid #f44336; }}
  .metric-card.success {{ border-left: 4px solid #4caf50; }}
  .chart-container {{ background: white; border-radius: 8px; padding: 20px; margin: 12px 0; box-shadow: 0 1px 3px rgba(0,0,0,0.1); overflow-x: auto; }}
  .chart-container svg {{ width: 100%; height: auto; }}
  .summary-table {{ width: 100%; border-collapse: collapse; font-size: 13px; margin: 12px 0; }}
  .summary-table thead {{ background: #1a1a2e; color: white; }}
  .summary-table th, .summary-table td {{ padding: 8px 12px; text-align: left; border-bottom: 1px solid #e9ecef; }}
  .summary-table tbody tr:nth-child(even) {{ background: #f8f9fa; }}
  .summary-table tbody tr:hover {{ background: #e9ecef; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 12px 0; }}
  .legend-item {{ display: flex; align-items: center; gap: 6px; font-size: 12px; }}
  .legend-color {{ width: 16px; height: 16px; border-radius: 3px; }}
  .legend-stripe {{ width: 16px; height: 16px; background: repeating-linear-gradient(45deg, #f44336, #f44336 4px, transparent 4px, transparent 8px); border-radius: 3px; }}
  .legend-purple {{ width: 16px; height: 16px; border: 3px solid #9c27b0; border-radius: 3px; }}
  .info-box {{ background: #fff3cd; border: 1px solid #ffc107; border-radius: 6px; padding: 12px 16px; margin: 12px 0; font-size: 13px; }}
  .info-box.preempted {{ background: #f8d7da; border-color: #f5c6cb; }}
  .info-box.chaos {{ background: #fff3cd; border-color: #ff9800; }}
  .info-box.migration {{ background: #f3e5f5; border-color: #9c27b0; }}
  .chaos-banner {{ background: linear-gradient(135deg, #f44336 0%, #ff9800 100%); color: white; padding: 10px 16px; border-radius: 6px; margin: 12px 0; font-weight: 600; }}
</style>
</head>
<body>
<div class="container">
  <h1>Heterogeneous Resource Scheduling Report{html.escape(chaos_flag)}</h1>
  <p style="color:#868e96;">Improved DRF Algorithm - Scheduling Simulation Result</p>

  {"<div class='chaos-banner'>⚠ CHAOS INJECTION ACTIVE - Node failures simulated during scheduling</div>" if has_chaos else ""}

  <h2>Overall Metrics</h2>
  <div class="metrics">
    <div class="metric-card"><div class="label">Makespan</div><div class="value">{self.result.makespan:.1f}</div></div>
    <div class="metric-card"><div class="label">Avg CPU Utilization</div><div class="value">{self.result.avg_cpu_utilization * 100:.1f}%</div></div>
    <div class="metric-card"><div class="label">Avg GPU Utilization</div><div class="value">{self.result.avg_gpu_utilization * 100:.1f}%</div></div>
    <div class="metric-card"><div class="label">Scheduled Tasks</div><div class="value">{len(self.result.slots)}</div></div>
    <div class="metric-card"><div class="label">Preempted Tasks</div><div class="value">{len(self.result.preempted_tasks)}</div></div>
    <div class="metric-card"><div class="label">Unscheduled Tasks</div><div class="value">{len(self.result.unscheduled_tasks)}</div></div>
    <div class="metric-card warning"><div class="label">Failed Nodes</div><div class="value">{len(self.result.failed_nodes)}</div></div>
    <div class="metric-card success"><div class="label">Task Migrations</div><div class="value">{self.result.total_migrations}</div></div>
    <div class="metric-card danger"><div class="label">Tasks Lost</div><div class="value">{len(self.result.tasks_lost_to_failure)}</div></div>
    <div class="metric-card warning"><div class="label">Total Downtime</div><div class="value">{self.result.total_downtime:.1f}</div></div>
  </div>

  <h2>Legend</h2>
  <div class="legend">
    <div class="legend-item"><div class="legend-color" style="background:#8ecae6"></div>Priority: LOW</div>
    <div class="legend-item"><div class="legend-color" style="background:#219ebc"></div>Priority: MEDIUM</div>
    <div class="legend-item"><div class="legend-color" style="background:#fb8500"></div>Priority: HIGH</div>
    <div class="legend-item"><div class="legend-color" style="background:#d62828"></div>Priority: CRITICAL</div>
    <div class="legend-item"><div class="legend-stripe"></div>Interrupted by Failure</div>
    <div class="legend-item"><div class="legend-purple"></div>Migrated Task</div>
    <div class="legend-item"><div class="legend-color" style="background:#f44336; opacity:0.15; border:2px dashed #f44336;"></div>Node Down Period</div>
  </div>

  <h2>Scheduling Gantt Chart</h2>
  <div class="chart-container">
    {gantt_svg}
  </div>

  <h2>Resource Utilization</h2>
  <div class="chart-container">
    {util_svg}
  </div>

  {failure_table}

  <h2>Schedule Details</h2>
  <div style="background:white;border-radius:8px;padding:12px;box-shadow:0 1px 3px rgba(0,0,0,0.1);overflow-x:auto;">
    {summary_table}
  </div>

  {"<div class='info-box preempted'>Preempted Tasks: " + html.escape(preempted) + "</div>" if self.result.preempted_tasks else ""}
  {"<div class='info-box'>Unscheduled Tasks: " + html.escape(unscheduled) + "</div>" if self.result.unscheduled_tasks else ""}
  {"<div class='info-box migration'>Migrated Tasks (" + str(self.result.total_migrations) + "): " + html.escape(migrated) + "</div>" if self.result.migrated_tasks else ""}
  {"<div class='info-box preempted'>Tasks Lost to Failure (" + str(len(self.result.tasks_lost_to_failure)) + "): " + html.escape(lost) + "</div>" if self.result.tasks_lost_to_failure else ""}
</div>
</body>
</html>"""
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(html_content)

    def generate_svg_gantt(self, output_path: str):
        svg = self._render_gantt_svg()
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(svg)

    def generate_svg_utilization(self, output_path: str):
        svg = self._render_utilization_svg()
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(svg)
