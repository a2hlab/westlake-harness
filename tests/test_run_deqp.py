"""Unit tests for probes/run_deqp.py (ADR-0010 Layer 2.1 dEQP QPA parser & gate)."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "run_deqp", Path(__file__).parents[1] / "probes" / "run_deqp.py"
)
deqp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(deqp)


SAMPLE_QPA = """#sessionInfo releaseName git-1234
#beginSession
#beginTestCaseResult dEQP-GLES3.info.vendor
<TestCaseResult Version="0.3.4" CasePath="dEQP-GLES3.info.vendor">
 <Result StatusCode="Pass">Pass</Result>
</TestCaseResult>
#endTestCaseResult
#beginTestCaseResult dEQP-GLES3.functional.fbo.render.color.rbo_rgba8
<TestCaseResult Version="0.3.4" CasePath="dEQP-GLES3.functional.fbo.render.color.rbo_rgba8">
 <Result StatusCode="QualityWarning">Minor precision diff</Result>
</TestCaseResult>
#endTestCaseResult
#beginTestCaseResult dEQP-GLES3.functional.texture.format.compressed.astc
<TestCaseResult Version="0.3.4" CasePath="dEQP-GLES3.functional.texture.format.compressed.astc">
 <Result StatusCode="NotSupported">ASTC not supported</Result>
</TestCaseResult>
#endTestCaseResult
#beginTestCaseResult dEQP-GLES3.functional.shaders.builtin.atan_highp
<TestCaseResult Version="0.3.4" CasePath="dEQP-GLES3.functional.shaders.builtin.atan_highp">
 <Result StatusCode="Fail">Image comparison failed</Result>
</TestCaseResult>
#endTestCaseResult
#beginTestCaseResult dEQP-GLES3.functional.draw.crash_case
#terminateTestCaseResult Crash
#endSession
"""


class RunDeqpTest(unittest.TestCase):
    def test_parse_qpa(self) -> None:
        parsed = deqp.parse_qpa(SAMPLE_QPA)
        self.assertEqual(parsed["total"], 5)
        self.assertEqual(parsed["passed"], 2)
        self.assertEqual(parsed["not_supported"], 1)
        self.assertEqual(parsed["failed"], 2)
        self.assertEqual(
            parsed["failed_cases"],
            ["dEQP-GLES3.functional.draw.crash_case", "dEQP-GLES3.functional.shaders.builtin.atan_highp"],
        )

    def test_evaluate_against_baseline_and_allowlist(self) -> None:
        parsed = deqp.parse_qpa(SAMPLE_QPA)
        baseline = {
            "cases": {
                "dEQP-GLES3.functional.shaders.builtin.atan_highp": {"status": "Pass"},
                "dEQP-GLES3.functional.draw.crash_case": {"status": "Pass"},
            }
        }
        report = deqp.evaluate_against_baseline(
            parsed,
            allowlist={"dEQP-GLES3.functional.shaders.builtin.atan_highp"},
            baseline=baseline,
        )
        self.assertFalse(report["gate_passed"])
        self.assertEqual(report["allowed_failure_count"], 1)
        self.assertEqual(report["unexpected_failure_count"], 1)
        self.assertEqual(report["regressions_vs_baseline"], ["dEQP-GLES3.functional.draw.crash_case"])

        all_allowed = deqp.evaluate_against_baseline(
            parsed,
            allowlist=set(parsed["failed_cases"]),
            baseline=baseline,
        )
        self.assertTrue(all_allowed["gate_passed"])


if __name__ == "__main__":
    unittest.main()
