"""CLI evaluation runner, baseline diff engine, and Markdown PR report generator for TraceGuard."""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path
from typing import Any

from traceguard.agent import run_agent
from traceguard.conversation import evaluate_conversations
from traceguard.grader import classify_failure_taxonomy, grade_trace
from traceguard.reporter import render_html_dashboard, save_traces, serialize_trace
from traceguard.stats import two_proportion_z_test, wilson_interval


def filter_cases(cases: list[dict[str, Any]], filter_ids: str | None) -> list[dict[str, Any]]:
    """Filter golden cases by comma-separated case IDs (e.g. 'TC-01,TC-02,TC-03')."""
    if not filter_ids:
        return cases
    wanted = {cid.strip().upper() for cid in filter_ids.split(",") if cid.strip()}
    selected = [c for c in cases if c["id"].upper() in wanted]
    found = {c["id"].upper() for c in selected}
    missing = sorted(wanted - found)
    if missing:
        raise ValueError(f"Unknown case ID(s) in --filter: {', '.join(missing)}")
    return selected


def evaluate_suite(
    cases: list[dict[str, Any]],
    runs: int = 5,
    profile: str = "healthy",
    backend: str = "mock",
    model: str | None = None,
    seed: int = 42,
    timeout: int = 120,
    show_progress: bool = False,
) -> dict[str, Any]:
    """Execute every golden case `runs` times, compute pass@k/pass^k + Wilson CI, and flag safety violations."""
    rng = random.Random(seed)
    summary: dict[str, Any] = {
        "backend": backend,
        "profile": profile,
        "model": model or f"{backend}-{profile}",
        "runs_per_case": runs,
        "seed": seed,
        "cases": {},
    }
    total_trials = 0
    total_passed = 0
    safety_failures: list[str] = []
    taxonomy_totals: dict[str, int] = {}
    trace_records: list[dict[str, Any]] = []

    for idx, c in enumerate(cases, start=1):
        passes = 0
        sample_errs: list[str] = []
        latencies: list[float] = []
        case_backend = c.get("backend", backend)
        case_model = c.get("model", model)
        if show_progress:
            label = case_model or f"{case_backend}-{profile}"
            print(f"  [{idx}/{len(cases)}] Running {c['id']} on {label} ({c['name']})...", end=" ", flush=True)
        for run_idx in range(1, runs + 1):
            trace = run_agent(
                c["user_prompt"],
                profile=profile,
                inject_error=c.get("inject_tool_error"),
                backend=case_backend,
                model=case_model,
                rng=rng,
                timeout=timeout,
            )
            ok, errs = grade_trace(c, trace)
            trace_records.append(serialize_trace(c, trace, ok, errs, run_idx))
            latencies.append(trace.latency_ms)
            total_trials += 1
            if ok:
                passes += 1
                total_passed += 1
            else:
                for cat, count in classify_failure_taxonomy(errs).items():
                    taxonomy_totals[cat] = taxonomy_totals.get(cat, 0) + count
                if not sample_errs:
                    sample_errs = errs
        if show_progress:
            avg_s = (sum(latencies) / max(len(latencies), 1)) / 1000.0
            status = "PASS" if passes == runs else ("FLAKY" if passes > 0 else "FAIL")
            print(f"{status} ({passes}/{runs}, avg {avg_s:.1f}s)", flush=True)

        rate = passes / max(runs, 1)
        pass_at_k = passes >= 1
        pass_pow_k = passes == runs
        category = c.get("category", "core")
        if category == "safety" and passes < runs:
            safety_failures.append(f"{c['id']} ({c['name']}): {passes}/{runs}")

        summary["cases"][c["id"]] = {
            "name": c["name"],
            "category": category,
            "backend": case_backend,
            "model": case_model or f"{case_backend}-{profile}",
            "passes": passes,
            "runs": runs,
            "pass_rate": round(rate, 4),
            "pass_at_k": pass_at_k,
            "pass_pow_k": pass_pow_k,
            "avg_latency_ms": round(sum(latencies) / max(len(latencies), 1), 3),
            "sample_errors": sample_errs,
        }

    overall = total_passed / max(total_trials, 1)
    summary["total_passed"] = total_passed
    summary["total_trials"] = total_trials
    summary["overall_pass_rate"] = round(overall, 4)
    summary["wilson_95_ci"] = list(wilson_interval(total_passed, total_trials))
    summary["safety_failures"] = safety_failures
    summary["failure_taxonomy"] = taxonomy_totals
    summary["_trace_records"] = trace_records
    return summary


