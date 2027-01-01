"""Unit tests for Round r6b:
- r6b_wave1 (9 strictly held-out visually audited apps) & r6b_cake_l4_12 (12-app expanded L4 Cake preset)
- bg_fg_check() live 'main name [...]' trampoline capture & single dark-redraw retry
- _run_hk_browse_open_scroll_journey() detail_diff >= 8.0 guard on verify_system_back
- Anti-false-pass guards added during r6b visual audits (Guardian Beta, NYT Games upsell,
  Weather Channel empty locations / My Places, Digital Compass Choose Language, Wordscapes Support,
  interactive puzzle game update/ToS/save/privacy modals)
- ZipoApps PremiumHelper 5.x StartLikeProActivity 'Close button' + live 8x9=72 check
"""
import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "harness", ROOT / "device"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import l4_functional_journeys as l4  # noqa: E402


class TestR6bPresetsAndHardening(unittest.TestCase):
    def test_r6b_wave1_preset_registered_and_unique(self):
        expected = [
            "webcomics_reader_e2e",
            "espn_sports_e2e",
            "mangatoon_comics_e2e",
            "nyt_games_crossword_e2e",
            "weatherbug_live_e2e",
            "kids_piano_music_e2e",
            "wordtrip_puzzle_e2e",
            "apps_r_compass_e2e",
            "wordsearch_puzzle_e2e",
        ]
        self.assertEqual(l4.PRESETS.get("r6b_wave1"), expected)
        self.assertEqual(len(set(expected)), len(expected))
        for name in expected:
            self.assertIn(name, l4.JOURNEYS)
            self.assertIn(name, l4.JOURNEY_PACKAGES)
            self.assertTrue(l4.JOURNEY_PACKAGES[name])

    def test_r6b_cake_l4_12_preset_has_12_unique_journeys(self):
        cake12 = l4.PRESETS.get("r6b_cake_l4_12")
        self.assertIsNotNone(cake12)
        self.assertEqual(len(cake12), 12)
        self.assertEqual(len(set(cake12)), 12)
        for name in cake12:
            self.assertIn(name, l4.JOURNEYS)
            self.assertIn(name, l4.JOURNEY_PACKAGES)

    def test_bg_fg_check_captures_live_main_name_and_retries_dark_redraw(self):
        src = inspect.getsource(l4.bg_fg_check)
        self.assertIn("main name [", src)
        self.assertIn("blank_low_stddev", src)
        self.assertIn("dead_black_void", src)

    def test_browse_helper_guards_system_back_on_real_detail_transition(self):
        src = inspect.getsource(l4._run_hk_browse_open_scroll_journey)
        self.assertIn("if verify_system_back and detail_diff >= 8.0:", src)
        self.assertIn("please update to the latest version of the beta", src)
        self.assertIn("allow access your location in the background", src)
        self.assertIn("you can do more than play in the app", src)

    def test_interactive_puzzle_game_blocks_false_pass_modals_and_support(self):
        src = inspect.getsource(l4._run_interactive_puzzle_game)
        for token in (
            "update is available",
            "pick up where you left off",
            "use this save",
            "yes,?\\s*i\\s*accept",
            "peoplefun support",
            "game overview",
            "are you sure you want to keep",
        ):
            self.assertIn(token, src)

    def test_digital_compass_refuses_choose_language_false_pass(self):
        import ui_state_driver as drv  # noqa: E402
        src = inspect.getsource(l4.journey_digital_compass)
        self.assertIn("ui_state_driver.run_device_ui_driver", src)
        self.assertIn("ui_state_driver.classify_ui_state", src)
        self.assertEqual(drv.classify_ui_state([], "Choose language Default English").state, drv.STATE_LANGUAGE_PICKER)

    def test_weather_channel_refuses_empty_location_and_my_places(self):
        import ui_state_driver as drv  # noqa: E402
        src = inspect.getsource(l4.journey_weather_channel)
        self.assertIn("ui_state_driver.run_device_ui_driver", src)
        self.assertEqual(drv.classify_ui_state([], "You have no locations set").state, drv.STATE_SEARCH_EMPTY_STATE)
        self.assertEqual(drv.classify_ui_state([], "Search address, city, or zip").state, drv.STATE_SEARCH_EMPTY_STATE)

    def test_zipoapps_journeys_use_viewtree_close_button_and_live_72(self):
        import ui_state_driver as drv  # noqa: E402
        calc_src = inspect.getsource(l4.journey_apps_r_calculator)
        comp_src = inspect.getsource(l4.journey_apps_r_compass)
        self.assertIn("ui_state_driver.run_device_ui_driver", calc_src)
        self.assertIn("^close button$", comp_src)
        self.assertIn("len(tapped) >= 3", calc_src)
        obs = drv.classify_ui_state([{"text": "Close button", "x": 40, "y": 60, "w": 80, "h": 80}], "START LIKE A PRO")
        act = drv.choose_dismiss_action(obs, [{"text": "Close button", "x": 40, "y": 60, "w": 80, "h": 80}], [])
        self.assertEqual(act.kind, "tap")
        self.assertIn("Close button", act.label)

    def test_run_l1_l4_suite_supports_l4_auto_install_after_l2(self):
        import run_l1_l4_suite as suite  # noqa: E402
        src_l4 = inspect.getsource(suite.run_l4)
        src_main = inspect.getsource(suite.main)
        self.assertIn("--auto-install", src_l4)
        self.assertIn("--cleanup-installed", src_l4)
        self.assertIn("--l4-auto-install", src_main)
        self.assertIn("--l4-cleanup-installed", src_main)


if __name__ == "__main__":
    unittest.main()
