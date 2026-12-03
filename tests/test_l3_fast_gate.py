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
        d = l3.parse_device_spec("e0c007f1:OP8T:mesa-adreno:oh-native")
        self.assertEqual(d, {"serial": "e0c007f1", "label": "OP8T", "gpu": "mesa-adreno", "mode": "oh-native"})
        d2 = l3.parse_device_spec("5cdbf6af")
        self.assertEqual(d2, {"serial": "5cdbf6af", "label": "5cdbf6af", "gpu": "unknown", "mode": "oh-native"})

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


if __name__ == "__main__":
    unittest.main()
