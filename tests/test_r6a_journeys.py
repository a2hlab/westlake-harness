"""Unit tests for Round r6a:
- run_l1_l4_suite.keep_screen_awake() & single outer power-shell timeout -r restore
- l4_functional_journeys.launch_clean() lockscreen wake/unlock guard
- r6a_wave1 preset (8 held-out visually audited apps: 62 -> 70)
- _run_hk_browse_open_scroll_journey verify_system_back + Play Store ad-click refusal
"""
import inspect
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "harness", ROOT / "device"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import l4_functional_journeys as l4  # noqa: E402
import run_l1_l4_suite as suite  # noqa: E402


class TestR6aLockscreenAndPreset(unittest.TestCase):
    def test_r6a_wave1_preset_registered(self):
        expected = [
            "traffic_rider_3d_game_e2e",
            "amap_navigation_gl_e2e",
            "wsj_news_reader_e2e",
            "color_by_number_e2e",
            "hkbus_eta_open_e2e",
            "shazam_music_e2e",
            "flightradar24_e2e",
            "goodnovel_reader_e2e",
        ]
        self.assertEqual(l4.PRESETS.get("r6a_wave1"), expected)
        for name in expected:
            self.assertIn(name, l4.JOURNEYS)
            self.assertIn(name, l4.JOURNEY_PACKAGES)
            self.assertTrue(l4.JOURNEY_PACKAGES[name])

    def test_run_l2_does_not_reset_screen_timeout_prematurely(self):
        src_l2 = inspect.getsource(suite.run_l2)
        self.assertNotIn("power-shell timeout -r", src_l2)
        src_main = inspect.getsource(suite.main)
        self.assertIn("power-shell timeout -r", src_main)
        self.assertIn("keep_screen_awake", src_main)

    def test_keep_screen_awake_unlocks_scb_screen_lock(self):
        calls = []

        def fake_shell(hdc, serial, cmd, timeout=20):
            calls.append(cmd)
            if "hidumper" in cmd:
                return "WindowName: SCBScreenLock\n"
            return ""

        with mock.patch.object(suite, "hdc_shell", side_effect=fake_shell), mock.patch.object(
            suite.time, "sleep", return_value=None
        ):
            suite.keep_screen_awake("hdc.exe", "FAKE_SERIAL")

        joined = " || ".join(calls)
        self.assertIn("power-shell wakeup", joined)
        self.assertIn("power-shell timeout -o 86400000", joined)
        self.assertIn("uinput -T -m 540 2000 540 500 200", joined)

    def test_keep_screen_awake_skips_swipe_when_already_unlocked(self):
        calls = []

        def fake_shell(hdc, serial, cmd, timeout=20):
            calls.append(cmd)
            if "hidumper" in cmd:
                return "WindowName: org.wikipedia\n"
            return ""

        with mock.patch.object(suite, "hdc_shell", side_effect=fake_shell), mock.patch.object(
            suite.time, "sleep", return_value=None
        ):
            suite.keep_screen_awake("hdc.exe", "FAKE_SERIAL")

        joined = " || ".join(calls)
        self.assertIn("power-shell wakeup", joined)
        self.assertNotIn("uinput -T -m", joined)

    def test_launch_clean_keeps_screen_awake_and_checks_lockscreen(self):
        src = inspect.getsource(l4.launch_clean)
        self.assertIn("power-shell timeout -o 1800000", src)
        self.assertIn("SCBScreenLock", src)

    def test_browse_helper_supports_verify_system_back_and_blocks_play_store_ad(self):
        sig = inspect.signature(l4._run_hk_browse_open_scroll_journey)
        self.assertIn("verify_system_back", sig.parameters)
        src = inspect.getsource(l4._run_hk_browse_open_scroll_journey)
        self.assertIn("uinput -K -d 2 -u 2", src)
        self.assertIn("sign in to find the latest android apps", src)
        self.assertIn("editors' choice.*install", src)

    def test_espn_journey_guards_favorite_leagues_onboarding(self):
        src = inspect.getsource(l4.journey_espn_sports)
        self.assertIn("tap your favorite", src)
        self.assertIn("sign up later", src)

    def test_bg_fg_check_reissues_aa_start_on_blurred_wallpaper(self):
        src = inspect.getsource(l4.bg_fg_check)
        self.assertIn('bg_anom.get("kind") == "blurred_wallpaper"', src)
        self.assertIn("aa start -b", src)

    def test_bms_run_suite_settles_after_uninstall(self):
        rs = (ROOT / "probes" / "run_suite.py").read_text(encoding="utf-8")
        self.assertIn("PACKAGE_REMOVED", rs)
        self.assertIn("PACKAGE_ADDED", rs)
        self.assertIn("time.sleep(2.5)", rs)

    def test_todo_local_db_cleans_sqlite_state_before_crud(self):
        src = inspect.getsource(l4.journey_todo_local_db)
        self.assertIn("bm clean -n {pkg} -d", src)

    def test_run_l2_returns_to_desktop_before_wms_probe(self):
        src = inspect.getsource(suite.run_l2)
        self.assertIn("uinput -K -d 1 -u 1", src)
        self.assertEqual(suite.L2_PRESETS["wire_core"][0], "wms-contracts")

    def test_filter_suite_for_mode_preserves_only_order(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("probes_run_suite", ROOT / "probes" / "run_suite.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fake_suite = [{"name": "a"}, {"name": "b"}, {"name": "c"}]
        got = [p["name"] for p in mod.filter_suite_for_mode(fake_suite, "bms", ["c", "a", "c"])]
        self.assertEqual(got, ["c", "a"])


if __name__ == "__main__":
    unittest.main()
