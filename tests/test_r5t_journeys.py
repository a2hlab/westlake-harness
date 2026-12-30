#!/usr/bin/env python3
"""Unit tests for Round r5t HK1000 deep E2E journey expansion and bilingual/cold-start hardening."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5tJourneys(unittest.TestCase):
    def test_new_hk1000_journeys_registered_and_mapped(self):
        expected = {
            "tvb_inews_hk_e2e": "com.tvb.iNews",
            "imdb_movies_e2e": "com.imdb.mobile",
            "uniqlo_hk_retail_e2e": "com.uniqlo.hk.catalogue",
            "webtoon_comics_e2e": "com.naver.linewebtoon",
            "ebay_shopping_e2e": "com.ebay.mobile",
            "guardian_news_e2e": "com.guardian",
            "windy_weather_gl_e2e": "com.windyty.android",
            "wetteronline_weather_e2e": "de.wetteronline.wetterapp",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
            self.assertIn(name, fj.PRESETS["r5t_expansion"])

    def test_r5t_anti_false_pass_guards(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Calculator must require visible OCR '65' in addition to ViewTree (prevents tooltip occlusion false pass)
        self.assertIn("exact_65 = vt_65 and ocr_65", src)
        # DeskClock stopwatch must require real pixel tick diff >= 1.5 (never pass on tick_rms=0.0)
        self.assertIn("ok_tick = started and (tick_diff or 0.0) >= 1.5", src)
        # Global login_wall guard must catch registration walls like Guardian's "You now need to sign in"
        self.assertIn("you now need to sign in|create an account to continue|sign in.*register for free", src)

    def test_zoom_workplace_bilingual_en_zh_support(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        m = re.search(r"def journey_zoom_workplace_deep.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        m_join = re.search(r'find_vt\(views1, text_rx=r"([^"]+)"\)', body)
        self.assertIsNotNone(m_join)
        rx_join = re.compile(m_join.group(1), re.I)
        self.assertTrue(rx_join.search("Join a Meeting"))
        self.assertTrue(rx_join.search("加入会议"))
        self.assertTrue(rx_join.search("加入會議"))

        m_id = re.search(r'find_vt\(views2, text_rx=r"([^"]+)"\)', body)
        self.assertIsNotNone(m_id)
        rx_id = re.compile(m_id.group(1), re.I)
        self.assertTrue(rx_id.search("Meeting ID"))
        self.assertTrue(rx_id.search("会议号"))
        self.assertIn('"加入会议"', body)
        self.assertIn('dev.input_hw_keys("1234567890"', body)

    def test_facebook_coldstart_poll_and_profile_navigation(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        m = re.search(r"def journey_facebook_meta.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        self.assertIn("i already have a profile", body)
        self.assertIn("for _ in range(8):", body)
        self.assertIn("oracles.detect_visual_anomaly(shot2)", body)

    def test_mtr_dismiss_regex_anchored_with_explore_yourself_now(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        m = re.search(r"def journey_mtr_hk_transit.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        m_rx = re.search(r'extra_dismiss_rx=r"([^"]+)"', body)
        self.assertIsNotNone(m_rx)
        rx = re.compile(m_rx.group(1), re.I)
        self.assertTrue(rx.search("Explore yourself now"))
        self.assertIsNone(rx.search("You can explore yourself now on MTR Mobile"))
        self.assertIn("max_onboard_steps=8", body)

    def test_run_l1_l4_suite_l4_only_does_not_force_default_preset(self):
        import argparse
        from unittest import mock
        import tempfile
        import run_l1_l4_suite as rsuite

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            args = argparse.Namespace(
                hdc="hdc", serial="e0c007f1", label="t",
                l4_preset=None, l4_only="mtr_hk_transit_e2e,youtube_e2e",
            )
            seen_cmd = []
            def fake_run(cmd, summary_path, tag):
                seen_cmd.extend(cmd)
                return 0, {"counts": {"PASS_FUNCTIONAL": 2}, "journeys": []}
            with mock.patch.object(rsuite, "run_with_summary", side_effect=fake_run):
                res = rsuite.run_l4(args, out_dir)
            self.assertNotIn("--preset", seen_cmd)
            self.assertIn("--only", seen_cmd)
            self.assertEqual(res["preset"], "")

            seen_cmd2 = []
            args2 = argparse.Namespace(
                hdc="hdc", serial="e0c007f1", label="t",
                l4_preset=None, l4_only="",
            )
            with mock.patch.object(rsuite, "run_with_summary", side_effect=lambda c, s, t: (seen_cmd2.extend(c) or (0, {"counts": {}, "journeys": []}))):
                res2 = rsuite.run_l4(args2, out_dir)
            self.assertIn("--preset", seen_cmd2)
            self.assertEqual(res2["preset"], "hk_expanded16")


if __name__ == "__main__":
    unittest.main()
