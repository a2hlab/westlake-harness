"""Corpus-wide static matrix, exclusion metrics, and cluster-derived L3 fast-gate selector.

Implements ADR-0010 Layer 1.3 (extended corpus inventory) and Layer 3 (cluster-derived
reference set) directly inside ``westlake_gap`` using ``scanner.py`` primitives.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import io
import json
import struct
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from .native import abi_from_archive_name
from .scanner import (
    _feature_splits,
    _inner_zip,
    _ordered_inner_apks,
    _parse_int,
    dex_blobs,
    elf_page_and_tls_signals,
    extract_platform_signals,
    foreign_process_provider_audit,
    is_32bit_only_abis,
    libc_version_api_level,
    provider_manifests,
    quiet_androguard,
    utc_now,
    write_json,
)

# Ordered from most specialized to broadest so the greedy selector satisfies rare engine/loader
# clusters first before filling general clusters.
FAST_GATE_CLUSTER_ORDER = (
    "geckoview",
    "flutter",
    "react_native",
    "unity",
    "unreal",
    "cocos",
    "meta_superpack",
    "foreign_dex_absent_provider",
    "gms_maps",
    "play_billing",
    "gms_core",
    "multi_split_arm64",
    "camera2",
    "native_audio_media",
    "compose",
    "chromium_webview",
    "view_classic",
)


def _read_uleb128(data: bytes, offset: int) -> tuple[int, int]:
    result = 0
    shift = 0
    pos = offset
    end = len(data)
    while pos < end:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            break
        shift += 7
    return result, pos


def dex_class_and_type_sets(blob: bytes) -> tuple[set[str], set[str]]:
    """Fast pure-binary DEX parser returning (defined_classes, referenced_types).

    Parses only the DEX header, string_ids, type_ids, and class_defs tables (no bytecode
    decoding), running ~50x faster than full Androguard analysis for corpus-scale classification.
    """
    if len(blob) < 112 or not blob.startswith(b"dex\n"):
        return set(), set()
    (
        string_ids_size,
        string_ids_off,
        type_ids_size,
        type_ids_off,
        _proto_size,
        _proto_off,
        _field_size,
        _field_off,
        _method_size,
        _method_off,
        class_defs_size,
        class_defs_off,
    ) = struct.unpack_from("<12I", blob, 56)

    if string_ids_off + string_ids_size * 4 > len(blob):
        return set(), set()
    if type_ids_off + type_ids_size * 4 > len(blob):
        return set(), set()
    if class_defs_off + class_defs_size * 32 > len(blob):
        return set(), set()

    string_offs = struct.unpack_from(f"<{string_ids_size}I", blob, string_ids_off)
    type_str_idxs = struct.unpack_from(f"<{type_ids_size}I", blob, type_ids_off)

    str_cache: dict[int, str] = {}

    def get_string(idx: int) -> str:
        cached = str_cache.get(idx)
        if cached is not None:
            return cached
        if idx >= string_ids_size:
            return ""
        off = string_offs[idx]
        if off >= len(blob):
            return ""
        _utf16_len, start = _read_uleb128(blob, off)
        nul = blob.find(b"\x00", start)
        if nul < 0:
            return ""
        text = blob[start:nul].decode("utf-8", "replace")
        str_cache[idx] = text
        return text

    type_names: list[str] = [get_string(sidx) for sidx in type_str_idxs]
    referenced = {name for name in type_names if name.startswith("L") and name.endswith(";")}
    defined: set[str] = set()
    for i in range(class_defs_size):
        class_idx = struct.unpack_from("<I", blob, class_defs_off + i * 32)[0]
        if class_idx < type_ids_size:
            name = type_names[class_idx]
            if name.startswith("L") and name.endswith(";"):
                defined.add(name)
    return defined, referenced


def _parse_elf_fast(data: bytes) -> dict[str, Any]:
    """Single-pass ELF parser returning PT_LOAD alignment, PT_TLS/DF_STATIC_TLS, and version tags."""
    try:
        from elftools.elf.dynamic import DynamicSection
        from elftools.elf.elffile import ELFFile
        from elftools.elf.gnuversions import GNUVerNeedSection

        elf = ELFFile(io.BytesIO(data))
        load_aligns: list[int] = []
        pt_tls_memsz = 0
        pt_tls_filesz = 0
        pt_tls_align = 0
        for seg in elf.iter_segments():
            seg_type = seg["p_type"]
            if seg_type == "PT_LOAD":
                load_aligns.append(int(seg["p_align"]))
            elif seg_type == "PT_TLS":
                pt_tls_memsz = int(seg["p_memsz"])
                pt_tls_filesz = int(seg["p_filesz"])
                pt_tls_align = int(seg["p_align"])

        has_df_static_tls = False
        tags: set[str] = set()
        for sec in elf.iter_sections():
            if isinstance(sec, DynamicSection):
                try:
                    for tag in sec.iter_tags():
                        if tag.entry.d_tag == "DT_FLAGS" and (int(tag.entry.d_val) & 0x10):
                            has_df_static_tls = True
                            break
                except Exception:
                    continue
            elif isinstance(sec, GNUVerNeedSection):
                try:
                    for _verneed, vernaux_iter in sec.iter_versions():
                        for vernaux in vernaux_iter:
                            if vernaux.name:
                                tags.add(str(vernaux.name))
                except Exception:
                    continue

        min_align = min(load_aligns) if load_aligns else None
        max_align = max(load_aligns) if load_aligns else None
        out: dict[str, Any] = {
            "pt_load_min_align": min_align,
            "pt_load_max_align": max_align,
            "page_size_16k_aligned": bool(load_aligns) and min_align is not None and min_align >= 16384,
            "has_df_static_tls": has_df_static_tls,
            "pt_tls_memsz": pt_tls_memsz,
            "pt_tls_filesz": pt_tls_filesz,
            "pt_tls_align": pt_tls_align,
        }
        if tags:
            sorted_tags = sorted(tags)
            apis = [lvl for tag in sorted_tags if (lvl := libc_version_api_level(tag)) is not None]
            out["import_version_tags"] = sorted_tags
            if apis:
                out["max_libc_version_api"] = max(apis)
        return out
    except Exception:
        return {}


def _is_non_code_config_split(name: str) -> bool:
    base = Path(name).name.lower()
    if not base.startswith("config.") or not base.endswith(".apk"):
        return False
    return not any(tok in base for tok in ("arm", "x86", "mips", "riscv"))


def _open_nested_apk(outer: zipfile.ZipFile, inner_name: str) -> zipfile.ZipFile:
    """Open an inner APK inside an XAPK/APKM without copying stored asset packs into RAM."""
    info = outer.getinfo(inner_name)
    if info.compress_type == zipfile.ZIP_STORED:
        return zipfile.ZipFile(outer.open(info, "r"))
    return _inner_zip(outer, inner_name)


def _scan_single_apk_zip(
    zf: zipfile.ZipFile,
    prefix: str,
    defined: set[str],
    type_refs: set[str],
    elf_records: list[dict[str, Any]],
    native_entries: list[str],
) -> int:
    """Single-pass extraction of DEX classes/types and ELF ABI signals from one open APK zip."""
    dex_count = 0
    names = zf.namelist()
    for name in sorted(names):
        if name.endswith(".dex") and ("/" not in name or name.startswith("classes")):
            if name == "classes.dex" or (name.startswith("classes") and name[7:-4].isdigit()):
                try:
                    d_cls, r_types = dex_class_and_type_sets(zf.read(name))
                    defined.update(d_cls)
                    type_refs.update(r_types)
                    dex_count += 1
                except Exception:
                    pass
        elif name.startswith("lib/") and name.endswith(".so"):
            native_entries.append(prefix + name)
            abi = abi_from_archive_name(name)
            info = zf.getinfo(name)
            if info.file_size > 256 * 1024 * 1024:
                elf_records.append({"name": prefix + name, "archive_entry": name, "abi": abi})
                continue
            try:
                raw = zf.read(name)
                elf_records.append(
                    {
                        "name": prefix + name,
                        "archive_entry": name,
                        "abi": abi,
                        "bytes": len(raw),
                        **_parse_elf_fast(raw),
                    }
                )
            except Exception as exc:
                elf_records.append({"name": prefix + name, "archive_entry": name, "abi": abi, "error": str(exc)})
    return dex_count


def _parse_manifest_xml(manifest_bytes: bytes) -> Any:
    """Parse binary AndroidManifest.xml bytes directly via Androguard AXMLPrinter (skips resources.arsc)."""
    from androguard.core.axml import AXMLPrinter

    return AXMLPrinter(manifest_bytes).get_xml_obj()


class _XmlManifestAdapter:
    """Minimal adapter exposing get_android_manifest_xml() for provider_manifests()."""

    def __init__(self, xml_obj: Any):
        self._xml = xml_obj

    def get_android_manifest_xml(self) -> Any:
        return self._xml


def _manifest_fields_from_xml(xml_obj: Any) -> tuple[str, int | None, int | None]:
    ns = "{http://schemas.android.com/apk/res/android}"
    if xml_obj is None:
        return "", None, None
    pkg = xml_obj.get("package") or ""
    uses_sdk = xml_obj.find("uses-sdk")
    min_sdk = _parse_int(uses_sdk.get(ns + "minSdkVersion")) if uses_sdk is not None else None
    target_sdk = _parse_int(uses_sdk.get(ns + "targetSdkVersion")) if uses_sdk is not None else None
    return pkg, min_sdk, target_sdk


def difficulty_tier(signals: dict[str, Any], identity: dict[str, Any]) -> int:
    """Assign HK1000 difficulty tier (1=easiest .. 5=hardest) from static signals."""
    clusters = set(signals.get("clusters") or ())
    walls = signals.get("policy_walls") or {}
    points = 0
    if "gms_core" in clusters:
        points += 1
    if "gms_maps" in clusters:
        points += 1
    if "play_billing" in clusters:
        points += 1
    if walls.get("references_play_integrity", walls.get("play_integrity")):
        points += 2
    if walls.get("references_widevine_drm", walls.get("widevine_drm")):
        points += 2
    if walls.get("references_anti_cheat_or_packer", walls.get("anti_cheat_or_packer")):
        points += 2
    if clusters & {"unity", "unreal", "cocos", "geckoview"}:
        points += 2
    elif clusters & {"flutter", "react_native", "meta_superpack"}:
        points += 1
    if "camera2" in clusters:
        points += 1
    if (identity.get("split_count") or 0) > 1:
        points += 1

    if points == 0:
        return 1
    if points <= 2:
        return 2
    if points <= 4:
        return 3
    if points <= 6:
        return 4
    return 5


def fast_scan_apk(path: Path, rank: int | None = None) -> dict[str, Any]:
    """Single-pass static matrix scan for one APK/XAPK/APKM (AXML + binary DEX + single-pass ELF)."""
    quiet_androguard()
    suffix = path.suffix.lower()
    defined: set[str] = set()
    type_refs: set[str] = set()
    elf_records: list[dict[str, Any]] = []
    native_entries: list[str] = []
    manifest_parts: list[Any] = []
    package_name = ""
    min_sdk: int | None = None
    target_sdk: int | None = None
    split_count = 1
    dex_count = 0
    manifest_ok = False
    ns = "{http://schemas.android.com/apk/res/android}"

    try:
        if suffix == ".apk":
            with zipfile.ZipFile(path) as zf:
                if "AndroidManifest.xml" in zf.namelist():
                    xml_obj = _parse_manifest_xml(zf.read("AndroidManifest.xml"))
                    package_name, min_sdk, target_sdk = _manifest_fields_from_xml(xml_obj)
                    manifest_parts.append(_XmlManifestAdapter(xml_obj))
                    manifest_ok = bool(package_name)
                dex_count += _scan_single_apk_zip(zf, "", defined, type_refs, elf_records, native_entries)
        elif suffix in {".xapk", ".apkm"}:
            with zipfile.ZipFile(path) as outer:
                inner_names = _ordered_inner_apks(outer)
                split_count = max(1, len(inner_names))
                for idx, inner_name in enumerate(inner_names):
                    if idx > 0 and _is_non_code_config_split(inner_name):
                        continue
                    try:
                        with _open_nested_apk(outer, inner_name) as inner_zf:
                            inames = inner_zf.namelist()
                            if idx == 0 and "AndroidManifest.xml" in inames:
                                xml_obj = _parse_manifest_xml(inner_zf.read("AndroidManifest.xml"))
                                package_name, min_sdk, target_sdk = _manifest_fields_from_xml(xml_obj)
                                manifest_parts.append(_XmlManifestAdapter(xml_obj))
                                manifest_ok = bool(package_name)
                            elif idx > 0 and not inner_name.startswith("config.") and "AndroidManifest.xml" in inames:
                                try:
                                    s_xml = _parse_manifest_xml(inner_zf.read("AndroidManifest.xml"))
                                    if s_xml is not None and str(s_xml.get(ns + "isFeatureSplit")).lower() == "true":
                                        manifest_parts.append(_XmlManifestAdapter(s_xml))
                                except Exception:
                                    pass
                            dex_count += _scan_single_apk_zip(
                                inner_zf, f"{inner_name}!", defined, type_refs, elf_records, native_entries
                            )
                    except Exception:
                        continue
    except Exception:
        pass

    abis = sorted(
        {
            entry.split("!", 1)[-1].split("/", 2)[1]
            for entry in native_entries
            if entry.split("!", 1)[-1].count("/") >= 2
        }
    )
    _all_providers, foreign_providers = provider_manifests(manifest_parts, package_name)
    identity: dict[str, Any] = {
        "package": package_name or path.stem,
        "filename": path.name,
        "manifest_available": manifest_ok,
        "split_count": split_count,
        "min_sdk_int": min_sdk,
        "target_sdk_int": target_sdk,
        "foreign_process_providers": foreign_providers,
        "abis": abis,
        "is_32bit_only": is_32bit_only_abis(abis),
    }
    arm64_or_all = [r for r in elf_records if r.get("abi") == "arm64-v8a"] or elf_records
    audit = foreign_process_provider_audit(foreign_providers, defined)
    signals = extract_platform_signals(identity, defined, type_refs, elf_records, arm64_or_all, audit)
    tier = difficulty_tier(signals, identity)
    return {
        "package": identity["package"],
        "filename": path.name,
        "size_bytes": path.stat().st_size if path.exists() else 0,
        "rank": rank,
        "manifest_available": manifest_ok,
        "split_count": split_count,
        "dex_count": dex_count,
        "defined_classes": len(defined),
        "elf_count": len(elf_records),
        "min_sdk": min_sdk,
        "target_sdk": target_sdk,
        "foreign_process_provider_audit": audit,
        "platform_signals": signals,
        "tier": tier,
    }


def record_from_scan(scan: dict[str, Any], rank: int | None = None) -> dict[str, Any]:
    """Convert an existing full ``scanner.scan_apk`` JSON document into a normalized matrix record."""
    identity = scan.get("apk") or {}
    inv = scan.get("inventory") or {}
    audit = inv.get("foreign_process_provider_audit") or {
        "total": len(identity.get("foreign_process_providers") or ()),
        "in_dex": 0,
        "dex_absent_count": 0,
        "dex_absent": [],
    }
    signals = inv.get("platform_signals")
    if not signals:
        elfs = inv.get("elfs") or []
        arm64_or_all = [r for r in elfs if r.get("abi") == "arm64-v8a"] or elfs
        # Reconstruct approximate type refs from platform_method_names keys if scan predates L1 extension.
        method_owners = set((inv.get("platform_method_names") or {}).keys())
        signals = extract_platform_signals(identity, set(), method_owners, elfs, arm64_or_all, audit)
    tier = difficulty_tier(signals, identity)
    return {
        "package": identity.get("package") or "",
        "filename": identity.get("filename") or "",
        "rank": rank,
        "manifest_available": bool(identity.get("manifest_available")),
        "split_count": int(identity.get("split_count") or 1),
        "dex_count": int(inv.get("dex_entries") or 0),
        "defined_classes": int(inv.get("defined_classes") or 0),
        "elf_count": len(inv.get("elfs") or ()),
        "min_sdk": signals.get("min_sdk"),
        "target_sdk": signals.get("target_sdk"),
        "foreign_process_provider_audit": audit,
        "platform_signals": signals,
        "tier": tier,
    }


def summarize_corpus(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate ADR-0010 L1 static shares across a corpus of matrix records."""
    items = list(records)
    total = len(items)
    pct = lambda n: round((100.0 * n / total), 2) if total else 0.0

    manifest_ok = 0
    arm64_capable = 0
    only_32bit = 0
    pure_java = 0
    non_16k_arm64 = 0
    arm64_with_elfs = 0
    static_tls_apps = 0
    max_tls_memsz = 0
    top_tls: list[tuple[int, str]] = []
    foreign_provider_apps = 0
    foreign_dex_absent_apps: list[dict[str, Any]] = []
    only_32bit_pkgs: list[str] = []
    min_sdk_counts: Counter[str] = Counter()
    target_sdk_counts: Counter[str] = Counter()
    libc_tag_counts: Counter[str] = Counter()
    max_libc_api_counts: Counter[str] = Counter()
    cluster_counts: Counter[str] = Counter()
    tier_counts: Counter[str] = Counter()
    play_integrity_count = 0
    widevine_count = 0
    packer_any_count = 0
    packer_counts: Counter[str] = Counter()
    multi_split_count = 0

    for rec in items:
        pkg = rec.get("package") or rec.get("filename") or "unknown"
        if rec.get("manifest_available"):
            manifest_ok += 1
        if (rec.get("split_count") or 1) > 1:
            multi_split_count += 1
        sig = rec.get("platform_signals") or {}
        abis = sig.get("available_abis") or []
        if not abis:
            pure_java += 1
            arm64_capable += 1
        elif sig.get("arm64_available"):
            arm64_capable += 1
            arm64_with_elfs += 1
            if not sig.get("page_size_16k_ready", True):
                non_16k_arm64 += 1
        elif sig.get("is_32bit_only"):
            only_32bit += 1
            only_32bit_pkgs.append(pkg)

        if (sig.get("static_tls_elf_count") or 0) > 0:
            static_tls_apps += 1
        tls_sz = int(sig.get("max_pt_tls_memsz") or 0)
        if tls_sz > 0:
            top_tls.append((tls_sz, pkg))
            if tls_sz > max_tls_memsz:
                max_tls_memsz = tls_sz

        audit = rec.get("foreign_process_provider_audit") or {}
        if (audit.get("total") or 0) > 0:
            foreign_provider_apps += 1
        if (audit.get("dex_absent_count") or 0) > 0:
            foreign_dex_absent_apps.append(
                {
                    "package": pkg,
                    "dex_absent_count": audit["dex_absent_count"],
                    "processes": sorted({p.get("process") or "" for p in audit.get("dex_absent") or ()}),
                }
            )

        if rec.get("min_sdk") is not None:
            min_sdk_counts[str(rec["min_sdk"])] += 1
        if rec.get("target_sdk") is not None:
            target_sdk_counts[str(rec["target_sdk"])] += 1
        for tag in sig.get("import_version_tags") or ():
            libc_tag_counts[tag] += 1
        if sig.get("max_libc_version_api") is not None:
            max_libc_api_counts[str(sig["max_libc_version_api"])] += 1
        for cluster in sig.get("clusters") or ():
            cluster_counts[cluster] += 1
        tier_counts[f"tier_{rec.get('tier', 0)}"] += 1

        walls = sig.get("policy_walls") or {}
        if walls.get("references_play_integrity", walls.get("play_integrity")):
            play_integrity_count += 1
        if walls.get("references_widevine_drm", walls.get("widevine_drm")):
            widevine_count += 1
        packers = walls.get("references_anti_cheat_or_packer", walls.get("anti_cheat_or_packer")) or []
        if packers:
            packer_any_count += 1
            for packer in packers:
                packer_counts[packer] += 1

    top_tls.sort(reverse=True)
    foreign_dex_absent_apps.sort(key=lambda x: (-x["dex_absent_count"], x["package"]))
    return {
        "generated_at": utc_now(),
        "total_apps": total,
        "manifest_available": manifest_ok,
        "multi_split_bundles": {"count": multi_split_count, "pct": pct(multi_split_count)},
        "abi_breakdown": {
            "arm64_capable": {"count": arm64_capable, "pct": pct(arm64_capable)},
            "arm64_with_native_elfs": {"count": arm64_with_elfs, "pct": pct(arm64_with_elfs)},
            "pure_java_no_native": {"count": pure_java, "pct": pct(pure_java)},
            "is_32bit_only": {
                "count": only_32bit,
                "pct": pct(only_32bit),
                "sample_packages": sorted(only_32bit_pkgs)[:25],
            },
        },
        "page_size_16k": {
            "arm64_apps_evaluated": arm64_with_elfs,
            "ready": arm64_with_elfs - non_16k_arm64,
            "non_16k_apps": non_16k_arm64,
            "ready_pct_of_arm64_native": round(
                100.0 * (arm64_with_elfs - non_16k_arm64) / arm64_with_elfs, 2
            )
            if arm64_with_elfs
            else 100.0,
        },
        "static_tls": {
            "apps_with_df_static_tls": static_tls_apps,
            "pct": pct(static_tls_apps),
            "max_pt_tls_memsz": max_tls_memsz,
            "largest_tls_apps": [{"package": pkg, "pt_tls_memsz": sz} for sz, pkg in top_tls[:10]],
        },
        "foreign_process_providers": {
            "apps_with_foreign_providers": foreign_provider_apps,
            "apps_with_dex_absent_foreign_providers": len(foreign_dex_absent_apps),
            "dex_absent_pct": pct(len(foreign_dex_absent_apps)),
            "cohort": foreign_dex_absent_apps[:30],
        },
        "sdk_distributions": {
            "min_sdk": dict(sorted(min_sdk_counts.items(), key=lambda kv: int(kv[0]))),
            "target_sdk": dict(sorted(target_sdk_counts.items(), key=lambda kv: int(kv[0]))),
        },
        "elf_import_versions": {
            "tag_app_counts": dict(sorted(libc_tag_counts.items())),
            "max_libc_api_distribution": dict(sorted(max_libc_api_counts.items(), key=lambda kv: int(kv[0]))),
        },
        "policy_walls": {
            "references_play_integrity": {"count": play_integrity_count, "pct": pct(play_integrity_count)},
            "references_widevine_drm": {"count": widevine_count, "pct": pct(widevine_count)},
            "references_anti_cheat_or_packer": {
                "count": packer_any_count,
                "pct": pct(packer_any_count),
                "by_packer": dict(sorted(packer_counts.items())),
            },
        },
        "cluster_counts": dict(sorted(cluster_counts.items())),
        "tier_counts": dict(sorted(tier_counts.items())),
    }


