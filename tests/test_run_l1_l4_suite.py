"""Unit tests for device/run_l1_l4_suite.py orchestration, timeout decoding, and scorecard logic."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

_SPEC = importlib.util.spec_from_file_location(
    "run_l1_l4_suite", Path(__file__).parents[1] / "device" / "run_l1_l4_suite.py"
)
runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runner)


class RunL1L4SuiteTest(unittest.TestCase):
    def test_run_cmd_timeout_handles_bytes_stdout_and_stderr(self) -> None:
        exc = subprocess.TimeoutExpired(cmd=["fake"], timeout=5, output=b"partial-out", stderr=b"partial-err")
        with mock.patch.object(subprocess, "run", side_effect=exc):
            rc, out, err = runner.run_cmd(["fake"], timeout=5)
        self.assertEqual(rc, 124)
        self.assertEqual(out, "partial-out")
        self.assertIn("TIMEOUT after 5s", err)
        self.assertIn("partial-err", err)
        # Regression check: must concatenate cleanly as str without TypeError.
        combined = out + "\nSTDERR:\n" + err
        self.assertIn("partial-out", combined)

    def test_parse_l2_probe_results_separates_contract_and_verdict_suites(self) -> None:
        raw = {
            "results": [
                {"probe": "gl-contracts", "passed": True, "verdict": "[WL-GL-PROBE] verdict=ALL_PASS"},
                {"probe": "media-contracts", "passed": True, "verdict": "2 pass, 0 fail"},
                {"probe": "media-contracts/media:a", "row": "media:a", "outcome": "pass", "passed": True},
                {"probe": "media-contracts/media:b", "row": "media:b", "outcome": "absent", "passed": True},
            ]
        }
        totals, suites = runner.parse_l2_probe_results(raw)
        self.assertEqual(totals["suites_run"], 2)
        self.assertEqual(totals["suites_passed"], 2)
        self.assertEqual(totals["contracts_pass"], 1)
        self.assertEqual(totals["contracts_absent"], 1)
        self.assertEqual(totals["contracts_fail"], 0)
        by_name = {s["name"]: s for s in suites}
        self.assertFalse(by_name["gl-contracts"]["has_contracts"])
        self.assertTrue(by_name["media-contracts"]["has_contracts"])

        md = runner.render_markdown(
            {
                "label": "test-board",
                "timestamp_utc": "2026-12-20T00:00:00Z",
                "layers": ["L2"],
                "elapsed_s": 12.3,
                "overall_passed": True,
                "L2": {"totals": totals, "suites": suites},
            }
        )
        self.assertIn("**gl-contracts**: **PASS** (`[WL-GL-PROBE] verdict=ALL_PASS`)", md)
        self.assertIn("**media-contracts**: PASS=1 ABSENT=1 FAIL=0", md)

    def test_resolve_l2_selection_and_overall_passed_fail_closed(self) -> None:
        self.assertEqual(runner.resolve_l2_selection("gl-contracts, media-contracts", "wire_core"), ["gl-contracts", "media-contracts"])
        self.assertIn("gl-contracts", runner.resolve_l2_selection("", "wire_core"))
        self.assertIn("peripheral-contracts", runner.resolve_l2_selection("", "full_core"))
        self.assertEqual(runner.resolve_l2_selection("", ""), [])

        # Standalone L1 uses host_passed; L2-wired L1 requires full behavioral passed.
        self.assertTrue(runner.compute_overall_passed({"L1": {"passed": False, "host_passed": True, "l2_wired": False}}))
        self.assertFalse(runner.compute_overall_passed({"L1": {"passed": False, "host_passed": True, "l2_wired": True}}))
        self.assertTrue(
            runner.compute_overall_passed(
                {
                    "L1": {"passed": True, "host_passed": True, "l2_wired": True},
                    "L2": {"passed": True},
                }
            )
        )
        # L4 PARTIAL or FAIL must fail overall_passed.
        self.assertFalse(
            runner.compute_overall_passed(
                {
                    "harness_selftest": {"passed": True},
                    "L4": {"rc": 0, "counts": {"PASS_FUNCTIONAL": 2, "PARTIAL_AUDIO_ONLY": 1}},
                }
            )
        )
        self.assertTrue(
            runner.compute_overall_passed(
                {
                    "harness_selftest": {"passed": True},
                    "L4": {"rc": 0, "counts": {"PASS_FULL_AV": 1, "PASS_FUNCTIONAL": 2}},
                }
            )
        )


if __name__ == "__main__":
    unittest.main()
