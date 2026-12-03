"""Unit tests for ADR-0010 L1.1 NDK .map.txt export gate & dual-header parity helpers."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from westlake_gap import abi_gate


SAMPLE_MAP = """
LIBC {
  global:
    __errno;
    __arm_only_sym; # arm
    __arm64_sym; # arm64 introduced=21
    __future_sym; # introduced=36
    __priv_sym; # platform-only
    environ; # var
  local:
    *;
};

LIBC_N {
  global:
    scandir64; # introduced=24
} LIBC;
"""


class AbiGateTests(unittest.TestCase):
    def test_parse_map_txt_filters_arch_api_and_platform_only(self) -> None:
        parsed = abi_gate.parse_map_txt(SAMPLE_MAP, arch="arm64", api_level=33)
        sv = parsed["symbol_versions"]
        self.assertEqual(sv["__errno"], "LIBC")
        self.assertEqual(sv["__arm64_sym"], "LIBC")
        self.assertEqual(sv["environ"], "LIBC")
        self.assertEqual(sv["scandir64"], "LIBC_N")
        self.assertNotIn("__arm_only_sym", sv)
        self.assertNotIn("__future_sym", sv)
        self.assertNotIn("__priv_sym", sv)
        self.assertIn("__future_sym", parsed["future_versions"]["LIBC"])

    def test_evaluate_export_gate_against_deployed_manifest_and_baseline(self) -> None:
        gate = {
            "api_level": 35,
            "libraries": {
                "libc.so": {"symbols": ["malloc", "free", "arc4random"]},
                "libm.so": {"symbols": ["sin", "cos"]},
            },
        }
        with tempfile.TemporaryDirectory() as td:
            mpath = Path(td) / "deployed.json"
            mpath.write_text(json.dumps({"firmware": {
                "libc.so": {"exports": ["malloc", "free"]},
                "libm.so": {"exports": ["sin", "cos"]},
            }}))
            ev = abi_gate.evaluate_export_gate(gate, deployed_manifests=[mpath])
            self.assertEqual(ev["status"], "evaluated")
            self.assertEqual(ev["missing_symbols_total"], 1)
            self.assertFalse(ev["gate_passed"])
            self.assertEqual(ev["per_library"]["libc.so"]["missing_symbols"], ["arc4random"])

            # Ratchet against baseline missing the same symbol passes; losing `free` fails.
            mpath2 = Path(td) / "deployed2.json"
            mpath2.write_text(json.dumps({"firmware": {
                "libc.so": {"exports": ["malloc"]},
                "libm.so": {"exports": ["sin", "cos"]},
            }}))
            ev_same = abi_gate.evaluate_export_gate(gate, deployed_manifests=[mpath], baseline_eval=ev)
            self.assertTrue(ev_same["gate_passed"])
            ev_reg = abi_gate.evaluate_export_gate(gate, deployed_manifests=[mpath2], baseline_eval=ev)
            self.assertFalse(ev_reg["gate_passed"])
            self.assertEqual(ev_reg["new_missing_symbols"], ["libc.so:free"])

    def test_audit_divergence_translations_flags_untranslated_v11_4(self) -> None:
        parity = {
            "divergences": [
                {"category": "sysconf", "name": "_SC_PAGESIZE", "bionic": 39, "musl": 30},
                {"category": "confstr", "name": "_CS_PATH", "bionic": None, "musl": 0},
                {"category": "netdb", "name": "AI_NUMERICSERV", "bionic": 8, "musl": 1024},
                {"category": "netdb", "name": "EAI_NONAME", "bionic": 8, "musl": -2},
                {"category": "layout", "name": "offsetof(struct addrinfo, ai_addr)", "bionic": 32, "musl": 24},
            ]
        }
        with tempfile.TemporaryDirectory() as td:
            shim = Path(td) / "shim.c"
            shim.write_text("long sysconf(int name) { return 0; }\nint getaddrinfo(void) { return 0; }\n")
            audit = abi_gate.audit_divergence_translations(parity, shim_sources=[shim])
            self.assertFalse(audit["gate_passed"])
            self.assertEqual(audit["translated_count"], 2)
            self.assertEqual(audit["untranslated_count"], 3)
            self.assertEqual(sorted(audit["untranslated_names"]), ["AI_NUMERICSERV", "EAI_NONAME", "_CS_PATH"])

    def test_render_parity_markdown(self) -> None:
        parity = {
            "arch": "aarch64",
            "total_checks": 2,
            "matched": 1,
            "diverged": 1,
            "by_category": {"layout": {"matched": 1, "diverged": 1}},
            "divergences": [{"category": "layout", "name": "offsetof(struct addrinfo, ai_addr)", "bionic": 32, "musl": 24}],
        }
        md = abi_gate.render_parity_markdown(parity)
        self.assertIn("offsetof(struct addrinfo, ai_addr)", md)
        self.assertIn("`32`", md)
        self.assertIn("`24`", md)


if __name__ == "__main__":
    unittest.main()
