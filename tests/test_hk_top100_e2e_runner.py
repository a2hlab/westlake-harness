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


if __name__ == "__main__":
    unittest.main()
