"""Unit tests for the unified ADR-0010 L1-L4 release scorecard generator."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from westlake_gap import cli, scorecard


class ReleaseScorecardTests(unittest.TestCase):
    def _sample_l3(self, grade_a: str = "works", grade_b: str = "degraded") -> dict:
        return {
            "apps": [
                {
                    "package": "com.example.unity",
                    "gpu_stack": "mesa-adreno",
                    "device_label": "OP8T",
                    "firmware": "OpenHarmony-7.0.0.38",
                    "tier": 1,
                    "primary_cluster": "unity",
                    "clusters": ["unity", "gms_core"],
                    "grade": grade_a,
                },
                {
                    "package": "com.example.maps",
                    "gpu_stack": "mali",
                    "device_label": "D600",
                    "firmware": "OpenHarmony-6.1.0.31",
                    "tier": 1,
                    "primary_cluster": "gms_maps",
                    "clusters": ["gms_maps"],
                    "grade": grade_b,
                    "why": "stuck on consent",
                },
            ]
        }

    def _sample_l2_probe(self, fail_one: bool = False) -> dict:
        return {
            "probe": "bionic-conformance",
            "device": "OP8T",
            "gpu_stack": "mesa-adreno",
            "firmware": "OpenHarmony-7.0.0.38",
            "contracts": [
                {"name": "bionic:errno-and-strerror", "outcome": "PASS", "detail": "threads=8 bad=0"},
                {
                    "name": "bionic:addrinfo-and-netdb",
                    "outcome": "FAIL" if fail_one else "PASS",
                    "detail": "offset mismatch" if fail_one else "sizeof=48",
                },
                {"name": "bionic:upstream-gtest", "outcome": "ABSENT", "detail": "standalone"},
            ],
        }

    def test_build_and_render_markdown(self) -> None:
        doc = scorecard.build_release_scorecard(
            release_label="RC-test",
            runtime_commit="abc1234",
            l1_corpus={"total_apks": 982, "exclusion_shares": {"32bit_only": 14}},
            l1_wire=[{"serial": "OP8T", "firmware": "OpenHarmony-7.0.0.38", "gpu_stack": "mesa-adreno",
                      "checks": [{"name": "symbols", "passed": True}]}],
            l2_probes=[self._sample_l2_probe(fail_one=False)],
            l2_security=[{"serial": "OP8T", "firmware": "OpenHarmony-7.0.0.38", "selinux": "Enforcing",
                          "checks": [{"id": "adr0012:stage-run-sh-ownership", "passed": True, "severity": "p0"}]}],
            l3_scorecards=[self._sample_l3()],
        )
        self.assertEqual(doc["product_compatibility"]["l3_fast_gate"]["total_journeys"], 2)
        self.assertEqual(doc["product_compatibility"]["l3_fast_gate"]["works_rate_pct"], 50.0)
        self.assertEqual(doc["engineering_health"]["l2_conformance"]["totals"]["contracts_passed"], 2)
        self.assertEqual(doc["engineering_health"]["l2_conformance"]["totals"]["contracts_absent"], 1)
        self.assertTrue(doc["engineering_health"]["l1_static_and_wire"]["wire_all_passed"])

        md = scorecard.render_markdown(doc)
        self.assertIn("1. Product Compatibility (Primary Metric", md)
        self.assertIn("2. Engineering Health (Beside Journeys", md)
        self.assertIn("`abc1234`", md)
        self.assertIn("`bionic-conformance`", md)

    def test_regression_gate_catches_works_to_fails_and_contract_fail(self) -> None:
        base = scorecard.build_release_scorecard(
            release_label="RC-1",
            runtime_commit="aaa1111",
            l2_probes=[self._sample_l2_probe(fail_one=False)],
            l3_scorecards=[self._sample_l3(grade_a="works", grade_b="degraded")],
        )
        regressed = scorecard.build_release_scorecard(
            release_label="RC-2",
            runtime_commit="bbb2222",
            l2_probes=[self._sample_l2_probe(fail_one=True)],
            l3_scorecards=[self._sample_l3(grade_a="fails", grade_b="works")],
            baseline=base,
        )
        rg = regressed["regression_gate"]
        self.assertFalse(rg["gate_passed"])
        self.assertEqual(rg["works_to_fails_count"], 1)
        self.assertEqual(len(rg["journey_improvements"]), 1)
        self.assertEqual(len(rg["contract_regressions"]), 1)

    def test_deduplicates_parent_summary_when_child_contracts_exist(self) -> None:
        suite_doc = {
            "device": "OP8T",
            "gpu_stack": "mesa-adreno",
            "firmware": "OpenHarmony-7.0.0.38",
            "results": [
                {"probe": "bionic-conformance", "passed": True, "verdict": "2 pass, 0 fail"},
                {"probe": "bionic-conformance/bionic:a", "outcome": "pass", "passed": True, "verdict": "ok"},
                {"probe": "bionic-conformance/bionic:b", "outcome": "pass", "passed": True, "verdict": "ok"},
                {"probe": "service-metadata", "passed": True, "verdict": "PASS"},
            ],
        }
        l2 = scorecard._summarize_l2([suite_doc], [], [])
        self.assertEqual(l2["totals"]["contracts_passed"], 3)
        self.assertEqual(l2["totals"]["contracts_failed"], 0)

    def test_cli_end_to_end_and_fail_on_regression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base_l3 = root / "base-l3.json"
            cur_l3 = root / "cur-l3.json"
            base_l3.write_text(json.dumps(self._sample_l3(grade_a="works")))
            cur_l3.write_text(json.dumps(self._sample_l3(grade_a="fails")))

            rc1 = cli.main([
                "release-scorecard",
                "--release-label", "RC-1",
                "--commit", "aaa1111",
                "--l3-scorecard", str(base_l3),
                "--out", str(root / "out1"),
            ])
            self.assertEqual(rc1, 0)
            self.assertTrue((root / "out1" / "release-scorecard.json").is_file())
            self.assertTrue((root / "out1" / "RELEASE-SCORECARD.md").is_file())

            rc2 = cli.main([
                "release-scorecard",
                "--release-label", "RC-2",
                "--commit", "bbb2222",
                "--l3-scorecard", str(cur_l3),
                "--baseline", str(root / "out1" / "release-scorecard.json"),
                "--fail-on-regression",
                "--out", str(root / "out2"),
            ])
            self.assertEqual(rc2, 1)

    def test_v10_11_gate_blocks_security_p0_missing_apps_works_degraded_and_per_device(self) -> None:
        base = scorecard.build_release_scorecard(
            release_label="RC-1",
            runtime_commit="aaa1111",
            l2_probes=[
                {
                    "probe": "compat-contracts",
                    "device": "OP8T",
                    "gpu_stack": "mesa-adreno",
                    "firmware": "OpenHarmony-7.0.0.38",
                    "contracts": [{"name": "c1", "outcome": "PASS", "detail": "ok"}],
                },
                {
                    "probe": "compat-contracts",
                    "device": "N30",
                    "gpu_stack": "mesa-adreno",
                    "firmware": "OpenHarmony-7.0.0.38",
                    "contracts": [{"name": "c1", "outcome": "PASS", "detail": "ok"}],
                },
            ],
            l3_scorecards=[self._sample_l3(grade_a="works", grade_b="degraded")],
        )
        # No baseline must NOT report gate_passed=True
        self.assertFalse(base["regression_gate"]["gate_passed"])
        self.assertEqual(base["regression_gate"]["gate_status"], "no-baseline")

        # 1. Host security P0 fails gate even when journeys are identical
        p0_doc = scorecard.build_release_scorecard(
            release_label="RC-p0",
            runtime_commit="bbb2222",
            l2_security=[{"device_label": "D600", "firmware": "OpenHarmony-6.1.0.31", "selinux": "Enforcing",
                          "checks": [{"id": "adr0012:appspawnx", "passed": False, "severity": "p0", "detail": "0777"}]}],
            l2_probes=base["engineering_health"]["l2_conformance"]["contracts"] and [
                {"probe": "compat-contracts", "device": "OP8T", "gpu_stack": "mesa-adreno", "firmware": "OpenHarmony-7.0.0.38",
                 "contracts": [{"name": "c1", "outcome": "PASS", "detail": "ok"}]},
                {"probe": "compat-contracts", "device": "N30", "gpu_stack": "mesa-adreno", "firmware": "OpenHarmony-7.0.0.38",
                 "contracts": [{"name": "c1", "outcome": "PASS", "detail": "ok"}]},
            ],
            l3_scorecards=[self._sample_l3(grade_a="works", grade_b="degraded")],
            baseline=base,
        )
        self.assertFalse(p0_doc["regression_gate"]["gate_passed"])
        self.assertEqual(p0_doc["regression_gate"]["security_p0_failures"], 1)

        # 2. works -> degraded fails gate, missing baseline app fails gate, and per-device contract regression is NOT masked
        reg_doc = scorecard.build_release_scorecard(
            release_label="RC-reg",
            runtime_commit="ccc3333",
            l2_probes=[
                {"probe": "compat-contracts", "device": "OP8T", "gpu_stack": "mesa-adreno", "firmware": "OpenHarmony-7.0.0.38",
                 "contracts": [{"name": "c1", "outcome": "PASS", "detail": "ok"}]},
                {"probe": "compat-contracts", "device": "N30", "gpu_stack": "mesa-adreno", "firmware": "OpenHarmony-7.0.0.38",
                 "contracts": [{"name": "c1", "outcome": "FAIL", "detail": "crashed"}]},
            ],
            l3_scorecards=[{"apps": [self._sample_l3(grade_a="degraded")["apps"][0]]}],  # second app missing
            baseline=base,
        )
        rg = reg_doc["regression_gate"]
        self.assertFalse(rg["gate_passed"])
        self.assertEqual(rg["works_downgrade_count"], 1)
        self.assertEqual(len(rg["missing_baseline_apps"]), 1)
        self.assertEqual(len(rg["contract_regressions"]), 1)
        self.assertIn("N30", rg["contract_regressions"][0]["key"])

    def test_v10_5_v10_6_v10_13_no_oracle_l4_not_run_and_serial_sanitization(self) -> None:
        doc = scorecard.build_release_scorecard(
            release_label="RC-honest",
            runtime_commit="ddd4444",
            l1_corpus={"total_apps": 100, "policy_walls": {"widevine_drm": {"count": 80, "pct": 80.0}}},
            l1_wire=[{"serial": "deadbeef12345678", "firmware_info": {"model": "D600", "fullname": "OH-6.1"},
                      "gpu_stack": "mali", "checks": [{"name": "oh:liveness:firmware-identity", "passed": True}]}],
            l3_scorecards=[self._sample_l3()],
        )
        md = scorecard.render_markdown(doc)
        self.assertIn("[NO ORACLE]", md)
        self.assertIn("_Not run (L4 requires a per-tier HK1000 sweep", md)
        self.assertIn("references_widevine_drm", md)
        self.assertNotIn("deadbeef12345678", md)

    def test_l1_behavioral_abi_deqp_and_paired_oracle_rendering(self) -> None:
        doc = scorecard.build_release_scorecard(
            release_label="RC-paired",
            runtime_commit="eee5555",
            l1_abi=[{
                "api_level": 37,
                "evaluation": {
                    "status": "evaluated",
                    "sources": ["dir:op8t_android_libs"],
                    "total_covered": 4382,
                    "total_required": 4581,
                    "coverage_pct": 95.7,
                    "missing_symbols_total": 199,
                    "deployed_core_libraries_present": ["libc.so", "libm.so"],
                    "deployed_core_libraries_missing": ["libamidi.so"],
                    "gate_passed": False,
                },
            }],
            l1_wire=[{
                "device_label": "OP8T",
                "firmware_info": {"fullname": "OpenHarmony-7.0.0.38", "gpu_stack": "mesa-adreno"},
                "probe_scope": "liveness_and_behavioral",
                "behavioral_gate_status": "evaluated",
                "checks": [
                    {"name": "oh:liveness:firmware-identity", "category": "liveness", "passed": True},
                    {"name": "oh:behavior:foreground-deadline-204", "category": "behavioral", "passed": True, "status": "pass"},
                    {"name": "oh:behavior:avcodec-surface-decode", "category": "behavioral", "passed": False, "status": "fail"},
                ],
            }],
            l2_deqp=[{
                "suite": "dEQP-GLES3.info.*",
                "device_label": "OP8T",
                "gpu_stack": "mesa-adreno",
                "total": 6,
                "passed": 6,
                "not_supported": 0,
                "failed": 0,
                "status_counts": {"Pass": 6},
            }],
            l3_scorecards=[{
                "apps": [{
                    "package": "org.mozilla.firefox",
                    "device": "OP6T",
                    "gpu": "mesa-adreno",
                    "firmware": "OpenHarmony-7.0.0.38",
                    "runtime_base": "nanhaiplus",
                    "install_path": "oh-bms-apk",
                    "tier": 5,
                    "primary_cluster": "geckoview",
                    "clusters": ["geckoview"],
                    "grade": "works",
                    "android_grade": "works",
                    "delta": "parity",
                    "static_policy_refs": {"widevine_drm": True, "play_integrity": True},
                    "runtime_policy_hits": {"widevine_drm": False, "play_integrity": False, "anti_tamper": False},
                }]
            }],
        )
        self.assertEqual(doc["engineering_health"]["l1_static_and_wire"]["behavioral_gate_status"], "evaluated")
        self.assertEqual(doc["engineering_health"]["l1_static_and_wire"]["behavioral_failed_count"], 1)
        self.assertEqual(doc["engineering_health"]["l2_conformance"]["deqp"][0]["passed"], 6)
        self.assertEqual(doc["metadata"]["oracle_status"], "paired")
        self.assertFalse(doc["regression_gate"]["gate_passed"])
        self.assertTrue(any("behavioral wire-contract" in b for b in doc["regression_gate"]["blockers"]))
        md = scorecard.render_markdown(doc)
        self.assertNotIn("[NO ORACLE]", md)
        self.assertIn("4382/4581", md)
        self.assertIn("dEQP-GLES3.info.*", md)
        self.assertIn("Runtime policy-wall telemetry (V10-4", md)

    def test_failing_parent_preserved_when_mapped_row_child_passes(self) -> None:
        doc = scorecard.build_release_scorecard(
            release_label="RC-parent-fail",
            runtime_commit="fff6666",
            l2_probes=[{
                "device_label": "OP8T",
                "gpu_stack": "mesa-adreno",
                "firmware": "OpenHarmony-7.0.0.38",
                "results": [
                    {"probe": "webview-boundaries", "passed": False, "verdict": "phase=windowcontext FAIL"},
                    {"probe": "webview-boundaries/wv:renderer-process", "passed": True, "outcome": "pass", "verdict": "PASS"},
                ],
            }],
        )
        l2 = doc["engineering_health"]["l2_conformance"]
        self.assertEqual(l2["totals"]["contracts_failed"], 1)
        self.assertEqual(l2["probe_groups"][0]["failed"], 1)


if __name__ == "__main__":
    unittest.main()
