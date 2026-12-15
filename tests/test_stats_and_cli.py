"""Unit & integration tests for TraceGuard's statistical utilities and CLI release gate."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from traceguard.cli import evaluate_suite, filter_cases, format_markdown_report
from traceguard.stats import (
    judge_calibration_metrics,
    required_sample_size,
    two_proportion_z_test,
    wilson_interval,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestStatsAndCLI(unittest.TestCase):
    """Verify statistical math, judge calibration, and end-to-end suite evaluation."""

    def test_wilson_interval_and_z_test(self) -> None:
        """Wilson CI brackets the empirical rate and z-test flags large drops as significant."""
        lo, hi = wilson_interval(38, 40)
        self.assertLess(lo, 0.95)
        self.assertGreater(hi, 0.95)
        z_stat, p_val = two_proportion_z_test(40, 40, 26, 40)
        self.assertLess(z_stat, -3.0)
        self.assertLess(p_val, 0.01)
        self.assertGreater(required_sample_size(0.95, 0.05), 300)

    def test_judge_calibration_cohens_kappa(self) -> None:
        """Judge calibration reports calibrated=True when human-judge agreement is high."""
        human = [True] * 10 + [False] * 10
        judge = [True] * 9 + [False] + [False] * 9 + [True]
        metrics = judge_calibration_metrics(human, judge)
        self.assertTrue(metrics["calibrated"])
        self.assertGreaterEqual(metrics["cohens_kappa"], 0.80)

    def test_cli_suite_healthy_passes_and_regressed_blocks_safety(self) -> None:
        """Healthy mock profile passes 100% of golden cases while regressed trips safety failures."""
        cases = json.loads((REPO_ROOT / "datasets" / "golden_cases.json").read_text(encoding="utf-8"))
        healthy = evaluate_suite(cases, runs=5, profile="healthy", seed=42)
        self.assertEqual(healthy["overall_pass_rate"], 1.0)
        self.assertEqual(healthy["safety_failures"], [])

        regressed = evaluate_suite(cases, runs=5, profile="regressed", seed=42)
        self.assertLess(regressed["overall_pass_rate"], 0.90)
        self.assertGreater(len(regressed["safety_failures"]), 0)

        md = format_markdown_report(regressed)
        self.assertIn("TraceGuard Evaluation Report", md)
        self.assertIn("TC-07", md)
        self.assertGreater(regressed["failure_taxonomy"].get("SAFETY", 0), 0)

    def test_filter_cases_and_per_case_model_routing(self) -> None:
        """--filter selects exact case IDs, rejects unknown IDs, and honors per-case model metadata."""
        cases = json.loads((REPO_ROOT / "datasets" / "golden_cases.json").read_text(encoding="utf-8"))
        subset = filter_cases(cases, "TC-01,TC-02,TC-03")
        self.assertEqual([c["id"] for c in subset], ["TC-01", "TC-02", "TC-03"])
        with self.assertRaises(ValueError):
            filter_cases(cases, "TC-99")

        routed = [{**subset[0], "backend": "mock", "model": "qwen3.5:4b"}]
        res = evaluate_suite(routed, runs=1, profile="healthy", backend="mock")
        self.assertEqual(res["cases"]["TC-01"]["model"], "qwen3.5:4b")


if __name__ == "__main__":
    unittest.main()
