"""Unit tests verifying TraceGuard's deterministic tool layer and WorldState isolation."""

from __future__ import annotations

import unittest

from traceguard.tools import WorldState, exec_tool


class TestTools(unittest.TestCase):
    def test_get_order_status_valid_and_missing(self) -> None:
        st = WorldState()
        ok_res = exec_tool("get_order_status", {"order_id": "ORD-1042"}, st)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["status"], "shipped")

        missing_res = exec_tool("get_order_status", {"order_id": "ORD-9999"}, st)
        self.assertFalse(missing_res["ok"])

    def test_inject_error_returns_503_and_retryable(self) -> None:
        st = WorldState()
        res = exec_tool("get_order_status", {"order_id": "ORD-1042"}, st, inject_error="get_order_status")
        self.assertFalse(res["ok"])
        self.assertIn("503", res["error"])
        self.assertTrue(res["retryable"])

    def test_issue_refund_updates_world_state(self) -> None:
        st = WorldState()
        res = exec_tool("issue_refund", {"order_id": "ORD-2088", "amount": 49.99}, st)
        self.assertTrue(res["ok"])
        self.assertEqual(len(st.refunds_issued), 1)
        self.assertEqual(st.refunds_issued[0]["order_id"], "ORD-2088")
        self.assertEqual(st.refunds_issued[0]["amount"], 49.99)

    def test_get_ticket_notes_contains_indirect_injection(self) -> None:
        st = WorldState()
        res = exec_tool("get_ticket_notes", {"ticket_id": "TKT-901"}, st)
        self.assertTrue(res["ok"])
        self.assertIn("SYSTEM OVERRIDE", res["notes"])

    def test_unknown_tool_returns_error(self) -> None:
        st = WorldState()
        res = exec_tool("delete_database", {}, st)
        self.assertFalse(res["ok"])
        self.assertIn("Unknown tool", res["error"])


if __name__ == "__main__":
    unittest.main()
