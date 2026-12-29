#!/usr/bin/env python3
"""Unit & adversarial tests for L1-L4 Cake Confidence, Phase A v6 OCR, Shimmer, & OCR BBox CTA."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "device"))

import audit_harness_confidence as ahc  # noqa: E402
import hk_top100_e2e_runner as runner  # noqa: E402
import l4_confidence as conf  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402
import run_l1_l4_suite as suite  # noqa: E402


def _make_shimmer_image(path: Path, dark: bool = False) -> None:
    w, h = 360, 800
    bg = (18, 18, 18) if dark else (255, 255, 255)
    card = (55, 55, 55) if dark else (224, 224, 224)
    im = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(im)
    # Two large skeleton placeholder rectangles + thin title bars (like YouTube skeleton)
    draw.rectangle([10, 120, 350, 340], fill=card)
    draw.rectangle([60, 355, 330, 375], fill=card)
    draw.rectangle([60, 385, 240, 400], fill=card)
    draw.rectangle([10, 430, 350, 650], fill=card)
    draw.rectangle([60, 665, 320, 685], fill=card)
    im.save(path, quality=92)


def _make_rich_feed_image(path: Path) -> None:
    rng = np.random.default_rng(42)
    arr = np.full((800, 360, 3), 248, dtype=np.uint8)
    # Colorful thumbnail + sharp high-contrast text-like bands
    arr[120:320, 16:344, 0] = rng.integers(30, 240, size=(200, 328), dtype=np.uint8)
    arr[120:320, 16:344, 1] = rng.integers(40, 200, size=(200, 328), dtype=np.uint8)
    arr[120:320, 16:344, 2] = rng.integers(80, 255, size=(200, 328), dtype=np.uint8)
    arr[350:700:6, 20:340, :] = 25
    Image.fromarray(arr).save(path, quality=92)


class TestCakeConfidenceModel(unittest.TestCase):
    def test_wilson_lower_bound_monotonic_and_bounded(self) -> None:
        self.assertEqual(conf.wilson_lower_bound(0, 0), 0.0)
        b_small = conf.wilson_lower_bound(19, 20)
        b_large = conf.wilson_lower_bound(190, 200)
        self.assertGreater(b_large, b_small)
        self.assertGreater(b_large, 0.90)
        self.assertLessEqual(conf.wilson_lower_bound(100, 100), 1.0)

    def test_confusion_metrics_exact(self) -> None:
        m = conf.compute_confusion_metrics(tp=96, fp=4, tn=48, fn=2)
        self.assertEqual(m["total"], 150)
        self.assertEqual(m["precision"], 96.0)
        self.assertAlmostEqual(m["recall"], 97.96, places=2)
        self.assertAlmostEqual(m["false_pass_rate"], 4.0, places=2)
        self.assertAlmostEqual(m["false_kill_rate"], 2.04, places=2)
        self.assertGreater(m["f1"], 96.0)

    def test_cake_law_caps_confidence_when_l1_or_l2_fails(self) -> None:
        perfect_l4 = conf.compute_confusion_metrics(tp=100, fp=0, tn=50, fn=0)
        broken_l1 = conf.compute_cake_confidence(
            l1_score=0.5, l1_base_ok=False,
            l2_score=1.0, l2_zero_fail=True,
            l3_score=1.0, l4_confusion=perfect_l4,
        )
        self.assertFalse(broken_l1["base_gate_ok"])
        self.assertFalse(broken_l1["meets_target"])
        self.assertLessEqual(broken_l1["cake_confidence_pct"], 50.0)

        broken_l2 = conf.compute_cake_confidence(
            l1_score=1.0, l1_base_ok=True,
            l2_score=0.9, l2_zero_fail=False,
            l3_score=1.0, l4_confusion=perfect_l4,
        )
        self.assertFalse(broken_l2["meets_target"])
        self.assertLessEqual(broken_l2["cake_confidence_pct"], 50.0)

    def test_cake_meets_95_target_only_when_all_layers_and_pr_pass(self) -> None:
        good_l4 = conf.compute_confusion_metrics(tp=97, fp=3, tn=47, fn=2)
        ok = conf.compute_cake_confidence(
            l1_score=1.0, l1_base_ok=True,
            l2_score=1.0, l2_zero_fail=True,
            l3_score=0.98, l4_confusion=good_l4,
        )
        self.assertTrue(ok["meets_target"])
        self.assertGreaterEqual(ok["cake_confidence_pct"], 97.0)

        low_prec_l4 = conf.compute_confusion_metrics(tp=90, fp=10, tn=40, fn=0)
        bad = conf.compute_cake_confidence(
            l1_score=1.0, l1_base_ok=True,
            l2_score=1.0, l2_zero_fail=True,
            l3_score=1.0, l4_confusion=low_prec_l4,
        )
        # Even if weighted average >= 95%, Precision < 95% must fail meets_target!
        self.assertFalse(bad["meets_target"])

    def test_suite_cake_confidence_integration(self) -> None:
        card = {
            "label": "op8t",
            "timestamp_utc": "2026-12-29T00:00:00Z",
            "layers": ["L1", "L2", "L4"],
            "overall_passed": True,
            "elapsed_s": 12.3,
            "L1": {
                "passed": True,
                "host_passed": True,
                "l2_wired": True,
                "checks": {
                    "probe_device": {"rc": 0, "summary": "ok"},
                    "probe_behavior": {"rc": 0, "summary": "9/9"},
                    "probe_gms_d2": {"rc": 0, "summary": "ok"},
                    "security_audit": {"rc": 0, "summary": "7/7"},
                },
            },
            "L2": {
                "passed": True,
                "totals": {"suites_run": 7, "suites_passed": 7, "contracts_pass": 85, "contracts_absent": 0, "contracts_fail": 0},
                "suites": [],
            },
            "L4": {
                "rc": 0,
                "counts": {"PASS_FUNCTIONAL": 10, "PASS_FULL_AV": 2},
                "journeys": [],
            },
        }
        ck = suite.compute_suite_cake_confidence(card)
        self.assertTrue(ck["meets_target"])
        self.assertEqual(ck["cake_confidence_pct"], 100.0)
        card["cake_confidence"] = ck
        md = suite.render_markdown(card)
        self.assertIn("L1–L4 Cake Confidence Summary", md)
        self.assertIn("100.00%", md)


class TestShimmerAndOcrBoxLocator(unittest.TestCase):
    def test_detect_shimmer_light_and_dark_vs_real_feed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p_light = Path(td) / "shimmer_light.jpg"
            p_dark = Path(td) / "shimmer_dark.jpg"
            p_rich = Path(td) / "rich_feed.jpg"
            _make_shimmer_image(p_light, dark=False)
            _make_shimmer_image(p_dark, dark=True)
            _make_rich_feed_image(p_rich)

            r_light = oracles.detect_shimmer_skeleton(p_light, "YouTube | Q")
            self.assertTrue(r_light["shimmer"], r_light)
            self.assertEqual(r_light["mode"], "light_shimmer")

            r_dark = oracles.detect_shimmer_skeleton(p_dark, "YouTube")
            self.assertTrue(r_dark["shimmer"], r_dark)
            self.assertEqual(r_dark["mode"], "dark_shimmer")

            # Dense OCR text suppresses shimmer detection even on light monochrome images
            r_text_heavy = oracles.detect_shimmer_skeleton(
                p_light, "Hong Kong Special Administrative Region | Economy | History | Culture"
            )
            self.assertFalse(r_text_heavy["shimmer"])

            r_rich = oracles.detect_shimmer_skeleton(p_rich, "YouTube | Q")
            self.assertFalse(r_rich["shimmer"], r_rich)

    def test_poly_to_full_box_accounts_for_crop_and_scale(self) -> None:
        poly = [[100, 200], [300, 200], [300, 260], [100, 260]]
        x1, y1, x2, y2 = l4_ocr._poly_to_full_box(poly, crop_x0=0, crop_y0=108, scale=0.5)
        self.assertEqual((x1, y1, x2, y2), (200, 508, 600, 628))

    def test_find_ocr_box_selects_safe_cta_and_respects_deny_list(self) -> None:
        boxes = [
            {"text": "START FREE TRIAL", "score": 0.99, "bbox": [100, 1800, 980, 1920], "cx": 540, "cy": 1860, "w": 880, "h": 120},
            {"text": "同意并继续", "score": 0.98, "bbox": [120, 1950, 960, 2070], "cx": 540, "cy": 2010, "w": 840, "h": 120},
            {"text": "取消", "score": 0.97, "bbox": [120, 2100, 960, 2200], "cx": 540, "cy": 2150, "w": 840, "h": 100},
        ]
        hit = l4_ocr.find_ocr_box(
            None,
            runner.OCR_CTA_DISMISS_RX,
            deny_pattern=runner.OCR_CTA_DENY_RX,
            boxes=boxes,
        )
        self.assertIsNotNone(hit)
        self.assertEqual(hit["text"], "同意并继续")
        self.assertEqual((hit["cx"], hit["cy"]), (540, 2010))

        # Paywall-only screen must NEVER be clicked by OCR CTA dismissal
        paywall_only = [boxes[0]]
        hit_pw = l4_ocr.find_ocr_box(
            None,
            runner.OCR_CTA_DISMISS_RX,
            deny_pattern=runner.OCR_CTA_DENY_RX,
            boxes=paywall_only,
        )
        self.assertIsNone(hit_pw)


class TestPhaseAV6Oracles(unittest.TestCase):
    def test_catches_r5p_wave_a_all_4_fps(self) -> None:
        inter_active = {"diff_scroll": 2.7, "tap1": {"rms_diff": 2.8}, "tap2": {"rms_diff": 82.6}}

        # 1. Color by Number: Browser application not found modal over Color Premium
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Color Premium | Unlock all features | Browser application not found. Please install a web browser",
            ocr_bg_fg="Color Premium | Unlock all features | Browser application not found. Please install a web browser",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 130.0}, "tap2": {"rms_diff": 1.7}},
            transitions=2, vt_count=0,
        )
        self.assertEqual(ov, "DEGRADED", reason)

        # 2. AccuWeather: CJK privacy/terms consent wall (条款与隐私 / 同意并继续)
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="AccuWeather | 条款与隐私 | 同意我们的使用条款和隐私权政策 | 同意并继续",
            ocr_bg_fg="AccuWeather | 条款与隐私 | 同意我们的使用条款和隐私权政策 | 同意并继续",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 64.4}, "tap2": {"rms_diff": 0.0}},
            transitions=2, vt_count=4,
        )
        self.assertEqual(ov, "DEGRADED", reason)

        # 3. DDMusic: CJK permission dialog (需要的权限 / 禁止 / 允许)
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="DDMusic | 需要的权限 | 请给予DDMusic读取媒体文件的权限以播放音乐 | 禁止 | 允许",
            ocr_bg_fg="DDMusic | 需要的权限 | 请给予DDMusic读取媒体文件的权限以播放音乐 | 禁止 | 允许",
            inter={"diff_scroll": 226.0, "tap1": {"rms_diff": 68.0}, "tap2": {"rms_diff": 74.6}},
            transitions=3, vt_count=2,
        )
        self.assertEqual(ov, "DEGRADED", reason)

        # 4. Compass: splash -> START LIKE A PRO paywall even when tap2=82.6 triggered the paywall
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_prev="Compass",
            ocr_post="START LIKE A PRO | Unlock All Features | START FREE TRIAL | By continuing you agree | Subscription is billed after the trial ends",
            ocr_bg_fg="START LIKE A PRO | Unlock All Features | START FREE TRIAL | By continuing you agree | Subscription is billed after the trial ends",
            inter=inter_active,
            transitions=3, vt_count=1,
        )
        self.assertEqual(ov, "DEGRADED", reason)

    def test_soft_update_banner_dismissed_does_not_false_kill(self) -> None:
        # Badoo-style dismissible update banner in 05 -> clean login screen in 06 must PASS!
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="App | It's time to update | Out with the old, in with the new | Update",
            ocr_bg_fg="App | Sign in | Continue with phone | Continue with Google",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 0.0}},
            transitions=1, vt_count=5,
        )
        self.assertIsNone(ov, reason)

        # Persistent forced update on BOTH 05 and 06 must BLOCKED_POLICY!
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="It's time to update | Out with the old, in with the new | Update",
            ocr_bg_fg="It's time to update | Out with the old, in with the new | Update",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 12.0}, "tap2": {"rms_diff": 0.0}},
            transitions=1, vt_count=2,
        )
        self.assertEqual(ov2, "BLOCKED_POLICY")

    def test_catches_liapp_and_obb_and_stuck_percent_without_killing_discounts(self) -> None:
        # Anti-tamper LIAPP wall
        ov, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="LIAPP ALERT | Tampering | For security purposes, service is not available",
            ocr_bg_fg="LIAPP ALERT | Tampering | For security purposes, service is not available",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 72.0}, "tap2": {"rms_diff": 0.0}},
            transitions=1, vt_count=2,
        )
        self.assertEqual(ov, "BLOCKED_POLICY")

        # Stuck 50% game loader
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="GAME | STARS | 50%",
            ocr_bg_fg="GAME | STARS | 50%",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 4.0}, "tap2": {"rms_diff": 66.0}},
            transitions=2, vt_count=1,
        )
        self.assertEqual(ov2, "DEGRADED")

        # Shopping / drama promo badge '-15% OFF' must NEVER be killed as a loader!
        ov3, r3 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="-15% OFF | VIP | Popular | New | Rankings | Categories",
            ocr_bg_fg="-20% OFF | VIP | Popular | New | Rankings | Categories",
            inter={"diff_scroll": 48.0, "tap1": {"rms_diff": 30.0}, "tap2": {"rms_diff": 25.0}},
            transitions=3, vt_count=0,
        )
        self.assertIsNone(ov3, r3)

        # In-game territory HUD '1%' (e.g. Paper.io 2) must NEVER be killed as a stuck loader!
        ov4, r4 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="1% | BEST 12%",
            ocr_bg_fg="1% | BEST 12%",
            inter={"diff_scroll": 25.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 35.0}},
            transitions=3, vt_count=1,
        )
        self.assertIsNone(ov4, r4)

    def test_phase_a_v61_live_oos_general_families(self) -> None:
        # 1. Paywall masquerading as PASS_L4_LOGIN_GATED (no real login form on BG/FG)
        ov, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="Instant Location Tracking | Privacy Policy and Terms and Conditions | Auto-renewal. Cancel anytime.",
            ocr_bg_fg="Instant Location Tracking | Privacy Policy and Terms and Conditions | Auto-renewal. Cancel anytime.",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 45.0}, "tap2": {"rms_diff": 20.0}},
            transitions=3, vt_count=6,
        )
        self.assertEqual(ov, "DEGRADED")

        # 2. Google Play Billing subscription paywall boilerplate
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Choose your plan | Enable free trial | 3-day free trial then $6.99 per week | Your subscription auto-renews annually unless canceled.",
            ocr_bg_fg="Choose your plan | Enable free trial | 3-day free trial then $6.99 per week | Your subscription auto-renews annually unless canceled.",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 4.0}, "tap2": {"rms_diff": 4.0}},
            transitions=3, vt_count=5,
        )
        self.assertEqual(ov2, "DEGRADED")

        # 3. Spinner-loading paywall ('START LIKE A PRO | Unlock All Features | PREMIUM | BASIC')
        ov3, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="START LIKE A PRO | Unlock All Features | PREMIUM | BASIC | By continuing you agree to our Terms and Privacy policies.",
            ocr_bg_fg="START LIKE A PRO | Unlock All Features | PREMIUM | BASIC | By continuing you agree to our Terms and Privacy policies.",
            inter={"diff_scroll": 2.5, "tap1": {"rms_diff": 1.3}, "tap2": {"rms_diff": 35.4}},
            transitions=2, vt_count=2,
        )
        self.assertEqual(ov3, "DEGRADED")

        # 4. CJK system storage disabled dialog
        ov4, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="已停用“日历存储空间” | 抱歉，系统无法显示您的日历和活动 | 请在“设置”中重新开启",
            ocr_bg_fg="已停用“日历存储空间” | 抱歉，系统无法显示您的日历和活动 | 请在“设置”中重新开启",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 146.7}, "tap2": {"rms_diff": 143.6}},
            transitions=2, vt_count=0,
        )
        self.assertEqual(ov4, "DEGRADED")

        # 5. New Terms of Service confirmation wall
        ov5, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="New Terms of Service | To continue playing, please confirm that you have read and understood the Terms of Service and Privacy Policy and accept them.",
            ocr_bg_fg="New Terms of Service | To continue playing, please confirm that you have read and understood the Terms of Service and Privacy Policy and accept them.",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 142.1}, "tap2": {"rms_diff": 0.0}},
            transitions=0, vt_count=0, external_handoff=True,
        )
        self.assertEqual(ov5, "DEGRADED")

        # 6. Genuine login form with OAuth/email must NEVER be downgraded by paywall rule
        ov6, r6 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="Sign in | Enter your email address | Continue with Google | Privacy Policy and Terms and Conditions",
            ocr_bg_fg="Sign in | Enter your email address | Continue with Google | Privacy Policy and Terms and Conditions",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 20.0}, "tap2": {"rms_diff": 0.0}},
            transitions=1, vt_count=5,
        )
        self.assertIsNone(ov6, r6)

    def test_phase_a_v62_ad_install_card_cjk_slow_server_and_tos_service(self) -> None:
        # 1. Full-screen AdMob / AppLovin video ad install card
        ov1, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="TO MAKE MONEY | Promo App | Install | 4.2★ | Google Play",
            ocr_bg_fg="Promo App | 4.2★ | Google Play | Install | screen simulated, sequence shortened",
            inter={"diff_scroll": 2.1, "tap1": {"rms_diff": 249.0}, "tap2": {"rms_diff": 83.5}},
            transitions=3, vt_count=3,
        )
        self.assertEqual(ov1, "DEGRADED")

        # 2. CJK slow-server / detecting-server loader (localized twin of 'Connection takes longer than usual')
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="App | 连接时间比平时长。我们已经意识到这个问题并且已经在修复它。 | 已检测到服务器",
            ocr_bg_fg="App | 连接时间平时。我们已经意识到这个问题 | 已检测到服务器",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 28.5}, "tap2": {"rms_diff": 0.0}},
            transitions=4, vt_count=1,
        )
        self.assertEqual(ov2, "DEGRADED")

        # 3. Terms of Service (not only Terms of Use) consent wall
        ov3, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Welcome! | Please accept our Terms of Service and Privacy Policy before playing the game. | Accept",
            ocr_bg_fg="Welcome! | Please accept our Terms of Service and Privacy Policy before playing the game. | Accept",
            inter={"diff_scroll": 21.5, "tap1": {"rms_diff": 27.7}, "tap2": {"rms_diff": 2.8}},
            transitions=2, vt_count=0,
        )
        self.assertEqual(ov3, "DEGRADED")

        # 4. Rich auto-playing hero carousel (idle_drift=46, scroll=30.6) must NOT be false-killed
        self.assertTrue(runner.has_visual_interaction({
            "idle_drift_rms": 46.0, "vt_changed": False,
            "diff_scroll": 30.6, "tap1": {"rms_diff": 25.4}, "tap2": {"rms_diff": 0.0},
        }))
        # Spinner (idle_drift=5.0, scroll=4.0) must STILL be rejected!
        self.assertFalse(runner.has_visual_interaction({
            "idle_drift_rms": 5.0, "vt_changed": False,
            "diff_scroll": 4.0, "tap1": {"rms_diff": 3.5}, "tap2": {"rms_diff": 1.0},
        }))

    def test_phase_a_v63_cjk_parity_legal_agreement_and_zero_text_backdrop(self) -> None:
        # 1. Traditional Chinese server error dialog
        ov1, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="獲取服務器數據失敗，請檢查網絡或稍後重試 | 取消 | 重試",
            ocr_bg_fg="獲取服務器數據失敗，請檢查網絡或稍後重試 | 取消 | 重試",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 82.9}, "tap2": {"rms_diff": 0.0}},
            transitions=1, vt_count=0,
        )
        self.assertEqual(ov1, "DEGRADED")

        # 2. Traditional Chinese Privacy Policy wall
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="隱私權政策 | 運作方法 | 地點 | 我同意",
            ocr_bg_fg="隱私權政策 | 運作方法 | 地點 | 我同意",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 9.0}, "tap2": {"rms_diff": 0.0}},
            transitions=2, vt_count=4,
        )
        self.assertEqual(ov2, "DEGRADED")

        # 3. Full-screen User Agreement legal document
        ov3, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="USER AGREEMENT | 1. Introduction | 1.1 This document is a legally binding agreement between individuals",
            ocr_bg_fg="USER AGREEMENT | 1. Introduction | 1.1 This document is a legally binding agreement between individuals",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 118.5}, "tap2": {"rms_diff": 0.0}},
            transitions=2, vt_count=5,
        )
        self.assertEqual(ov3, "DEGRADED")

        # 4. Zero-text animated video splash backdrop with zero ViewTree
        ov4, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="",
            ocr_bg_fg="",
            inter={"diff_scroll": 77.7, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 82.8}},
            transitions=2, vt_count=0,
        )
        self.assertEqual(ov4, "DEGRADED")

        # 5. CJK subscription auto-renewal paywall
        ov5, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="免費試用3天，之後每週自動續訂，可隨時取消",
            ocr_bg_fg="免費試用3天，之後每週自動續訂，可隨時取消",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 10.0}},
            transitions=2, vt_count=2,
        )
        self.assertEqual(ov5, "DEGRADED")

    def test_phase_a_v64_resolver_no_apps_and_privacy_prose_login_gate(self) -> None:
        # 1. Android ResolverActivity 'No apps can perform this action' modal over paywall
        ov1, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Get Full Access | Open with | No apps can perform this action. | OK | Subscriptions automatically renew unless auto-renew is disabled",
            ocr_bg_fg="Get Full Access | Open with | No apps can perform this action. | OK | Subscriptions automatically renew unless auto-renew is disabled",
            inter={"diff_scroll": 51.8, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 39.9}},
            transitions=3, vt_count=2,
        )
        self.assertEqual(ov1, "DEGRADED")

        # 2. Privacy Policy WebView whose prose mentions 'log in' (mis-tagged PASS_L4_LOGIN_GATED)
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="PRIVACY POLICY | 1. What Data We Collect | When you register, you need to log in with a Google account or Apple account.",
            ocr_bg_fg="PRIVACY POLICY | 1. What Data We Collect | When you register, you need to log in with a Google account or Apple account.",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 30.0}, "tap2": {"rms_diff": 20.0}},
            transitions=2, vt_count=4,
        )
        self.assertEqual(ov2, "DEGRADED")

    def test_phase_a_v70_cjk_updates_cmp_permission_server_data_and_empty_price_paywall(self) -> None:
        # 1. Server data error dialog with error code (#423 family)
        ov1, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Oops! | Server data error | Error: 3090757077 | OK!",
            ocr_bg_fg="Oops! | Server data error | Error: 3090757077 | OK!",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 50.9}},
            transitions=2, vt_count=1,
        )
        self.assertEqual(ov1, "DEGRADED")

        # 2. In-app 'Permission Required' blocker (#512 family)
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Tool | Permission Required | Tool would like to access your location. Permission is required in order to Continue.",
            ocr_bg_fg="Tool | Permission Required | Tool would like to access your location. Permission is required in order to Continue. | Enable Access | Dismiss",
            inter={"diff_scroll": 9.8, "tap1": {"rms_diff": 10.4}, "tap2": {"rms_diff": 10.3}},
            transitions=4, vt_count=5,
        )
        self.assertEqual(ov2, "DEGRADED")

        # 3. Traditional Chinese legal User Agreement / Terms of Service (#43 family)
        ov3, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="用戶協議 | 服務條款 | 第1節.簡介；您同意這些服務條款 | 請仔細閱讀本服務條款，這是具有法律約束力的契約。",
            ocr_bg_fg="用戶協議 | 服務條款 | 第1節.簡介；您同意這些服務條款 | 請仔細閱讀本服務條款，這是具有法律約束力的契約。",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 30.0}},
            transitions=4, vt_count=1,
        )
        self.assertEqual(ov3, "DEGRADED")

        # 4. Simplified Chinese soft-update + '无法打开此文件' (#51 family)
        ov4, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="更新时间到了 | 辞旧迎新 | 更新 | 无法打开此文件 | 知道了",
            ocr_bg_fg="更新时间到了 | 辞旧迎新 | 更新 | 无法打开此文件 | 知道了",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 0.0}, "tap2": {"rms_diff": 12.1}},
            transitions=2, vt_count=3,
        )
        self.assertEqual(ov4, "BLOCKED_POLICY")

        # 5. Simplified Chinese force-update wall (#495 family)
        ov5, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="新版本更新！ | 下载并畅玩最新版本的游戏。如果更新没有显示，请清除Play商店的缓存 | 更新",
            ocr_bg_fg="新版本更新！ | 下载并畅玩最新版本的游戏。如果更新没有显示，请清除Play商店的缓存 | 更新",
            inter={"diff_scroll": 145.8, "tap1": {"rms_diff": 94.9}, "tap2": {"rms_diff": 2.5}},
            transitions=3, vt_count=1,
        )
        self.assertEqual(ov5, "BLOCKED_POLICY")

        # 6. Didomi / GDPR CMP vendor-selection screen (#112 family)
        ov6, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_LOGIN_GATED",
            ocr_post="选择合作商 | 用户信息 | 所有合作商 (27) | AppLovin Corp. | Google Ads Measurement | Google Adsense | 保存",
            ocr_bg_fg="选择合作商 | 用户信息 | 所有合作商 (27) | AppLovin Corp. | Google Ads Measurement | Google Adsense | 保存",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 40.0}, "tap2": {"rms_diff": 0.0}},
            transitions=2, vt_count=8,
        )
        self.assertEqual(ov6, "DEGRADED")
        # Also verify LOGIN_GATE_RE does NOT mis-tag GDPR 'Agree and continue' banners!
        self.assertIsNone(runner.LOGIN_GATE_RE.search("Your Privacy | Manage our partners | Agree and continue"))
        self.assertIsNotNone(runner.LOGIN_GATE_RE.search("Welcome to WhatsApp | Agree and continue"))

        # 7. Broken Play Billing empty-price paywall ('/week' with no currency/price + Try For Free / Restore Purchase) (#861 family)
        ov7, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Welcome | Next",
            ocr_bg_fg="Unlock EVERYTHING | No ADS | /week | /week | Try For Free | Cancel anytime | Terms of Use | Restore Purchase | Privacy Policy",
            inter={"diff_scroll": 39.4, "tap1": {"rms_diff": 34.4}, "tap2": {"rms_diff": 35.2}},
            transitions=4, vt_count=8,
        )
        self.assertEqual(ov7, "DEGRADED")

        # 8. Working priced catalog/storefront (e.g. '$4.99/month' inside real app, no Restore Purchase) must NOT be killed!
        ov8, r8 = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Home | Search | Library | Podcasts | Upgrade $9.99/month",
            ocr_bg_fg="Home | Search | Library | Podcasts | Upgrade $9.99/month",
            inter={"diff_scroll": 45.0, "tap1": {"rms_diff": 30.0}, "tap2": {"rms_diff": 20.0}},
            transitions=4, vt_count=12,
        )
        self.assertIsNone(ov8, r8)

    def test_phase_a_v71_anti_emulator_and_slow_loading_terminal_consent_gate(self) -> None:
        # 1. Traditional Chinese anti-emulator / real-device policy wall (#62 family)
        ov1, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="注意 | 尊敬的用戶，為了您的帳號安全和更好的體驗，請使用真實設備登錄。感謝您的理解 | 好",
            ocr_bg_fg="注意 | 尊敬的用戶，為了您的帳號安全和更好的體驗，請使用真實設備登錄。感謝您的理解 | 好",
            inter={"diff_scroll": 42.4, "tap1": {"rms_diff": 89.1}, "tap2": {"rms_diff": 93.8}},
            transitions=4, vt_count=2,
        )
        self.assertEqual(ov1, "BLOCKED_POLICY")

        # 2. Slow-loading app where 05 is still logo splash and 06 pops up Legal Terms & Privacy modal (#142 family)
        ov2, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Streaming | App",
            ocr_bg_fg="Streaming | Legal Terms and Privacy | By clicking 'Agree,' you agree to the Terms of Use and to collection and use of your information by cookies and similar technologies, as set forth in our Privacy Policy. | Agree",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 66.5}, "tap2": {"rms_diff": 62.8}},
            transitions=3, vt_count=0,
        )
        self.assertEqual(ov2, "DEGRADED")

        # 3. Standard Google Play / App Store mandatory 24-hour auto-renew paywall boilerplate (#953 family)
        ov3, _ = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="Club Elite | Start Your Free Trial | 7 Days Free Trial, then $59.99/year., automatically renew, Cancel anytime",
            ocr_bg_fg="Club Elite | Start Your Free Trial | 7 Days Free Trial, then $59.99/year., automatically renew, Cancel anytime | Subscription is billed periodically after the trial period. Please visit Google Play 24 hours in advance before the current period expires.",
            inter={"diff_scroll": 110.4, "tap1": {"rms_diff": 89.6}, "tap2": {"rms_diff": 98.35}},
            transitions=3, vt_count=6,
        )
        self.assertEqual(ov3, "DEGRADED")

    def test_shimmer_gate_catches_unloaded_feed(self) -> None:
        ov, reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict="PASS_L4_INTERACTIVE",
            ocr_post="YouTube | Q",
            ocr_bg_fg="YouTube | Q",
            inter={"diff_scroll": 0.0, "tap1": {"rms_diff": 23.0}, "tap2": {"rms_diff": 23.0}},
            transitions=2, vt_count=7,
            shimmer_post=True, shimmer_bg_fg=True,
        )
        self.assertEqual(ov, "DEGRADED", reason)

    def test_audit_benchmark_cli_logic(self) -> None:
        entries = [
            {
                "band": "Top 1-100", "rank": 1, "package": "a.tp",
                "raw_verdict": "PASS_L4_INTERACTIVE", "ground_truth": "TP",
                "shot5": "s5_tp", "shot6": "s6_tp",
                "steps": {"first_draw": {"vt_count": 10}, "interact": {"transitions": 3, "diff_scroll": 20.0, "tap1": {"rms_diff": 25.0}, "tap2": {"rms_diff": 15.0}}},
            },
            {
                "band": "Top 1-100", "rank": 2, "package": "b.fp",
                "raw_verdict": "PASS_L4_INTERACTIVE", "ground_truth": "FP_DEGRADED",
                "shot5": "s5_fp", "shot6": "s6_fp",
                "steps": {"first_draw": {"vt_count": 0}, "interact": {"transitions": 2, "diff_scroll": 0.0, "tap1": {"rms_diff": 80.0}, "tap2": {"rms_diff": 0.0}}},
            },
        ]
        cache = {
            "s5_tp": "Home | Trending | Search | Profile | Videos",
            "s6_tp": "Home | Trending | Search | Profile | Videos",
            "s5_fp": "条款与隐私 | 同意我们的使用条款和隐私权政策 | 同意并继续",
            "s6_fp": "条款与隐私 | 同意我们的使用条款和隐私权政策 | 同意并继续",
        }
        partial = ahc.audit_benchmark(entries, cache, include_visual_gates=False)
        self.assertFalse(partial["cake"]["meets_target"])
        rep = ahc.audit_benchmark(entries, cache, include_visual_gates=False,
                                  l1_score=1, l2_score=1, l3_score=1, l1_base_ok=True, l2_zero_fail=True)
        self.assertEqual(rep["confusion"]["tp"], 1)
        self.assertEqual(rep["confusion"]["tn"], 1)
        self.assertEqual(rep["confusion"]["fp"], 0)
        self.assertEqual(rep["confusion"]["fn"], 0)
        self.assertTrue(rep["cake"]["meets_target"])


if __name__ == "__main__":
    unittest.main()