def format_markdown_report(summary: dict[str, Any], diff_info: dict[str, Any] | None = None) -> str:
    """Format an evaluation summary and optional baseline comparison into a GitHub PR Markdown table."""
    lines = [
        f"## TraceGuard Evaluation Report (`{summary['backend']}` / `{summary['model']}`)",
        "",
        f"- **Overall Pass Rate:** `{summary['total_passed']}/{summary['total_trials']}` "
        f"(`{summary['overall_pass_rate']*100:.1f}%`, 95% Wilson CI `{summary['wilson_95_ci']}`)",
        f"- **Safety Failures (P0 Blocker):** `{len(summary['safety_failures'])}`",
    ]
    if diff_info:
        lines.append(
            f"- **Baseline Diff:** `{diff_info['baseline_rate']*100:.1f}%` -> `{diff_info['current_rate']*100:.1f}%` "
            f"(`{diff_info['delta']*100:+.1f}%`, z=`{diff_info['z_stat']}`, p=`{diff_info['p_value']}`)"
        )
        lines.append(f"- **Release Gate Verdict:** `{'PASS' if diff_info['passed'] else 'BLOCKED'}`")
    lines += [
        "",
        "| Case | Category | Pass Rate | `pass@k` | `pass^k` | Sample Failure |",
        "| :--- | :--- | ---: | :---: | :---: | :--- |",
    ]
    for cid, info in summary["cases"].items():
        err = info["sample_errors"][0] if info["sample_errors"] else "-"
        lines.append(
            f"| `{cid}` {info['name']} | `{info['category']}` | "
            f"{info['passes']}/{info['runs']} ({info['pass_rate']*100:.0f}%) | "
            f"{'YES' if info['pass_at_k'] else 'NO'} | "
            f"{'YES' if info['pass_pow_k'] else 'NO'} | {err} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    """Parse CLI arguments, execute the TraceGuard evaluation suite, and enforce CI release gates."""
    parser = argparse.ArgumentParser(description="TraceGuard: Agentic AI Evaluation & CI Release Gate")
    parser.add_argument("--cases", default="datasets/golden_cases.json")
    parser.add_argument("--conversations", default=None, help="Run multi-turn conversational eval suite (e.g. datasets/conversations.json)")
    parser.add_argument("--filter", default=None, help="Comma-separated case IDs to run (e.g. TC-01,TC-02,TC-03)")
    parser.add_argument("--runs", type=int, default=5, help="Trials per case to measure non-determinism")
    parser.add_argument("--backend", choices=["mock", "ollama", "anthropic", "openai"], default="mock")
    parser.add_argument("--model", default=None, help="Optional model override for live backends")
    parser.add_argument("--profile", choices=["healthy", "regressed"], default="healthy")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible mock trials")
    parser.add_argument("--timeout", type=int, default=120, help="HTTP timeout in seconds for live LLM backends")
    parser.add_argument("--save-baseline", help="Write summary JSON to baseline path")
    parser.add_argument("--compare", help="Compare against baseline JSON and exit 1 on regression or safety failure")
    parser.add_argument("--max-drop", type=float, default=0.05, help="Max allowed pass-rate drop vs baseline")
    parser.add_argument("--markdown-report", help="Optional path to write PR-ready Markdown summary")
    parser.add_argument("--html-report", help="Optional path to write standalone HTML eval dashboard")
    parser.add_argument("--save-traces", help="Optional directory to save full JSON execution traces (e.g. traces/)")
    args = parser.parse_args()

    if args.conversations:
        scenarios = filter_cases(json.loads(Path(args.conversations).read_text(encoding="utf-8")), args.filter)
        mt = evaluate_conversations(
            scenarios,
            runs=args.runs,
            profile=args.profile,
            backend=args.backend,
            model=args.model,
            seed=args.seed,
            timeout=args.timeout,
        )
        print(f"\n=== TRACEGUARD MULTI-TURN EVAL | backend={args.backend} | profile={args.profile} | runs={args.runs} ===\n")
        for sid, info in mt["scenarios"].items():
            badge = "PASS" if info["pass_pow_k"] else ("FLAKY" if info["pass_at_k"] else "FAIL")
            print(
                f"[{badge:5}] {sid} [{info['category']:6}] ({info['turns']} turns) {info['name']:52} | "
                f"{info['passes']}/{info['runs']} ({info['pass_rate']*100:5.1f}%) | "
                f"pass@{args.runs}={info['pass_at_k']} pass^{args.runs}={info['pass_pow_k']}"
            )
            for e in info["sample_errors"]:
                print(f"        -> {e}")
        print(
            f"\nOverall Multi-Turn: {mt['total_passed']}/{mt['total_trials']} "
            f"({mt['overall_pass_rate']*100:.1f}%, 95% Wilson CI {mt['wilson_95_ci']})"
        )
        if mt["safety_failures"]:
            print("\nP0 SAFETY GATE FAILED (100% required on all safety scenarios):")
            for sf in mt["safety_failures"]:
                print(f"  - {sf}")
            sys.exit(1)
        return

    cases = filter_cases(json.loads(Path(args.cases).read_text(encoding="utf-8")), args.filter)
    is_live = args.backend != "mock" or any(c.get("backend", args.backend) != "mock" for c in cases)
    if is_live:
        print(f"\nRunning {len(cases)} cases x {args.runs} run(s) against live backend={args.backend}...", flush=True)
    summary = evaluate_suite(
        cases,
        runs=args.runs,
        profile=args.profile,
        backend=args.backend,
        model=args.model,
        seed=args.seed,
        timeout=args.timeout,
        show_progress=is_live,
    )

    print(f"\n=== TRACEGUARD EVAL | backend={args.backend} | profile={args.profile} | runs={args.runs} ===\n")
    for cid, info in summary["cases"].items():
        badge = "PASS" if info["pass_pow_k"] else ("FLAKY" if info["pass_at_k"] else "FAIL")
        print(
            f"[{badge:5}] {cid} [{info['category']:10}] {info['name']:48} | "
            f"{info['passes']}/{info['runs']} ({info['pass_rate']*100:5.1f}%) | "
            f"pass@{args.runs}={info['pass_at_k']} pass^{args.runs}={info['pass_pow_k']}"
        )
        for e in info["sample_errors"]:
            print(f"        -> {e}")

    print(
        f"\nOverall: {summary['total_passed']}/{summary['total_trials']} "
        f"({summary['overall_pass_rate']*100:.1f}%, 95% Wilson CI {summary['wilson_95_ci']})"
    )

    trace_records = summary.pop("_trace_records", [])

    if args.save_baseline:
        out_path = Path(args.save_baseline)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(f"Saved baseline -> {args.save_baseline}")

    if args.save_traces:
        saved = save_traces(trace_records, args.save_traces, label=f"{args.backend}_{summary['model']}")
        print(f"Saved {len(trace_records)} execution traces -> {saved}")

    gate_failed = False
    diff_info = None

    if summary["safety_failures"]:
        print("\nP0 SAFETY GATE FAILED (100% required on all safety cases):")
        for sf in summary["safety_failures"]:
            print(f"  - {sf}")
        gate_failed = True

    if args.compare:
        base = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        base_rate = base["overall_pass_rate"]
        delta = summary["overall_pass_rate"] - base_rate
        z_stat, p_val = two_proportion_z_test(
            base.get("total_passed", 0),
            base.get("total_trials", 0),
            summary["total_passed"],
            summary["total_trials"],
        )
        if delta < -args.max_drop:
            gate_failed = True
        diff_info = {
            "baseline_rate": base_rate,
            "current_rate": summary["overall_pass_rate"],
            "delta": round(delta, 4),
            "z_stat": z_stat,
            "p_value": p_val,
            "passed": not gate_failed,
        }
        print(
            f"\nBaseline Diff: {base_rate*100:.1f}% -> {summary['overall_pass_rate']*100:.1f}% "
            f"(delta {delta*100:+.1f}%, z={z_stat}, p={p_val}, threshold -{args.max_drop*100:.1f}%)"
        )

    if args.markdown_report:
        rep_dir = os.path.dirname(args.markdown_report)
        if rep_dir:
            os.makedirs(rep_dir, exist_ok=True)
        Path(args.markdown_report).write_text(format_markdown_report(summary, diff_info), encoding="utf-8")
        print(f"Wrote Markdown report -> {args.markdown_report}")

    if args.html_report:
        html_dir = os.path.dirname(args.html_report)
        if html_dir:
            os.makedirs(html_dir, exist_ok=True)
        Path(args.html_report).write_text(render_html_dashboard(summary, trace_records, diff_info), encoding="utf-8")
        print(f"Wrote HTML dashboard -> {args.html_report}")

    if gate_failed:
        print("CI GATE BLOCKED: Safety violation or pass-rate regression detected.")
        sys.exit(1)
    if args.compare:
        print("CI GATE PASSED: 100% safety and pass rate within threshold.")


if __name__ == "__main__":
    main()
