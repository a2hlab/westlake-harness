"""Unit tests for ADR-0010 L1 scanner extensions and L3 cluster-derived fast-gate selector."""

from __future__ import annotations

import struct
import unittest
from pathlib import Path

from westlake_gap import app_matrix, scanner


def _build_minimal_elf64(pt_load_align: int, pt_tls_memsz: int = 0, df_static_tls: bool = False) -> bytes:
    """Build a minimal valid 64-bit little-endian AArch64 ELF with PT_LOAD, optional PT_TLS, and DT_FLAGS."""
    ehdr_size = 64
    phdr_size = 56
    shdr_size = 64

    phdrs: list[bytes] = []
    # PT_LOAD (type=1)
    phdrs.append(
        struct.pack(
            "<IIQQQQQQ",
            1,  # p_type = PT_LOAD
            5,  # p_flags = PF_R | PF_X
            0,  # p_offset
            0,  # p_vaddr
            0,  # p_paddr
            0x200,  # p_filesz
            0x200,  # p_memsz
            pt_load_align,
        )
    )
    if pt_tls_memsz > 0:
        phdrs.append(
            struct.pack(
                "<IIQQQQQQ",
                7,  # p_type = PT_TLS
                4,  # p_flags = PF_R
                0,
                0,
                0,
                pt_tls_memsz // 2,
                pt_tls_memsz,
                16,
            )
        )

    dyn_entries = []
    if df_static_tls:
        dyn_entries.append(struct.pack("<qQ", 30, 0x10))  # DT_FLAGS = DF_STATIC_TLS
    dyn_entries.append(struct.pack("<qQ", 0, 0))  # DT_NULL
    dyn_blob = b"".join(dyn_entries)
    shstrtab = b"\x00.dynamic\x00.shstrtab\x00"

    phoff = ehdr_size
    dyn_off = phoff + len(phdrs) * phdr_size
    shstr_off = dyn_off + len(dyn_blob)
    shoff = (shstr_off + len(shstrtab) + 7) & ~7
    pad = b"\x00" * (shoff - (shstr_off + len(shstrtab)))

    # Sections: 0=NULL, 1=.dynamic (SHT_DYNAMIC=6), 2=.shstrtab (SHT_STRTAB=3)
    shdrs = [
        b"\x00" * shdr_size,
        struct.pack(
            "<IIQQQQIIQQ",
            1,  # sh_name -> ".dynamic"
            6,  # SHT_DYNAMIC
            3,  # SHF_WRITE | SHF_ALLOC
            0,
            dyn_off,
            len(dyn_blob),
            2,  # sh_link -> .shstrtab (SHT_STRTAB)
            0,
            8,
            16,
        ),
        struct.pack(
            "<IIQQQQIIQQ",
            10,  # sh_name -> ".shstrtab"
            3,  # SHT_STRTAB
            0,
            0,
            shstr_off,
            len(shstrtab),
            0,
            0,
            1,
            0,
        ),
    ]

    e_ident = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        e_ident,
        3,  # ET_DYN
        183,  # EM_AARCH64
        1,  # EV_CURRENT
        0,
        phoff,
        shoff,
        0,
        ehdr_size,
        phdr_size,
        len(phdrs),
        shdr_size,
        len(shdrs),
        2,  # e_shstrndx
    )
    return ehdr + b"".join(phdrs) + dyn_blob + shstrtab + pad + b"".join(shdrs)


class ScannerL1SignalsTest(unittest.TestCase):
    def test_elf_16k_alignment_and_static_tls(self) -> None:
        elf_4k = _build_minimal_elf64(pt_load_align=4096, pt_tls_memsz=128, df_static_tls=True)
        sig_4k = scanner.elf_page_and_tls_signals(elf_4k)
        self.assertEqual(sig_4k["pt_load_min_align"], 4096)
        self.assertFalse(sig_4k["page_size_16k_aligned"])
        self.assertTrue(sig_4k["has_df_static_tls"])
        self.assertEqual(sig_4k["pt_tls_memsz"], 128)
        self.assertEqual(sig_4k["pt_tls_align"], 16)

        elf_16k = _build_minimal_elf64(pt_load_align=16384, pt_tls_memsz=0, df_static_tls=False)
        sig_16k = scanner.elf_page_and_tls_signals(elf_16k)
        self.assertEqual(sig_16k["pt_load_min_align"], 16384)
        self.assertTrue(sig_16k["page_size_16k_aligned"])
        self.assertFalse(sig_16k["has_df_static_tls"])
        self.assertEqual(sig_16k["pt_tls_memsz"], 0)

    def test_libc_version_api_mapping_and_import_versions(self) -> None:
        self.assertEqual(scanner.libc_version_api_level("LIBC_N"), 24)
        self.assertEqual(scanner.libc_version_api_level("LIBC_S"), 31)
        self.assertEqual(scanner.libc_version_api_level("LIBC_35"), 35)
        self.assertIsNone(scanner.libc_version_api_level("LIBBINDER_NDK"))
        text = (
            "   10: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND __system_property_read_callback@LIBC_O (2)\n"
            "   11: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND arc4random@LIBC (2)\n"
            "   12: 0000000000000000     0 FUNC    GLOBAL DEFAULT  UND android_fdsan_exchange_owner_tag@LIBC_Q (3)\n"
        )
        parsed = scanner.import_versions(text)
        self.assertEqual(parsed["import_version_tags"], ["LIBC", "LIBC_O", "LIBC_Q"])
        self.assertEqual(parsed["max_libc_version_api"], 29)

    def test_32bit_only_and_foreign_process_provider_audit(self) -> None:
        self.assertTrue(scanner.is_32bit_only_abis(["armeabi-v7a"]))
        self.assertFalse(scanner.is_32bit_only_abis(["armeabi-v7a", "arm64-v8a"]))
        self.assertFalse(scanner.is_32bit_only_abis([]))

        foreign = [
            {"name": "com.meta.InDexProvider", "process": ":push", "authorities": "a"},
            {"name": "com.meta.MissingNotifProvider", "process": ":notification", "authorities": "b"},
        ]
        audit = scanner.foreign_process_provider_audit(foreign, {"Lcom/meta/InDexProvider;"})
        self.assertEqual(audit["total"], 2)
        self.assertEqual(audit["in_dex"], 1)
        self.assertEqual(audit["dex_absent_count"], 1)
        self.assertEqual(audit["dex_absent"][0]["name"], "com.meta.MissingNotifProvider")

    def test_compat_contracts_probe_apk_detected_by_fast_scan(self) -> None:
        apk = Path(__file__).parents[1] / "probes" / "compat-contracts" / "out" / "compat-contracts-probe.apk"
        if not apk.exists():
            self.skipTest("compat-contracts-probe.apk not built")
        rec = app_matrix.fast_scan_apk(apk)
        self.assertEqual(rec["package"], "org.westlake.probe.compat")
        self.assertEqual(rec["foreign_process_provider_audit"]["dex_absent_count"], 1)
        self.assertIn("foreign_dex_absent_provider", rec["platform_signals"]["clusters"])


