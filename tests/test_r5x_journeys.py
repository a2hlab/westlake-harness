#!/usr/bin/env python3
"""Unit tests for Round r5x HK1000 deep E2E expansion (44 -> 50+) and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5xJourneys(unittest.TestCase):
    def test_r5x_journeys_registered_and_mapped(self):
        expected = {
            "aegis_2fa_security_e2e": "com.beemdevelopment.aegis",
            "iqiyi_phone_video_e2e": "com.iqiyi.i18n",
            "wetv_hk_video_e2e": "com.tencent.qqlivei18n",
            "jobsdb_hk_careers_e2e": "com.jobsdb",
            "yelp_dining_reviews_e2e": "com.yelp.android",
            "lemonde_news_e2e": "com.lemonde.androidapp",
            "alibaba_b2b_marketplace_e2e": "com.alibaba.wireless",
            "audiomack_music_e2e": "com.audiomack",
            "naver_search_portal_e2e": "com.nhn.android.search",
            "idealista_realestate_e2e": "com.idealista.android",
            "midland_hk_property_e2e": "com.midland.mrinfo",
            "moneyback_hk_rewards_e2e": "com.asw.moneyback",
            "yuu_hk_rewards_e2e": "com.yuurewards.app",
            "fotmob_football_e2e": "com.mobilefootie.wc2010",
            "waze_maps_gl_e2e": "com.waze",
            "transit_app_e2e": "com.thetransitapp.droid",
            "apps_r_calculator_e2e": "apps.r.calculator",
            "rain_alarm_radar_e2e": "de.mdiener.rain.usa",
            "google_keep_notes_e2e": "com.google.android.keep",
            "google_calendar_e2e": "com.google.android.calendar",
            "macrodroid_automation_e2e": "com.arlosoft.macrodroid",
            "perplexity_ai_search_e2e": "ai.perplexity.app.android",
            "inshot_editor_e2e": "com.camerasideas.instashot",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        for preset in ("r5x_wave1", "r5x_wave2", "r5x_wave3", "r5x_wave4", "r5x_wave5"):
            self.assertIn(preset, fj.PRESETS)
            for j in fj.PRESETS[preset]:
                self.assertIn(j, fj.JOURNEYS)

    def test_r5x_anti_false_pass_guards_present(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Guard 1: Animated-marquee Create Account / Login splash wall (caught on Audiomack audit)
        self.assertIn(r're.search(r"\bcreate account\b", after_low)', src)
        self.assertIn(r're.search(r"\b(login|log in|sign in)\b", after_low)', src)
        # Guard 2: BG/FG blurred SceneBoard wallpaper rejection + retry (caught on iQIYI audit)
        m_bg = re.search(r"def bg_fg_check.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_bg)
        self.assertIn('"blurred_wallpaper"', m_bg.group(0))
        # Guard 3: Full-screen ad interstitial wall refusal (caught on Le Monde & iQIYI audits, incl. AdMob Bouton fermeture)
        self.assertIn('verdict = "BLOCKED_AD_INTERSTITIAL"', src)
        self.assertIn("online ready content|online content ready", src)
        self.assertIn("bouton fermeture", src)
        # Guard 4: Runtime permission-prompt wall refusal (caught on Google Calendar audit)
        self.assertIn('verdict = "BLOCKED_PERMISSION_PROMPT"', src)
        m_cal = re.search(r"def journey_google_calendar.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_cal)
        self.assertIn("BLOCKED_PERMISSION_PROMPT", m_cal.group(0))
        # Guard 5: Transit waits past "Searching the stars" location spinner before recording home/detail
        m_tr = re.search(r"def journey_transit_app.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_tr)
        self.assertIn("searching the stars", m_tr.group(0))
        # Guard 3: JobsDB refuses pass if still stuck on unsearched Welcome screen
        m_jobs = re.search(r"def journey_jobsdb_hk_careers.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_jobs)
        self.assertIn("still_welcome", m_jobs.group(0))
        # Guard 4: Aegis 2FA verifies genuine 6-digit TOTP generation + Base32 secret entry
        m_aegis = re.search(r"def journey_aegis_2fa_security.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_aegis)
        self.assertIn("JBSWY3DPEHPK3PXP", m_aegis.group(0))
        self.assertIn(r'\b\d{3}\s?\d{3}\b', m_aegis.group(0))
        # Guard 6: Apps.r Calculator verifies live 8*9=72 computation
        m_calc = re.search(r"def journey_apps_r_calculator.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_calc)
        self.assertIn("got_72", m_calc.group(0))

    def test_r5x_hilog_stream_reaps_remote_pid(self):
        rs = (REPO / "probes" / "run_suite.py").read_text(encoding="utf-8")
        m_hs = re.search(r"class HilogStream:.*?(?=\ndef )", rs, re.S)
        self.assertIsNotNone(m_hs)
        body = m_hs.group(0)
        self.assertIn("exec hilog 2>/dev/null", body)
        self.assertIn("self._pidfile", body)
        self.assertIn("kill -9 $(cat {self._pidfile})", body)


if __name__ == "__main__":
    unittest.main()
