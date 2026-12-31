#!/usr/bin/env python3
"""Unit tests for Round r5y deep E2E expansion (50 -> 56+) and anti-false-pass guards."""
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import l4_functional_journeys as fj  # noqa: E402


class TestR5yJourneys(unittest.TestCase):
    def test_r5y_journeys_registered_and_mapped(self):
        expected = {
            "taobao_ecommerce_e2e": "com.taobao.taobao",
            "amap_navigation_gl_e2e": "com.autonavi.minimap",
            "wps_office_e2e": "cn.wps.moffice_eng",
            "duolingo_learn_e2e": "com.duolingo",
            "kahoot_quiz_e2e": "no.mobitroll.kahoot.android",
            "sharethemeal_charity_e2e": "org.sharethemeal.app",
            "regenradar_weather_e2e": "com.deeporbit.regenradarlivenl",
            "supertuxkart_3d_game_e2e": "org.supertuxkart.stk",
            "localsend_p2p_e2e": "org.localsend.localsend_app",
            "keepassdx_vault_e2e": "com.kunzisoft.keepass.libre",
            "breezy_weather_e2e": "org.breezyweather",
            "organicmaps_gl_e2e": "app.organicmaps",
            "foodpanda_hk_delivery_e2e": "com.global.foodpanda.android",
            "fennec_browser_web_e2e": "org.mozilla.fennec_fdroid",
            "microsoft_excel_e2e": "com.microsoft.office.excel",
            "fossify_gallery_e2e": "org.fossify.gallery",
        }
        for name, pkg in expected.items():
            self.assertIn(name, fj.JOURNEYS)
            self.assertEqual(fj.JOURNEY_PACKAGES.get(name), pkg)
        for preset in ("r5y_wave1", "r5y_op6t1_wave1", "r5y_op6t1_wave2", "r5y_op6t1_wave3"):
            self.assertIn(preset, fj.PRESETS)
            for j in fj.PRESETS[preset]:
                self.assertIn(j, fj.JOURNEYS)

    def test_r5y_anti_false_pass_guards_present(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Guard 1: Taobao Platform Service Agreement hyperlink inside login wall
        self.assertIn("platform service agreement|exemption or limitation of liability", src)
        # Guard 2: Microsoft Excel all-files storage permission modal refusal
        m_xl = re.search(r"def journey_microsoft_excel.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_xl)
        self.assertIn("allow access to all files in settings", m_xl.group(0))
        self.assertIn('verdict = "BLOCKED_PERMISSION_PROMPT"', m_xl.group(0))
        # Guard 3: Breezy Weather refuses shallow "Weather sources" modal pass and demands real temperature
        m_bw = re.search(r"def journey_breezy_weather.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_bw)
        self.assertIn("stuck_sources", m_bw.group(0))
        self.assertIn(r're.search(r"-?\d+\s*°", combined)', m_bw.group(0))
        # Guard 4: KeePassDX refuses shallow TapTarget spotlight pass on home screen
        m_kp = re.search(r"def journey_keepassdx_vault.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_kp)
        self.assertIn("still_home", m_kp.group(0))
        # Guard 5: Duolingo waits past "COURSE BUILDING..." spinner and refuses welcome wall
        m_dl = re.search(r"def journey_duolingo_learn.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_dl)
        self.assertIn("course building", m_dl.group(0))
        self.assertIn("still_welcome", m_dl.group(0))
        # Guard 6: Organic Maps refuses pass if still stuck on world map download screen
        m_om = re.search(r"def journey_organicmaps_gl.*?(?=\ndef )", src, re.S)
        self.assertIsNotNone(m_om)
        self.assertIn("still_dl", m_om.group(0))


if __name__ == "__main__":
    unittest.main()
