"""Unit tests for OH host wire-contract symbol diff and behavioral helpers."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "oh_wire_contract", Path(__file__).parents[1] / "probes" / "oh_wire_contract.py"
)
owc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(owc)


class OhWireContractTest(unittest.TestCase):
    def test_parse_readelf_exports(self) -> None:
        sample = """
Symbol table '.dynsym' contains 4 entries:
   Num:    Value          Size Type    Bind   Vis      Ndx Name
     0: 0000000000000000     0 NOTYPE  LOCAL  DEFAULT  UND
     1: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND malloc@LIBC (2)
     2: 0000000000012340    64 FUNC    GLOBAL DEFAULT   12 _ZN4OHOS5Rosen6Window4ShowEv
     3: 0000000000012400    16 FUNC    WEAK   DEFAULT   12 OH_NativeWindow_Create@@OH_10
"""
        syms = owc.parse_readelf_exports(sample)
        self.assertEqual(sorted(syms), ["OH_NativeWindow_Create", "_ZN4OHOS5Rosen6Window4ShowEv"])
        self.assertTrue(syms["OH_NativeWindow_Create"]["default_version"])
        self.assertEqual(syms["OH_NativeWindow_Create"]["version"], "OH_10")
        self.assertEqual(syms["_ZN4OHOS5Rosen6Window4ShowEv"]["size"], 64)

    def test_diff_firmware_manifests_and_required_gate(self) -> None:
        base = {
            "firmware": {
                "libsurface.z.so": {"symbols": {"_ZN4OHOS7Surface4InitEv": {}, "OH_Surface_Create": {}}},
                "libhilog.so": {"symbols": {"HiLogPrint": {}}},
                "libremoved.so": {"symbols": {"OldApi": {}}},
            }
        }
        target = {
            "firmware": {
                "libsurface.z.so": {"symbols": {"OH_Surface_Create": {}, "_ZN4OHOS7Surface5Init2Ev": {}}},
                "libhilog.so": {"symbols": {"HiLogPrint": {}, "HiLogPrintV2": {}}},
            }
        }
        report = owc.diff_firmware_manifests(
            base,
            target,
            required_symbols={"libsurface.z.so": ["OH_Surface_Create", "_ZN4OHOS7Surface4InitEv"]},
        )
        s = report["summary"]
        self.assertEqual(s["common_lib_count"], 2)
        self.assertEqual(s["missing_lib_count"], 1)
        self.assertEqual(s["changed_lib_count"], 2)
        self.assertEqual(s["libs_with_cpp_removals_count"], 1)
        self.assertEqual(s["addition_only_lib_count"], 1)
        self.assertFalse(report["gate_passed"])
        self.assertEqual(len(report["missing_required"]), 1)
        self.assertEqual(report["missing_required"][0]["symbol"], "_ZN4OHOS7Surface4InitEv")

        clean = owc.diff_firmware_manifests(
            base,
            target,
            required_symbols={"libsurface.z.so": ["OH_Surface_Create"], "libhilog.so": ["HiLogPrint"]},
        )
        self.assertTrue(clean["gate_passed"])

    def test_detect_gpu_stack(self) -> None:
        self.assertEqual(owc.detect_gpu_stack("/dev/mali0 /vendor/lib64/libmali.so"), "mali")
        self.assertEqual(owc.detect_gpu_stack("/dev/kgsl-3d0 /vendor/lib64/egl/libEGL_mesa.so"), "mesa-adreno")
        self.assertEqual(owc.detect_gpu_stack(""), "unknown")

    def test_behavioral_contracts_marked_not_implemented_v10_2(self) -> None:
        self.assertGreaterEqual(len(owc.BEHAVIORAL_WIRE_CONTRACTS), 7)
        for c in owc.BEHAVIORAL_WIRE_CONTRACTS:
            self.assertEqual(c["status"], "not_implemented")
            self.assertTrue(c["name"].startswith("oh:behavior:"))


if __name__ == "__main__":
    unittest.main()
