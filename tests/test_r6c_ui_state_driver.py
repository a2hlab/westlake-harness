#!/usr/bin/env python3
"""Unit tests for Round r6c harness architecture upgrades:

1. Generic ViewTree + OCR UI state classifier (`device/ui_state_driver.py`) across all 9 states:
   AD_INTERSTITIAL, PAYWALL_CLOSE, PERMISSION_DIALOG, LANGUAGE_PICKER, CONSENT_MODAL,
   CLOUD_SAVE_PICKER, SEARCH_EMPTY_STATE, LOGIN_WALL (including CAPTCHA refusal), LIVE_APP_CONTENT.
2. Deterministic action chooser (`choose_dismiss_action`) & `UiStateDriver` state machine:
   - Multi-step overlay dismissal into LIVE_APP_CONTENT
   - Repeated-action & stuck-fingerprint loop detection (`loop_detected`, `ui_script_blocked=True`)
   - Mandatory LOGIN_WALL & CAPTCHA strict refusal (`external_gate=True`, zero clicks!)
3. Clean defect vs UI-script-blocked split (`device/l4_oracles.py`, `device/l4_confidence.py`,
   `device/run_l1_l4_suite.py`):
   - `APP_WORKING_UI_SCRIPT_BLOCKED` ONLY when app is 100% healthy (same_pid, fg_after, 0 faults,
     0 fatal, 0 poison, 0 clip, 0 visual anomaly, BG/FG OK)
   - Any platform defect ALWAYS overrides `ui_script_blocked=True`
   - `APP_WORKING_UI_SCRIPT_BLOCKED` NEVER counts as PASS in `PASS_STATES["L4"]` or `compute_overall_passed()`
4. `run_l1_l4_suite.keep_screen_awake()` lockscreen unlock verification loop +
   `probes/oh_wire_contract.probe_device_gms_d2()` clean GMS stop when probe launched GMS.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))
sys.path.insert(0, str(REPO / "probes"))

import l4_confidence as l4_conf  # noqa: E402
import l4_oracles as oracles  # noqa: E402
import oh_wire_contract as owc  # noqa: E402
import run_l1_l4_suite as suite  # noqa: E402
import ui_state_driver as drv  # noqa: E402


class TestUiStateClassifierAndActions(unittest.TestCase):
    def test_classifies_all_nine_states(self) -> None:
        cases = [
            (
                [{"text": "Skip ad", "x": 920, "y": 80, "w": 120, "h": 60, "id": "ad_close"}],
                "Sponsored Install Free",
                drv.STATE_AD_INTERSTITIAL,
            ),
            (
                [{"text": "Close button", "x": 40, "y": 70, "w": 80, "h": 80, "id": "btn_close"}],
                "START LIKE A PRO Unlock all features",
                drv.STATE_PAYWALL_CLOSE,
            ),
            (
                [{"text": "While using the app", "x": 200, "y": 1400, "w": 680, "h": 100, "id": "permission_allow"}],
                "Allow Weather to access this device's location? Only while using the app Don't allow",
                drv.STATE_PERMISSION_DIALOG,
            ),
            (
                [],
                "Choose language Default English Deutsch Espanol",
                drv.STATE_LANGUAGE_PICKER,
            ),
            (
                [],
                "We value your privacy. Agree and continue to accept our Terms of Service and Privacy Policy.",
                drv.STATE_CONSENT_MODAL,
            ),
            (
                [],
                "Pick up where you left off Current Device Save Cloud Save USE THIS SAVE",
                drv.STATE_CLOUD_SAVE_PICKER,
            ),
            (
                [],
                "You have no locations set Search for location",
                drv.STATE_SEARCH_EMPTY_STATE,
            ),
            (
                [],
                "Continue with Google or Sign in to continue",
                drv.STATE_LOGIN_WALL,
            ),
            (
                [{"text": "8", "x": 350, "y": 1200, "w": 150, "h": 150, "id": "digit_8"}],
                "DEG sin cos tan 72",
                drv.STATE_LIVE_APP_CONTENT,
            ),
        ]
        for nodes, ocr_text, expected in cases:
            obs = drv.classify_ui_state(nodes, ocr_text, 1080, 2340)
            self.assertEqual(obs.state, expected, f"failed for ocr={ocr_text!r}: got {obs}")

    def test_refuses_captcha_and_mandatory_login_wall(self) -> None:
        cap_obs = drv.classify_ui_state([], "Verify you are human before continuing", 1080, 2340)
        cap_act = drv.choose_dismiss_action(cap_obs, [], [], 1080, 2340)
        self.assertEqual(cap_act.kind, "none")
        self.assertEqual(cap_act.reason, "captcha_or_antibot_gate")

        login_obs = drv.classify_ui_state([], "Sign in to continue Continue with Google", 1080, 2340)
        login_act = drv.choose_dismiss_action(login_obs, [], [], 1080, 2340)
        self.assertEqual(login_act.kind, "none")
        self.assertEqual(login_act.reason, "mandatory_login_wall")

        # Optional skip on login wall IS allowed
        skip_nodes = [{"text": "Skip for now", "x": 400, "y": 2000, "w": 280, "h": 90, "id": "skip"}]
        opt_act = drv.choose_dismiss_action(login_obs, skip_nodes, [], 1080, 2340)
        self.assertEqual(opt_act.kind, "tap")
        self.assertIn("Skip for now", opt_act.label)

    def test_driver_multi_step_overlay_to_live_content(self) -> None:
        screens = [
            (True, [], "Choose language Default English", []),
            (True, [{"text": "Close button", "x": 40, "y": 60, "w": 80, "h": 80, "id": "close"}], "START LIKE A PRO", []),
            (True, [{"text": "Yes, I Accept", "x": 300, "y": 1400, "w": 480, "h": 100, "id": "accept"}], "Yes, I Accept Privacy", []),
            (True, [{"text": "Compass 180 South", "x": 200, "y": 800, "w": 600, "h": 100, "id": "dial"}], "Compass 180° S Magnetic", []),
        ]
        executed: list[drv.UiAction] = []
        idx = {"n": 0}

        def observe(_step: int):
            i = min(idx["n"], len(screens) - 1)
            return screens[i]

        def execute(act: drv.UiAction):
            executed.append(act)
            idx["n"] += 1

        driver = drv.UiStateDriver(max_steps=8, max_repeats=2, live_domain_hints=("compass", "magnetic"))
        out = driver.drive_to_live_content(observe_fn=observe, execute_fn=execute)
        self.assertTrue(out.reached_live)
        self.assertEqual(out.final_state, drv.STATE_LIVE_APP_CONTENT)
        self.assertFalse(out.ui_script_blocked)
        self.assertFalse(out.external_gate)
        self.assertEqual(len(executed), 3)
        self.assertEqual(
            out.states_seen,
            [
                drv.STATE_LANGUAGE_PICKER,
                drv.STATE_PAYWALL_CLOSE,
                drv.STATE_CONSENT_MODAL,
                drv.STATE_LIVE_APP_CONTENT,
            ],
        )

    def test_driver_aborts_on_repeated_action_loop(self) -> None:
        # Screen never changes despite tapping Close button -> MUST abort cleanly with loop_detected!
        stuck_nodes = [{"text": "Close button", "x": 40, "y": 60, "w": 80, "h": 80, "id": "btn_close"}]
        executed: list[drv.UiAction] = []
        driver = drv.UiStateDriver(max_steps=10, max_repeats=2)
        out = driver.drive_to_live_content(
            observe_fn=lambda _s: (True, stuck_nodes, "START LIKE A PRO Unlock all features", []),
            execute_fn=lambda act: executed.append(act),
        )
        self.assertFalse(out.reached_live)
        self.assertTrue(out.stopped_reason.startswith("loop_detected:PAYWALL_CLOSE:"))
        self.assertTrue(out.ui_script_blocked)
        self.assertFalse(out.external_gate)
        self.assertEqual(len(executed), 2)

    def test_cloud_save_two_step_transition(self) -> None:
        s1 = drv.classify_ui_state([], "Pick up where you left off Current Device Save USE THIS SAVE", 1080, 2340)
        self.assertEqual(s1.state, drv.STATE_CLOUD_SAVE_PICKER)
        a0 = drv.choose_dismiss_action(s1, [], [], 1080, 2340, step_index=0)
        a1 = drv.choose_dismiss_action(s1, [], [], 1080, 2340, step_index=1)
        self.assertEqual(a0.reason, "cloud_save_select_device")
        self.assertEqual(a1.reason, "cloud_save_confirm_fallback")
        s2 = drv.classify_ui_state([], "ARE YOU SURE YOU WANT TO KEEP THE SAVE DATA CANCEL OVERWRITE", 1080, 2340)
        a2 = drv.choose_dismiss_action(s2, [], [{"text": "OVERWRITE", "cx": 740, "cy": 1500}], 1080, 2340)
        self.assertEqual(a2.kind, "tap")
        self.assertEqual((a2.x, a2.y), (740, 1500))

    def test_long_ocr_preserves_bottom_cta_and_waits_for_target_ready(self) -> None:
        # Long OCR (>200 chars) must NOT truncate bottom CTAs like "Not right now" or "OVERWRITE"
        long_twc = ("Downtown Office San Diego CA 62F " * 6) + "Personalize Your Places Set and save the app Not right now"
        obs = drv.classify_ui_state([], long_twc, 1080, 2340)
        self.assertEqual(obs.state, drv.STATE_CONSENT_MODAL)
        act = drv.choose_dismiss_action(obs, [], [{"text": "Not right now", "cx": 540, "cy": 2120}], 1080, 2340)
        self.assertEqual(act.kind, "tap")
        self.assertIn("Not right now", act.label)

        # When target_ready_fn is provided, splash spinner (classified as LIVE_APP_CONTENT) waits until ready
        seq = iter([
            (True, [], "Calculator", []),
            (True, [{"text": "Close button", "x": 40, "y": 60, "w": 80, "h": 80}], "START LIKE A PRO", []),
            (True, [{"text": "8", "x": 350, "y": 1200, "w": 100, "h": 100}, {"text": "=", "x": 600, "y": 1900, "w": 100, "h": 100}], "8 =", []),
        ])
        driver = drv.UiStateDriver(max_steps=6, max_repeats=2)
        out = driver.drive_to_live_content(
            observe_fn=lambda _s: next(seq),
            execute_fn=lambda _a: None,
            target_ready_fn=lambda v, _o: any(n.get("text") == "8" for n in v),
        )
        self.assertTrue(out.reached_live)
        self.assertEqual(out.stopped_reason, "target_ready")

    def test_admob_visit_site_and_twc_step1_classification(self) -> None:
        ad_obs = drv.classify_ui_state([], "With Grace Hospice Learn more now Visit Site", 1080, 2340)
        self.assertEqual(ad_obs.state, drv.STATE_AD_INTERSTITIAL)
        a0 = drv.choose_dismiss_action(ad_obs, [], [], 1080, 2340, step_index=0)
        a1 = drv.choose_dismiss_action(ad_obs, [], [], 1080, 2340, step_index=1)
        self.assertEqual(a0.kind, "system_back")
        self.assertEqual(a1.kind, "tap")
        self.assertEqual(a1.reason, "ad_corner_x")

        twc_obs = drv.classify_ui_state(
            [{"text": "Skip for now", "x": 380, "y": 2050, "w": 320, "h": 90}],
            "Step 1 of 2 Tell us where you are Go to device settings Skip for now",
            1080, 2340,
        )
        self.assertEqual(twc_obs.state, drv.STATE_CONSENT_MODAL)
        twc_act = drv.choose_dismiss_action(
            twc_obs, [{"text": "Skip for now", "x": 380, "y": 2050, "w": 320, "h": 90}], [], 1080, 2340
        )
        self.assertEqual(twc_act.kind, "tap")
        self.assertIn("Skip for now", twc_act.label)


class TestFailureTaxonomyAndStrictGate(unittest.TestCase):
    def test_ui_script_blocked_only_when_platform_healthy(self) -> None:
        v, why = oracles.evaluate_journey_verdict(
            pkg="apps.r.calculator",
            fg_after="apps.r.calculator",
            same_pid=True,
            faults=[],
            fatal_exception=False,
            bg_fg_ok=True,
            vt_texts=["START LIKE A PRO", "Close button"],
            visual_anomaly={"anomalous": False, "content_stddev": 48.0},
            functional_ok=False,
            ui_script_blocked=True,
            ui_script_block_reason="overlay=PAYWALL_CLOSE loop_detected",
        )
        self.assertEqual(v, "APP_WORKING_UI_SCRIPT_BLOCKED")
        self.assertEqual(oracles.classify_failure_bucket(v, why), "APP_WORKING_UI_SCRIPT_BLOCKED")
        # NEVER counted as PASS!
        self.assertNotIn(v, suite.PASS_STATES["L4"])

    def test_platform_defects_always_override_ui_script_blocked(self) -> None:
        base = dict(
            pkg="apps.r.calculator",
            fg_after="apps.r.calculator",
            same_pid=True,
            faults=[],
            fatal_exception=False,
            bg_fg_ok=True,
            vt_texts=["OK"],
            visual_anomaly={"anomalous": False, "content_stddev": 45.0},
            functional_ok=False,
            ui_script_blocked=True,
        )
        # Crash / tombstone overrides
        v_crash, _ = oracles.evaluate_journey_verdict(**{**base, "faults": ["cppcrash"]})
        self.assertEqual(v_crash, "FAIL")
        self.assertEqual(oracles.classify_failure_bucket(v_crash), "PLATFORM_DEFECT")
        # Dead PID overrides
        v_died, _ = oracles.evaluate_journey_verdict(**{**base, "same_pid": False})
        self.assertEqual(v_died, "FAIL_DIED")
        # Visual anomaly overrides
        v_vis, _ = oracles.evaluate_journey_verdict(
            **{**base, "visual_anomaly": {"anomalous": True, "kind": "dead_black_void", "content_stddev": 1.0}}
        )
        self.assertEqual(v_vis, "FAIL_VISUAL_ANOMALY")
        # BG/FG failure overrides
        v_bg, _ = oracles.evaluate_journey_verdict(**{**base, "bg_fg_ok": False})
        self.assertEqual(v_bg, "FAIL_BLANK_REDRAW")
        # Poison dialog overrides
        v_poi, _ = oracles.evaluate_journey_verdict(**{**base, "vt_texts": ["Calculator keeps stopping"]})
        self.assertEqual(v_poi, "FAIL_POISON_DIALOG")

    def test_scorecard_never_passes_ui_script_blocked_and_splits_buckets(self) -> None:
        card = {
            "L4": {
                "rc": 0,
                "counts": {"PASS_FUNCTIONAL": 11, "APP_WORKING_UI_SCRIPT_BLOCKED": 1},
            }
        }
        self.assertFalse(suite.compute_overall_passed(card))

        buckets = l4_conf.summarize_failure_buckets([
            {"journey": "calc", "verdict": "PASS_FUNCTIONAL", "why": "ok"},
            {"journey": "twc", "verdict": "APP_WORKING_UI_SCRIPT_BLOCKED", "why": "ad loop"},
            {"journey": "fb", "verdict": "BLOCKED_LOGIN", "why": "mandatory login"},
            {"journey": "bad", "verdict": "FAIL_VISUAL_ANOMALY", "why": "black void"},
            {"journey": "gms", "verdict": "BLOCKED_GMS", "why": "gms unavailable"},
        ])
        self.assertEqual(buckets["pass_count"], 1)
        self.assertEqual(buckets["ui_script_blocked_count"], 1)
        self.assertEqual(buckets["external_gate_count"], 1)
        self.assertEqual(buckets["platform_defect_count"], 2)


class TestScreenAwakeAndGmsProbeCleanup(unittest.TestCase):
    def test_keep_screen_awake_retries_until_lockscreen_cleared(self) -> None:
        wms_locked = "SCBScreenLock10 ZOrd=2000\n---------------------------------------------------------------------------------------\n"
        wms_unlocked = "EntryView ZOrd=10\n---------------------------------------------------------------------------------------\n"
        calls: list[str] = []
        wms_seq = iter([wms_locked, wms_locked, wms_unlocked])

        def fake_shell(_hdc, _ser, cmd, timeout=20):
            calls.append(cmd)
            if "WindowManagerService" in cmd:
                return next(wms_seq)
            return ""

        with mock.patch.object(suite, "hdc_shell", side_effect=fake_shell), mock.patch.object(suite.time, "sleep"):
            unlocked = suite.keep_screen_awake("hdc.exe", "SER", max_unlock_attempts=3)
        self.assertTrue(unlocked)
        swipes = [c for c in calls if "uinput -T -m" in c]
        self.assertEqual(len(swipes), 2)

    def test_probe_gms_d2_cleans_up_self_started_gms(self) -> None:
        seen_cmds: list[str] = []

        class FakeRunner:
            def shell(self, cmd: str, timeout: int = 15):
                seen_cmds.append(cmd)
                if "param get persist.oh.adapter.gms_d2" in cmd:
                    return 0, "true\n", ""
                if "zygote/props/persist.oh.adapter.gms_d2" in cmd:
                    return 0, "true\n", ""
                if "adapter-restore-pending" in cmd:
                    return 0, "CLEAR\n", ""
                if "adapter-restore-bound" in cmd:
                    return 0, "BOUND\n", ""
                if "bms_restore_same_object" in cmd:
                    return 0, "bms_rdb=1 native_rdb=1 bms_apk=1 apk_inst=1 bms_at=1 at_sdk=1 at_q=1\n", ""
                if "bm dump -n com.google.android.gsf" in cmd:
                    return 0, '"uid": 20010099, "fingerprint": "' + ("7" * 64) + '"', ""
                if "bm dump -n com.google.android.gms" in cmd:
                    return 0, '"uid": 20010099, "fingerprint": "' + ("5" * 64) + '"', ""
                if "bm dump -n com.android.vending" in cmd:
                    return 0, '"uid": 20010100, "fingerprint": "' + ("7" * 64) + '"', ""
                if "APK install refused:" in cmd:
                    return 0, "PRESENT\n", ""
                if "@nhp.d2.v2." in cmd:
                    return 0, "PID=1234\nSOCK=@nhp.d2.v2.20010099\nDENIED=\nCLEANED=1\n", ""
                return 0, "", ""

        rep = owc.probe_device_gms_d2(FakeRunner(), require_gms_d2=True)
        self.assertTrue(rep["passed"])
        live_cmds = [c for c in seen_cmds if "@nhp.d2.v2." in c]
        self.assertEqual(len(live_cmds), 1)
        self.assertIn("STARTED=1", live_cmds[0])
        self.assertIn("aa force-stop com.google.android.gms", live_cmds[0])


if __name__ == "__main__":
    unittest.main()
