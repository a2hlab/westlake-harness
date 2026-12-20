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

    def test_parse_aa_wms_and_audio_helpers(self) -> None:
        aa = "    bundle name [com.example.app]\n    ability name [Main]\n    state #FOREGROUND\n"
        self.assertEqual(owc.parse_aa_bundle_state(aa, "com.example.app"), "FOREGROUND")
        self.assertEqual(owc.parse_aa_bundle_state(aa, "com.other"), "absent")

        wms = (
            "WindowName DisplayId Pid WinId Type Mode Flag ZOrder\n"
            "com.example.app0 0 1234 42 1 1 0 100 [0 0 1080 2400]\n"
        )
        rows = owc.parse_wms_windows(wms)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["window_name"], "com.example.app0")
        self.assertEqual(rows[0]["z_order"], "100")

        a3009 = "Output devices:\n  SPEAKER id=1 role=output\nInput devices:\n  MIC id=2 role=input\n"
        devs = owc.parse_oh_audio_devices(a3009)
        self.assertIn("SPEAKER", devs["outputs"])
        self.assertIn("MIC", devs["inputs"])

    def test_evaluate_behavioral_from_l2_catches_real_failures(self) -> None:
        l2 = {
            "results": [
                {"probe": "dialog-before-window", "passed": True, "verdict": "2 pass"},
                {"probe": "wms-contracts", "passed": True, "verdict": "7 pass, 1 absent"},
                {"probe": "wms-contracts/wms:w4-01-overlay-fail-closed", "passed": True, "verdict": "PASS"},
                {"probe": "gl-contracts", "passed": False, "verdict": "textureview-frames 0x300b"},
                {"probe": "framework-contracts/svc:audio", "passed": False, "verdict": "FAIL outputs=0"},
                {"probe": "media-contracts", "passed": False, "verdict": "2 pass, 7 fail"},
                {"probe": "media-contracts/media:decode-hw", "passed": False, "verdict": "FAIL"},
            ]
        }
        checks = {
            c["name"]: c
            for c in owc.evaluate_behavioral_from_l2(
                l2,
                audio_devices={"outputs": ["SPEAKER"], "inputs": ["MIC"]},
                live_wms_active=1,
                live_wms_leaked=0,
                live_wms_sample="win=app0(z=100)",
            )
        }
        self.assertTrue(checks["oh:behavior:window-stacking-order"]["passed"])
        self.assertTrue(checks["oh:behavior:session-connect-and-teardown"]["passed"])
        self.assertFalse(checks["oh:behavior:native-window-swapchain-fence"]["passed"])
        self.assertFalse(checks["oh:behavior:ohaudio-stream-lifecycle"]["passed"])
        self.assertFalse(checks["oh:behavior:avcodec-surface-decode"]["passed"])

        # Missing L2 results must NEVER produce fake passes
        empty_checks = owc.evaluate_behavioral_from_l2(None)
        self.assertTrue(all(not c["passed"] and c["status"] == "not_run" for c in empty_checks))

    def test_ohaudio_lifecycle_accepts_media_contracts_when_framework_not_run(self) -> None:
        l2_media_only = {
            "results": [
                {"probe": "media-contracts", "passed": True, "verdict": "15 pass"},
                {"probe": "media-contracts/media:audio-44100-48000-stutter-gate", "passed": True, "verdict": "PASS"},
            ]
        }
        checks = {
            c["name"]: c
            for c in owc.evaluate_behavioral_from_l2(
                l2_media_only, audio_devices={"outputs": ["SPEAKER"], "inputs": ["MIC"]}
            )
        }
        self.assertTrue(checks["oh:behavior:ohaudio-stream-lifecycle"]["passed"])
        self.assertTrue(checks["oh:behavior:audio-44100-48000-stutter-gate"]["passed"])

        # If framework-contracts ran and aborted, it MUST still fail even if media-contracts passed.
        l2_fw_abort = {
            "results": [
                {"probe": "framework-contracts", "passed": False, "verdict": "aborted"},
                {"probe": "media-contracts/media:audio-44100-48000-stutter-gate", "passed": True, "verdict": "PASS"},
            ]
        }
        checks_abort = {
            c["name"]: c
            for c in owc.evaluate_behavioral_from_l2(
                l2_fw_abort, audio_devices={"outputs": ["SPEAKER"], "inputs": ["MIC"]}
            )
        }
        self.assertFalse(checks_abort["oh:behavior:ohaudio-stream-lifecycle"]["passed"])


if __name__ == "__main__":
    unittest.main()