def _candidate_sort_key(rec: dict[str, Any], prefer_max_mb: float = 350.0) -> tuple[Any, ...]:
    sig = rec.get("platform_signals") or {}
    walls = sig.get("policy_walls") or {}
    has_packer = bool(walls.get("references_anti_cheat_or_packer", walls.get("anti_cheat_or_packer")))
    has_integrity = bool(walls.get("references_play_integrity", walls.get("play_integrity")))
    has_drm = bool(walls.get("references_widevine_drm", walls.get("widevine_drm")))
    size_bytes = int(rec.get("size_bytes") or 0)
    oversized = size_bytes > int(prefer_max_mb * 1024 * 1024)
    rank = rec.get("rank")
    return (
        oversized,
        has_packer,
        has_drm,
        has_integrity,
        rank is None,
        rank if rank is not None else 10**9,
        -len(sig.get("clusters") or ()),
        rec.get("package") or "",
    )


def select_cluster_fast_gate(
    records: Iterable[dict[str, Any]],
    per_cluster: int = 2,
    max_apps: int = 28,
    prefer_max_mb: float = 350.0,
) -> dict[str, Any]:
    """Derive the L3 Cluster-Derived Fast-Gate Reference Set from corpus records.

    Picks up to ``per_cluster`` runnable arm64/pure-Java representatives for every populated
    cluster (avoiding 32-bit-only apps and preferring compact <= ``prefer_max_mb`` non-packed
    high-rank apps so per-build fleet gates stay under 10 minutes).
    """
    all_items = list(records)
    eligible = [
        rec
        for rec in all_items
        if rec.get("manifest_available") and not (rec.get("platform_signals") or {}).get("is_32bit_only")
    ]
    by_cluster: dict[str, list[dict[str, Any]]] = defaultdict(list)
    populated: set[str] = set()
    for rec in all_items:
        for cluster in (rec.get("platform_signals") or {}).get("clusters") or ():
            populated.add(cluster)
    for rec in eligible:
        for cluster in (rec.get("platform_signals") or {}).get("clusters") or ():
            by_cluster[cluster].append(rec)
    for cluster in by_cluster:
        by_cluster[cluster].sort(key=lambda r: _candidate_sort_key(r, prefer_max_mb=prefer_max_mb))

    selected_by_pkg: dict[str, dict[str, Any]] = {}
    selected_order: list[str] = []
    coverage: dict[str, list[str]] = defaultdict(list)

    cluster_order = list(FAST_GATE_CLUSTER_ORDER) + sorted(populated - set(FAST_GATE_CLUSTER_ORDER))

    # Pass 1: guarantee at least 1 representative per populated eligible cluster before adding 2nd picks.
    for target_count in range(1, per_cluster + 1):
        for cluster in cluster_order:
            if cluster not in by_cluster:
                continue
            # Count already-selected apps that also cover this cluster.
            for pkg in selected_order:
                if pkg not in coverage[cluster] and cluster in (
                    selected_by_pkg[pkg].get("platform_signals") or {}
                ).get("clusters", ()):
                    coverage[cluster].append(pkg)
            while len(coverage[cluster]) < target_count and len(selected_order) < max_apps:
                picked = next(
                    (cand for cand in by_cluster[cluster] if cand["package"] not in selected_by_pkg),
                    None,
                )
                if picked is None:
                    break
                pkg = picked["package"]
                selected_by_pkg[pkg] = {**picked, "_primary_cluster": cluster}
                selected_order.append(pkg)
                for c in (picked.get("platform_signals") or {}).get("clusters") or ():
                    if pkg not in coverage[c]:
                        coverage[c].append(pkg)

    selected_rows = []
    for pkg in selected_order:
        rec = selected_by_pkg[pkg]
        sig = rec.get("platform_signals") or {}
        selected_rows.append(
            {
                "package": pkg,
                "filename": rec.get("filename"),
                "size_mb": round(int(rec.get("size_bytes") or 0) / (1024 * 1024), 1),
                "rank": rec.get("rank"),
                "tier": rec.get("tier"),
                "primary_cluster": rec.get("_primary_cluster"),
                "clusters": sig.get("clusters") or [],
                "abis": sig.get("available_abis") or [],
                "split_count": rec.get("split_count", 1),
                "min_sdk": rec.get("min_sdk"),
                "target_sdk": rec.get("target_sdk"),
                "policy_walls": sig.get("policy_walls") or {},
            }
        )

    uncovered = sorted(c for c in populated if not coverage.get(c))
    return {
        "generated_at": utc_now(),
        "selection_policy": {
            "per_cluster_target": per_cluster,
            "max_apps": max_apps,
            "prefer_max_mb": prefer_max_mb,
            "excludes_32bit_only": True,
            "prefers_non_policy_walled_high_rank": True,
        },
        "selected_count": len(selected_rows),
        "populated_cluster_count": len(populated),
        "covered_cluster_count": len(populated) - len(uncovered),
        "uncovered_clusters": uncovered,
        "cluster_coverage": {c: coverage[c] for c in sorted(coverage)},
        "apps": selected_rows,
    }


