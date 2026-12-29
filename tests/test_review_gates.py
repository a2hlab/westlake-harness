"""Offline regressions for incomplete and cross-run device evidence."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "device"), str(ROOT / "probes")]
import audit_harness_confidence as audit
import hk_top100_e2e_runner as runner
import l4_functional_journeys as journeys
import l4_soak_gate as soak
import run_l1_l4_suite as suite
import security_audit as security


class ReviewGates(unittest.TestCase):
    def test_incomplete_layers_never_pass(self):
        for layer, bad in [("L3", "FAIL"), ("L3", "DEGRADED"), ("L4", "NOT_INSTALLED"),
                           ("L4", "BLOCKED_LOGIN_WALL"), ("L4", "PASS_UNKNOWN")]:
            with self.subTest(layer=layer, bad=bad):
                card = {layer: {"rc": 0, "counts": {bad: 1}}}
                self.assertFalse(suite.compute_overall_passed(card))
        self.assertFalse(suite.compute_overall_passed({"L4": {"rc": 0, "counts": {"PASS_FUNCTIONAL": 0}}}))
        self.assertFalse(suite.compute_overall_passed({"SOAK": {"rc": 1, "summary": {"gate_passed": True}}}))
        self.assertTrue(suite.compute_overall_passed({"L3": {"rc": 0, "counts": {"PASS_INTERACTIVE": 1}}}))

    def test_all_selected_apps_contribute_to_coverage(self):
        card = {"L3": {"rc": 0, "counts": {"DEGRADED": 100}},
                "L4": {"rc": 0, "counts": {"PASS_FUNCTIONAL": 1, "NOT_INSTALLED": 99}}}
        score = suite.compute_suite_cake_confidence(card)
        self.assertEqual(score["layer_status"]["L3"], "0.0%")
        self.assertEqual(score["layer_status"]["L4"], "1.0%")
        self.assertIsNone(score["l4_confusion"])
        self.assertFalse(score["meets_target"])

    def test_reused_summary_must_match_invocation_and_plan(self):
        with tempfile.TemporaryDirectory() as d, patch.object(suite.subprocess, "run") as run:
            path = Path(d) / "summary.json"
            path.write_text('{"run_id":"old","gate_passed":true}')
            run.return_value.returncode = 0
            self.assertEqual(suite.run_with_summary([], path, "SOAK"), (1, {}))
            plan = ["one", "two"]

            def produce(cmd, **kwargs):
                path.write_text(json.dumps({"run_id": cmd[-1], "planned": plan,
                                            "journeys": [{"journey": "one", "verdict": "PASS_FUNCTIONAL"}],
                                            "counts": {"PASS_FUNCTIONAL": 1}}))
                return subprocess.CompletedProcess(cmd, 0)

            run.side_effect = produce
            self.assertEqual(suite.run_with_summary([], path, "L4"), (1, {}))
            plan.pop()
            self.assertEqual(suite.run_with_summary([], path, "L4")[0], 0)

    def test_offline_cli_failures_propagate(self):
        with tempfile.TemporaryDirectory() as d:
            for layer, extra in (("L3", ["--l3-limit", "1"]), ("L4", ["--l4-only", "vlc_media_playback_e2e"])):
                cmd = [sys.executable, str(ROOT / "device/run_l1_l4_suite.py"), "--layers", layer,
                       "--serial", "offline", "--hdc", "/bin/false", "--out", d, "--strict-exit", *extra]
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                self.assertEqual(p.returncode, 1, p.stderr)
                card = json.loads((Path(d) / "l1_l4_scorecard.json").read_text())
                self.assertEqual(card[layer]["rc"], 0)
                self.assertFalse(card["overall_passed"])

    def test_unknown_or_conflicting_install_never_owns_cleanup(self):
        journey = "vlc_media_playback_e2e"
        pkg = journeys.JOURNEY_PACKAGES[journey]
        with tempfile.TemporaryDirectory() as d, patch.object(journeys, "FunctionalDevice") as factory, \
                patch.object(runner, "send_file_abs", return_value=(True, "")), patch.object(runner.time, "sleep"), \
                patch.object(journeys, "build_sheet"), patch.dict(journeys.JOURNEYS, {journey: Mock(
                    return_value=dict(verdict="FAIL", why="fixture"))}):
            (Path(d) / f"{pkg}@play.apk").touch()
            argv = ["l4", "--serial", "fake", "--out", d, "--corpus-dl", d, "--only", journey,
                    "--auto-install", "--cleanup-installed"]
            success = "install bundle successfully."
            fresh = f'{pkg}:\n' + json.dumps(dict(versionCode=1, installTime=50, updateTime=50))
            upgrade = f'{pkg}:\n' + json.dumps(dict(versionCode=1, installTime=30, updateTime=50))
            for initial, install, after, final, owned in [
                ("", "error: already installed", fresh, fresh, False),
                ("not found", "error: already installed", fresh, fresh, False),
                ("not found", "failed to install bundle successfully.", fresh, fresh, False),
                ("not found", success, upgrade, upgrade, False),
                ("not found", success, fresh, upgrade, False),
                ("not found", success, fresh, "", False),
                ("not found", success, fresh, fresh, True),
            ]:
                shell = factory.return_value.shell
                shell.reset_mock()
                responses = iter([initial, initial, after, final])

                def reply(cmd, **kw):
                    if cmd.startswith("bm dump"):
                        return next(responses)
                    return install if cmd.startswith("bm install") else ""

                shell.side_effect = reply
                with patch.object(sys, "argv", argv):
                    journeys.main()
                commands = [call.args[0] for call in shell.call_args_list]
                self.assertEqual(any("bm uninstall" in cmd for cmd in commands), owned)
                if not initial:
                    self.assertFalse(any("bm install" in cmd for cmd in commands))

    def test_bms_generic_error_needs_complete_user_listing(self):
        dev = Mock()
        generic = "error: failed to get information and the parameters may be wrong."
        listing = "ID: 100:\n\torg.other\n"
        for text, result in [
            (listing, None),
            ("error\n__BM_LIST_COMPLETE__", None),
            (listing + "__BM_LIST_COMPLETE__", False),
            (listing + "\torg.example\n__BM_LIST_COMPLETE__", True),
        ]:
            dev.shell.side_effect = [generic, text]
            self.assertIs(runner.hk.package_present(dev, "org.example"), result)

    def test_missing_evidence_is_unevaluated(self):
        for item in [{"steps": {"first_draw": {"vt_count": 10}}},
                     {"raw_verdict": "PASS_L4_INTERACTIVE", "ground_truth": "TP", "package": "org.example"}]:
            report = audit.audit_benchmark([item], {}, l1_score=1, l2_score=1, l3_score=1,
                                           l1_base_ok=True, l2_zero_fail=True)
            self.assertEqual(report["confusion"]["total"], 0)
            self.assertEqual(report["unaudited_indices"], [0])
            self.assertFalse(report["cake"]["meets_target"])

    def test_missing_soak_metrics_are_not_zero(self):
        dev = Mock()
        dev.shell.return_value = ""
        self.assertEqual(soak._proc_stats(dev, 10), {"rss_kb": None, "fds": None})
        dev.shell.return_value = "VmRSS: 900 kB\nFD_COUNT=8\n"
        self.assertEqual(soak._proc_stats(dev, 10), {"rss_kb": 900, "fds": 8})

    def test_soak_requires_each_measurement_and_a_completed_fault_scan(self):
        with tempfile.TemporaryDirectory() as d, patch.object(soak.hk, "OhDevice") as factory, \
                patch.object(soak.time, "sleep"), patch.object(soak.hk, "image_stddev", return_value=18), \
                patch.object(soak.oracles, "detect_window_clip", return_value={"clipped": False}):
            dev = factory.return_value
            dev.resolve_main_ability.return_value = "Main"
            dev.pid_of.return_value = 456
            dev.foreground_info.return_value = ("example.app", "Main")
            argv = ["soak", "--serial", "fake", "--apps", "example.app", "--cycles", "1", "--out", d]
            for missing in ("baseline", "end", "app", "marker", "scan", None):
                stages = iter(("baseline", "app", "end"))

                def shell(command, **kw):
                    if command.startswith("pidof zygote"):
                        return "123"
                    if command.startswith("grep"):
                        return "" if next(stages) == missing else "VmRSS: 1024 kB\nFD_COUNT=5\n"
                    if command.startswith("touch"):
                        return "" if missing == "marker" else "CREATED"
                    if command.startswith("find"):
                        return "" if missing == "scan" else "SCAN_FINISHED"
                    return ""

                dev.shell.side_effect = shell
                with self.subTest(missing=missing), patch.object(sys, "argv", argv):
                    soak.main()
                    data = json.loads((Path(d) / "soak_summary.json").read_text())
                    self.assertIs(data["gate_passed"], missing is None)
                    if missing in ("baseline", "end"):
                        self.assertIsNone(data["zygote_rss_growth_mb"])
                        self.assertIsNone(data["zygote_fd_growth"])

    def test_audit_transport_and_remote_failures(self):
        for code, output in [(1, ""), (0, ""), (0, "__WESTLAKE_AUDIT_RC__1\n")]:
            with patch.object(security.subprocess, "run", return_value=subprocess.CompletedProcess([], code, output, "")):
                report = security.collect_device_audit("fake", "offline")
                self.assertFalse(report["summary"]["ok"])
                self.assertEqual(report["checks"][0]["status"], "unavailable")

    def test_successful_audit_accepts_complete_empty_searches(self):
        def reply(command, **kwargs):
            script = command[-1]
            self.assertIn("__WESTLAKE_AUDIT_RC__", script)
            value = "fixture" if "param get" in script else "Enforcing" if "getenforce" in script else ""
            return subprocess.CompletedProcess(command, 0, f"{value}\n__WESTLAKE_AUDIT_RC__0\n", "")

        with patch.object(security.subprocess, "run", side_effect=reply):
            report = security.collect_device_audit("fake", "offline")
        self.assertTrue(report["summary"]["ok"])
        self.assertEqual(report["summary"]["passed"], 7)

    def test_resume_keys_cover_runtime_app_device_and_oracle(self):
        dev = Mock()
        params = dict(serial="one", label="lab", no_ocr=True, ocr_url="", no_install=True, keep_gms=False)

        def key(runtime="a", version=1, **changes):
            hashes = runtime * 64 + "  framework.jar\n" + "b" * 64 + "  bridge.so\n"
            dev.shell.reset_mock()
            dev.shell.side_effect = [hashes, json.dumps({"versionCode": version})]
            res = runner.resume_key(dev, argparse.Namespace(**(params | changes)), "org.example")
            cmd = dev.shell.call_args_list[0].args[0]
            self.assertIn("/system/android/lib64/liboh_adapter_bridge.so", cmd)
            self.assertLess(
                cmd.index("/system/android/lib64/liboh_adapter_bridge.so"),
                cmd.index("/system/android/lib64/oh-kit/liboh_adapter_bridge.so"),
            )
            return res

        first = key()
        self.assertTrue(first)
        self.assertEqual(first, key())
        for other in (key("c"), key(version=2), key(serial="two"), key(no_ocr=False)):
            self.assertNotEqual(first, other)
        self.assertIsNone(key(""))

    def test_rerun_excludes_stale_rows_without_resume(self):
        def app(rank, verdict):
            return dict(rank=rank, title=str(rank), package=f"app.{rank}", verdict=verdict, why="fixture", steps={})

        with tempfile.TemporaryDirectory() as d, patch.object(runner.l4j, "FunctionalDevice") as factory, \
                patch.object(runner, "ensure_display_snapshot_ready", return_value=(True, "snapshot_ok")), \
                patch.object(runner, "run_hk_app_e2e", return_value=app(2, "FAIL")), \
                patch.object(runner, "build_contact_sheet"):
            factory.return_value.shell.return_value = "101 102"
            path = Path(d)
            runner.write_summary(path, "old", [app(1, "PASS_L4_FUNCTIONAL")], 0)
            csv = path / "test.csv"
            csv.write_text("rank,title,appId\n1,1,app.1\n2,2,app.2\n")
            with patch.object(sys, "argv", ["hk", "--serial", "fake", "--only", "app.2", "--csv", str(csv),
                                           "--dl-json", str(path / "none"), "--out", d]):
                runner.main()
            card = json.loads((path / "hk_top100_scorecard.json").read_text())
            self.assertEqual((card["total_passed"], card["total_tested"]), (0, 1))
            self.assertEqual((card["tested_this_run"], card["reused_from_cache"]), (1, 0))
            runner.write_summary(path, "merged", [dict(app(1, "PASS_L4_FUNCTIONAL"), cached=True),
                                                   app(2, "FAIL")], 0)
            card = json.loads((path / "hk_top100_scorecard.json").read_text())
            self.assertEqual((card["tested_this_run"], card["reused_from_cache"]), (1, 1))

    def test_empty_ocr_cache_string_is_evaluated(self):
        item = {
            "band": "Top 1-100",
            "rank": 1,
            "package": "org.graphic.app",
            "raw_verdict": "PASS_L4_INTERACTIVE",
            "ground_truth": "TP",
            "shot5": "s5_graphic",
            "shot6": "s6_graphic",
            "steps": {"first_draw": {"vt_count": 5}, "interact": {"transitions": 1}},
        }
        rep_present = audit.audit_benchmark(
            [item],
            {"s5_graphic": "", "s6_graphic": ""},
            include_visual_gates=False,
            l1_score=1,
            l2_score=1,
            l3_score=1,
            l1_base_ok=True,
            l2_zero_fail=True,
        )
        self.assertEqual(rep_present["unaudited_indices"], [])
        self.assertEqual(rep_present["confusion"]["total"], 1)

        rep_missing = audit.audit_benchmark(
            [item],
            {"s5_graphic": ""},
            include_visual_gates=False,
            l1_score=1,
            l2_score=1,
            l3_score=1,
            l1_base_ok=True,
            l2_zero_fail=True,
        )
        self.assertEqual(rep_missing["unaudited_indices"], [0])
        self.assertEqual(rep_missing["confusion"]["total"], 0)

    def test_westlake_v2_source_audit_allows_absent_v1_play_channel(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            empty_checks = {c.id: c for c in security.audit_westlake_source(root)}
            self.assertFalse(empty_checks["adr0012:source-coverage"].passed)
            self.assertFalse(empty_checks["adr0012:play-channel-identity-default-enforce"].passed)

            v1 = root / "v1"
            v1_bridge = v1 / "framework/window/jni/oh_input_bridge.cpp"
            v1_bridge.parent.mkdir(parents=True)
            v1_bridge.write_text("// clean v1 bridge\n")
            v1_checks = {c.id: c for c in security.audit_westlake_source(v1)}
            self.assertTrue(v1_checks["adr0012:noice-tap-reflection-stripped"].passed)
            self.assertFalse(v1_checks["adr0012:play-channel-identity-default-enforce"].passed)

            v2 = root / "v2"
            v2_bridge = v2 / "src/framework/app-bridge/window/jni/oh_input_bridge.cpp"
            v2_bridge.parent.mkdir(parents=True)
            v2_bridge.write_text("// clean v2 bridge\n")
            v2_checks = {c.id: c for c in security.audit_westlake_source(v2)}
            self.assertTrue(v2_checks["adr0012:noice-tap-reflection-stripped"].passed)
            self.assertTrue(v2_checks["adr0012:play-channel-identity-default-enforce"].passed)
            self.assertEqual(v2_checks["adr0012:play-channel-identity-default-enforce"].status, "not_present")
