#!/usr/bin/env python3
"""Unit tests for Round r5z deep E2E expansion (56 -> 62), live system-back, and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5zJourneys(unittest.TestCase):
    def test_r5z_journeys_registered_and_mapped(self):
        expected = {
            "inshot_editor_e2e": "com.camerasideas.instashot",
            "lemonde_news_e2e": "com.lemonde.androidapp",
            "wps_office_e2e": "cn.wps.moffice_eng",
            "kahoot_quiz_e2e": "no.mobitroll.kahoot.android",
            "lotsa_slots_3d_game_e2e": "com.diamondlife.slots.vegas.free",
            "gu_hk_fashion_e2e": "com.gu_japan.osharemaker.hk",
            "amap_navigation_gl_e2e": "com.autonavi.minimap",
            "wetteronline_weather_e2e": "de.wetteronline.wetterapp",
            "todolist_reminders_e2e": "todolist.scheduleplanner.dailyplanner.todo.reminders",
            "toomics_comics_e2e": "com.toomics.global.google",
            "daily_planner_todo_e2e": "com.daily.plan.list.todo",
            "transparent_weather_e2e": "com.droid27.transparentclockweather",
            "real_drum_audio_e2e": "br.com.rodrigokolb.realdrum",
            "mlb_sports_e2e": "com.bamnetworks.mobile.android.gameday.atbat",
            "word_cookies_game_e2e": "com.bitmango.go.wordcookies",
            "fast_translator_e2e": "com.fapp.translate.language.translator.fasttranslation",
            "calendar_planner_e2e": "calendar.agenda.calendarplanner.agendaplanner",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        self.assertIn("r5z_wave1", fj.PRESETS)
        self.assertEqual(len(fj.PRESETS["r5z_wave1"]), 6)
        for j in fj.PRESETS["r5z_wave1"]:
            self.assertIn(j, fj.JOURNEYS)

    def test_r5z_anti_false_pass_guards_and_system_back(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Guard 1: bg_fg_check retries transient splash/wallpaper and refuses ANY visual anomaly (e.g., FLAG_SECURE black screen)
        m_bg = re.search(r"def bg_fg_check\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_bg)
        self.assertIn('"blurred_wallpaper"', m_bg.group(0))
        self.assertIn('"dead_white_void"', m_bg.group(0))
        self.assertIn('not bg_anom.get("anomalous")', m_bg.group(0))
        # Guard 2: Le Monde exercises live OH 7.0 system Back (uinput -K -d 2 -u 2) and refuses GDPR cookie wall
        m_lm = re.search(r"def journey_lemonde_news\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_lm)
        self.assertIn("uinput -K -d 2 -u 2", m_lm.group(0))
        self.assertIn("still_cookie_wall", m_lm.group(0))
        # Guard 3: Amap refuses empty location-gated "暂无信息" screen
        m_am = re.search(r"def journey_amap_navigation_gl\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_am)
        self.assertIn("暂无信息", m_am.group(0))
        self.assertIn("这里好像什么都没有发生过", m_am.group(0))
        # Guard 4: WPS Office refuses "Tips for Terms of Service" and "Sign In and Sync Files" walls
        m_wps = re.search(r"def journey_wps_office\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_wps)
        self.assertIn("still_tos_or_signin", m_wps.group(0))
        # Guard 5: Kahoot refuses age gate AND "Into the glacier" seasonal promo modal
        m_kh = re.search(r"def journey_kahoot_quiz\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_kh)
        self.assertIn("still_age_gate", m_kh.group(0))
        self.assertIn("into the glacier", m_kh.group(0))
        # Guard 6: Lotsa Slots refuses guest-login / benefits-connect modals
        m_ls = re.search(r"def journey_lotsa_slots_3d_game\(.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_ls)
        self.assertIn("still_guest_gate", m_ls.group(0))
        self.assertIn("benefits are here", m_ls.group(0))


if __name__ == "__main__":
    unittest.main()