def _load_rank_map(apps_csv: Path | None) -> dict[str, int]:
    if apps_csv is None or not apps_csv.exists():
        return {}
    ranks: dict[str, int] = {}
    with apps_csv.open(encoding="utf-8", errors="replace") as fh:
        reader = csv.reader(fh)
        idx = 0
        for row in reader:
            if not row:
                continue
            pkg = row[0].strip()
            if not pkg or pkg.startswith("#") or pkg.lower() in {"package", "pkg", "package_name"}:
                continue
            idx += 1
            ranks.setdefault(pkg, idx)
    return ranks


def _pkg_hint_from_filename(path: Path) -> str:
    stem = path.stem
    for sep in ("@", "_"):
        if sep in stem:
            return stem.split(sep, 1)[0]
    return stem


def scan_corpus_directory(
    apk_dir: Path,
    apps_csv: Path | None = None,
    workers: int = 8,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    ranks = _load_rank_map(apps_csv)
    paths = sorted(
        p for p in apk_dir.iterdir() if p.is_file() and p.suffix.lower() in {".apk", ".xapk", ".apkm"}
    )
    if ranks:
        paths.sort(key=lambda p: (ranks.get(_pkg_hint_from_filename(p), 10**9), p.name))
    if limit is not None:
        paths = paths[:limit]

    records: list[dict[str, Any]] = []
    if workers <= 1 or len(paths) <= 2:
        for p in paths:
            rec = fast_scan_apk(p, ranks.get(_pkg_hint_from_filename(p)))
            if rec.get("rank") is None and rec.get("package") in ranks:
                rec["rank"] = ranks[rec["package"]]
            records.append(rec)
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(fast_scan_apk, p, ranks.get(_pkg_hint_from_filename(p))): p for p in paths
            }
            for fut in concurrent.futures.as_completed(futures):
                rec = fut.result()
                if rec.get("rank") is None and rec.get("package") in ranks:
                    rec["rank"] = ranks[rec["package"]]
                records.append(rec)
    records.sort(key=lambda r: (r["rank"] is None, r["rank"] if r["rank"] is not None else 10**9, r["package"]))
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk-dir", type=Path, required=True, help="Directory of APK/XAPK/APKM files")
    parser.add_argument("--apps-csv", type=Path, help="Optional rank-ordered apps.csv (package per line)")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for matrix/summary/fast-gate JSON")
    parser.add_argument("--workers", type=int, default=8, help="Parallel worker threads")
    parser.add_argument("--limit", type=int, help="Optional limit on number of APKs to scan")
    parser.add_argument("--per-cluster", type=int, default=2, help="Target representatives per cluster")
    parser.add_argument("--max-apps", type=int, default=28, help="Maximum apps in L3 fast-gate set")
    args = parser.parse_args(argv)

    records = scan_corpus_directory(args.apk_dir, args.apps_csv, workers=args.workers, limit=args.limit)
    summary = summarize_corpus(records)
    fast_gate = select_cluster_fast_gate(records, per_cluster=args.per_cluster, max_apps=args.max_apps)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_json(args.out_dir / "corpus-matrix.json", {"generated_at": utc_now(), "apps": records})
    write_json(args.out_dir / "corpus-summary.json", summary)
    write_json(args.out_dir / "l3-fast-gate.json", fast_gate)
    print(
        f"scanned={summary['total_apps']} arm64={summary['abi_breakdown']['arm64_capable']['count']} "
        f"32bit_only={summary['abi_breakdown']['is_32bit_only']['count']} "
        f"non_16k={summary['page_size_16k']['non_16k_apps']} "
        f"static_tls={summary['static_tls']['apps_with_df_static_tls']} "
        f"foreign_dex_absent={summary['foreign_process_providers']['apps_with_dex_absent_foreign_providers']} "
        f"fast_gate={fast_gate['selected_count']} apps covering "
        f"{fast_gate['covered_cluster_count']}/{fast_gate['populated_cluster_count']} clusters"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
