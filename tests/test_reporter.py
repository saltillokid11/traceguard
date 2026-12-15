"""Unit tests for TraceGuard's trace recorder and standalone HTML eval dashboard."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from traceguard.cli import evaluate_suite
from traceguard.reporter import render_html_dashboard, save_traces

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestReporter(unittest.TestCase):
    """Verify trace persistence and HTML dashboard rendering."""

    def test_save_traces_and_render_html_dashboard(self) -> None:
        """Saving traces writes valid JSON and HTML dashboard includes KPIs, taxonomy, and traces."""
        cases = json.loads((REPO_ROOT / "datasets" / "golden_cases.json").read_text(encoding="utf-8"))
        summary = evaluate_suite(cases, runs=2, profile="regressed", seed=42)
        records = summary.pop("_trace_records")
        self.assertEqual(len(records), len(cases) * 2)

        with tempfile.TemporaryDirectory() as tmp:
            trace_file = save_traces(records, tmp, label="test_regressed")
            self.assertTrue(trace_file.exists())
            loaded = json.loads(trace_file.read_text(encoding="utf-8"))
            self.assertEqual(len(loaded), len(records))

        html_doc = render_html_dashboard(summary, records)
        self.assertIn("TraceGuard Evaluation Dashboard", html_doc)
        self.assertIn("Failure Taxonomy", html_doc)
        self.assertIn("TC-07", html_doc)
        self.assertIn("BLOCKED", html_doc)


if __name__ == "__main__":
    unittest.main()
