"""Automated benchmark & harness script-hygiene regression guards (r6d).

Enforces `benchmark/CONSOLIDATION_POLICY.md` so one-off `prepare.py` / `collect.py`
script sprawl cannot creep back into `benchmark/` and keeps `device/l4_functional_journeys.py`
modularized behind `device/l4_journeys/`.
"""
from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts" / "lab"))
import experiment_common as ec  # noqa: E402


class TestBenchmarkHygiene(unittest.TestCase):
    def test_no_historical_script_sprawl_in_benchmark(self) -> None:
        bm = REPO / "benchmark"
        py_files = list(bm.rglob("*.py"))
        self.assertLessEqual(
            len(py_files),
            105,
            f"benchmark/**/*.py grew back to {len(py_files)} (cap=105); put reusable logic in harness/ or device/",
        )
        prepare_files = [p for p in py_files if p.name == "prepare.py"]
        collect_files = [p for p in py_files if p.name == "collect.py"]
        self.assertEqual(len(prepare_files), 0, f"Unexpected prepare.py in benchmark/: {prepare_files[:5]}")
        self.assertLessEqual(len(collect_files), 2, f"Unexpected collect.py in benchmark/: {collect_files[:5]}")

    def test_no_new_python_scripts_in_post_2026_10_benchmark_dirs(self) -> None:
        bm = REPO / "benchmark"
        offenders: list[str] = []
        for p in bm.rglob("*.py"):
            top = p.relative_to(bm).parts[0]
            m = re.match(r"^(\d{4})-(\d{2})", top)
            if m and (int(m.group(1)), int(m.group(2))) > (2026, 10):
                offenders.append(str(p.relative_to(REPO)))
        self.assertEqual(
            offenders,
            [],
            f"New benchmark experiments must store configs/evidence only (no .py scripts): {offenders}",
        )

    def test_l4_functional_journeys_stays_modular_facade(self) -> None:
        facade = REPO / "device" / "l4_functional_journeys.py"
        lines = facade.read_text(encoding="utf-8").splitlines()
        self.assertLess(
            len(lines),
            300,
            f"device/l4_functional_journeys.py grew to {len(lines)} lines; keep journeys inside device/l4_journeys/",
        )
        pkg_dir = REPO / "device" / "l4_journeys"
        for required in ("__init__.py", "common.py", "core_apps.py", "hk_regional.py", "extended_apps.py", "registry.py"):
            self.assertTrue((pkg_dir / required).is_file(), f"Missing modular journey file: {required}")

    def test_experiment_common_freeze_and_pin_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sample = root / "artifact.json"
            ec.atomic_write_json(sample, {"a": 1, "b": "ok"})
            pins = ec.collect_file_pins([sample], repo_root=root)
            self.assertEqual(len(pins), 1)
            self.assertTrue(pins[0]["path"].startswith("$REPO/"))
            ok, errs = ec.verify_file_pins(pins, repo_root=root)
            self.assertTrue(ok, errs)

            frozen = ec.freeze_record({"pkg": "com.example.app", "verdict": "PREDICT_PASS"}, digest_key="forecast_sha256")
            self.assertTrue(ec.verify_frozen_record(frozen, digest_key="forecast_sha256"))
            tampered = dict(frozen)
            tampered["verdict"] = "PREDICT_FAIL"
            self.assertFalse(ec.verify_frozen_record(tampered, digest_key="forecast_sha256"))


if __name__ == "__main__":
    unittest.main()
