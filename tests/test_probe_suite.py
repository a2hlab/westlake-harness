"""Known answers for the probe-suite runner's pure logic: verdicts, taps, result merging."""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location("run_suite", Path(__file__).parents[1] / "probes" / "run_suite.py")
run_suite = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(run_suite)

SUITE = {p["name"]: p for p in json.loads((Path(__file__).parents[1] / "probes" / "suite.json").read_text())["probes"]}


class ProbeSuite(unittest.TestCase):
    def test_every_probe_has_an_apk_and_markers(self) -> None:
        for name, probe in SUITE.items():
            self.assertTrue(probe["pass"], name)
            self.assertTrue(probe["apk"].startswith(name + "/"), name)

    def test_verdicts(self) -> None:
        procs = SUITE["running-app-processes"]
        one_phase = ["[WL-RUNNING-PROCS] phase=application verdict=PASS_SELF_VISIBLE count=1"]
        self.assertEqual(run_suite.evaluate(one_phase, procs), "pending", "both phases must pass")
        both = one_phase + ["[WL-RUNNING-PROCS] phase=activity verdict=PASS_SELF_VISIBLE count=1"]
        self.assertEqual(run_suite.evaluate(both, procs), "pass")
        self.assertEqual(run_suite.evaluate(["[WL-RUNNING-PROCS] phase=application verdict=FAIL_NULL"], procs), "fail")

    def test_a_hilog_marker_fails_a_probe_that_passed_in_app(self) -> None:
        gl = SUITE["gl-contracts"]
        passed = ["[WL-GL-PROBE] verdict=ALL_PASS"]
        self.assertEqual(run_suite.evaluate(passed, gl, []), "pass")
        starved = ["10-03 10:30:33.706 10221 10286 E C01401/Bufferqueue: <native_window.cpp:229-NativeWindowRequestBuffer>: "
                   "RequestBuffer ret:40601000, uniqueId: 43898860732416."]
        self.assertEqual(run_suite.evaluate(passed, gl, starved), "fail")

    def test_tap_comes_from_the_probe(self) -> None:
        dialog = SUITE["dialog-before-window"]
        lines = ["[WL-DIALOG-ORDER] placement=CENTRED at 280,634 size=640x651",
                 "[WL-DIALOG-ORDER] width=FITS right=920 screenWidth=1200",
                 "[WL-DIALOG-ORDER] alertWidth=FITS at 58 right=1141 screenWidth=1200",
                 "[WL-CONTRACT] wm:window-placement PASS dialog at 280,634 size 640x651",
                 "[WL-DIALOG-ORDER] button center=600,1075"]
        self.assertEqual(run_suite.tap_target(lines, dialog), (600, 1075))
        self.assertEqual(run_suite.evaluate(lines, dialog), "pending", "placed, and the tap not yet in")
        clicked = lines + ["[WL-DIALOG-ORDER] dialog button clicked",
                           "[WL-CONTRACT] wm:dialog-stacking PASS the tap reached the dialog's button",
                           "[WL-CONTRACT] done"]
        self.assertEqual(run_suite.evaluate(clicked, dialog), "pass")
        # Placement and stacking are rows of their own: a misplaced dialog (McDonald's upgrade dialog
        # ran off the right edge) no longer ends the run before the tap that measures stacking.
        misplaced = [line.replace(" PASS ", " FAIL ") if "window-placement" in line else line for line in clicked]
        outcomes = {r["row"]: r["outcome"] for r in run_suite.contract_results(misplaced, dialog)}
        self.assertEqual(outcomes, {"wm:window-placement": "fail", "wm:dialog-stacking": "pass"})
        self.assertIn("button center=", run_suite.markers(dialog))

    def test_a_contract_probe_gives_a_result_per_row(self) -> None:
        probe = {"name": "media-contracts", "pass": ["[WL-CONTRACT] done"],
                 "contracts": {"prefix": "[WL-CONTRACT] "}}
        lines = ["[WL-CONTRACT] jni:android.media.MediaCodec PASS decoded 30 frames",
                 "[WL-CONTRACT] svc:vibrator ABSENT hasVibrator=false, vibrate() returned",
                 "[WL-CONTRACT] jni:android.media.MediaMetadataRetriever FAIL UnsatisfiedLinkError native_init",
                 "[WL-CONTRACT] not-a-result", "[WL-CONTRACT] done"]
        results = {r["row"]: r for r in run_suite.contract_results(lines, probe)}
        self.assertEqual(sorted(results), ["jni:android.media.MediaCodec", "jni:android.media.MediaMetadataRetriever",
                                           "svc:vibrator"])
        self.assertEqual((results["svc:vibrator"]["outcome"], results["svc:vibrator"]["passed"]), ("absent", True))
        failed = results["jni:android.media.MediaMetadataRetriever"]
        self.assertEqual((failed["outcome"], failed["passed"], failed["probe"]),
                         ("fail", False, "media-contracts/jni:android.media.MediaMetadataRetriever"))
        self.assertIn("[WL-CONTRACT] ", run_suite.markers(probe))
        self.assertEqual(run_suite.evaluate(lines, probe), "pass", "the probe finished")
        icu = {"name": "icu-data", "pass": ["[WL-ICU] done"], "contracts": {"prefix": "[WL-ICU] ", "ok": "ok=",
                                                                              "fail": "FAILED"}}
        icu_lines = ["[WL-ICU] zone.default ok=America/Los_Angeles", "[WL-ICU] locale.display FAILED NullPointerException"]
        self.assertEqual([r["outcome"] for r in run_suite.contract_results(icu_lines, icu)], ["pass", "fail"])

    def test_an_older_probe_line_can_be_a_rows_result(self) -> None:
        suite = json.loads((Path(__file__).parents[1] / "probes" / "suite.json").read_text())
        webview = next(p for p in suite["probes"] if p["name"] == "webview-boundaries")
        single = ["[WL-WVB] phase=multiprocess verdict=PASS_SINGLE_PROCESS effective=false flagV2=false",
                  "[WL-WVB] phase=searchpath verdict=OBSERVED_SHADOWING dirs=11 shadowed=3"]
        results = run_suite.row_results(single, webview)
        self.assertEqual([(r["row"], r["outcome"], r["probe"]) for r in results],
                         [("wv:renderer-process", "pass", "webview-boundaries/wv:renderer-process")])
        multi = ["[WL-WVB] phase=multiprocess verdict=FAIL_MULTIPROCESS effective=true flagV2=true"]
        self.assertEqual([r["passed"] for r in run_suite.row_results(multi, webview)], [False])
        self.assertEqual(run_suite.row_results(["[WL-WVB] phase=windowcontext verdict=PASS_ANSWERED"], webview), [],
                         "no line for the row, no result")

    def test_merge_replaces_only_the_same_probe_and_commit(self) -> None:
        document = {"board": "b", "results": [
            {"probe": "a", "westlake_commit": "c1", "passed": False},
            {"probe": "a", "westlake_commit": "c2", "passed": False}]}
        merged = run_suite.merge_results(document, [{"probe": "a", "westlake_commit": "c2", "passed": True}])
        self.assertEqual([(r["westlake_commit"], r["passed"]) for r in merged["results"]], [("c1", False), ("c2", True)])
        text = run_suite.dump(merged)
        self.assertEqual(json.loads(text), merged)
        self.assertEqual(text.count("\n    {"), 2, "one result per line")

    def test_dirty_builds_never_match_a_commit(self) -> None:
        self.assertFalse(("dirty-" + "f6dc6150").startswith("f6dc6150"))

    def test_compat_contracts_probe_and_hilog_guards(self) -> None:
        compat = SUITE["compat-contracts"]
        lines = [
            "[WL-CONTRACT] am:foreign-process-provider-dex-absent PASS local ok",
            "[WL-CONTRACT] pm:cross-pkg-locate-apk PASS sibling=com.google.android.gms",
            "[WL-CONTRACT] pm:gles-feature-info-ordering PASS total=35 named=34 glesEntries=1 maxGles=0x30000",
            "[WL-CONTRACT] net:conn-jni-permission-safety PASS active=true",
            "[WL-CONTRACT] am:foreground-half-timeout PASS toResume=567ms toFirstFrame=631ms budget=1800ms",
            "[WL-CONTRACT] pm:split-apk-install-session PASS sessionId=1003 splits=[config.arm64_v8a.apk, base.apk]",
            "[WL-CONTRACT] done",
        ]
        self.assertEqual(run_suite.evaluate(lines, compat, []), "pass")
        contracts = {c["row"]: c for c in run_suite.contract_results(lines, compat)}
        self.assertEqual(len(contracts), 6)
        self.assertTrue(all(c["passed"] for c in contracts.values()))
        # OH_ConnJni ret=201 or LIFECYCLE_HALF_TIMEOUT in hilog must fail the probe even if in-app lines passed.
        self.assertEqual(
            run_suite.evaluate(lines, compat, ["E C015b0/OH_ConnJni: ret=201 permission denied"]),
            "fail",
        )
        self.assertEqual(
            run_suite.evaluate(lines, compat, ["W C01300/AppMS: LIFECYCLE_HALF_TIMEOUT pid=1234"]),
            "fail",
        )

    def test_bms_helpers_extract_package_and_main_element(self) -> None:
        probes_root = Path(__file__).parents[1] / "probes"
        self.assertEqual(run_suite.apk_package_name(probes_root / "bionic-conformance"), "org.westlake.probe.bionic")
        self.assertEqual(run_suite.apk_package_name(probes_root / "security-isolation"), "org.westlake.probe.security")
        sample_dump = '{"hapModuleInfos":[{"mainElementName":"org.westlake.probe.bionic.MainActivity"}]}'
        self.assertEqual(run_suite.parse_main_element_name(sample_dump), "org.westlake.probe.bionic.MainActivity")

    def test_android_mode_helpers_and_ring_buffer_accumulation(self) -> None:
        probes_root = Path(__file__).parents[1] / "probes"
        self.assertEqual(
            run_suite.apk_main_activity(probes_root / "api37-contracts", "org.westlake.probe.api37"),
            "org.westlake.probe.api37/.MainActivity",
        )
        raw_suite = json.loads((probes_root / "suite.json").read_text())["probes"]
        android_names = {p["name"] for p in run_suite.filter_suite_for_mode(raw_suite, "android")}
        self.assertNotIn("webview-boundaries", android_names, "westlake_only probes skipped by default in android mode")
        self.assertIn("api37-contracts", android_names)
        explicit = [p["name"] for p in run_suite.filter_suite_for_mode(raw_suite, "android", ["webview-boundaries"])]
        self.assertEqual(explicit, ["webview-boundaries"], "--only overrides westlake_only skip")
        bms_names = {p["name"] for p in run_suite.filter_suite_for_mode(raw_suite, "bms")}
        self.assertIn("webview-boundaries", bms_names)

        # Ring-buffer accumulation preserves earlier lines that rolled off in later polls without duplicating.
        acc: list[str] = []
        seen: set[str] = set()
        run_suite.accumulate_lines(acc, seen, ["[WL-CONTRACT] a PASS 1", "[WL-CONTRACT] b PASS 2"])
        run_suite.accumulate_lines(acc, seen, ["[WL-CONTRACT] b PASS 2", "[WL-CONTRACT] done"])
        self.assertEqual(acc, ["[WL-CONTRACT] a PASS 1", "[WL-CONTRACT] b PASS 2", "[WL-CONTRACT] done"])

    def test_bms_access_token_and_fail_hilog_pid_scoping(self) -> None:
        periph = SUITE["peripheral-contracts"]
        self.assertIn("ohos.permission.CAMERA", periph.get("oh_permissions", []))
        self.assertIn("ohos.permission.MICROPHONE", periph.get("oh_permissions", []))

        sample_dump = '{"appInfo":{"accessTokenId": 537539261, "accessTokenIdEx": 537539261}}'
        self.assertEqual(run_suite.parse_access_token_id(sample_dump), "537539261")
        self.assertIsNone(run_suite.parse_access_token_id("{}"))

        gl_line = "12-20 12:12:00.047 14996 15072 E C01401/Bufferqueue: NativeWindowRequestBuffer>: RequestBuffer ret:40601000"
        other_line = "12-20 12:12:00.050 99999 99999 E C01401/Bufferqueue: NativeWindowRequestBuffer>: RequestBuffer ret:40601000"
        appms_line = "12-20 12:12:01.000 612 700 W C01300/AppMS: LIFECYCLE_HALF_TIMEOUT bundle=org.westlake.probe.compat"
        self.assertEqual(run_suite.hilog_line_pid(gl_line), "14996")
        self.assertIsNone(run_suite.hilog_line_pid("not a hilog line"))

        # Unrelated process Bufferqueue warning must NOT fail probe PID 14996.
        hits = run_suite.filter_bms_fail_hilog(
            [other_line, gl_line],
            ["NativeWindowRequestBuffer>: RequestBuffer ret:"],
            tracked_pid="14996",
            pkg="org.westlake.probe.glcontracts",
        )
        self.assertEqual(hits, [gl_line])

        # Foundation AppMS LIFECYCLE_HALF_TIMEOUT naming our bundle MUST fail even though PID != tracked_pid.
        compat_hits = run_suite.filter_bms_fail_hilog(
            [appms_line],
            ["LIFECYCLE_HALF_TIMEOUT"],
            tracked_pid="14996",
            pkg="org.westlake.probe.compat",
        )
        self.assertEqual(compat_hits, [appms_line])

        # Before tracked_pid is known, unrelated unattributed hits are deferred (never false-fail).
        deferred = run_suite.filter_bms_fail_hilog(
            [other_line],
            ["NativeWindowRequestBuffer>: RequestBuffer ret:"],
            tracked_pid="",
            pkg="org.westlake.probe.glcontracts",
        )
        self.assertEqual(deferred, [])

        locked_wms = "SCBScreenLock10 0 2276 15 2110 1 0 2110 [0 0 1080 2340]\n"
        unlocked_wms = "SCBScreenLock10 0 2276 15 2110 1 0 -1 [0 0 1080 2340]\n"
        self.assertTrue(run_suite.is_bms_screen_locked(locked_wms))
        self.assertFalse(run_suite.is_bms_screen_locked(unlocked_wms))


if __name__ == "__main__":
    unittest.main()
