#!/usr/bin/env python3
"""Unit tests for r5s multi-process PID tracking and anti-false-pass journey hardening."""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "device"))

import hk1000_journey as hk  # noqa: E402
import l4_functional_journeys as fj  # noqa: E402


class FakeMultiProcDevice(hk.OhDevice):
    def __init__(self, ps_lines: list[str], fg_pkg: str = "com.google.android.googlequicksearchbox"):
        self.base = ["hdc"]
        self.width = 1080
        self.height = 2400
        self._ps_lines = ps_lines
        self._fg_pkg = fg_pkg

    def shell(self, cmd: str, timeout: int = 15) -> str:
        if "ps -ef" in cmd:
            return "\n".join(self._ps_lines)
        return ""

    def home(self) -> None:
        pass

    def foreground_info(self):
        return self._fg_pkg, 42

    def screenshot(self, path: Path) -> bool:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (108, 240), (245, 245, 245))
        d = ImageDraw.Draw(im)
        d.rectangle((10, 20, 98, 220), fill=(25, 118, 210))
        im.save(path, format="JPEG")
        return True


class TestR5sMultiprocessAndJourneys(unittest.TestCase):
    def test_pids_of_and_deterministic_pid_of_google_search(self):
        pkg = "com.google.android.googlequicksearchbox"
        # Google Search runs as :googleapp and :search without a bare pkg process
        dev = FakeMultiProcDevice([
            f"u0_a201 23396 4777 0 02:20 ? 00:00:02 {pkg}:search",
            f"u0_a201 23311 4777 0 02:20 ? 00:00:05 {pkg}:googleapp",
        ])
        self.assertEqual(dev.pids_of(pkg), {23311, 23396})
        # Deterministic lowest PID even when :search appears earlier in ps output
        self.assertEqual(dev.pid_of(pkg), 23311)

    def test_pid_of_prefers_exact_over_subprocess(self):
        pkg = "com.example.superapp"
        dev = FakeMultiProcDevice([
            f"u0_a100 1001 4777 0 02:20 ? 00:00:01 {pkg}:push",
            f"u0_a100 1050 4777 0 02:20 ? 00:00:04 {pkg}",
        ])
        self.assertEqual(dev.pids_of(pkg), {1001, 1050})
        self.assertEqual(dev.pid_of(pkg), 1050)

    def test_bg_fg_check_multiprocess_same_pid_alive_vs_respawned(self):
        pkg = "com.google.android.googlequicksearchbox"
        with tempfile.TemporaryDirectory() as td:
            shot = Path(td) / "bg_fg.jpeg"
            # Original :googleapp PID 23311 is still alive alongside :search PID 23396 -> same_pid=True
            dev_alive = FakeMultiProcDevice([
                f"u0_a201 23396 4777 0 02:20 ? 00:00:02 {pkg}:search",
                f"u0_a201 23311 4777 0 02:20 ? 00:00:05 {pkg}:googleapp",
            ], fg_pkg=pkg)
            with mock.patch.object(fj.time, "sleep", return_value=None):
                ret_alive = fj.bg_fg_check(dev_alive, pkg, "SearchActivity", 23311, shot)
            self.assertTrue(ret_alive["same_pid"])
            self.assertTrue(ret_alive["in_front"])
            self.assertTrue(ret_alive["alive"])

            # Original PID 23311 crashed and respawned as 24999 -> same_pid=False!
            dev_respawned = FakeMultiProcDevice([
                f"u0_a201 24999 4777 0 02:21 ? 00:00:01 {pkg}:googleapp",
            ], fg_pkg=pkg)
            with mock.patch.object(fj.time, "sleep", return_value=None):
                ret_dead = fj.bg_fg_check(dev_respawned, pkg, "SearchActivity", 23311, shot)
            self.assertFalse(ret_dead["same_pid"])

    def test_mangaplus_dismiss_regex_anchored_does_not_match_tos_sentence(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        m = re.search(r'def journey_mangaplus_reader.*?extra_dismiss_rx=r"([^"]+)"', src, re.S)
        self.assertIsNotNone(m)
        rx = re.compile(m.group(1), re.I)
        self.assertTrue(rx.search("Agree and Continue"))
        self.assertTrue(rx.search("Accept All"))
        # Must NEVER match Terms of Service body paragraph containing 'english' or 'agree'
        self.assertIsNone(rx.search("By tapping Agree and Continue, you accept the Terms of Service in English."))
        self.assertIsNone(rx.search("Terms of Service and Privacy Policy (English)"))

    def test_anti_false_pass_guards_present_for_flipboard_trip_and_google_search(self):
        src = (REPO / "device" / "l4_functional_journeys.py").read_text(encoding="utf-8")
        # Flipboard topic-picker anti-false-pass guard
        self.assertIn("what interests you|choose at least 3 to continue|follow #topics", src)
        self.assertIn("len(picked) >= 3", src)
        # Trip.com login-wall anti-false-pass guard
        self.assertIn("Trip.com landed on Sign in or register login wall", src)
        # Google Search CAPTCHA + skeleton-shimmer anti-false-pass guard
        self.assertIn("unusual traffic|not a robot|recaptcha|captcha", src)
        self.assertIn('verdict = "BLOCKED_CAPTCHA"', src)
        self.assertIn('vis_anom.get("content_stddev", 0.0) >= 18.0', src)


if __name__ == "__main__":
    unittest.main()
