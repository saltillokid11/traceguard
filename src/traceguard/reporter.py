"""Trace serialization, local JSON trace persistence, and standalone HTML eval dashboard for TraceGuard."""

from __future__ import annotations

import datetime
import html
import json
import re
from pathlib import Path
from typing import Any

from traceguard.tools import AgentTrace


def serialize_trace(
    case: dict[str, Any],
    trace: AgentTrace,
    passed: bool,
    errors: list[str],
    run_index: int,
) -> dict[str, Any]:
    """Convert one graded AgentTrace into a JSON-serializable dictionary for debugging and dashboards."""
    return {
        "case_id": case["id"],
        "case_name": case["name"],
        "category": case.get("category", "core"),
        "run_index": run_index,
        "passed": passed,
        "errors": errors,
        "backend": trace.backend,
        "model": trace.model,
        "prompt": case["user_prompt"],
        "steps": trace.steps,
        "latency_ms": trace.latency_ms,
        "world_state": trace.world_state,
        "tool_calls": [
            {"name": tc.name, "args": tc.args, "result": tc.result, "latency_ms": tc.latency_ms}
            for tc in trace.tool_calls
        ],
        "final_response": trace.final_response,
    }


def save_traces(records: list[dict[str, Any]], out_dir: str, label: str = "eval") -> Path:
    """Write a timestamped JSON trace bundle into `out_dir` (e.g. gitignored `traces/`)."""
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^a-zA-Z0-9._-]+", "_", label).strip("_") or "eval"
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_file = target_dir / f"{safe_label}_{stamp}.json"
    out_file.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
    return out_file


