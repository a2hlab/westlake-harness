"""Build-time Layer 1 NDK .map.txt export gate & Bionic-vs-musl dual-header ABI parity matrix.

Implements ADR-0010 Layer 1.1 & ADR-0011 Stage 1 (0 s device time):
  1. Parses AOSP `.map.txt` version scripts (`libc`, `libm`, `libdl`, `libstdc++`, ...)
     and NDK sysroot stub libraries (`libGLESv1_CM`, `libsync`, `libicu`, `libamidi`,
     `libneuralnetworks`, ...) to generate a versioned public NDK export gate.
  2. Compiles aarch64 `.rodata` constant & struct-layout probe objects against both
     AOSP Bionic headers and OpenHarmony musl headers, extracting exact compiler-computed
     constants (`_SC_*`, `_PC_*`, `_CS_*`, `E*`, `O_*`, `AF_*`, `SO_*`, `SIG*`, `AI_*`)
     and `sizeof`/`offsetof` values directly from ELF `.rodata` sections.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import struct
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from elftools.elf.elffile import ELFFile

from . import ndk

ADR0010_CORE_NDK_LIBS = (
    "libc.so",
    "libm.so",
    "libdl.so",
    "libstdc++.so",
    "libGLESv1_CM.so",
    "libsync.so",
    "libicu.so",
    "libamidi.so",
    "libneuralnetworks.so",
)

# Structured probe table compiled for both aarch64 Bionic and aarch64 OH musl.
# Each entry is (category, name, c_expression).
ABI_PROBE_ENTRIES: list[tuple[str, str, str]] = [
    # _SC_* sysconf constants
    ("sysconf", "_SC_ARG_MAX", "_SC_ARG_MAX"),
    ("sysconf", "_SC_CHILD_MAX", "_SC_CHILD_MAX"),
    ("sysconf", "_SC_CLK_TCK", "_SC_CLK_TCK"),
    ("sysconf", "_SC_NGROUPS_MAX", "_SC_NGROUPS_MAX"),
    ("sysconf", "_SC_OPEN_MAX", "_SC_OPEN_MAX"),
    ("sysconf", "_SC_PAGESIZE", "_SC_PAGESIZE"),
    ("sysconf", "_SC_PAGE_SIZE", "_SC_PAGE_SIZE"),
    ("sysconf", "_SC_NPROCESSORS_CONF", "_SC_NPROCESSORS_CONF"),
    ("sysconf", "_SC_NPROCESSORS_ONLN", "_SC_NPROCESSORS_ONLN"),
    ("sysconf", "_SC_PHYS_PAGES", "_SC_PHYS_PAGES"),
    ("sysconf", "_SC_AVPHYS_PAGES", "_SC_AVPHYS_PAGES"),
    ("sysconf", "_SC_GETGR_R_SIZE_MAX", "_SC_GETGR_R_SIZE_MAX"),
    ("sysconf", "_SC_GETPW_R_SIZE_MAX", "_SC_GETPW_R_SIZE_MAX"),
    ("sysconf", "_SC_LOGIN_NAME_MAX", "_SC_LOGIN_NAME_MAX"),
    ("sysconf", "_SC_TTY_NAME_MAX", "_SC_TTY_NAME_MAX"),
    ("sysconf", "_SC_THREAD_STACK_MIN", "_SC_THREAD_STACK_MIN"),
    ("sysconf", "_SC_THREAD_KEYS_MAX", "_SC_THREAD_KEYS_MAX"),
    ("sysconf", "_SC_IOV_MAX", "_SC_IOV_MAX"),
    ("sysconf", "_SC_MONOTONIC_CLOCK", "_SC_MONOTONIC_CLOCK"),
    ("sysconf", "_SC_HOST_NAME_MAX", "_SC_HOST_NAME_MAX"),
    ("sysconf", "_SC_SYMLOOP_MAX", "_SC_SYMLOOP_MAX"),
    # _PC_* pathconf constants
    ("pathconf", "_PC_LINK_MAX", "_PC_LINK_MAX"),
    ("pathconf", "_PC_MAX_CANON", "_PC_MAX_CANON"),
    ("pathconf", "_PC_MAX_INPUT", "_PC_MAX_INPUT"),
    ("pathconf", "_PC_NAME_MAX", "_PC_NAME_MAX"),
    ("pathconf", "_PC_PATH_MAX", "_PC_PATH_MAX"),
    ("pathconf", "_PC_PIPE_BUF", "_PC_PIPE_BUF"),
    ("pathconf", "_PC_CHOWN_RESTRICTED", "_PC_CHOWN_RESTRICTED"),
    ("pathconf", "_PC_NO_TRUNC", "_PC_NO_TRUNC"),
    ("pathconf", "_PC_VDISABLE", "_PC_VDISABLE"),
    ("pathconf", "_PC_FILESIZEBITS", "_PC_FILESIZEBITS"),
    ("pathconf", "_PC_SYMLINK_MAX", "_PC_SYMLINK_MAX"),
    # _CS_* confstr constants
    ("confstr", "_CS_PATH", "_CS_PATH"),
    # errno constants
    ("errno", "EPERM", "EPERM"),
    ("errno", "ENOENT", "ENOENT"),
    ("errno", "EINTR", "EINTR"),
    ("errno", "EIO", "EIO"),
    ("errno", "EBADF", "EBADF"),
    ("errno", "EAGAIN", "EAGAIN"),
    ("errno", "ENOMEM", "ENOMEM"),
    ("errno", "EACCES", "EACCES"),
    ("errno", "EINVAL", "EINVAL"),
    ("errno", "EPIPE", "EPIPE"),
    ("errno", "ERANGE", "ERANGE"),
    ("errno", "ENOSYS", "ENOSYS"),
    ("errno", "ELOOP", "ELOOP"),
    ("errno", "ETIMEDOUT", "ETIMEDOUT"),
    ("errno", "ECONNREFUSED", "ECONNREFUSED"),
    # fcntl O_* constants
    ("fcntl", "O_RDONLY", "O_RDONLY"),
    ("fcntl", "O_WRONLY", "O_WRONLY"),
    ("fcntl", "O_RDWR", "O_RDWR"),
    ("fcntl", "O_CREAT", "O_CREAT"),
    ("fcntl", "O_EXCL", "O_EXCL"),
    ("fcntl", "O_TRUNC", "O_TRUNC"),
    ("fcntl", "O_APPEND", "O_APPEND"),
    ("fcntl", "O_NONBLOCK", "O_NONBLOCK"),
    ("fcntl", "O_DIRECTORY", "O_DIRECTORY"),
    ("fcntl", "O_NOFOLLOW", "O_NOFOLLOW"),
    ("fcntl", "O_CLOEXEC", "O_CLOEXEC"),
    # socket & netdb constants
    ("netdb", "AF_INET", "AF_INET"),
    ("netdb", "AF_INET6", "AF_INET6"),
    ("netdb", "AF_UNIX", "AF_UNIX"),
    ("netdb", "SOCK_STREAM", "SOCK_STREAM"),
    ("netdb", "SOCK_DGRAM", "SOCK_DGRAM"),
    ("netdb", "SOCK_CLOEXEC", "SOCK_CLOEXEC"),
    ("netdb", "SOCK_NONBLOCK", "SOCK_NONBLOCK"),
    ("netdb", "SOL_SOCKET", "SOL_SOCKET"),
    ("netdb", "SO_PEERCRED", "SO_PEERCRED"),
    ("netdb", "SO_REUSEADDR", "SO_REUSEADDR"),
    ("netdb", "AI_PASSIVE", "AI_PASSIVE"),
    ("netdb", "AI_CANONNAME", "AI_CANONNAME"),
    ("netdb", "AI_NUMERICHOST", "AI_NUMERICHOST"),
    ("netdb", "AI_NUMERICSERV", "AI_NUMERICSERV"),
    ("netdb", "EAI_NONAME", "EAI_NONAME"),
    ("netdb", "EAI_AGAIN", "EAI_AGAIN"),
    # signal constants
    ("signal", "SIGUSR1", "SIGUSR1"),
    ("signal", "SIGUSR2", "SIGUSR2"),
    ("signal", "SIGSEGV", "SIGSEGV"),
    ("signal", "SIGPIPE", "SIGPIPE"),
    ("signal", "SA_SIGINFO", "SA_SIGINFO"),
    ("signal", "SA_RESTART", "SA_RESTART"),
    ("signal", "SIG_BLOCK", "SIG_BLOCK"),
    ("signal", "SIG_UNBLOCK", "SIG_UNBLOCK"),
    ("signal", "SIG_SETMASK", "SIG_SETMASK"),
    # struct sizes & critical offsets (ADR-0011 dual-domain traps)
    ("layout", "sizeof(struct stat)", "sizeof(struct stat)"),
    ("layout", "offsetof(struct stat, st_mode)", "offsetof(struct stat, st_mode)"),
    ("layout", "offsetof(struct stat, st_uid)", "offsetof(struct stat, st_uid)"),
    ("layout", "offsetof(struct stat, st_size)", "offsetof(struct stat, st_size)"),
    ("layout", "sizeof(struct addrinfo)", "sizeof(struct addrinfo)"),
    ("layout", "offsetof(struct addrinfo, ai_flags)", "offsetof(struct addrinfo, ai_flags)"),
    ("layout", "offsetof(struct addrinfo, ai_addrlen)", "offsetof(struct addrinfo, ai_addrlen)"),
    ("layout", "offsetof(struct addrinfo, ai_canonname)", "offsetof(struct addrinfo, ai_canonname)"),
    ("layout", "offsetof(struct addrinfo, ai_addr)", "offsetof(struct addrinfo, ai_addr)"),
    ("layout", "offsetof(struct addrinfo, ai_next)", "offsetof(struct addrinfo, ai_next)"),
    ("layout", "sizeof(struct dirent)", "sizeof(struct dirent)"),
    ("layout", "offsetof(struct dirent, d_ino)", "offsetof(struct dirent, d_ino)"),
    ("layout", "offsetof(struct dirent, d_type)", "offsetof(struct dirent, d_type)"),
    ("layout", "offsetof(struct dirent, d_name)", "offsetof(struct dirent, d_name)"),
    ("layout", "sizeof(sigset_t)", "sizeof(sigset_t)"),
    ("layout", "sizeof(struct sigaction)", "sizeof(struct sigaction)"),
    ("layout", "offsetof(struct sigaction, sa_flags)", "offsetof(struct sigaction, sa_flags)"),
    ("layout", "offsetof(struct sigaction, sa_mask)", "offsetof(struct sigaction, sa_mask)"),
    ("layout", "sizeof(struct sockaddr_in)", "sizeof(struct sockaddr_in)"),
    ("layout", "sizeof(struct sockaddr_in6)", "sizeof(struct sockaddr_in6)"),
    ("layout", "sizeof(struct epoll_event)", "sizeof(struct epoll_event)"),
    ("layout", "sizeof(struct timespec)", "sizeof(struct timespec)"),
    ("layout", "sizeof(struct rlimit)", "sizeof(struct rlimit)"),
    ("layout", "sizeof(pthread_mutex_t)", "sizeof(pthread_mutex_t)"),
    ("layout", "sizeof(pthread_cond_t)", "sizeof(pthread_cond_t)"),
]

_ARCH_TAGS = {"arm", "arm64", "x86", "x86_64", "riscv64"}


def parse_map_txt(
    text: str,
    *,
    arch: str = "arm64",
    api_level: int = 35,
    include_platform_only: bool = False,
) -> dict[str, Any]:
    """Parse an AOSP `.map.txt` symbol version script for one architecture & API level."""
    current_version: str | None = None
    in_global = False
    versions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_versions: dict[str, str] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m_ver = re.match(r"^([A-Za-z0-9_.-]+)\s*\{", line)
        if m_ver:
            current_version = m_ver.group(1)
            in_global = False
            continue
        if line.startswith("global:"):
            in_global = True
            continue
        if line.startswith("local:"):
            in_global = False
            continue
        if line.startswith("}"):
            current_version = None
            in_global = False
            continue
        if not current_version or not in_global:
            continue

        code, _, comment = line.partition("#")
        sym = code.strip().rstrip(";").strip()
        if not sym or sym == "*":
            continue

        tags = comment.split()
        tag_set = set(tags)
        if not include_platform_only and ("platform-only" in tag_set or "llndk" in tag_set and "apex" not in tag_set and not any(t.startswith("introduced") for t in tags)):
            if "platform-only" in tag_set:
                continue

        # Architecture filter: if explicit arch tags are listed, target arch must be among them.
        explicit_arches = tag_set & _ARCH_TAGS
        if explicit_arches and arch not in explicit_arches:
            continue

        # API level filter: check introduced-<arch>=N or introduced=N
        intro: int | None = None
        arch_key = f"introduced-{arch}="
        for tok in tags:
            if tok.startswith(arch_key):
                val = tok[len(arch_key):]
                if val.isdigit():
                    intro = int(val)
                break
        if intro is None:
            for tok in tags:
                if tok.startswith("introduced="):
                    val = tok[len("introduced="):]
                    if val.isdigit():
                        intro = int(val)
                    break
        if intro is not None and intro > api_level:
            continue

        entry = {
            "symbol": sym,
            "version": current_version,
            "is_var": "var" in tag_set,
            "introduced": intro,
        }
        versions[current_version].append(entry)
        symbol_versions[sym] = current_version

    return {
        "arch": arch,
        "api_level": api_level,
        "symbol_count": len(symbol_versions),
        "versions": {v: items for v, items in sorted(versions.items())},
        "symbol_versions": symbol_versions,
    }


def generate_ndk_export_gate(
    ndk_api_dir: Path,
    map_files: dict[str, Path] | None = None,
    api_level: int = 33,
) -> dict[str, Any]:
    """Generate the versioned public NDK export gate from NDK stubs + optional AOSP `.map.txt`."""
    libraries: dict[str, dict[str, Any]] = {}
    for so_path in sorted(ndk_api_dir.glob("*.so")):
        data = so_path.read_bytes()
        exports = ndk.elf_exports(data)
        if not exports:
            continue
        versions = ndk.elf_export_versions(data)
        libraries[so_path.name] = {
            "source": "ndk_stub",
            "symbol_count": len(exports),
            "versioned_count": len(versions),
            "symbols": sorted(exports),
            "versions": versions,
        }

    for lib_name, map_path in sorted((map_files or {}).items()):
        parsed = parse_map_txt(map_path.read_text(encoding="utf-8", errors="ignore"),
                               arch="arm64", api_level=api_level)
        existing = libraries.get(lib_name)
        if existing:
            merged_syms = sorted(set(existing["symbols"]) | set(parsed["symbol_versions"].keys()))
            merged_vers = {**existing["versions"], **parsed["symbol_versions"]}
            libraries[lib_name] = {
                "source": "ndk_stub+map_txt",
                "map_txt_symbols": parsed["symbol_count"],
                "symbol_count": len(merged_syms),
                "versioned_count": len(merged_vers),
                "symbols": merged_syms,
                "versions": merged_vers,
            }
        else:
            libraries[lib_name] = {
                "source": "map_txt",
                "map_txt_symbols": parsed["symbol_count"],
                "symbol_count": parsed["symbol_count"],
                "versioned_count": parsed["symbol_count"],
                "symbols": sorted(parsed["symbol_versions"].keys()),
                "versions": parsed["symbol_versions"],
            }

    core_present = [lib for lib in ADR0010_CORE_NDK_LIBS if lib in libraries]
    core_missing = [lib for lib in ADR0010_CORE_NDK_LIBS if lib not in libraries]
    return {
        "schema": "westlake.ndk_export_gate.v1",
        "api_level": api_level,
        "library_count": len(libraries),
        "total_symbols": sum(v["symbol_count"] for v in libraries.values()),
        "core_libraries_present": core_present,
        "core_libraries_missing": core_missing,
        "libraries": libraries,
    }


def evaluate_export_gate(gate: dict[str, Any], provider_dirs: list[Path]) -> dict[str, Any]:
    """Measure how completely board/runtime `.so` directories satisfy the generated NDK export gate."""
    available: dict[str, dict[str, Any]] = {}
    for directory in provider_dirs:
        if not directory.is_dir():
            continue
        for name, info in ndk.library_exports(directory).items():
            if ndk.is_variant(name):
                continue
            cur = available.setdefault(name, {"exports": set(), "versions": {}})
            cur["exports"] |= info["exports"]
            cur["versions"].update(info["versions"])

    all_exports: set[str] = set()
    for info in available.values():
        all_exports |= info["exports"]

    per_lib: dict[str, Any] = {}
    total_req = 0
    total_cov = 0
    for lib_name, spec in sorted(gate["libraries"].items()):
        req_syms = set(spec["symbols"])
        lib_syms = available.get(lib_name, {}).get("exports", set())
        direct_hit = req_syms & lib_syms
        global_hit = req_syms & all_exports
        missing = sorted(req_syms - global_hit)
        total_req += len(req_syms)
        total_cov += len(global_hit)
        per_lib[lib_name] = {
            "required": len(req_syms),
            "direct_covered": len(direct_hit),
            "any_lib_covered": len(global_hit),
            "missing_count": len(missing),
            "coverage_pct": round(100.0 * len(global_hit) / len(req_syms), 1) if req_syms else 100.0,
            "sample_missing": missing[:15],
        }
    return {
        "total_required": total_req,
        "total_covered": total_cov,
        "coverage_pct": round(100.0 * total_cov / total_req, 1) if total_req else 100.0,
        "per_library": per_lib,
    }


def _generate_musl_bits(musl_root: Path, gen_dir: Path) -> None:
    bits_dir = gen_dir / "bits"
    bits_dir.mkdir(parents=True, exist_ok=True)
    sed_script = musl_root / "tools" / "mkalltypes.sed"
    arch_in = musl_root / "arch" / "aarch64" / "bits" / "alltypes.h.in"
    inc_in = musl_root / "include" / "alltypes.h.in"
    out_alltypes = subprocess.check_output(
        ["sed", "-f", str(sed_script), str(arch_in), str(inc_in)],
        text=True,
    )
    (bits_dir / "alltypes.h").write_text(out_alltypes, encoding="utf-8")

    sys_in = musl_root / "arch" / "aarch64" / "bits" / "syscall.h.in"
    if sys_in.is_file():
        raw = sys_in.read_text(encoding="utf-8")
        lines = [raw, re.sub(r"\b__NR_", "SYS_", raw)]
        (bits_dir / "syscall.h").write_text("\n".join(lines), encoding="utf-8")

    fortify_linux = musl_root / "include" / "fortify" / "linux"
    if fortify_linux.is_dir():
        (gen_dir / "fortify").symlink_to(fortify_linux)


_ABSENT_SENTINEL = -(1 << 63)


def _probe_c_source(entries: list[tuple[str, str, str]]) -> str:
    body = [
        "#include <stddef.h>",
        "#include <stdint.h>",
        "#include <errno.h>",
        "#include <fcntl.h>",
        "#include <dirent.h>",
        "#include <netdb.h>",
        "#include <netinet/in.h>",
        "#include <pthread.h>",
        "#include <signal.h>",
        "#include <sys/epoll.h>",
        "#include <sys/resource.h>",
        "#include <sys/socket.h>",
        "#include <sys/stat.h>",
        "#include <time.h>",
        "#include <unistd.h>",
        "",
        "#define WL_ABSENT INT64_MIN",
        "",
        "const int64_t wl_abi_probe_values[] __attribute__((used)) = {",
    ]
    for cat, name, expr in entries:
        if cat == "layout" or "(" in expr:
            body.append(f"  (int64_t)({expr}), /* {name} */")
        else:
            body.append(f"#ifdef {expr}")
            body.append(f"  (int64_t)({expr}), /* {name} */")
            body.append("#else")
            body.append(f"  WL_ABSENT, /* {name} absent */")
            body.append("#endif")
    body.append("};")
    return "\n".join(body) + "\n"


def _read_symbol_i64_array(obj_path: Path, sym_name: str, count: int) -> list[int]:
    data = obj_path.read_bytes()
    elf = ELFFile(io.BytesIO(data))
    symtab = elf.get_section_by_name(".symtab")
    if symtab is None:
        raise RuntimeError(f"missing .symtab in {obj_path}")
    target = None
    for s in symtab.iter_symbols():
        if s.name == sym_name:
            target = s
            break
    if target is None:
        raise RuntimeError(f"symbol {sym_name} not found in {obj_path}")
    sec = elf.get_section(target["st_shndx"])
    raw = sec.data()
    off = target["st_value"]
    chunk = raw[off : off + count * 8]
    if len(chunk) != count * 8:
        raise RuntimeError(f"unexpected {sym_name} size: {len(chunk)} != {count * 8}")
    return list(struct.unpack(f"<{count}q", chunk))


def probe_dual_header_parity(
    bionic_clang: Path,
    musl_root: Path,
    *,
    entries: list[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    """Compile aarch64 ABI probe objects against Bionic & OH musl and diff every constant & struct layout."""
    probe_entries = entries or ABI_PROBE_ENTRIES
    src_text = _probe_c_source(probe_entries)

    with tempfile.TemporaryDirectory(prefix="wl-abi-parity-") as td:
        tmp = Path(td)
        src_path = tmp / "abi_probe.c"
        src_path.write_text(src_text, encoding="utf-8")

        # 1. Compile against AOSP Bionic (aarch64-linux-android)
        bionic_obj = tmp / "bionic_probe.o"
        p_bio = subprocess.run(
            [str(bionic_clang), "-std=gnu11", "-D_GNU_SOURCE", "-c", str(src_path), "-o", str(bionic_obj)],
            capture_output=True,
            text=True,
            check=False,
        )
        if p_bio.returncode != 0:
            raise RuntimeError(f"bionic probe compile failed:\n{p_bio.stderr}")
        bionic_vals = _read_symbol_i64_array(bionic_obj, "wl_abi_probe_values", len(probe_entries))

        # 2. Generate OH musl bits/alltypes.h & compile against OH musl (aarch64)
        musl_gen = tmp / "musl_gen"
        _generate_musl_bits(musl_root, musl_gen)
        musl_obj = tmp / "musl_probe.o"
        musl_cmd = [
            str(bionic_clang),
            "--target=aarch64-linux-musl",
            "-std=gnu11",
            "-D_GNU_SOURCE",
            "-nostdinc",
            f"-I{musl_gen}",
            f"-I{musl_root / 'arch' / 'aarch64'}",
            f"-I{musl_root / 'arch' / 'generic'}",
            f"-I{musl_root / 'include'}",
            "-c",
            str(src_path),
            "-o",
            str(musl_obj),
        ]
        p_musl = subprocess.run(musl_cmd, capture_output=True, text=True, check=False)
        if p_musl.returncode != 0:
            raise RuntimeError(f"musl probe compile failed:\n{p_musl.stderr}")
        musl_vals = _read_symbol_i64_array(musl_obj, "wl_abi_probe_values", len(probe_entries))

    rows: list[dict[str, Any]] = []
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"matched": 0, "diverged": 0})
    divergences: list[dict[str, Any]] = []

    for (cat, name, _expr), raw_b, raw_m in zip(probe_entries, bionic_vals, musl_vals):
        bval: int | None = None if raw_b == _ABSENT_SENTINEL else raw_b
        mval: int | None = None if raw_m == _ABSENT_SENTINEL else raw_m
        same = (bval == mval)
        row = {
            "category": cat,
            "name": name,
            "bionic": bval,
            "musl": mval,
            "match": same,
        }
        rows.append(row)
        if same:
            by_category[cat]["matched"] += 1
        else:
            by_category[cat]["diverged"] += 1
            divergences.append(row)

    return {
        "schema": "westlake.dual_header_abi_parity.v1",
        "arch": "aarch64",
        "total_checks": len(rows),
        "matched": sum(1 for r in rows if r["match"]),
        "diverged": len(divergences),
        "by_category": dict(sorted(by_category.items())),
        "divergences": divergences,
        "rows": rows,
    }


def render_parity_markdown(parity: dict[str, Any], gate: dict[str, Any] | None = None) -> str:
    lines = [
        "# ADR-0010 / ADR-0011 Layer 1 Build-Time ABI Gate",
        "",
        f"- **Architecture:** `{parity['arch']}`",
        f"- **Dual-header checks:** **{parity['total_checks']}** "
        f"(**{parity['matched']}** exact matches, **{parity['diverged']}** Bionic-vs-OH-musl divergences requiring shim translation)",
        "",
        "## Dual-Header Parity Summary (Bionic vs. OH musl)",
        "",
        "| Category | Matched | Diverged |",
        "|---|---:|---:|",
    ]
    for cat, counts in parity["by_category"].items():
        lines.append(f"| `{cat}` | {counts['matched']} | {counts['diverged']} |")

    if parity["divergences"]:
        lines.extend([
            "",
            "## Measured Bionic-vs-OH-musl Divergences (Must Be Translated by Shim)",
            "",
            "| Category | Constant / Struct Field | AOSP Bionic | OH musl |",
            "|---|---|---:|---:|",
        ])
        for d in parity["divergences"]:
            lines.append(f"| `{d['category']}` | `{d['name']}` | `{d['bionic']}` | `{d['musl']}` |")

    if gate:
        lines.extend([
            "",
            "## Public NDK Export Gate",
            "",
            f"- **API Level:** {gate['api_level']} · **Libraries:** {gate['library_count']} · **Total public symbols:** {gate['total_symbols']}",
            f"- **ADR-0010 core libraries present:** {len(gate['core_libraries_present'])}/{len(ADR0010_CORE_NDK_LIBS)} "
            f"(missing: {', '.join(gate['core_libraries_missing']) or 'none'})",
        ])
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ADR-0010 L1.1 NDK export gate & Bionic-vs-musl dual-header ABI parity.")
    ap.add_argument("--ndk-api-dir", type=Path, help="NDK sysroot arm64 API dir (e.g. .../aarch64-linux-android/33).")
    ap.add_argument("--map-txt", action="append", default=[], help="Optional `libname.so=/path/to/lib.map.txt` (repeatable).")
    ap.add_argument("--api-level", type=int, default=33, help="Target Android API level for .map.txt filtering.")
    ap.add_argument("--bionic-clang", type=Path, help="Path to aarch64-linux-android*-clang.")
    ap.add_argument("--musl-root", type=Path, help="Path to OpenHarmony musl source tree (with include/ & arch/aarch64/).")
    ap.add_argument("--provider-dir", action="append", type=Path, default=[], help="Optional board/runtime .so dir(s) to check against gate.")
    ap.add_argument("--out", required=True, type=Path, help="Output directory.")
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    gate: dict[str, Any] | None = None
    if args.ndk_api_dir:
        maps: dict[str, Path] = {}
        for spec in args.map_txt:
            if "=" in spec:
                k, v = spec.split("=", 1)
                maps[k.strip()] = Path(v.strip())
        gate = generate_ndk_export_gate(args.ndk_api_dir, map_files=maps, api_level=args.api_level)
        if args.provider_dir:
            gate["evaluation"] = evaluate_export_gate(gate, args.provider_dir)
        (args.out / "ndk-export-gate.json").write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
        print(f"ndk-export-gate: {gate['library_count']} libs, {gate['total_symbols']} symbols -> {args.out / 'ndk-export-gate.json'}")

    parity: dict[str, Any] | None = None
    if args.bionic_clang and args.musl_root:
        parity = probe_dual_header_parity(args.bionic_clang, args.musl_root)
        (args.out / "dual-header-parity.json").write_text(json.dumps(parity, indent=2) + "\n", encoding="utf-8")
        (args.out / "ABI-GATE.md").write_text(render_parity_markdown(parity, gate), encoding="utf-8")
        print(
            f"dual-header-parity: {parity['matched']}/{parity['total_checks']} matched, "
            f"{parity['diverged']} divergences -> {args.out / 'ABI-GATE.md'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
