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


if __name__ == "__main__":
    unittest.main()
