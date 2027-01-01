#!/usr/bin/env python3
"""Unit tests for Round r5v HK1000 deep E2E journey expansion and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5vJourneys(unittest.TestCase):
    def test_r5v_journeys_registered_and_mapped(self):
        expected = {
            "libretube_video_e2e": "com.github.libretube",
            "wetter_com_weather_e2e": "com.wetter.androidclient",
            "adobe_acrobat_pdf_e2e": "com.adobe.reader",
            "chrome_browser_web_e2e": "com.android.chrome",
            "files_by_google_e2e": "com.google.android.apps.nbu.files",
            "parknshop_hk_supermarket_e2e": "com.parknshop.parknshopapp",
            "crossword_puzzles_e2e": "com.easybrain.crossword.puzzles",
            "word_connections_e2e": "solitaire.word.association.connections.puzzle",
            "alquran_offline_reader_e2e": "quran.offline.alquran.holyquran.quranpak.quranmajeed.readquranoffline.holybookreading.alquranulkareem",
            "nikkei_news_e2e": "com.nikkei.newspaper",
            "digital_compass_e2e": "com.compassfree.digitalcompass.forandroid.app",
            "mangaup_reader_e2e": "com.square_enix.android_googleplay.mangaup_global",
            "pocket_champs_game_e2e": "com.pocketchamps.game",
            "tradingview_charts_e2e": "com.tradingview.tradingviewapp",
            "zedge_wallpapers_e2e": "net.zedge.android",
            "webcomics_reader_e2e": "com.webcomics.manga",
            "apps_r_compass_e2e": "apps.r.compass",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        for preset in ("r5v_wave1", "r5v_wave2", "r5v_wave3", "r5v_wave4"):
            self.assertIn(preset, fj.PRESETS)
            for j in fj.PRESETS[preset]:
                self.assertIn(j, fj.JOURNEYS)

    def test_r5v_anti_false_pass_guards_present(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        drv_src = (REPO / "device" / "ui_state_driver.py").read_text(encoding="utf-8")
        # Guard 1: Pro subscription upsell ("START LIKE A PRO / Unlock All Features") caught via generic UiStateDriver
        self.assertIn("start like a pro|unlock all features", drv_src)
        self.assertIn("ui_state_driver.run_device_ui_driver", src)
        self.assertIn("APP_WORKING_UI_SCRIPT_BLOCKED", src)
        # Guard 2: Chrome foreground guard prevents tapping OHOS desktop icons if Chrome fails to foreground
        m_chrome = re.search(r"def journey_chrome_browser_web.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_chrome)
        self.assertIn("if fg_h == pkg:", m_chrome.group(0))
        # Guard 3: Wetter.com empty-location guard refuses pass if "no location found" persists
        m_wetter = re.search(r"def journey_wetter_com_weather.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_wetter)
        self.assertIn('"no location found" in combined', m_wetter.group(0))
        # Guard 4: Adobe Acrobat "1 of 2 [Skip]" coachmark dismissal + PDF metadata row targeting
        m_pdf = re.search(r"def journey_adobe_acrobat_pdf.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_pdf)
        self.assertIn("welcome to acrobat|easily highlight|1 of 2", m_pdf.group(0))
        # Guard 5: LibreTube skips generic OCR onboarding (prevents tapping "CLOSE" inside video thumbnails)
        m_lt = re.search(r"def journey_libretube_video.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_lt)
        self.assertNotIn("_dismiss_generic_onboarding", m_lt.group(0))
        # Guard 6: Word Connections interactive Unity drag+draw gameplay
        m_wc = re.search(r"def journey_word_connections_puzzle.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_wc)
        self.assertIn("dev.swipe(", m_wc.group(0))
        # Guard 7: bg_fg_check single retry on transient empty surface capture
        m_bg = re.search(r"def bg_fg_check.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_bg)
        self.assertIn("if std is None", m_bg.group(0))


if __name__ == "__main__":
    unittest.main()
