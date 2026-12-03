"""Unit tests for device/l3_fast_gate.py (ADR-0010 Phase 2 parallel L3 fleet runner)."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "l3_fast_gate", Path(__file__).parents[1] / "device" / "l3_fast_gate.py"
)
l3 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(l3)


class L3FastGateTest(unittest.TestCase):
    def test_parse_device_spec(self) -> None:
        d = l3.parse_device_spec("BOARD_A_SERIAL:OP8T:mesa-adreno:oh-native")
        self.assertEqual(d, {"serial": "BOARD_A_SERIAL", "label": "OP8T", "gpu": "mesa-adreno", "mode": "oh-native"})
        d2 = l3.parse_device_spec("BOARD_B_SERIAL")
        self.assertEqual(d2, {"serial": "BOARD_B_SERIAL", "label": "BOARD_B_SERIAL", "gpu": "unknown", "mode": "oh-native"})

    def test_shard_apps_balanced(self) -> None:
        apps = [
            {"package": "a", "size_mb": 900.0},
            {"package": "b", "size_mb": 200.0},
            {"package": "c", "size_mb": 180.0},
            {"package": "d", "size_mb": 100.0},
            {"package": "e", "size_mb": 80.0},
            {"package": "f", "size_mb": 60.0},
        ]
        shards = l3.shard_apps_balanced(apps, 3)
        self.assertEqual(len(shards), 3)
        self.assertEqual(sum(len(s) for s in shards), 6)
        # Heavy 900 MB app gets its own shard while smaller apps balance onto the other two.
        heavy_shard = next(s for s in shards if any(x["package"] == "a" for x in s))
        self.assertEqual(len(heavy_shard), 1)

    def test_select_install_splits_filters_32bit_when_arm64_present(self) -> None:
        names = [
            "com.example.apk",
            "config.arm64_v8a.apk",
            "config.armeabi_v7a.apk",
            "config.x86.apk",
            "config.xxhdpi.apk",
            "config.en.apk",
            "manifest.json",
        ]
        chosen = l3.select_install_splits(names)
        self.assertIn("com.example.apk", chosen)
        self.assertIn("config.arm64_v8a.apk", chosen)
        self.assertIn("config.xxhdpi.apk", chosen)
        self.assertNotIn("config.armeabi_v7a.apk", chosen)
        self.assertNotIn("config.x86.apk", chosen)
        self.assertNotIn("manifest.json", chosen)

    def test_parse_uitest_views(self) -> None:
        tree = {
            "attributes": {"type": "root", "bounds": "[0,0][1080,2400]"},
            "children": [
                {
                    "attributes": {
                        "type": "Button",
                        "id": "btn_agree",
                        "text": "Agree",
                        "clickable": "true",
                        "bounds": "[100,1800][980,1920]",
                    },
                    "children": [],
                }
            ],
        }
        views = l3.parse_uitest_views(tree)
        self.assertTrue(any(v.text == "Agree" and v.clickable for v in views))

    def test_grade_journey_and_android_delta(self) -> None:
        self.assertEqual(
            l3.grade_journey(
                installed=True, pid=123, first_flat=False, visual_screens=3, view_screens=2,
                died_at=None, crashes=[], errors=[], login_gate=[], return_ok=True, hilog_faults=[],
            )[0],
            "works",
        )
        self.assertEqual(
            l3.grade_journey(
                installed=True, pid=123, first_flat=False, visual_screens=1, view_screens=1,
                died_at=None, crashes=[], errors=[], login_gate=["Sign in"], return_ok=True, hilog_faults=[],
            )[0],
            "login-gated",
        )
        self.assertEqual(
            l3.grade_journey(
                installed=True, pid=123, first_flat=False, visual_screens=3, view_screens=3,
                died_at=None, crashes=[], errors=[], login_gate=[], return_ok=True,
                hilog_faults=["OH_ConnJni: ret=201"],
            )[0],
            "degraded",
        )
        self.assertEqual(
            l3.grade_journey(
                installed=True, pid=123, first_flat=False, visual_screens=2, view_screens=2,
                died_at=4.2, crashes=[], errors=[], login_gate=[], return_ok=None, hilog_faults=[],
            )[0],
            "fails",
        )
        self.assertEqual(l3.compute_delta("works", "works"), "parity")
        self.assertEqual(l3.compute_delta("login-gated", "works"), "parity")
        self.assertEqual(l3.compute_delta("fails", "works"), "westlake-gap")
        self.assertEqual(l3.compute_delta("fails", "fails"), "both-fail")
        self.assertEqual(l3.compute_delta("works", None), "no-oracle")
        self.assertEqual(l3.compute_delta("invalid", "works"), "invalid")

    def test_grade_journey_h3_h6_and_invalid_zero_frames(self) -> None:
        # V10-7: 0 screenshots (asleep screen) must be `invalid`, not `degraded`
        g_inv, _ = l3.grade_journey(
            installed=True, pid=123, first_flat=None, visual_screens=0, view_screens=0,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=True, hilog_faults=[],
            shots_captured=0,
        )
        self.assertEqual(g_inv, "invalid")
        # V10-8: failed kill/restore degrades `works`
        g_kr, why_kr = l3.grade_journey(
            installed=True, pid=123, first_flat=False, visual_screens=3, view_screens=2,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=True, hilog_faults=[],
            kill_restore_ok=False, shots_captured=3,
        )
        self.assertEqual(g_kr, "degraded")
        self.assertIn("kill/restore", why_kr)
        # V10-8: high hidden CPU degrades `works`
        g_cpu, why_cpu = l3.grade_journey(
            installed=True, pid=123, first_flat=False, visual_screens=3, view_screens=2,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=True, hilog_faults=[],
            kill_restore_ok=True, hidden_cpu_pct=109.0, shots_captured=3,
        )
        self.assertEqual(g_cpu, "degraded")
        self.assertIn("109.0%", why_cpu)

    def test_parse_android_vt_lines_and_filter_oh_chrome(self) -> None:
        vt = (
            'VT ==== root[0] ====\n'
            'VT android.widget.Button id=btn_ok rect=[100,1800 400x120] c=1 en=1 itm=0 "Continue"\n'
            'VT ==== end ====\n'
        )
        views = l3.parse_android_vt_lines(vt)
        self.assertEqual(len(views), 1)
        self.assertEqual(views[0].text, "Continue")
        self.assertTrue(views[0].clickable)

        oh_only = [
            l3.View("root", "-", 0, 0, 1080, 2400, False, ""),
            l3.View("Text", "-", 20, 10, 120, 40, False, "09:41"),
            l3.View("Text", "-", 920, 10, 80, 40, False, "5G"),
        ]
        self.assertEqual(l3.filter_oh_chrome_views(oh_only, 2400), [])

    def test_attribute_failure_buckets(self) -> None:
        self.assertEqual(l3.attribute_failure("works", "")[0], "none")
        self.assertEqual(l3.attribute_failure("login-gated", "stops at Sign in", login_gate=["Sign in"])[0], "human_step")
        self.assertEqual(
            l3.attribute_failure("degraded", "error dialog", texts=["This app is not available in your country"])[0],
            "region",
        )
        self.assertEqual(
            l3.attribute_failure("fails", "Play Integrity verdict failed", texts=["Device is not certified"])[0],
            "policy",
        )
        self.assertEqual(
            l3.attribute_failure("fails", "native crash", crashes=["cppcrash-1: SIGSEGV"])[0],
            "gap",
        )

    def test_bisect_gate_locates_exact_first_bad(self) -> None:
        import bisect_gate as bg

        commits = [f"c{i}" for i in range(10)]
        # c0..c5 pass, c6..c9 fail
        res = bg.bisect_sequence(commits, lambda c: (int(c[1:]) < 6, f"checked {c}"), verify_endpoints=True)
        self.assertEqual(res["status"], "located")
        self.assertEqual(res["last_good"], "c5")
        self.assertEqual(res["first_bad"], "c6")
        self.assertLessEqual(res["probes_run"], 6)

    def test_build_scorecard_and_markdown(self) -> None:
        results = [
            {
                "package": "com.foo",
                "device": {"label": "OP8T", "gpu": "mesa-adreno", "fw": "OpenHarmony-7.0.0.38"},
                "primary_cluster": "flutter",
                "clusters": ["flutter", "gms_core"],
                "tier": 2,
                "grade": "works",
                "why": "",
                "steps": {
                    "launch": {"cold_start_s": 2.1, "rss_kb": 120000},
                    "explore": {"visual_screens": 3, "view_screens": 2},
                    "return": {"ok": True, "hidden_cpu_pct": 0.5},
                },
                "crashes": [],
            },
            {
                "package": "com.bar",
                "device": {"label": "D600", "gpu": "mali", "fw": "OpenHarmony-6.1.0.31"},
                "primary_cluster": "unity",
                "clusters": ["unity"],
                "tier": 3,
                "grade": "fails",
                "why": "process died at 5.0s",
                "steps": {"launch": {"cold_start_s": 4.0}, "explore": {"visual_screens": 1, "view_screens": 0}},
                "crashes": ["cppcrash-1"],
            },
        ]
        sc = l3.build_scorecard(
            results,
            {"populated_cluster_count": 3},
            android_oracle={"com.foo": "works", "com.bar": "works"},
        )
        self.assertEqual(sc["grades"], {"works": 1, "fails": 1})
        self.assertEqual(sc["deltas"], {"parity": 1, "westlake-gap": 1})
        self.assertIn("mesa-adreno", sc["by_gpu"])
        self.assertIn("mali", sc["by_gpu"])
        md = l3.render_markdown(sc)
        self.assertIn("# Westlake L3 Cluster-Derived Fast-Gate Scorecard", md)
        self.assertIn("com.foo", md)
        self.assertIn("com.bar", md)

    def test_detect_runtime_policy_hits_v10_4(self) -> None:
        clean = l3.detect_runtime_policy_hits(["normal log line"], ["Sign in"])
        self.assertFalse(clean["any_hit"])
        self.assertFalse(clean["widevine_drm"])
        self.assertFalse(clean["play_integrity"])
        self.assertFalse(clean["anti_tamper"])

        hit = l3.detect_runtime_policy_hits(
            [
                "MediaDrm: creating session for edef8ba9-79d6-4ace-a3c8-27dcd51d21ed",
                "PlayIntegrity: StandardIntegrityManager token requested",
                "LicenseClient: pairip check failed",
            ]
        )
        self.assertTrue(hit["any_hit"])
        self.assertTrue(hit["widevine_drm"])
        self.assertTrue(hit["play_integrity"])
        self.assertTrue(hit["anti_tamper"])
        self.assertEqual(len(hit["samples"]), 3)

    def test_parse_faultlog_entry_tombstone_and_sysfreeze(self) -> None:
        tombstone = (
            "Cmdline: com.taobao.taobao\n"
            "pid: 20463, tid: 20500\n"
            "signal 6 (SIGABRT), code -6 (SI_TKILL)\n"
            "backtrace:\n"
            "      #00 pc 0000000000076cf8  /system/android/lib64/libc.so (abort+156)\n"
            "      #04 pc 0000000000734404  /system/android/lib64/libhwui.so (EglManager::swapBuffers+260)\n"
        )
        p1 = l3.parse_faultlog_entry("/data/log/faultlog/temp/stacktrace-20463-1796278712220", tombstone)
        self.assertEqual(p1["kind"], "stacktrace")
        self.assertEqual(p1["process"], "com.taobao.taobao")
        self.assertEqual(p1["pid"], "20463")
        self.assertIn("SIGABRT", p1["reason"])
        self.assertIn("EglManager::swapBuffers", p1["top_frame"])

        sysfreeze = (
            "Module name:com.discord\n"
            "Pid:16457\n"
            "Reason:LIFECYCLE_TIMEOUT\n"
            "STRINGID:LIFECYCLE_TIMEOUT\n"
        )
        p2 = l3.parse_faultlog_entry("/data/log/faultlog/faultlogger/sysfreeze-com.discord-1.log", sysfreeze)
        self.assertEqual(p2["kind"], "sysfreeze")
        self.assertEqual(p2["process"], "com.discord")
        self.assertEqual(p2["reason"], "LIFECYCLE_TIMEOUT")

    def test_classify_root_causes_known_and_new(self) -> None:
        r_egl = {
            "grade": "fails",
            "why": "process died at 10.1s from launch",
            "crashes": ["stacktrace-1 | com.taobao.taobao | signal 6 (SIGABRT) | EglManager::swapBuffers"],
            "background_crashes": ["stacktrace-2 | com.google.android.gms.unstable | SensorManager::assertStateLocked"],
        }
        rcs = l3.classify_root_causes(r_egl)
        self.assertIn("RC-01:egl-bad-native-window", rcs)
        self.assertIn("RC-03:bg-gms-libsensor-abort", rcs)

        r_new = {
            "grade": "fails",
            "why": "process died at 8.0s from launch",
            "crashes": [],
            "hilog_faults": ["FATAL EXCEPTION: java.lang.IllegalArgumentException: bad arg"],
        }
        self.assertEqual(l3.classify_root_causes(r_new), ["NEW-RC:IllegalArgumentException"])

        r_appops = {
            "grade": "fails",
            "why": "process died at 9.7s from launch",
            "crashes": [],
            "hilog_faults": ["java.lang.SecurityException: Package com.facebook.lite does not belong to 20010154"],
        }
        self.assertIn("RC-17:appops-uid-package-mismatch", l3.classify_root_causes(r_appops))

        r_drm = {
            "grade": "fails",
            "why": "process died at 10.7s from launch",
            "crashes": [],
            "hilog_faults": ["java.lang.IllegalArgumentException: Failed to query crypto scheme support", "at android.media.MediaDrm.isCryptoSchemeSupported"],
        }
        self.assertIn("RC-23:mediadrm-query-throw", l3.classify_root_causes(r_drm))

        r_winid = {
            "grade": "fails",
            "why": "process died at 9.9s from launch",
            "crashes": [],
            "hilog_faults": ["NullPointerException: WindowId.equals(Object) on null at androidx.transition.j0.equals(WindowIdApi18.java:11)"],
        }
        self.assertIn("RC-21:window-id-null", l3.classify_root_causes(r_winid))

        r_view_web = {
            "grade": "fails",
            "why": "process died at 11.2s from launch",
            "crashes": [],
            "hilog_faults": [
                "android.content.ActivityNotFoundException: No Activity found to handle Intent { act=android.intent.action.VIEW dat=https://www.amazon.com/ }"
            ],
        }
        self.assertEqual(l3.classify_root_causes(r_view_web), ["RC-25:intent-view-web-missing"])

        r_sqlite = {
            "grade": "fails",
            "why": "process died at 9.4s from launch",
            "crashes": [
                "stacktrace-1472 | com.zyhwplatform.shortplay | signal 6 (SIGABRT) | scudo::reportMisalignedPointer / sqlite3_free"
            ],
            "hilog_faults": [],
        }
        self.assertEqual(l3.classify_root_causes(r_sqlite), ["RC-26:libsqlite-scudo-abort"])

        r_ttcrypto = {
            "grade": "fails",
            "why": "process died at 8.5s from launch",
            "crashes": [
                "cppcrash-23968 | com.zhiliaoapp.musically | signal 11 (SIGSEGV) | libttcrypto.so"
            ],
            "hilog_faults": [],
        }
        self.assertEqual(l3.classify_root_causes(r_ttcrypto), ["RC-27:mali-libttcrypto-segv"])

        r_pairip = {
            "grade": "fails",
            "why": "process died at 4.0s from launch",
            "crashes": [],
            "hilog_faults": [],
            "runtime_policy_hits": {"any_hit": True, "anti_tamper": True},
        }
        self.assertEqual(l3.classify_root_causes(r_pairip), ["POLICY:pairip-or-anti-tamper"])

        sig35 = l3.parse_faultlog_entry(
            "/data/log/faultlog/temp/stacktrace-123-1",
            "Cmdline: com.foo\npid: 123\nsignal 35 (<debuggerd signal>), code -2 (SI_TIMER)\n",
        )
        self.assertTrue(sig35["non_fatal_sample"])


if __name__ == "__main__":
    unittest.main()
