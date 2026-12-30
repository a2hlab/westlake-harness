#!/usr/bin/env python3
"""Unit tests for Round r5u HK1000 deep E2E journey expansion and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5uJourneys(unittest.TestCase):
    def test_r5u_journeys_registered_and_mapped(self):
        expected = {
            "opera_browser_web_e2e": "com.opera.browser",
            "ankidroid_flashcards_e2e": "com.ichi2.anki",
            "pocketcasts_podcast_e2e": "au.com.shiftyjelly.pocketcasts",
            "store759_hk_retail_e2e": "com.ceccoils.online759",
            "parknshop_hk_supermarket_e2e": "com.parknshop.parknshopapp",
            "sushiro_hk_dining_e2e": "hk.co.akindo_sushiro.sushiroapp",
            "scameter_hk_security_e2e": "scameter.hk.cyberdefender",
            "speedtest_network_e2e": "org.zwanoo.android.speedtest",
            "sketchbook_gpu_draw_e2e": "com.adsk.sketchbook",
            "libretube_video_e2e": "com.github.libretube",
            "google_news_e2e": "com.google.android.apps.magazines",
            "files_by_google_e2e": "com.google.android.apps.nbu.files",
            "chrome_browser_web_e2e": "com.android.chrome",
            "smartnews_hk_e2e": "jp.gocro.smartnews.android",
            "weathernews_live_e2e": "wni.WeathernewsTouch.jp",
            "wetter_com_weather_e2e": "com.wetter.androidclient",
            "home_workout_fitness_e2e": "homeworkout.fitness.app",
            "fillwords_puzzle_game_e2e": "com.openmygame.games.android.fillwordsoffline",
            "carousell_hk_marketplace_e2e": "com.thecarousell.Carousell",
            "ibispaint_gpu_draw_e2e": "jp.ne.ibis.ibispaintx.app",
            "adobe_acrobat_pdf_e2e": "com.adobe.reader",
            "ventusky_weather_gl_e2e": "cz.ackee.ventusky",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        for preset in ("r5u_expansion", "r5u_wave2", "r5u_wave3"):
            self.assertIn(preset, fj.PRESETS)
            for j in fj.PRESETS[preset]:
                self.assertIn(j, fj.JOURNEYS)

    def test_r5u_welcome_carousel_and_cloudflare_guards_present(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Guard 1: Welcome carousel ("Get Started" + "Log in" / "Sign in") caught during Pocket Casts visual audit
        self.assertIn('"get started" in after_low', src)
        self.assertIn('for k in ("log in", "sign in", "create account", "sign up")', src)
        # Guard 2: Cloudflare / anti-bot security verification caught during Google News -> AP News visual audit
        self.assertIn("performing security verification|verifying you are not a bot|", src)
        self.assertIn('verdict = "BLOCKED_CAPTCHA"', src)

    def test_r5u_targeted_onboarding_regexes(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Chrome: "Stay signed out"
        m_chrome = re.search(r"def journey_chrome_browser_web.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_chrome)
        self.assertIn("stay signed out", m_chrome.group(0))
        # Wetter.com: "Accept & Continue"
        m_wetter = re.search(r"def journey_wetter_com_weather.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_wetter)
        self.assertIn("accept & continue", m_wetter.group(0))
        # Adobe Acrobat: open bundled Welcome PDF + multi-page scroll
        m_pdf = re.search(r"def journey_adobe_acrobat_pdf.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_pdf)
        self.assertIn(r'text_rx=r"^welcome$"', m_pdf.group(0))
        # Google News: stay in native sections + Cloudflare guard
        m_gn = re.search(r"def journey_google_news.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_gn)
        self.assertIn("BLOCKED_CAPTCHA", m_gn.group(0))
        self.assertIn("newsstand", m_gn.group(0))


if __name__ == "__main__":
    unittest.main()
