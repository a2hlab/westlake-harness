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
    api_level: int = 37,
    include_platform_only: bool = False,
) -> dict[str, Any]:
    """Parse an AOSP `.map.txt` symbol version script for one architecture & API level.

    Also records symbols introduced above ``api_level`` (e.g. ``LIBC_36`` /
    ``LIBC_37``) under ``future_versions`` for ADR-0013 upgrade tracking.
    """
    current_version: str | None = None
    in_global = False
    versions: dict[str, list[dict[str, Any]]] = defaultdict(list)
    symbol_versions: dict[str, str] = {}
    future_versions: dict[str, list[str]] = defaultdict(list)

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
            future_versions[current_version].append(sym)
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
        "future_versions": {v: sorted(syms) for v, syms in sorted(future_versions.items())},
    }


def generate_ndk_export_gate(
    ndk_api_dir: Path,
    map_files: dict[str, Path] | None = None,
    api_level: int = 37,
) -> dict[str, Any]:
    """Generate the versioned public NDK reference catalog from NDK stubs + optional AOSP `.map.txt`.

    NOTE (ADR-0010 Review V10-3): this builds the *reference* symbol catalog
    only. Call ``evaluate_export_gate()`` against deployed runtime/shim libraries
    or ``nm -D`` manifests to evaluate whether a runtime satisfies it.
    """
    libraries: dict[str, dict[str, Any]] = {}
    future_version_counts: dict[str, int] = defaultdict(int)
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
        for fver, fsyms in parsed.get("future_versions", {}).items():
            future_version_counts[fver] += len(fsyms)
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

    ref_present = [lib for lib in ADR0010_CORE_NDK_LIBS if lib in libraries]
    ref_missing = [lib for lib in ADR0010_CORE_NDK_LIBS if lib not in libraries]
    return {
        "schema": "westlake.ndk_export_gate.v2",
        "api_level": api_level,
        "library_count": len(libraries),
        "total_symbols": sum(v["symbol_count"] for v in libraries.values()),
        "reference_core_libraries_present": ref_present,
        "reference_core_libraries_missing": ref_missing,
        "future_version_counts": dict(sorted(future_version_counts.items())),
        "libraries": libraries,
        "evaluation": {
            "status": "not_evaluated",
            "gate_passed": False,
            "note": "reference catalog only; pass --provider-dir or --deployed-manifest to evaluate runtime exports",
        },
    }


def _load_deployed_manifest_exports(manifest_path: Path) -> dict[str, set[str]]:
    """Load exported symbol sets from an OH firmware ABI manifest or nm -D JSON."""
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    out: dict[str, set[str]] = {}
    if isinstance(raw.get("firmware"), dict):
        src = raw["firmware"]
    elif isinstance(raw.get("libraries"), dict):
        src = raw["libraries"]
    elif isinstance(raw.get("exports"), dict):
        src = raw["exports"]
    else:
        src = raw
    for lib_name, entry in src.items():
        if not isinstance(lib_name, str) or not lib_name.endswith(".so"):
            continue
        if isinstance(entry, list):
            syms = {str(s).split("@", 1)[0] for s in entry if s}
        elif isinstance(entry, dict):
            raw_syms = entry.get("exports") or entry.get("symbols") or []
            syms = {str(s).split("@", 1)[0] for s in raw_syms if s}
        else:
            continue
        if syms:
            out.setdefault(lib_name, set()).update(syms)
    return out


