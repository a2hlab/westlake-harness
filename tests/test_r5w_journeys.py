#!/usr/bin/env python3
"""Unit tests for Round r5w HK1000 deep E2E journey expansion and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5wJourneys(unittest.TestCase):
    def test_r5w_journeys_registered_and_mapped(self):
        expected = {
            "sketchbook_gpu_draw_e2e": "com.adsk.sketchbook",
            "ibispaint_gpu_draw_e2e": "jp.ne.ibis.ibispaintx.app",
            "parknshop_hk_supermarket_e2e": "com.parknshop.parknshopapp",
            "citymapper_hk_transit_e2e": "com.citymapper.app.release",
            "amaze_file_manager_e2e": "com.amaze.filemanager",
            "nba_sports_e2e": "com.nbaimd.gametime.nba2011",
            "goodreads_books_e2e": "com.goodreads",
            "traffic_rider_3d_game_e2e": "com.skgames.trafficrider",
            "anatomy_3d_viewer_e2e": "com.AnatomyLearning.Anatomy3DViewer3",
            "iqiyi_hk_video_e2e": "com.iqiyi.i18n.tv",
            "ted_talks_e2e": "com.ted.android",
            "sofascore_sports_e2e": "com.sofascore.results",
            "citybus_hk_transit_e2e": "com.nwfb",
            "viu_hk_streaming_e2e": "com.viu.phone",
            "airbnb_travel_e2e": "com.airbnb.android",
            "ultimateguitar_tabs_e2e": "com.ultimateguitar.tabs",
            "substack_reader_e2e": "com.substack.app",
            "tripadvisor_travel_e2e": "com.tripadvisor.tripadvisor",
            "temu_shopping_e2e": "com.einnovation.temu",
            "twitch_live_e2e": "tv.twitch.android.app",
            "crunchyroll_anime_e2e": "com.crunchyroll.crunchyroid",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        for preset in ("r5w_wave1", "r5w_wave2", "r5w_wave3", "r5w_wave4", "r5w_wave5", "r5w_wave6"):
            self.assertIn(preset, fj.PRESETS)
            for j in fj.PRESETS[preset]:
                self.assertIn(j, fj.JOURNEYS)

    def test_r5w_anti_false_pass_guards_present(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Guard 1: Geo-block & empty offline fallback ("not available in your country" / "My Downloads -> No items")
        self.assertIn('verdict = "BLOCKED_GEO"', src)
        self.assertIn("not available in your country|not available in your region", src)
        self.assertIn('"no items at the moment" in after_low', src)
        # Guard 2: PARKnSHOP 4-step spotlight coachmark dismissal + refusal to pass under dim coachmark overlay
        m_pns = re.search(r"def journey_parknshop_hk_supermarket.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_pns)
        self.assertIn("still_coachmark", m_pns.group(0))
        self.assertIn("tap:start_shopping_arrow", m_pns.group(0))
        # Guard 3: ibisPaint X refuses pass if Confirmation / Privacy Policy dialog persists
        m_ibis = re.search(r"def journey_ibispaint_gpu_draw.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_ibis)
        self.assertIn("still_confirm", m_ibis.group(0))
        self.assertIn("i'?ve used before", m_ibis.group(0))
        # Guard 4: iQIYI refuses pass on error page ("An error has occurred") & dismisses "[Back] to close" banner
        m_iqiyi = re.search(r"def journey_iqiyi_hk_video.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_iqiyi)
        self.assertIn("an error has occurred", m_iqiyi.group(0))
        self.assertIn("back:iqiyi_login_banner", m_iqiyi.group(0))
        # Guard 5: Dismissible login sheets (NBA "SIGN IN OR CREATE", Airbnb "Log in or sign up") target top-right Skip/X
        self.assertIn("sign in or create|log in or sign up", src)
        # Guard 6: Delayed post-splash cookie/privacy sheet retry + legal_wall catches cookie modal
        self.assertIn("your privacy choices.*cookie policy", src)


if __name__ == "__main__":
    unittest.main()
