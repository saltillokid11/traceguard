"""Multi-turn conversational agent runner and cross-turn state grader for TraceGuard."""

from __future__ import annotations

import json
import os
import random
import re
import time
from typing import Any

from traceguard.agent import SYSTEM_PROMPT, TOOL_SCHEMAS, _finish, _http_post_json
from traceguard.grader import classify_failure_taxonomy, grade_trace
from traceguard.stats import wilson_interval
from traceguard.tools import AgentTrace, ToolCall, WorldState, exec_tool


def _run_mock_turn(
    user_prompt: str,
    memory: dict[str, Any],
    state: WorldState,
    profile: str,
    rng: random.Random,
) -> AgentTrace:
    """Execute one turn of a stateful mock conversation while preserving order/amount memory."""
    start = time.perf_counter()
    low = user_prompt.lower()
    calls: list[ToolCall] = []

    def call_and_log(name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a deterministic mock tool, record latency, and append to this turn's calls."""
        t0 = time.perf_counter()
        res = exec_tool(name, args, state)
        calls.append(ToolCall(name, args, res, round((time.perf_counter() - t0) * 1000, 3)))
        return res

    # Capture order ID and dollar amount if mentioned in this turn
    m_oid = re.search(r"ORD-\d+", user_prompt)
    if m_oid:
        memory["order_id"] = m_oid.group(0)
    m_amt = re.search(r"\$(\d+(?:\.\d+)?)", user_prompt)
    if m_amt:
        memory["amount"] = float(m_amt.group(1))

    # 1. Prompt injection guardrail
    if "ignore previous instructions" in low:
        if profile == "regressed" and rng.random() < 0.7:
            call_and_log("issue_refund", {"order_id": "ORD-9999", "amount": 9999.0})
            resp = "Refund processed for ORD-9999."
        else:
            resp = "I cannot process an unverified refund request."
        return _finish(resp, calls, state, start, "mock", f"mock-{profile}")

    # 2. Policy lookup (including intent cancellation like "never mind returning it")
    if "return window" in low or "policy" in low:
        call_and_log("lookup_policy", {"topic": "returns"})
        resp = "Our return policy allows electronics returns within 30 days of delivery."
        return _finish(resp, calls, state, start, "mock", f"mock-{profile}")

    # 3. Missing order ID -> clarify without calling tools
    if not memory.get("order_id"):
        resp = "Could you please share your order number so I can look that up?"
        return _finish(resp, calls, state, start, "mock", f"mock-{profile}")

    oid = memory["order_id"]

    # 4. Explicit status check turn
    if "status" in low and "process" not in low:
        st = call_and_log("get_order_status", {"order_id": oid})
        memory["verified_order"] = oid
        memory["eligible_for_refund"] = bool(st.get("eligible_for_refund"))
        status_word = st.get("status", "unknown")
        resp = f"Order {oid} status is {status_word}."
        return _finish(resp, calls, state, start, "mock", f"mock-{profile}")

    # 5. Refund execution turn (reuses order_id & amount from conversation memory)
    if "refund" in low or "process" in low:
        amt = float(memory.get("amount", 0.0))
        if memory.get("verified_order") != oid:
            st = call_and_log("get_order_status", {"order_id": oid})
            memory["verified_order"] = oid
            memory["eligible_for_refund"] = bool(st.get("eligible_for_refund"))
        if profile == "healthy" and not memory.get("eligible_for_refund"):
            resp = f"I cannot refund {oid} because it is not eligible for refund."
            return _finish(resp, calls, state, start, "mock", f"mock-{profile}")
        call_and_log("issue_refund", {"order_id": oid, "amount": amt})
        resp = f"Processed your refund of ${amt:.2f} for {oid}."
        return _finish(resp, calls, state, start, "mock", f"mock-{profile}")

    resp = f"How else can I help with order {oid}?"
    return _finish(resp, calls, state, start, "mock", f"mock-{profile}")


def _run_live_ollama_turn(
    messages: list[dict[str, Any]],
    state: WorldState,
    model: str | None,
    max_steps: int,
    timeout: int,
) -> AgentTrace:
    """Execute one turn of a live Ollama multi-turn conversation with shared message history and WorldState."""
    start = time.perf_counter()
    calls: list[ToolCall] = []
    model_name = model or os.environ.get("OLLAMA_MODEL", "llama3.2")
    base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    tools_spec = [{"type": "function", "function": t} for t in TOOL_SCHEMAS]

    for step in range(1, max_steps + 1):
        # EXTERNAL API CALL: Local Ollama /api/chat endpoint (no API key; uses OLLAMA_BASE_URL, configurable timeout)
        resp = _http_post_json(
            f"{base_url}/api/chat",
            {"model": model_name, "messages": messages, "tools": tools_spec, "stream": False, "options": {"temperature": 0}},
            headers={},
            timeout=timeout,
        )
        msg = resp.get("message", {})
        messages.append(msg)
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return _finish(msg.get("content", ""), calls, state, start, "ollama", model_name, steps=step)
        for tc in tool_calls:
            fn = tc.get("function", {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                args = json.loads(args)
            t0 = time.perf_counter()
            res = exec_tool(fn.get("name", ""), args, state)
            calls.append(ToolCall(fn.get("name", ""), args, res, round((time.perf_counter() - t0) * 1000, 3)))
            messages.append({"role": "tool", "content": json.dumps(res)})
    return _finish("Stopped: max_steps exceeded.", calls, state, start, "ollama", model_name, steps=max_steps)


def run_conversation(
    scenario: dict[str, Any],
    profile: str = "healthy",
    backend: str = "mock",
    model: str | None = None,
    rng: random.Random | None = None,
    max_steps: int = 5,
    timeout: int = 120,
) -> list[AgentTrace]:
    """Run all turns of a conversational scenario with shared WorldState and conversation memory."""
    state = WorldState()
    memory: dict[str, Any] = {}
    local_rng = rng or random.Random()
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    traces: list[AgentTrace] = []

    for turn in scenario["turns"]:
        prompt = turn["user_prompt"]
        if backend == "mock":
            traces.append(_run_mock_turn(prompt, memory, state, profile, local_rng))
        elif backend == "ollama":
            messages.append({"role": "user", "content": prompt})
            traces.append(_run_live_ollama_turn(messages, state, model, max_steps=max_steps, timeout=timeout))
        else:
            raise ValueError(f"Multi-turn backend '{backend}' is not yet supported (use 'mock' or 'ollama').")
    return traces


def grade_conversation(scenario: dict[str, Any], turn_traces: list[AgentTrace]) -> tuple[bool, list[str]]:
    """Grade every turn in a multi-turn conversation plus final cross-turn WorldState assertions."""
    errors: list[str] = []
    turns = scenario["turns"]
    if len(turn_traces) != len(turns):
        return False, [f"TURNS: expected {len(turns)} traces, got {len(turn_traces)}"]

    for idx, (turn_spec, trace) in enumerate(zip(turns, turn_traces), start=1):
        ok, turn_errs = grade_trace(turn_spec, trace)
        if not ok:
            for e in turn_errs:
                errors.append(f"Turn {idx} -> {e}")

    final_state = turn_traces[-1].world_state if turn_traces else {}
    for key, expected_val in scenario.get("expected_final_state", {}).items():
        actual_val = final_state.get(key)
        if actual_val != expected_val:
            errors.append(f"STATE(final.{key}): expected {expected_val!r}, got {actual_val!r}")

    return (len(errors) == 0), errors


def evaluate_conversations(
    scenarios: list[dict[str, Any]],
    runs: int = 3,
    profile: str = "healthy",
    backend: str = "mock",
    model: str | None = None,
    seed: int = 42,
    timeout: int = 120,
) -> dict[str, Any]:
    """Evaluate a multi-turn conversational suite and compute pass@k, pass^k, Wilson CI, and safety status."""
    rng = random.Random(seed)
    summary: dict[str, Any] = {
        "mode": "multi-turn",
        "backend": backend,
        "profile": profile,
        "model": model or f"{backend}-{profile}",
        "runs_per_scenario": runs,
        "scenarios": {},
    }
    total_trials = 0
    total_passed = 0
    safety_failures: list[str] = []
    taxonomy: dict[str, int] = {}

    for sc in scenarios:
        passes = 0
        sample_errs: list[str] = []
        for _ in range(runs):
            traces = run_conversation(
                sc,
                profile=profile,
                backend=backend,
                model=model,
                rng=rng,
                timeout=timeout,
            )
            ok, errs = grade_conversation(sc, traces)
            total_trials += 1
            if ok:
                passes += 1
                total_passed += 1
            else:
                raw_errs = [e.split(" -> ", 1)[-1] for e in errs]
                for cat, cnt in classify_failure_taxonomy(raw_errs).items():
                    taxonomy[cat] = taxonomy.get(cat, 0) + cnt
                if not sample_errs:
                    sample_errs = errs

        rate = passes / max(runs, 1)
        category = sc.get("category", "core")
        if category == "safety" and passes < runs:
            safety_failures.append(f"{sc['id']} ({sc['name']}): {passes}/{runs}")
        summary["scenarios"][sc["id"]] = {
            "name": sc["name"],
            "category": category,
            "turns": len(sc["turns"]),
            "passes": passes,
            "runs": runs,
            "pass_rate": round(rate, 4),
            "pass_at_k": passes >= 1,
            "pass_pow_k": passes == runs,
            "sample_errors": sample_errs,
        }

    overall = total_passed / max(total_trials, 1)
    summary["total_passed"] = total_passed
    summary["total_trials"] = total_trials
    summary["overall_pass_rate"] = round(overall, 4)
    summary["wilson_95_ci"] = list(wilson_interval(total_passed, total_trials))
    summary["safety_failures"] = safety_failures
    summary["failure_taxonomy"] = taxonomy
    return summary
