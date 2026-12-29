#!/usr/bin/env python3
"""Unit tests for device/hk_top100_e2e_runner.py helper & split-selection logic."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "device"))
import hk_top100_e2e_runner as runner  # noqa: E402


class TestHkTop100Runner(unittest.TestCase):
    def test_select_install_splits_filters_32bit_when_arm64_present(self) -> None:
        names = [
            "base.apk",
            "config.arm64_v8a.apk",
            "config.armeabi_v7a.apk",
            "config.x86.apk",
            "config.xxhdpi.apk",
            "manifest.json",
            "icon.png",
        ]
        got = runner.select_install_splits(names)
        self.assertEqual(got, ["base.apk", "config.arm64_v8a.apk", "config.xxhdpi.apk"])

    def test_select_install_splits_keeps_single_apk(self) -> None:
        self.assertEqual(runner.select_install_splits(["app.apk", "meta.json"]), ["app.apk"])

    def test_filter_app_hilog_catches_ohzygote_fatal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "stream.log"
            log.write_text(
                "12-21 18:29:21.119 16623 16623 E C00f05/OhZygote: child: ActivityThread.main threw\n"
                "12-21 18:29:21.119 16623 16623 E C00f05/OhZygote: java.lang.RuntimeException: boom\n"
                "12-21 18:29:21.119 99999 99999 I C00f04/OtherApp: unrelated\n",
                encoding="utf-8",
            )
            txt, errs, _ = runner.filter_app_hilog(log, "com.android.vending", 16623)
            self.assertIn("OhZygote", txt)
            self.assertNotIn("OtherApp", txt)
            self.assertTrue(errs.get("FATAL_EXCEPTION"))

    def test_pick_distinct_vt_targets_avoids_destructive(self) -> None:
        views = [
            {"cls": "Button", "id": "delete_btn", "x": 100, "y": 400, "w": 200, "h": 80, "clickable": True, "text": "Delete"},
            {"cls": "Button", "id": "search_tab", "x": 100, "y": 2100, "w": 200, "h": 100, "clickable": True, "text": "Search"},
            {"cls": "Button", "id": "home_tab", "x": 450, "y": 2100, "w": 200, "h": 100, "clickable": True, "text": "Home"},
        ]
        picked = runner.pick_distinct_vt_targets(views, 1080, 2400, [])
        labels = [p[2] for p in picked]
        self.assertTrue(any("Search" in l for l in labels))
        self.assertFalse(any("Delete" in l for l in labels))

    def test_pick_distinct_vt_targets_avoids_close_and_policy_wall_matched(self) -> None:
        views = [
            {"cls": "Button", "id": "btn_close", "x": 400, "y": 1400, "w": 200, "h": 80, "clickable": True, "text": "Close"},
            {"cls": "Button", "id": "btn_quit", "x": 100, "y": 1400, "w": 200, "h": 80, "clickable": True, "text": "退出"},
            {"cls": "Button", "id": "btn_explore", "x": 500, "y": 2100, "w": 200, "h": 100, "clickable": True, "text": "Explore"},
        ]
        picked = runner.pick_distinct_vt_targets(views, 1080, 2400, [])
        labels = [p[2] for p in picked]
        self.assertTrue(any("Explore" in l for l in labels))
        self.assertFalse(any("Close" in l or "退出" in l for l in labels))
        self.assertIsNotNone(
            runner.POLICY_BLOCK_RE.search("Check that Google Play is enabled on your device")
        )
        self.assertIsNotNone(
            runner.POLICY_BLOCK_RE.search("Your device is not supported by this mobile application(E1002)")
        )
        poisoned, cat, _ = runner.oracles.detect_poison_viewtree(
            ["Network connection error. Please check your network settings and try again."]
        )
        self.assertTrue(poisoned)
        self.assertEqual(cat, "fatal_load_error")

    def test_content_stddev_ignores_status_bar_on_blank_screen(self) -> None:
        from PIL import Image, ImageDraw
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "blank_with_statusbar.jpg"
            im = Image.new("RGB", (1080, 2400), (255, 255, 255))
            draw = ImageDraw.Draw(im)
            draw.rectangle([40, 20, 200, 60], fill=(0, 0, 0))
            draw.rectangle([850, 20, 1040, 60], fill=(0, 0, 0))
            draw.rectangle([380, 2370, 700, 2385], fill=(80, 80, 80))
            im.save(p, quality=95)
            self.assertLess(runner.content_stddev(p), 1.0)

    def test_age_gate_consent_and_exit_tap_guard(self) -> None:
        import re
        self.assertIsNotNone(re.match(runner.CONSENT_RX, "Yes, I am 18 or older", re.I))
        views = [
            {"cls": "Button", "id": "under18", "x": 100, "y": 1300, "w": 300, "h": 100, "clickable": True, "text": "No,I am under 18"},
            {"cls": "Button", "id": "over18", "x": 600, "y": 1300, "w": 300, "h": 100, "clickable": True, "text": "Yes, I am 18 or older"},
        ]
        picked = runner.pick_distinct_vt_targets(views, 1080, 2400, [])
        labels = [p[2] for p in picked]
        self.assertFalse(any("under 18" in l.lower() for l in labels))
        self.assertTrue(any("18 or older" in l.lower() for l in labels))

    def test_find_oh_permission_allow_button_vertical_location_card(self) -> None:
        import l4_functional_journeys as l4j
        layout = {
            "attributes": {"bounds": "[0,0][1080,2400]"},
            "children": [
                {"attributes": {"type": "Text", "bounds": "[184,641][897,791]", "clickable": "false", "text": "Allow Uber to access your approximate location?"}},
                {"attributes": {"type": "Button", "bounds": "[90,1542][990,1655]", "clickable": "true", "text": "Allow while using the app"}},
                {"attributes": {"type": "Button", "bounds": "[90,1666][990,1779]", "clickable": "true", "text": "Allow this time only"}},
                {"attributes": {"type": "Button", "bounds": "[90,1789][990,1902]", "clickable": "true", "text": "Cancel"}},
            ],
        }
        self.assertEqual(l4j.FunctionalDevice.find_oh_permission_allow_button(layout), (540, 1598))

    def test_transient_install_internal_error_retry_and_hk_policy_walls(self) -> None:
        self.assertIsNotNone(runner.POLICY_BLOCK_RE.search("有新版本可用 請更新到最新版本"))
        poisoned, cat, _ = runner.oracles.detect_poison_viewtree(
            ["Failed to obtain server data. Please check the network or try again later"]
        )
        self.assertTrue(poisoned)
        self.assertEqual(cat, "fatal_load_error")

        class FakeDev:
            def __init__(self) -> None:
                self.bm_calls = 0

            def shell(self, cmd: str, timeout: int = 15) -> str:
                if cmd.startswith("bm dump"):
                    return "not found"
                if cmd.startswith("bm install"):
                    self.bm_calls += 1
                    if self.bm_calls == 1:
                        return "error: failed to install bundle.\ncode:9568257\nerror: install internal error."
                    return "install bundle successfully."
                return ""

        with tempfile.TemporaryDirectory() as td:
            dl = Path(td)
            (dl / "com.example.retry@arm64-v8a.apk").write_bytes(b"PK\x03\x04")
            dev = FakeDev()
            orig_send = runner.send_file_abs
            orig_sleep = runner.time.sleep
            runner.send_file_abs = lambda d, l, r, timeout=180: (True, "ok")
            runner.time.sleep = lambda s: None
            try:
                res = runner.ensure_installed(dev, "com.example.retry", {}, dl)
            finally:
                runner.send_file_abs = orig_send
                runner.time.sleep = orig_sleep
            self.assertTrue(res["ok"])
            self.assertEqual(dev.bm_calls, 2)

    def test_r5h_policy_walls_and_pinterest_ability_picker(self) -> None:
        import hk1000_journey as hk
        # 5 English force-update & LIAPP walls seen in HK Top 201-300
        for msg in (
            "Please update your HSBC HK app to continue.",
            "Please update app to latest version",
            "Version 4.2.1 is out of date",
            "Your version is too old to use this service",
            "The new version has been released. Update now.",
            "LIAPP ALERT: Detected modified environment",
        ):
            self.assertIsNotNone(runner.POLICY_BLOCK_RE.search(msg), f"unmatched policy wall: {msg}")

        # Pinterest-like bm dump: mainElementName == "" and SDK HiddenActivity first
        bm_data = {
            "hapModuleInfos": [{
                "mainElementName": "",
                "abilityInfos": [
                    {"name": "androidx.credentials.playservices.HiddenActivity", "isLauncherAbility": False},
                    {"name": "com.google.android.gms.auth.api.signin.internal.SignInHubActivity", "isLauncherAbility": False},
                    {"name": "com.pinterest.activity.webhook.WebhookActivity", "isLauncherAbility": False},
                    {"name": "com.pinterest.activity.PinterestActivity", "isLauncherAbility": False},
                ],
            }]
        }
        picked = hk.OhDevice._pick_ability_from_bm_dump("com.pinterest", bm_data)
        self.assertEqual(picked, "com.pinterest.activity.PinterestActivity")

        # When isLauncherAbility is True, prefer it directly
        bm_launcher = {
            "hapModuleInfos": [{
                "mainElementName": "",
                "abilityInfos": [
                    {"name": "androidx.credentials.playservices.HiddenActivity", "isLauncherAbility": False},
                    {"name": "com.example.app.EntryActivity", "isLauncherAbility": True},
                ],
            }]
        }
        self.assertEqual(
            hk.OhDevice._pick_ability_from_bm_dump("com.example.app", bm_launcher),
            "com.example.app.EntryActivity",
        )

    def test_r5j_home_keycode_rasp_policy_and_stuck_splash_oracle(self) -> None:
        import hk1000_journey as hk

        # 1. dev.home() uses OHOS KEYCODE_HOME (1), never portrait-only swipe coords
        cmds: list[str] = []
        dev = hk.OhDevice.__new__(hk.OhDevice)
        dev.width = 1080
        dev.height = 2400
        dev.shell = lambda cmd, timeout=10: cmds.append(cmd) or ""
        dev.home()
        self.assertEqual(len(cmds), 1)
        self.assertIn("uinput -K -d 1 -u 1", cmds[0])
        self.assertNotIn("uinput -T", cmds[0])

        # 2. PayPal RASP anti-root + missing OBB + game force-update walls
        for msg in (
            "com.paypal.android.p2pmobile.RootDetectionSecurityException: Security policy violation: s=root",
            "Download failed because the resources could not be found",
            "We have released a major new update! Update needed!",
            "Version outdated. Please update to continue playing.",
            "The new version is now available on Google Play.",
        ):
            self.assertIsNotNone(runner.POLICY_BLOCK_RE.search(msg), f"unmatched r5j policy wall: {msg}")
        self.assertIsNotNone(
            runner.RASP_POLICY_CRASH_RE.search("Caused by: RootDetectionSecurityException: Security policy violation: s=root")
        )
        self.assertIsNone(runner.RASP_POLICY_CRASH_RE.search("java.lang.NullPointerException: boom"))

        # 3. Stuck splash/loader (scroll=0, tap1=0, tap2=0) rejected by has_visual_interaction
        self.assertFalse(runner.has_visual_interaction({
            "diff_scroll": 0.0,
            "tap1": {"rms_diff": 0.0},
            "tap2": {"rms_diff": 0.4},
        }))
        self.assertTrue(runner.has_visual_interaction({
            "diff_scroll": 0.0,
            "tap1": {"rms_diff": 4.2},
            "tap2": {"rms_diff": 0.0},
        }))

    def test_r5k_zygote_gms_d2_preflight_and_update_walls(self) -> None:
        class FakeDev:
            def __init__(self, pidof_out: str, stat_out: str) -> None:
                self.pidof_out = pidof_out
                self.stat_out = stat_out
                self.cmds: list[str] = []

            def shell(self, cmd: str, timeout: int = 10) -> str:
                self.cmds.append(cmd)
                return self.pidof_out if cmd.strip() == "pidof zygote" else self.stat_out

        # Matching bound inode + size + gms_d2=true (including transient fork child PID) -> PASS
        dev_ok = FakeDev("22983 17457\n", "670 133849\n670 133849\nPROP=true\n")
        ok, detail = runner.check_zygote_gms_d2_ready(dev_ok)
        self.assertTrue(ok, detail)
        self.assertIn("17457", detail)
        self.assertIn("/proc/17457/exe", dev_ok.cmds[1])

        # Post-reboot stale zygote (stock 133729B vs bound 133849B) -> FAIL FAST!
        ok_stale, detail_stale = runner.check_zygote_gms_d2_ready(
            FakeDev("585\n", "123 133729\n670 133849\nPROP=true\n")
        )
        self.assertFalse(ok_stale)
        self.assertIn("stale zygote", detail_stale)

        # Missing gms_d2 prop -> FAIL FAST!
        ok_prop, detail_prop = runner.check_zygote_gms_d2_ready(
            FakeDev("8344\n", "670 133849\n670 133849\nPROP=false\n")
        )
        self.assertFalse(ok_prop)
        self.assertIn("gms_d2", detail_prop)

        # Top 401-600 force-update walls matched cleanly
        for msg in (
            "Version update found. Please download the latest version.",
            "NEW VERSION UPDATE: A new update is now available!",
            "New update available! Go to Store.",
            "UPGRADE ALERT: This version is no longer supported.",
            "A new version of the game is available!",
            "Please update the game to continue playing.",
            "Please update to the latest version to continue.",
            "Update the app to continue using our service.",
        ):
            self.assertIsNotNone(runner.POLICY_BLOCK_RE.search(msg), f"unmatched r5k update wall: {msg}")

    def test_r5k_sceneboard_snapshot_recovery(self) -> None:
        class SnapDev:
            def __init__(self, responses: list[str]) -> None:
                self.responses = list(responses)
                self.cmds: list[str] = []

            def shell(self, cmd: str, timeout: int = 10) -> str:
                self.cmds.append(cmd)
                if "snapshot_display" in cmd:
                    return self.responses.pop(0) if self.responses else "SNAP_FAIL\n"
                if cmd.strip() == "pidof com.ohos.sceneboard":
                    return "16764\n"
                return ""

        # 1. Healthy display -> immediate SNAP_OK without touching sceneboard
        d_ok = SnapDev(["SNAP_OK\n"])
        ok, detail = runner.ensure_display_snapshot_ready(d_ok, sleep_fn=lambda _: None)
        self.assertTrue(ok)
        self.assertEqual(detail, "snapshot_ok")
        self.assertEqual(len(d_ok.cmds), 1)

        # 2. Corrupted RSLogicalDisplayNode -> kill sceneboard + unlock -> SNAP_OK
        d_rec = SnapDev(["SNAP_FAIL\n", "SNAP_OK\n"])
        ok_r, detail_r = runner.ensure_display_snapshot_ready(d_rec, sleep_fn=lambda _: None)
        self.assertTrue(ok_r, detail_r)
        self.assertIn("recovered_after_1", detail_r)
        self.assertTrue(any("kill -9 16764" in c for c in d_rec.cmds))
        self.assertTrue(any("uinput -T -m 540 2000 540 500 200" in c for c in d_rec.cmds))

        # 3. Persistent failure -> fails closed after max_recoveries
        d_fail = SnapDev(["SNAP_FAIL\n", "SNAP_FAIL\n", "SNAP_FAIL\n"])
        ok_f, detail_f = runner.ensure_display_snapshot_ready(d_fail, max_recoveries=2, sleep_fn=lambda _: None)
        self.assertFalse(ok_f)
        self.assertIn("after 2", detail_f)

    def test_phase_a_ocr_verdict_gate_and_idle_drift(self) -> None:
        import l4_ocr

        # 1. GLES forced update walls -> BLOCKED_POLICY
        for txt in (
            "UPGRADE ALERT | This version is no longer supported. Unlock the latest features by updating your game",
            "News | New Update Available! | A new version of the game is available!",
            "Please update the game to continue-playing. | UPDATE NOW",
            "Download | Let's go to the store to start the download.",
            "Tip | Version update found. Press the button below to download the latest version.",
            "OB56 | PATCH NOTES | UPDATE",
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=txt,
                ocr_bg_fg=txt,
                inter={"diff_scroll": 12.0, "tap1": {"rms_diff": 8.0}, "tap2": {"rms_diff": 14.0}},
                transitions=3,
                vt_count=0,
            )
            self.assertEqual(v, "BLOCKED_POLICY", f"missed policy wall: {txt} -> {v} ({why})")

        # 2. Active resource downloaders & stuck ad loaders -> DEGRADED
        for txt5, txt6 in (
            ("正在下载資源(759.13KB/11.42MB)", "正在下载資源(1.39MB/11.42MB)"),
            ("正在檢查資源", "正在檢查資源"),
            ("Downloading resources... 9.66% (101.34M/1.02G)", "Downloading resources... 12%"),
            ("FAST | 62%", "FAST | 96%"),
            ("Quick File Share | This action may contain ads, please wait..", "Quick File Share | This action may contain ads, please wait.."),
        ):
            v, _ = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=txt5,
                ocr_bg_fg=txt6,
                inter={"diff_scroll": 6.4, "tap1": {"rms_diff": 6.5}, "tap2": {"rms_diff": 5.8}},
                transitions=4,
                vt_count=1,
            )
            self.assertEqual(v, "DEGRADED", f"missed loader: {txt5}")

        # 3. Splash -> paywall / consent wall with tap2=0 -> DEGRADED
        v_pw, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="START LIKE A PRO | Unlock All Features | PREMIUM | BASIC | START FREE TRIAL",
            ocr_bg_fg="START LIKE A PRO | Unlock All Features | PREMIUM | BASIC | START FREE TRIAL",
            inter={"diff_scroll": 1.1, "tap1": {"rms_diff": 180.0}, "tap2": {"rms_diff": 0.0}},
            transitions=2,
            vt_count=3,
        )
        self.assertEqual(v_pw, "DEGRADED")

        # 4. Ad-only interstitial handoff -> DEGRADED
        v_ad, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Browser | 百度",
            ocr_bg_fg="Beauty Camera | Continue to app | Advertisement | For US audiences only",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 68.6}, "tap2": {"rms_diff": 0.0}},
            transitions=0,
            vt_count=0,
            external_handoff=True,
        )
        self.assertEqual(v_ad, "DEGRADED")

        # 5. Genuine interactive game & genuine login screen MUST NOT be downgraded
        v_ok, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Piano Kids | Instruments | Songs | Play | Sounds",
            ocr_bg_fg="Piano Kids | Instruments | Songs | Play | Sounds",
            inter={"diff_scroll": 19.8, "tap1": {"rms_diff": 22.9}, "tap2": {"rms_diff": 19.0}},
            transitions=4,
            vt_count=0,
        )
        self.assertIsNone(v_ok)

        v_login, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="Hi new friend, welcome to Reddit | Continue with Google | Email",
            ocr_bg_fg="Hi new friend, welcome to Reddit | Continue with Google | Email",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 0.0}},
            transitions=1,
            vt_count=10,
        )
        self.assertIsNone(v_login)

        # 6. Idle-drift baseline rejects self-animating progress bars without stronger response or VT change
        self.assertFalse(runner.has_visual_interaction({
            "idle_drift_rms": 6.0,
            "vt_changed": False,
            "diff_scroll": 6.2,
            "tap1": {"rms_diff": 6.5},
            "tap2": {"rms_diff": 5.8},
        }))
        self.assertTrue(runner.has_visual_interaction({
            "idle_drift_rms": 6.0,
            "vt_changed": False,
            "diff_scroll": 6.2,
            "tap1": {"rms_diff": 42.0},
            "tap2": {"rms_diff": 5.8},
        }))
        self.assertTrue(runner.has_visual_interaction({
            "idle_drift_rms": 6.0,
            "vt_changed": True,
            "diff_scroll": 6.2,
            "tap1": {"rms_diff": 6.5},
            "tap2": {"rms_diff": 5.8},
        }))

        # 7. Long (>64-char) package names truncated by OHOS `ps -ef` still resolve PID cleanly (#513)
        import hk1000_journey as hk
        long_pkg = "com.blood.sugar.tracker.glucometer.Diary.test.diabetes.checker.info.glucose.convert.logger.health.fitness.monitor.history"
        dev_long = hk.OhDevice.__new__(hk.OhDevice)
        dev_long.shell = lambda cmd, timeout=10: f"20010652 28234 17457 0 07:30 ? 00:00:01 {long_pkg[:80]}\n"
        self.assertEqual(dev_long.pid_of(long_pkg), 28234)

    def test_phase_a_v2_unseen_top700_fp_guards(self) -> None:
        import l4_ocr

        # 1. Raw byte-ratio loader + decimal rising % (#609 Dreamscape Island)
        v609, why609 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Dreamscape | Island | Notice | Clear | Cache | Support | 30.0%",
            ocr_bg_fg="Dreamscape | Island | Notice | Clear | Cache | Support | 下载地L原35%(2.8/32.8MB)",
            inter={"diff_scroll": 5.67, "tap1": {"rms_diff": 81.55}, "tap2": {"rms_diff": 3.86}},
            transitions=3,
            vt_count=1,
        )
        self.assertEqual(v609, "DEGRADED", why609)

        # 2. Stipple-distorted UPDATE REOUIRED (#621) & NFL NEEDS AN UPDATE (#688) -> BLOCKED_POLICY
        for txt in (
            "UPDATE REOUIRED | A NEW VERSION OF | CASHMAN CASINO IS AVAILABLE! | To continue playing, please update to the latest versicn",
            "NFL | THE NFL APP | NEEDS AN | UPDATE | Go to update",
            "UPDATE TO PLAY | Please update now to play!",
        ):
            v_pol, why_pol = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post="https://m.example.com/",
                ocr_bg_fg=txt,
                inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 220.4}, "tap2": {"rms_diff": 0.0}},
                transitions=0,
                vt_count=1,
                external_handoff=True,
            )
            self.assertEqual(v_pol, "BLOCKED_POLICY", f"{txt} -> {v_pol} ({why_pol})")
            self.assertIsNotNone(
                runner.POLICY_BLOCK_RE.search("THE NFL APP NEEDS AN UPDATE")
            )

        # 3. Post-splash request/connection failure dialog (#660 Car Play Sync) -> DEGRADED
        v660, why660 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="",
            ocr_bg_fg="WARNING | The app failed to perform a request | Try again | Contact support",
            inter={"diff_scroll": 7.24, "tap1": {"rms_diff": 5.28}, "tap2": {"rms_diff": 5.35}},
            transitions=3,
            vt_count=0,
        )
        self.assertEqual(v660, "DEGRADED", why660)

        # 4. Persistent paywall-only (#635), GO PREMIUM (#689), and consent-only (#645) -> DEGRADED
        v635, why635 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Get Full Access | Built on GPT-4 | Cancel Anytime, Auto Renewable | Subscription Terms",
            ocr_bg_fg="Get Full Access | Built on GPT-4 | Cancel Anytime, Auto Renewable | Subscription Terms",
            inter={"diff_scroll": 51.62, "tap1": {"rms_diff": 51.5}, "tap2": {"rms_diff": 0.0}},
            transitions=2,
            vt_count=6,
        )
        self.assertEqual(v635, "DEGRADED", why635)

        v689, why689 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="GO PREMIUM | Unlock All Features and Remove Ads | GET IT NOW | OPEN LIMITED VERSION",
            ocr_bg_fg="GO PREMIUM | Unlock All Features and Remove Ads | GET IT NOW | OPEN LIMITED VERSION",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 138.37}, "tap2": {"rms_diff": 0.0}},
            transitions=2,
            vt_count=4,
        )
        self.assertEqual(v689, "DEGRADED", why689)

        v645, why645 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Welcome to Wink | You can start using Wink only after agreeing to: | I accept and agree to the Terms of Service and Privacy Policy. | Accept and continue",
            ocr_bg_fg="Welcome to Wink | You can start using Wink only after agreeing to: | I accept and agree to the Terms of Service and Privacy Policy. | Accept and continue",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 6.48}},
            transitions=1,
            vt_count=5,
        )
        self.assertEqual(v645, "DEGRADED", why645)

        # 5. True pass with promo sheet + active tap2 (#622 Moovit) MUST NOT be downgraded
        v622, why622 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="moovit | Where do you want to go? | SALE 66% OFF | Claim now",
            ocr_bg_fg="moovit | Where do you want to go? | SALE 66% OFF | Claim now",
            inter={"diff_scroll": 0.55, "tap1": {"rms_diff": 9.27}, "tap2": {"rms_diff": 9.28}},
            transitions=4,
            vt_count=8,
        )
        self.assertIsNone(v622, why622)

    def test_phase_a_v3_unseen_top800_fp_guards(self) -> None:
        import l4_ocr

        # 1. App sunset / shutdown wall even on LOGIN_GATED (#753 Marvel Unlimited) & Korean update -> BLOCKED_POLICY
        for raw_v, txt in (
            (
                "PASS_L4_LOGIN_GATED",
                "THE MARVEL COMICS APP IS NOW AVAILABLE | Marvel Unlimited will be shut down on 12/07/2026 | SIGN IN",
            ),
            (
                "PASS_L4_INTERACTIVE",
                "새로운 버전의 앱이 있습니다. 업데이트 후 이용해주세요.",
            ),
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict=raw_v,
                ocr_post=txt,
                ocr_bg_fg=txt,
                inter={"diff_scroll": 49.3, "tap1": {"rms_diff": 43.3}, "tap2": {"rms_diff": 0.0}},
                transitions=3,
                vt_count=4,
            )
            self.assertEqual(v, "BLOCKED_POLICY", f"{txt} -> {v} ({why})")
            self.assertIsNotNone(runner.POLICY_BLOCK_RE.search(txt))

        # 2. Cannot open file (#712), Camera error (#744), Vulkan error, GMS map updating (#782) -> DEGRADED
        for raw_v, t5, t6 in (
            ("PASS_L4_INTERACTIVE", ". | Cannot open this file | Got it", ". | Cannot open this file | Got it"),
            ("PASS_L4_INTERACTIVE", "输入网址.. | 百度", "Open Camera Failed! Please grant camera permission"),
            ("PASS_L4_INTERACTIVE", "Unable to Initialize Vulkan Graphics", "Unable to Initialize Vulkan Graphics"),
            ("PASS_L4_LOGIN_GATED", "Find location by phone number | FIND", "Google Play services updating | Find location by phone number"),
            ("PASS_L4_INTERACTIVE", "LIVE | Showing ad... | Live score", "Trimble Earthworks 3D | GPS"),
            ("PASS_L4_INTERACTIVE", "Kid Security | Connection takes longer than usual. | Server detected", "Welcome to Kid Security! | Next"),
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict=raw_v,
                ocr_post=t5,
                ocr_bg_fg=t6,
                inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 55.0}, "tap2": {"rms_diff": 34.0}},
                transitions=2,
                vt_count=3,
            )
            self.assertEqual(v, "DEGRADED", f"{t5} / {t6} -> {v} ({why})")

        # 3. Persistent privacy policy (#723), permission-rationale-only (#733), perm->cookie (#749), feedback dead-end (#736)
        v723, why723 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Privacy policy | How it works | Location | The app needs to access your location",
            ocr_bg_fg="Privacy policy | How it works | Location | The app needs to access your location",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 8.8}, "tap2": {"rms_diff": 0.0}},
            transitions=2,
            vt_count=4,
        )
        self.assertEqual(v723, "DEGRADED", why723)

        v733, why733 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Access your calendar | Google Calendar needs permission to create and display your events. | Allow calendar access",
            ocr_bg_fg="Access your calendar | Google Calendar needs permission to create and display your events. | Allow calendar access",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 126.56}, "tap2": {"rms_diff": 130.13}},
            transitions=2,
            vt_count=4,
        )
        self.assertEqual(v733, "DEGRADED", why733)

        v749, why749 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Ative sua localização e melhore sua experiência! | Precisaremos de permissão para acessar sua localização.",
            ocr_bg_fg="PREMIERE | Nós usamos cookies e outras tecnologias semelhantes | Política de Privacidade | PROSSEGUIR",
            inter={"diff_scroll": 84.03, "tap1": {"rms_diff": 25.54}, "tap2": {"rms_diff": 14.01}},
            transitions=3,
            vt_count=5,
        )
        self.assertEqual(v749, "DEGRADED", why749)

        v736, why736 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Thank you for helping us improve our products.",
            ocr_bg_fg="Thank you for helping us improve our products.",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 138.71}, "tap2": {"rms_diff": 0.0}},
            transitions=1,
            vt_count=1,
        )
        self.assertEqual(v736, "DEGRADED", why736)

        # 4. Real interactive / login apps with footer Privacy Policy or "showing address" MUST NOT be downgraded
        v_safe, why_safe = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Veeka | Showing address book | Login via Facebook | By continuing you agree to Privacy Policy",
            ocr_bg_fg="Veeka | Showing address book | Login via Facebook | By continuing you agree to Privacy Policy",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 69.89}},
            transitions=1,
            vt_count=4,
        )
        self.assertIsNone(v_safe, why_safe)

    def test_phase_a_v4_unseen_top900_fp_guards(self) -> None:
        import l4_ocr

        # 1. PerimeterX / anti-bot human verification even on LOGIN_GATED (#814 Quizlet) -> BLOCKED_POLICY
        v814, why814 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="The best way to study | Sign up for free | Continue with Google",
            ocr_bg_fg="Before we continue... | Press & Hold to confirm you are a human (and not a bot). | Press & Hold",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 0.0}},
            transitions=0,
            vt_count=6,
        )
        self.assertEqual(v814, "BLOCKED_POLICY", why814)
        self.assertIsNotNone(runner.POLICY_BLOCK_RE.search("Press & Hold to confirm you are a human"))

        # 2. Offline error modal (#827 mySugr) -> DEGRADED
        v827, why827 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="mySugr | Oops, you're offline | Please go online and try again. | Cancel | Try again",
            ocr_bg_fg="mySugr | Oops, you're offline | Please go online and try again. | Cancel | Try again",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 1.5}, "tap2": {"rms_diff": 0.0}},
            transitions=1,
            vt_count=3,
        )
        self.assertEqual(v827, "DEGRADED", why827)

        # 3. Persistent CCPA / legal ToS / GDPR / IAB TCF v2 consent walls (#806, #816, #842, #844, #853) -> DEGRADED
        for txt in (
            "My data preferences | Allow the sale or sharing of my data | Don't sell or share my data | Save and close",
            "Terms of Service Privacy Policy | TERMS OF SERVICE | PLEASE READ THESE TERMS CAREFULLY BECAUSE THEY ARE A LEGAL AGREEMENT BETWEEN YOU AND RIVER GAME",
            "Please accept our Terms of use and Privacy policy to play | By pressing Accept you confirm that you have read and agreed",
            "weather24 | Free with ads | Storage and processing of data for personalized advertising | Privacy Center | We and our partners need your consent",
            "This app will process personal and device data which may be shared with 35 third-party vendors | Store and/or access information on a device | Create profiles for personalised advertising | ACCEPT ALL",
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=txt,
                ocr_bg_fg=txt,
                inter={"diff_scroll": 12.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 15.0}},
                transitions=3,
                vt_count=2,
            )
            self.assertEqual(v, "DEGRADED", f"{txt[:40]} -> {v} ({why})")

        # 4. Scareware / countdown ad (#826), DoorDash external ad (#851), OHOS browser escape (#819, #857) -> DEGRADED
        for t5, t6, inter, vt in (
            (
                "Phone Cleanup: AI Cleaner",
                "Your Android device is severely compromised by 92 viruses. | 30 seconds to clean up. | OK",
                {"diff_scroll": 20.4, "tap1": {"rms_diff": 7.7}, "tap2": {"rms_diff": 22.4}},
                1,
            ),
            (
                "输入网址... | OHOS | OH移植 | 百度 | 必应",
                "WHEN WERE YOU BORN? | 2008 | START | BY TAPPING START YOU AGREE THE TERMS OF SERVICE",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 120.3}},
                1,
            ),
            (
                "输入网址... | OHOS | OH移植 | 百度 | 必应",
                "Your time. Your goals. | Sign up to become a Dasher",
                {"diff_scroll": 144.4, "tap1": {"rms_diff": 112.7}, "tap2": {"rms_diff": 0.0}},
                2,
            ),
            (
                "输入网址... | OHOS | OH移植 | 百度 | 必应",
                "CARROM | Login with Facebook | Play as Guest | By playing our game, you confirm you accept our privacy policy and terms and conditions.",
                {"diff_scroll": 0.14, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 149.4}},
                0,
            ),
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=t5,
                ocr_bg_fg=t6,
                inter=inter,
                transitions=2,
                vt_count=vt,
                external_handoff=True,
            )
            self.assertEqual(v, "DEGRADED", f"{t6[:40]} -> {v} ({why})")

        # 5. Persistent animated paywall carousel (#847), stuck LOADING splash (#870), static single-label splash (#804) -> DEGRADED
        v847, why847 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="GEOTRACK360 | Privacy Policy and Terms and Conditions | Auto-renewal. Cancel anytime.",
            ocr_bg_fg="Type a number | Privacy Policy and Terms and Conditions | Auto-renewal. Cancel anytime.",
            inter={"diff_scroll": 49.8, "tap1": {"rms_diff": 67.0}, "tap2": {"rms_diff": 68.1}},
            transitions=4,
            vt_count=15,
        )
        self.assertEqual(v847, "DEGRADED", why847)

        v870, why870 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="LOADING..",
            ocr_bg_fg="LOADING",
            inter={"diff_scroll": 11.3, "tap1": {"rms_diff": 9.3}, "tap2": {"rms_diff": 10.2}},
            transitions=4,
            vt_count=1,
        )
        self.assertEqual(v870, "DEGRADED", why870)

        v804, why804 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="G GlobalComix",
            ocr_bg_fg="G GlobalComix",
            inter={"diff_scroll": 24.2, "tap1": {"rms_diff": 24.2}, "tap2": {"rms_diff": 11.3}},
            transitions=4,
            vt_count=0,
        )
        self.assertEqual(v804, "DEGRADED", why804)

        # 6. Genuine interactive app with browser OAuth handoff even at vt=0 (#756 Veeka) MUST NOT be downgraded
        v_veeka, why_veeka = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="输入网址.. | OHOS | OH移植 | 百度 | 必应",
            ocr_bg_fg="Veeka | User cancelled | Login via Facebook | Login via Google | By continuing you agree to the User Services Agreement",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 69.89}},
            transitions=1,
            vt_count=0,
            external_handoff=True,
        )
        self.assertIsNone(v_veeka, why_veeka)

    def test_phase_a_v5_top901_1000_precision_oracles(self) -> None:
        import l4_ocr

        # 1. CJK fraction asset downloader (#935 貓咪大戰爭) & 'This process may contain ads' (#945) -> DEGRADED
        v935, why935 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="下載中1/36 | 2026年，跨年這一天",
            ocr_bg_fg="下載中3/36 | 2026年，跨年這一天",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 55.6}, "tap2": {"rms_diff": 16.2}},
            transitions=3,
            vt_count=0,
        )
        self.assertEqual(v935, "DEGRADED", why935)

        v945, why945 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="PDF Reader & PDF Viewer | This process may contain ads",
            ocr_bg_fg="Advertisement | The AI App that knows you beyond the chat",
            inter={"diff_scroll": 12.9, "tap1": {"rms_diff": 16.1}, "tap2": {"rms_diff": 13.2}},
            transitions=3,
            vt_count=2,
        )
        self.assertEqual(v945, "DEGRADED", why945)

        # 2. Network connection failure (#972) & age-restriction dead-end (#944) -> DEGRADED
        for txt in (
            "Network connection failure | Retry | TiKie",
            "Unable to play | Unfortunately, this game is unavailable due to age restrictions. | BACK",
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=txt,
                ocr_bg_fg=txt,
                inter={"diff_scroll": 4.3, "tap1": {"rms_diff": 6.0}, "tap2": {"rms_diff": 29.8}},
                transitions=4,
                vt_count=0,
            )
            self.assertEqual(v, "DEGRADED", f"{txt[:40]} -> {v} ({why})")

        # 3. Pure legal ToS WebView (#912, #957) & Cookie-Banner-only (#921) caught even on PASS_L4_LOGIN_GATED
        for txt in (
            "Hiya' s Terms Of Service | Last Modified: March 07, 2023 | Section 1. Introduction; Your Agreement to these Terms of Service | PLEASE READ THESE TERMS OF USE CAREFULLY. THIS IS A BINDING CONTRACT.",
            "We use cookies to offer you better user experience, personalize content, provide social media features and analyze traffic.",
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_LOGIN_GATED",
                ocr_post=txt,
                ocr_bg_fg=txt,
                inter={"diff_scroll": 30.1, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 0.0}},
                transitions=1,
                vt_count=12,
            )
            self.assertEqual(v, "DEGRADED", f"{txt[:40]} -> {v} ({why})")

        # 4. EULA (#916), privacy-policy update modal (#952), class-action arbitration ToS (#979, #981), ToS->Privacy WebView (#1000)
        for t5, t6, inter in (
            (
                "Terms of Agreement | BILIBILI GAME END-USER LICENSE AGREEMENT (Required)",
                "Terms of Agreement | BILIBILI GAME END-USER LICENSE AGREEMENT (Required)",
                {"diff_scroll": 248.4, "tap1": {"rms_diff": 46.7}, "tap2": {"rms_diff": 109.1}},
            ),
            (
                "WELCOME | Dear users, we have updated the privacy policy. Click on the privacy policy below to view. If you continue, please agree to accept all changes.",
                "WELCOME | Dear users, we have updated the privacy policy. Click on the privacy policy below to view. If you continue, please agree to accept all changes.",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 110.6}, "tap2": {"rms_diff": 13.5}},
            ),
            (
                "Terms of Service and Privacy Policy | The Terms of Service include a Class Action Waiver and Arbitration Clause | Accept",
                "Terms of Service and Privacy Policy | The Terms of Service include a Class Action Waiver and Arbitration Clause | Accept",
                {"diff_scroll": 69.3, "tap1": {"rms_diff": 42.5}, "tap2": {"rms_diff": 8.2}},
            ),
            (
                "Terms and Privacy Notice | By tapping 'Accept', You agree to our Terms of service, which establish a contract and include a class action waiver and arbitration clause | ACCEPT",
                "Terms and Privacy Notice | By tapping 'Accept', You agree to our Terms of service, which establish a contract and include a class action waiver and arbitration clause | ACCEPT",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 126.5}, "tap2": {"rms_diff": 0.0}},
            ),
            (
                "Terms and conditions | Welcome to Xiaomi Earbuds! | Read and agree to the Xiaomi Earbuds User Agreement and Xiaomi Earbuds Privacy Policy before using our services.",
                "Xiaomi Earbuds | 繁體中文(香港) | 小米耳機應用程式私隱政策",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 1.66}},
            ),
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict="PASS_L4_INTERACTIVE",
                ocr_post=t5,
                ocr_bg_fg=t6,
                inter=inter,
                transitions=2,
                vt_count=2,
            )
            self.assertEqual(v, "DEGRADED", f"{t5[:40]} -> {v} ({why})")

        # 5. OHOS browser escape on Japanese ToS (#987) and scrolled browser home (#993) -> DEGRADED
        v987, why987 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="输入网址.. | OHOS | OH移植 | 百度 | 必应",
            ocr_bg_fg="NAVITIME | ようこそ! | 利用規約とプライバシーポリシーに | 同意の上お進みください | 同意してはじめる",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 80.0, "fg": "ohos.samples.browser1"}, "tap2": {"rms_diff": 0.0}},
            transitions=1,
            vt_count=0,
        )
        self.assertEqual(v987, "DEGRADED", why987)

        v993, why993 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="浏览器 | 输入网址.. | OHOS | 必应 | 大众点评 | 拼多多",
            ocr_bg_fg="myVIP | SLOTS | Facebook Connect | Guest Login | SIGN IN",
            inter={"diff_scroll": 17.0, "tap1": {"rms_diff": 111.8, "fg": "ohos.samples.browser1"}, "tap2": {"rms_diff": 0.0}},
            transitions=2,
            vt_count=0,
        )
        self.assertEqual(v993, "DEGRADED", why993)

        # 6. Genuine PASS_L4_LOGIN_GATED apps (#954 DARTSLIVE, #988 Dating.com, #970 Azar) & interactive (#960) MUST NOT be killed
        for raw_v, t5, t6, inter in (
            (
                "PASS_L4_LOGIN_GATED",
                "输入网址.. | OHOS | 百度 | 必应",
                "Enjoy darts more with the DARTSLIVE app | Create Account (FREE) | Login",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 118.9, "fg": "ohos.samples.browser1"}, "tap2": {"rms_diff": 0.0}},
            ),
            (
                "PASS_L4_LOGIN_GATED",
                "Terms",
                "Terms | Dating.com: Terms of Use Agreement | YOUR CANCELLATION RIGHTS",
                {"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 207.6}},
            ),
            (
                "PASS_L4_INTERACTIVE",
                "WORDS with friends | By tapping one of the buttons, you AGREE to our Terms of Service | Sign in with Email | Play as Guest",
                "WORDS with friends | By tapping one of the buttons, you AGREE to our Terms of Service | Sign in with Email | Play as Guest",
                {"diff_scroll": 3.9, "tap1": {"rms_diff": 98.8}, "tap2": {"rms_diff": 9.7}},
            ),
        ):
            v, why = l4_ocr.evaluate_ocr_verdict_gate(
                raw_verdict=raw_v,
                ocr_post=t5,
                ocr_bg_fg=t6,
                inter=inter,
                transitions=2,
                vt_count=0,
            )
            self.assertIsNone(v, f"False kill on TP ({t6[:40]}): {v} ({why})")


if __name__ == "__main__":
    unittest.main()
