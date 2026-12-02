"""Unit tests for ADR-0010 L1.1 NDK .map.txt export gate & dual-header parity helpers."""

from __future__ import annotations

import unittest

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