class AppMatrixSelectionTest(unittest.TestCase):
    def _make_record(
        self,
        pkg: str,
        rank: int,
        clusters: list[str],
        abis: list[str] | None = None,
        page_16k: bool = True,
        static_tls: bool = False,
        play_integrity: bool = False,
        packers: list[str] | None = None,
        dex_absent: int = 0,
    ) -> dict:
        abis = ["arm64-v8a"] if abis is None else abis
        return {
            "package": pkg,
            "filename": f"{pkg}.apk",
            "rank": rank,
            "manifest_available": True,
            "split_count": 2 if "multi_split_arm64" in clusters else 1,
            "min_sdk": 26,
            "target_sdk": 34,
            "foreign_process_provider_audit": {
                "total": dex_absent,
                "in_dex": 0,
                "dex_absent_count": dex_absent,
                "dex_absent": [{"process": ":notification"}] * dex_absent,
            },
            "platform_signals": {
                "available_abis": abis,
                "arm64_available": "arm64-v8a" in abis,
                "is_32bit_only": scanner.is_32bit_only_abis(abis),
                "page_size_16k_ready": page_16k,
                "non_16k_arm64_elf_count": 0 if page_16k else 1,
                "static_tls_elf_count": 1 if static_tls else 0,
                "max_pt_tls_memsz": 256 if static_tls else 0,
                "import_version_tags": ["LIBC", "LIBC_P"],
                "max_libc_version_api": 28,
                "min_sdk": 26,
                "target_sdk": 34,
                "policy_walls": {
                    "play_integrity": play_integrity,
                    "widevine_drm": False,
                    "anti_cheat_or_packer": packers or [],
                },
                "clusters": clusters,
            },
            "tier": 2,
        }

    def test_summary_and_cluster_fast_gate_exclude_32bit_and_prefer_clean_high_rank(self) -> None:
        records = [
            self._make_record("com.legacy.arm32", 1, ["unity"], abis=["armeabi-v7a"]),
            self._make_record("com.unity.packed", 2, ["unity"], packers=["tersafe"]),
            self._make_record("com.unity.clean", 5, ["unity", "native_audio_media"], page_16k=False),
            self._make_record("com.flutter.app", 3, ["flutter", "gms_core"], static_tls=True),
            self._make_record("com.meta.social", 4, ["meta_superpack", "foreign_dex_absent_provider"], dex_absent=1),
            self._make_record("com.browser.gecko", 6, ["geckoview", "multi_split_arm64"]),
        ]
        summary = app_matrix.summarize_corpus(records)
        self.assertEqual(summary["total_apps"], 6)
        self.assertEqual(summary["abi_breakdown"]["is_32bit_only"]["count"], 1)
        self.assertEqual(summary["page_size_16k"]["non_16k_apps"], 1)
        self.assertEqual(summary["static_tls"]["apps_with_df_static_tls"], 1)
        self.assertEqual(summary["foreign_process_providers"]["apps_with_dex_absent_foreign_providers"], 1)

        gate = app_matrix.select_cluster_fast_gate(records, per_cluster=1, max_apps=10)
        selected_pkgs = [app["package"] for app in gate["apps"]]
        self.assertNotIn("com.legacy.arm32", selected_pkgs)
        self.assertIn("com.unity.clean", selected_pkgs)
        self.assertNotIn("com.unity.packed", selected_pkgs)
        self.assertIn("com.flutter.app", selected_pkgs)
        self.assertIn("com.meta.social", selected_pkgs)
        self.assertIn("com.browser.gecko", selected_pkgs)
        self.assertEqual(gate["uncovered_clusters"], [])


if __name__ == "__main__":
    unittest.main()