def evaluate_export_gate(
    gate: dict[str, Any],
    provider_dirs: list[Path] | None = None,
    *,
    deployed_manifests: list[Path] | None = None,
    baseline_eval: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare the NDK reference catalog against actual deployed runtime/shim libraries or nm -D manifests."""
    available: dict[str, dict[str, Any]] = {}
    sources_used: list[str] = []

    for directory in provider_dirs or []:
        if not directory.is_dir():
            continue
        sources_used.append(f"dir:{directory.name}")
        for name, info in ndk.library_exports(directory).items():
            if ndk.is_variant(name):
                continue
            cur = available.setdefault(name, {"exports": set(), "versions": {}})
            cur["exports"] |= info["exports"]
            cur["versions"].update(info["versions"])

    for mpath in deployed_manifests or []:
        if not mpath.is_file():
            continue
        sources_used.append(f"manifest:{mpath.name}")
        for name, syms in _load_deployed_manifest_exports(mpath).items():
            cur = available.setdefault(name, {"exports": set(), "versions": {}})
            cur["exports"] |= syms

    all_exports: set[str] = set()
    for info in available.values():
        all_exports |= info["exports"]

    per_lib: dict[str, Any] = {}
    total_req = 0
    total_cov = 0
    missing_all: dict[str, list[str]] = {}
    for lib_name, spec in sorted(gate["libraries"].items()):
        req_syms = set(spec["symbols"])
        lib_syms = available.get(lib_name, {}).get("exports", set())
        direct_hit = req_syms & lib_syms
        global_hit = req_syms & all_exports
        missing = sorted(req_syms - global_hit)
        total_req += len(req_syms)
        total_cov += len(global_hit)
        if missing:
            missing_all[lib_name] = missing
        per_lib[lib_name] = {
            "required": len(req_syms),
            "direct_covered": len(direct_hit),
            "any_lib_covered": len(global_hit),
            "missing_count": len(missing),
            "coverage_pct": round(100.0 * len(global_hit) / len(req_syms), 1) if req_syms else 100.0,
            "sample_missing": missing[:15],
            "missing_symbols": missing,
        }

    deployed_core_present = [
        lib for lib in ADR0010_CORE_NDK_LIBS
        if lib in per_lib and per_lib[lib]["any_lib_covered"] > 0
    ]
    deployed_core_missing = [
        lib for lib in ADR0010_CORE_NDK_LIBS
        if lib not in deployed_core_present
    ]
    missing_total = total_req - total_cov

    new_missing: list[str] = []
    if baseline_eval and isinstance(baseline_eval.get("per_library"), dict):
        base_per_lib = baseline_eval["per_library"]
        for lib_name, cur_missing in missing_all.items():
            prev_info = base_per_lib.get(lib_name) or {}
            prev_missing = set(prev_info.get("missing_symbols") or prev_info.get("sample_missing") or [])
            for sym in cur_missing:
                if sym not in prev_missing:
                    new_missing.append(f"{lib_name}:{sym}")

    gate_passed = (len(new_missing) == 0) if baseline_eval else (missing_total == 0 and total_req > 0)
    return {
        "status": "evaluated",
        "sources": sources_used,
        "deployed_library_count": len(available),
        "deployed_core_libraries_present": deployed_core_present,
        "deployed_core_libraries_missing": deployed_core_missing,
        "total_required": total_req,
        "total_covered": total_cov,
        "missing_symbols_total": missing_total,
        "coverage_pct": round(100.0 * total_cov / total_req, 1) if total_req else 0.0,
        "baseline_compared": bool(baseline_eval),
        "new_missing_symbols": sorted(new_missing),
        "gate_passed": gate_passed,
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


def audit_divergence_translations(
    parity: dict[str, Any],
    *,
    shim_sources: list[Path] | None = None,
    translation_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit each Bionic-vs-OH-musl divergence against shim translation sites & tests (ADR-0011 Review V11-4).

    Every divergence row receives a ``translation_site``, ``test``, and
    ``status`` (``translated`` or ``untranslated``). Any untranslated
    divergence fails ``gate_passed``.
    """
    src_blobs: list[tuple[str, str]] = []
    for sp in shim_sources or []:
        if sp.is_file():
            src_blobs.append((sp.name, sp.read_text(encoding="utf-8", errors="ignore")))

    def find_symbol(pattern: str) -> str | None:
        rx = re.compile(pattern)
        for fname, txt in src_blobs:
            m = rx.search(txt)
            if m:
                lineno = txt[: m.start()].count("\n") + 1
                return f"{fname}:{lineno}"
        return None

    manual = translation_map or {}
    rows: list[dict[str, Any]] = []
    for d in parity.get("divergences") or []:
        cat = str(d.get("category") or "")
        name = str(d.get("name") or "")
        bval = d.get("bionic")
        mval = d.get("musl")

        override = manual.get(name) or manual.get(f"{cat}:{name}")
        if override:
            site = str(override.get("translation_site") or "")
            test = str(override.get("test") or "")
            status = str(override.get("status") or ("translated" if site else "untranslated"))
            note = str(override.get("note") or "")
        elif not src_blobs:
            site = ""
            test = ""
            status = "untranslated"
            note = "no --shim-source or --translation-map supplied"
        elif cat == "sysconf":
            site = find_symbol(r"\blong\s+sysconf\s*\(") or ""
            test = "probes/bionic-conformance (bionic:sysconf-and-pathconf)" if site else ""
            status = "translated" if site else "untranslated"
            note = "sysconf constant translation table" if site else "missing sysconf wrapper"
        elif cat == "pathconf":
            site = find_symbol(r"\blong\s+f?pathconf\s*\(") or ""
            test = "probes/bionic-conformance (bionic:sysconf-and-pathconf)" if site else ""
            status = "translated" if site else "untranslated"
            note = "pathconf/fpathconf wrapper" if site else "missing pathconf/fpathconf wrapper"
        elif cat == "confstr":
            site = find_symbol(r"\bsize_t\s+confstr\s*\(") or ""
            test = "probes/bionic-conformance (bionic:sysconf-and-pathconf)" if site else ""
            status = "translated" if site else "untranslated"
            note = "confstr wrapper" if site else "no confstr wrapper in shim"
        elif cat == "netdb" and name == "AI_NUMERICSERV":
            ga_site = find_symbol(r"\bint\s+getaddrinfo\s*\(")
            flag_site = find_symbol(r"AI_NUMERICSERV|0x0*400\b|1024") if ga_site else None
            site = flag_site or ""
            test = "probes/bionic-conformance (bionic:addrinfo-and-netdb)" if site else ""
            status = "translated" if site else "untranslated"
            note = "hints->ai_flags AI_NUMERICSERV translation" if site else "getaddrinfo wrapper does not translate AI_NUMERICSERV (8 vs 1024)"
        elif cat == "netdb" and name.startswith("EAI_"):
            gai_str = find_symbol(r"\bconst\s+char\s*\*\s*gai_strerror\s*\(")
            gni = find_symbol(r"\bint\s+getnameinfo\s*\(")
            if gai_str and gni:
                site = f"{gai_str}, {gni}"
                test = "probes/bionic-conformance (bionic:addrinfo-and-netdb)"
                status = "translated"
                note = "gai_strerror + getnameinfo EAI_* translation"
            else:
                missing_fns = [fn for fn, hit in (("gai_strerror", gai_str), ("getnameinfo", gni)) if not hit]
                site = ""
                test = ""
                status = "untranslated"
                note = f"missing wrapper(s): {', '.join(missing_fns)}"
        elif cat == "layout" and "addrinfo" in name:
            site = find_symbol(r"\bint\s+getaddrinfo\s*\(|bionic_addrinfo|copy_addrinfo") or ""
            test = "probes/bionic-conformance (bionic:addrinfo-and-netdb)" if site else ""
            status = "translated" if site else "untranslated"
            note = "getaddrinfo/freeaddrinfo addrinfo field-swap wrapper" if site else "missing getaddrinfo wrapper"
        elif cat == "layout" and ("sigset_t" in name or "sigaction" in name):
            site = find_symbol(r"\bint\s+sigaction\s*\(") or ""
            test = "probes/bionic-conformance (bionic:sigset-and-sigaction)" if site else ""
            status = "translated" if site else "untranslated"
            note = "sigaction/sigset translation wrapper" if site else "missing sigaction wrapper"
        else:
            site = ""
            test = ""
            status = "untranslated"
            note = "no shim translation registered"

        rows.append({
            "category": cat,
            "name": name,
            "bionic": bval,
            "musl": mval,
            "status": status,
            "translation_site": site or "-",
            "test": test or "-",
            "note": note,
        })

    untranslated = [r for r in rows if r["status"] != "translated"]
    return {
        "total_divergences": len(rows),
        "translated_count": len(rows) - len(untranslated),
        "untranslated_count": len(untranslated),
        "gate_passed": len(untranslated) == 0,
        "untranslated_names": [r["name"] for r in untranslated],
        "rows": rows,
    }


def render_parity_markdown(parity: dict[str, Any], gate: dict[str, Any] | None = None) -> str:
    lines = [
        "# ADR-0010 / ADR-0011 Layer 1 Build-Time ABI Gate",
        "",
        f"- **Architecture:** `{parity['arch']}`",
        f"- **Dual-header checks:** **{parity['total_checks']}** "
        f"(**{parity['matched']}** exact matches, **{parity['diverged']}** Bionic-vs-OH-musl divergences requiring shim translation)",
    ]
    ta = parity.get("translation_audit")
    if ta:
        verdict = "PASS" if ta["gate_passed"] else "FAIL"
        lines.append(
            f"- **Shim translation audit (V11-4):** **{verdict}** — "
            f"**{ta['translated_count']}/{ta['total_divergences']}** translated, "
            f"**{ta['untranslated_count']}** untranslated"
        )
    lines.extend([
        "",
        "## Dual-Header Parity Summary (Bionic vs. OH musl)",
        "",
        "| Category | Matched | Diverged |",
        "|---|---:|---:|",
    ])
    for cat, counts in parity["by_category"].items():
        lines.append(f"| `{cat}` | {counts['matched']} | {counts['diverged']} |")

    if ta and ta.get("rows"):
        lines.extend([
            "",
            "## Measured Bionic-vs-OH-musl Divergences & Shim Translation Audit",
            "",
            "| Category | Constant / Struct Field | AOSP Bionic | OH musl | Status | Translation Site | Test | Note |",
            "|---|---|---:|---:|---|---|---|---|",
        ])
        for r in ta["rows"]:
            st = "**UNTRANSLATED**" if r["status"] != "translated" else "translated"
            lines.append(
                f"| `{r['category']}` | `{r['name']}` | `{r['bionic']}` | `{r['musl']}` | "
                f"{st} | `{r['translation_site']}` | `{r['test']}` | {r['note']} |"
            )
    elif parity["divergences"]:
        lines.extend([
            "",
            "## Measured Bionic-vs-OH-musl Divergences (Translation Audit Not Run)",
            "",
            "| Category | Constant / Struct Field | AOSP Bionic | OH musl |",
            "|---|---|---:|---:|",
        ])
        for d in parity["divergences"]:
            lines.append(f"| `{d['category']}` | `{d['name']}` | `{d['bionic']}` | `{d['musl']}` |")

    if gate:
        ref_present = gate.get("reference_core_libraries_present", gate.get("core_libraries_present", []))
        ref_missing = gate.get("reference_core_libraries_missing", gate.get("core_libraries_missing", []))
        lines.extend([
            "",
            "## Public NDK Export Gate",
            "",
            f"- **Target API Level:** {gate['api_level']} · **Reference libraries:** {gate['library_count']} · **Reference public symbols:** {gate['total_symbols']}",
            f"- **Reference catalog core libraries:** {len(ref_present)}/{len(ADR0010_CORE_NDK_LIBS)} "
            f"(missing from reference: {', '.join(ref_missing) or 'none'})",
        ])
        fvers = gate.get("future_version_counts") or {}
        if fvers:
            lines.append(
                "- **Tracked post-API version tags (ADR-0013):** "
                + ", ".join(f"`{k}`={v}" for k, v in sorted(fvers.items()))
            )
        ev = gate.get("evaluation") or {}
        if ev.get("status") == "evaluated":
            ev_verdict = "PASS" if ev.get("gate_passed") else "FAIL"
            lines.extend([
                f"- **Deployed runtime/shim evaluation:** **{ev_verdict}** "
                f"(sources: {', '.join(ev.get('sources') or []) or 'none'})",
                f"- **Deployed symbol coverage:** **{ev['total_covered']}/{ev['total_required']}** "
                f"({ev['coverage_pct']}%) · **Missing symbols:** {ev['missing_symbols_total']} · "
                f"**Deployed core libs covered:** {len(ev['deployed_core_libraries_present'])}/{len(ADR0010_CORE_NDK_LIBS)} "
                f"(missing: {', '.join(ev['deployed_core_libraries_missing']) or 'none'})",
            ])
            if ev.get("baseline_compared"):
                lines.append(f"- **New missing symbols vs baseline:** {len(ev.get('new_missing_symbols') or [])}")
            lines.extend([
                "",
                "| Library | Required | Direct | Any-Lib Covered | Missing | Coverage | Sample Missing |",
                "|---|---:|---:|---:|---:|---:|---|",
            ])
            for lib_name, info in sorted((ev.get("per_library") or {}).items()):
                sample = ", ".join(f"`{s}`" for s in info.get("sample_missing", [])[:5]) or "-"
                lines.append(
                    f"| `{lib_name}` | {info['required']} | {info['direct_covered']} | "
                    f"{info['any_lib_covered']} | {info['missing_count']} | {info['coverage_pct']}% | {sample} |"
                )
        else:
            lines.append(
                "- **Deployed runtime/shim evaluation:** **NOT EVALUATED** "
                "(reference catalog only — pass `--provider-dir` or `--deployed-manifest` to diff against deployed libraries)"
            )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ADR-0010 L1.1 NDK export gate & Bionic-vs-musl dual-header ABI parity.")
    ap.add_argument("--ndk-api-dir", type=Path, help="NDK sysroot arm64 API dir (e.g. .../aarch64-linux-android/35).")
    ap.add_argument("--map-txt", action="append", default=[], help="Optional `libname.so=/path/to/lib.map.txt` (repeatable).")
    ap.add_argument("--api-level", type=int, default=37, help="Target Android API level for .map.txt filtering (default: 37 / AOSP 17).")
    ap.add_argument("--bionic-clang", type=Path, help="Path to aarch64-linux-android*-clang.")
    ap.add_argument("--musl-root", type=Path, help="Path to OpenHarmony musl source tree (with include/ & arch/aarch64/).")
    ap.add_argument("--provider-dir", action="append", type=Path, default=[], help="Deployed runtime/shim .so dir(s) to diff against gate.")
    ap.add_argument("--deployed-manifest", action="append", type=Path, default=[], help="Deployed nm -D / firmware ABI JSON manifest(s) to diff against gate.")
    ap.add_argument("--baseline-eval", type=Path, help="Optional prior ndk-export-gate.json to fail only on newly missing symbols.")
    ap.add_argument("--shim-source", action="append", type=Path, default=[], help="Shim C/C++ source file(s) to audit divergence translation coverage (V11-4).")
    ap.add_argument("--translation-map", type=Path, help="Optional JSON mapping divergent symbol/field -> {translation_site, test, status}.")
    ap.add_argument("--fail-on-missing-symbols", action="store_true", help="Exit 1 if deployed export evaluation fails.")
    ap.add_argument("--fail-on-untranslated", action="store_true", help="Exit 1 if any Bionic-vs-musl divergence is untranslated.")
    ap.add_argument("--out", required=True, type=Path, help="Output directory.")
    args = ap.parse_args(argv)

    args.out.mkdir(parents=True, exist_ok=True)
    rc = 0
    gate: dict[str, Any] | None = None
    if args.ndk_api_dir:
        maps: dict[str, Path] = {}
        for spec in args.map_txt:
            if "=" in spec:
                k, v = spec.split("=", 1)
                maps[k.strip()] = Path(v.strip())
        gate = generate_ndk_export_gate(args.ndk_api_dir, map_files=maps, api_level=args.api_level)
        if args.provider_dir or args.deployed_manifest:
            base_eval = None
            if args.baseline_eval and args.baseline_eval.is_file():
                raw_base = json.loads(args.baseline_eval.read_text(encoding="utf-8"))
                base_eval = raw_base.get("evaluation", raw_base)
            gate["evaluation"] = evaluate_export_gate(
                gate,
                args.provider_dir,
                deployed_manifests=args.deployed_manifest,
                baseline_eval=base_eval,
            )
            if args.fail_on_missing_symbols and not gate["evaluation"]["gate_passed"]:
                rc = 1
        elif args.fail_on_missing_symbols:
            rc = 1
        (args.out / "ndk-export-gate.json").write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
        ev = gate["evaluation"]
        print(
            f"ndk-export-gate: api={gate['api_level']} ref_libs={gate['library_count']} "
            f"ref_syms={gate['total_symbols']} eval={ev['status']} -> {args.out / 'ndk-export-gate.json'}"
        )

    parity: dict[str, Any] | None = None
    if args.bionic_clang and args.musl_root:
        parity = probe_dual_header_parity(args.bionic_clang, args.musl_root)
        tmap = json.loads(args.translation_map.read_text(encoding="utf-8")) if args.translation_map else None
        if args.shim_source or tmap is not None:
            parity["translation_audit"] = audit_divergence_translations(
                parity,
                shim_sources=args.shim_source,
                translation_map=tmap,
            )
            if args.fail_on_untranslated and not parity["translation_audit"]["gate_passed"]:
                rc = 1
        elif args.fail_on_untranslated:
            rc = 1
        (args.out / "dual-header-parity.json").write_text(json.dumps(parity, indent=2) + "\n", encoding="utf-8")
        (args.out / "ABI-GATE.md").write_text(render_parity_markdown(parity, gate), encoding="utf-8")
        print(
            f"dual-header-parity: {parity['matched']}/{parity['total_checks']} matched, "
            f"{parity['diverged']} divergences -> {args.out / 'ABI-GATE.md'}"
        )
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
