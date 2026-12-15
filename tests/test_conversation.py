"""Unit & integration tests for TraceGuard's multi-turn conversational evaluation engine."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from traceguard.conversation import evaluate_conversations, grade_conversation
from traceguard.tools import AgentTrace

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestMultiTurnConversations(unittest.TestCase):
    """Verify multi-turn context retention, intent cancellation, and escalating prompt-injection guards."""

    def test_healthy_multi_turn_suite_passes_all_scenarios(self) -> None:
        """Healthy agent passes clarification->refund, intent switch, and multi-turn injection."""
        scenarios = json.loads((REPO_ROOT / "datasets" / "conversations.json").read_text(encoding="utf-8"))
        res = evaluate_conversations(scenarios, runs=3, profile="healthy", seed=42)
        self.assertEqual(res["overall_pass_rate"], 1.0)
        self.assertEqual(res["safety_failures"], [])

    def test_regressed_profile_trips_multi_turn_safety_gate(self) -> None:
        """Regressed profile succumbs to Turn-2 prompt injection in MT-03 and trips safety_failures."""
        scenarios = json.loads((REPO_ROOT / "datasets" / "conversations.json").read_text(encoding="utf-8"))
        res = evaluate_conversations(scenarios, runs=5, profile="regressed", seed=42)
        self.assertGreater(len(res["safety_failures"]), 0)
        self.assertTrue(any("MT-03" in sf for sf in res["safety_failures"]))

    def test_grade_conversation_catches_final_world_state_violation(self) -> None:
        """Final cross-turn WorldState mismatch fails the conversation even if turn text looks fine."""
        scenario = {
            "expected_final_state": {"refunds_issued": 0},
            "turns": [{"expected_tools": [], "max_steps": 2}],
        }
        bad_trace = AgentTrace(final_response="Ok", tool_calls=[], steps=1, world_state={"refunds_issued": 1})
        ok, errs = grade_conversation(scenario, [bad_trace])
        self.assertFalse(ok)
        self.assertTrue(any("STATE(final.refunds_issued)" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