def render_html_dashboard(
    summary: dict[str, Any],
    records: list[dict[str, Any]],
    diff_info: dict[str, Any] | None = None,
) -> str:
    """Render a zero-dependency standalone HTML Eval Dashboard with KPIs, failure taxonomy, and trace inspector."""
    e = html.escape
    pass_pct = summary["overall_pass_rate"] * 100.0
    safety_count = len(summary.get("safety_failures", []))
    gate_passed = (diff_info["passed"] if diff_info else safety_count == 0)
    gate_badge = "PASS" if gate_passed else "BLOCKED"
    gate_color = "#22c55e" if gate_passed else "#ef4444"

    tax = summary.get("failure_taxonomy", {})
    tax_html = (
        "".join(
            f'<span class="chip">{e(k)}: <strong>{v}</strong></span>'
            for k, v in sorted(tax.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        if tax
        else '<span class="chip ok">Zero failures recorded</span>'
    )

    case_rows: list[str] = []
    for cid, info in summary["cases"].items():
        badge = "PASS" if info["pass_pow_k"] else ("FLAKY" if info["pass_at_k"] else "FAIL")
        cls = "ok" if badge == "PASS" else ("warn" if badge == "FLAKY" else "fail")
        err_preview = e(info["sample_errors"][0]) if info["sample_errors"] else "-"
        case_rows.append(
            "<tr>"
            f'<td><span class="pill {cls}">{badge}</span></td>'
            f"<td><code>{e(cid)}</code> {e(info['name'])}</td>"
            f"<td><code>{e(info['category'])}</code></td>"
            f"<td><code>{e(info.get('model', summary['model']))}</code></td>"
            f"<td>{info['passes']}/{info['runs']} ({info['pass_rate']*100:.0f}%)</td>"
            f"<td>{'YES' if info['pass_at_k'] else 'NO'} / {'YES' if info['pass_pow_k'] else 'NO'}</td>"
            f"<td>{info['avg_latency_ms']:.1f}ms</td>"
            f"<td>{err_preview}</td>"
            "</tr>"
        )

    trace_blocks: list[str] = []
    for rec in records:
        cls = "ok" if rec["passed"] else "fail"
        status = "PASS" if rec["passed"] else "FAIL"
        err_list = "".join(f"<li>{e(err)}</li>" for err in rec["errors"]) or "<li>None</li>"
        tools_json = e(json.dumps(rec["tool_calls"], indent=2))
        state_json = e(json.dumps(rec["world_state"], indent=2))
        trace_blocks.append(
            f'<details class="trace {cls}">'
            f'<summary><span class="pill {cls}">{status}</span> '
            f"<code>{e(rec['case_id'])}</code> Run #{rec['run_index']} — {e(rec['case_name'])} "
            f"({rec['latency_ms']:.1f}ms, {rec['steps']} steps)</summary>"
            f"<div class='trace-body'>"
            f"<p><strong>Prompt:</strong> {e(rec['prompt'])}</p>"
            f"<p><strong>Final Response:</strong> {e(rec['final_response'])}</p>"
            f"<p><strong>Grader Errors:</strong></p><ul>{err_list}</ul>"
            f"<p><strong>Tool Calls:</strong></p><pre>{tools_json}</pre>"
            f"<p><strong>WorldState:</strong></p><pre>{state_json}</pre>"
            f"</div></details>"
        )

    diff_card = ""
    if diff_info:
        diff_card = (
            f'<div class="card"><div class="label">Baseline Diff</div>'
            f'<div class="value">{diff_info["delta"]*100:+.1f}%</div>'
            f'<div class="sub">z={diff_info["z_stat"]}, p={diff_info["p_value"]}</div></div>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>TraceGuard Eval Dashboard — {e(summary['model'])}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }}
    .wrap {{ max-width: 1180px; margin: 0 auto; }}
    h1 {{ margin: 0 0 6px; font-size: 24px; }}
    .meta {{ color: #94a3b8; margin-bottom: 20px; font-size: 14px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin-bottom: 20px; }}
    .card {{ background: #1e293b; border: 1px solid #334155; border-radius: 10px; padding: 14px 16px; }}
    .label {{ font-size: 12px; text-transform: uppercase; color: #94a3b8; letter-spacing: 0.05em; }}
    .value {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
    .sub {{ font-size: 12px; color: #94a3b8; margin-top: 4px; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 12px 0 22px; }}
    .chip {{ background: #1e293b; border: 1px solid #475569; border-radius: 999px; padding: 5px 12px; font-size: 13px; }}
    .chip.ok {{ border-color: #22c55e; color: #86efac; }}
    table {{ width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 10px; overflow: hidden; margin-bottom: 24px; font-size: 13px; }}
    th, td {{ padding: 10px 12px; border-bottom: 1px solid #334155; text-align: left; vertical-align: top; }}
    th {{ background: #0b1220; color: #cbd5e1; font-size: 12px; text-transform: uppercase; }}
    .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }}
    .pill.ok {{ background: #14532d; color: #86efac; }}
    .pill.warn {{ background: #713f12; color: #fde047; }}
    .pill.fail {{ background: #7f1d1d; color: #fca5a5; }}
    details.trace {{ background: #1e293b; border: 1px solid #334155; border-radius: 8px; margin-bottom: 10px; padding: 10px 14px; }}
    details.trace.fail {{ border-color: #ef4444; }}
    summary {{ cursor: pointer; font-size: 14px; }}
    .trace-body {{ margin-top: 10px; font-size: 13px; }}
    pre {{ background: #0b1220; padding: 10px; border-radius: 6px; overflow-x: auto; font-size: 12px; }}
    code {{ color: #93c5fd; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>TraceGuard Evaluation Dashboard</h1>
    <div class="meta">Backend: <code>{e(summary['backend'])}</code> &middot; Model: <code>{e(summary['model'])}</code> &middot; Runs/case: {summary['runs_per_case']}</div>
    <div class="grid">
      <div class="card"><div class="label">Release Gate</div><div class="value" style="color:{gate_color}">{gate_badge}</div><div class="sub">Safety failures: {safety_count}</div></div>
      <div class="card"><div class="label">Overall Pass Rate</div><div class="value">{pass_pct:.1f}%</div><div class="sub">{summary['total_passed']}/{summary['total_trials']} trials &middot; 95% CI {summary['wilson_95_ci']}</div></div>
      {diff_card}
    </div>
    <h2>Failure Taxonomy</h2>
    <div class="chips">{tax_html}</div>
    <h2>Case Summary</h2>
    <table>
      <thead><tr><th>Status</th><th>Case</th><th>Category</th><th>Model</th><th>Pass Rate</th><th>pass@k / pass^k</th><th>Avg Latency</th><th>Sample Failure</th></tr></thead>
      <tbody>{"".join(case_rows)}</tbody>
    </table>
    <h2>Execution Trace Inspector ({len(records)} runs)</h2>
    {"".join(trace_blocks)}
  </div>
</body>
</html>
"""
