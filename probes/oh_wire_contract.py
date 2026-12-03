#!/usr/bin/env python3
"""OH Host Wire-Contract Gate (Symbol + Behavioral) — ADR-0010 Layer 1.2.

Subcommands:
  diff          Diff two OH firmware ABI manifests (e.g. oh61 vs oh70) and optionally gate
                against a required-symbols manifest.
  capture       Pull linked OH host libraries from a live board over hdc and emit a firmware
                ABI JSON manifest (compatible with oh61-firmware-abi.json).
  probe-device  Run fast, read-only behavioral wire-contract checks against a live OH board
                (firmware/GPU identity, host services, ability/window dumper timings,
                libapk_installer.so presence, core OH graphics/media host libraries).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Default OH host libraries inspected during behavioral smoke when no manifest list is provided.
CORE_OH_HOST_LIBS = (
    "libEGL.so",
    "libGLESv3.so",
    "libnative_window.so",
    "libohaudio.so",
    "libnative_media_vdec.so",
    "libnative_media_adec.so",
    "libnative_media_codecbase.so",
    "libhilog.so",
    "libsurface.z.so",
    "libwm.z.so",
    "libability_runtime.z.so",
    "libapk_installer.so",
)

OH_LIB_SEARCH_DIRS = (
    "/system/lib64",
    "/system/lib64/platformsdk",
    "/system/lib64/chipset-pub-sdk",
    "/system/lib64/chipset-sdk",
    "/system/lib64/chipset-sdk-sp",
    "/system/lib64/ndk",
    "/system/lib64/module",
    "/vendor/lib64",
    "/vendor/lib64/chipsetsdk",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_symbol_names(lib_entry: dict[str, Any]) -> set[str]:
    syms = lib_entry.get("symbols")
    if isinstance(syms, dict):
        return set(syms.keys())
    if isinstance(syms, list):
        return set(syms)
    return set()


def parse_readelf_exports(readelf_text: str) -> dict[str, dict[str, Any]]:
    """Parse ``readelf --wide -Ws`` dynamic symbol output into firmware-abi symbol entries."""
    symbols: dict[str, dict[str, Any]] = {}
    in_dynsym = False
    for line in readelf_text.splitlines():
        if "Symbol table '.dynsym'" in line:
            in_dynsym = True
            continue
        if in_dynsym and line.startswith("Symbol table '"):
            in_dynsym = False
            continue
        if not in_dynsym:
            continue
        parts = line.split()
        # Format: Num: Value Size Type Bind Vis Ndx Name
        if len(parts) < 8 or not parts[0].endswith(":"):
            continue
        size_raw, sym_type, binding, _vis, ndx, raw_name = (
            parts[2],
            parts[3],
            parts[4],
            parts[5],
            parts[6],
            parts[7],
        )
        if ndx == "UND" or binding not in {"GLOBAL", "WEAK"}:
            continue
        default_version = "@@" in raw_name
        if "@@" in raw_name:
            name, version = raw_name.split("@@", 1)
        elif "@" in raw_name:
            name, version = raw_name.split("@", 1)
        else:
            name, version = raw_name, None
        if not name:
            continue
        try:
            size = int(size_raw, 0)
        except ValueError:
            size = 0
        symbols[name] = {
            "binding": binding,
            "default_version": default_version,
            "size": size,
            "type": sym_type,
            "version": version,
        }
    return symbols


def diff_firmware_manifests(
    base: dict[str, Any],
    target: dict[str, Any],
    required_symbols: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Compare two OH firmware ABI manifests and optionally gate required adapter symbols."""
    base_fw = base.get("firmware") or {}
    target_fw = target.get("firmware") or {}

    missing_libs = sorted(set(base_fw) - set(target_fw))
    added_libs = sorted(set(target_fw) - set(base_fw))
    common_libs = sorted(set(base_fw) & set(target_fw))

    changed_libs: list[str] = []
    cpp_changed_libs: list[str] = []
    libs_with_cpp_removals: list[str] = []
    libs_with_c_removals: list[str] = []
    addition_only_libs: list[str] = []
    per_lib: dict[str, dict[str, Any]] = {}

    for lib in common_libs:
        b_syms = _extract_symbol_names(base_fw[lib])
        t_syms = _extract_symbol_names(target_fw[lib])
        removed = sorted(b_syms - t_syms)
        added = sorted(t_syms - b_syms)
        if not removed and not added:
            continue
        changed_libs.append(lib)
        removed_cpp = [s for s in removed if s.startswith("_Z")]
        removed_c = [s for s in removed if not s.startswith("_Z")]
        added_cpp = [s for s in added if s.startswith("_Z")]
        if removed_cpp or added_cpp:
            cpp_changed_libs.append(lib)
        if removed_cpp:
            libs_with_cpp_removals.append(lib)
        if removed_c:
            libs_with_c_removals.append(lib)
        if not removed and added:
            addition_only_libs.append(lib)
        per_lib[lib] = {
            "base_symbol_count": len(b_syms),
            "target_symbol_count": len(t_syms),
            "removed_total": len(removed),
            "removed_cpp_count": len(removed_cpp),
            "removed_c_count": len(removed_c),
            "added_total": len(added),
            "removed_cpp_sample": removed_cpp[:15],
            "removed_c_sample": removed_c[:15],
        }

    missing_required: list[dict[str, str]] = []
    if required_symbols:
        for lib, req_list in sorted(required_symbols.items()):
            t_entry = target_fw.get(lib)
            if t_entry is None:
                for sym in req_list:
                    missing_required.append({"library": lib, "symbol": sym, "reason": "library-missing"})
                continue
            t_syms = _extract_symbol_names(t_entry)
            for sym in req_list:
                if sym not in t_syms:
                    missing_required.append({"library": lib, "symbol": sym, "reason": "symbol-missing"})

    return {
        "generated_at": utc_now(),
        "summary": {
            "base_lib_count": len(base_fw),
            "target_lib_count": len(target_fw),
            "common_lib_count": len(common_libs),
            "missing_lib_count": len(missing_libs),
            "added_lib_count": len(added_libs),
            "changed_lib_count": len(changed_libs),
            "cpp_changed_lib_count": len(cpp_changed_libs),
            "libs_with_cpp_removals_count": len(libs_with_cpp_removals),
            "libs_with_c_removals_count": len(libs_with_c_removals),
            "addition_only_lib_count": len(addition_only_libs),
            "missing_required_count": len(missing_required),
        },
        "gate_passed": len(missing_required) == 0,
        "missing_libs": missing_libs,
        "added_libs": added_libs,
        "libs_with_cpp_removals": libs_with_cpp_removals,
        "libs_with_c_removals": libs_with_c_removals,
        "addition_only_libs": addition_only_libs,
        "missing_required": missing_required,
        "per_lib": per_lib,
    }


class HdcRunner:
    def __init__(self, hdc: str, serial: str):
        self.serial = serial
        self.base_cmd = shlex.split(hdc) + ["-t", serial]

    def _invalidate_wsl_interop_cache(self) -> None:
        cache = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"wl-wsl-interop-{os.getuid()}"
        try:
            cache.unlink(missing_ok=True)
        except OSError:
            pass

    def shell(self, command: str, timeout: int = 30) -> tuple[int, str, float]:
        last_rc, last_out, last_ms = 1, "", 0.0
        for attempt in range(3):
            t0 = time.monotonic()
            try:
                proc = subprocess.run(
                    self.base_cmd + ["shell", command],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                last_rc, last_out, last_ms = 124, "", round((time.monotonic() - t0) * 1000.0, 1)
                self._invalidate_wsl_interop_cache()
                time.sleep(0.5)
                continue
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
            out = proc.stdout.replace("\r", "")
            err = proc.stderr.replace("\r", "")
            last_rc, last_out, last_ms = proc.returncode, out, elapsed_ms
            if "UtilAcceptVsock" in (out + err):
                self._invalidate_wsl_interop_cache()
                time.sleep(0.5)
                continue
            if proc.returncode == 0 or out.strip():
                return proc.returncode, out, elapsed_ms
            if attempt < 2:
                time.sleep(0.5)
        return last_rc, last_out, last_ms

    def pull(self, remote_path: str, local_path: Path, timeout: int = 60) -> bool:
        # Run from local_path.parent with relative filename so Windows hdc.exe under WSL works.
        for attempt in range(2):
            proc = subprocess.run(
                self.base_cmd + ["file", "recv", remote_path, local_path.name],
                cwd=str(local_path.parent),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                check=False,
            )
            if proc.returncode == 0 and local_path.exists() and local_path.stat().st_size > 0:
                return True
            if attempt == 0:
                time.sleep(0.5)
        return False


def _locate_device_libs(runner: HdcRunner, lib_names: list[str]) -> dict[str, str]:
    search = " ".join(shlex.quote(d) for d in OH_LIB_SEARCH_DIRS)
    names = " ".join(shlex.quote(n) for n in lib_names)
    cmd = (
        f"for n in {names}; do "
        f"found=; "
        f"for d in {search}; do "
        f"if [ -f \"$d/$n\" ]; then found=\"$d/$n\"; break; fi; "
        f"done; "
        f"if [ -n \"$found\" ]; then echo \"$n=$found\"; fi; "
        f"done"
    )
    _rc, out, _ms = runner.shell(cmd, timeout=45)
    found: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            if k.strip() and v.strip().startswith("/"):
                found[k.strip()] = v.strip()
    return found


def capture_device_manifest(
    runner: HdcRunner,
    lib_names: list[str],
    staging_dir: Path | None = None,
) -> dict[str, Any]:
    """Pull requested OH libraries from the board and build an ABI JSON manifest."""
    _rc, meta_out, _ms = runner.shell(
        "echo FULLNAME=$(param get const.ohos.fullname 2>/dev/null); "
        "echo API=$(param get const.ohos.apiversion 2>/dev/null); "
        "echo MODEL=$(param get const.product.model 2>/dev/null); "
        "echo ARCH=$(uname -m 2>/dev/null)",
        timeout=20,
    )
    meta: dict[str, str] = {}
    for line in meta_out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            meta[k.strip().lower()] = v.strip()

    located = _locate_device_libs(runner, lib_names)
    firmware: dict[str, Any] = {}
    missing: list[str] = [name for name in lib_names if name not in located]

    ctx = tempfile.TemporaryDirectory(prefix="wl-oh-abi-") if staging_dir is None else None
    work_dir = Path(ctx.name) if ctx is not None else staging_dir
    assert work_dir is not None
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        for name, remote_path in sorted(located.items()):
            local_file = work_dir / name
            if local_file.exists():
                local_file.unlink()
            if not runner.pull(remote_path, local_file, timeout=60):
                missing.append(name)
                continue
            raw = local_file.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            proc = subprocess.run(
                ["readelf", "--wide", "-d", "-Ws", str(local_file)],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=30,
                check=False,
            )
            needed = sorted(set(re.findall(r"\(NEEDED\).*\[([^]]+)\]", proc.stdout)))
            symbols = parse_readelf_exports(proc.stdout)
            firmware[name] = {
                "path": remote_path,
                "sha256": sha,
                "bytes": len(raw),
                "needed": needed,
                "symbols": symbols,
            }
            if ctx is not None:
                local_file.unlink(missing_ok=True)
    finally:
        if ctx is not None:
            ctx.cleanup()

    return {
        "generated_at": utc_now(),
        "device": meta,
        "requested_lib_count": len(lib_names),
        "captured_lib_count": len(firmware),
        "missing_libs": sorted(set(missing)),
        "firmware": firmware,
    }


def detect_gpu_stack(shell_probe_out: str) -> str:
    lower = shell_probe_out.lower()
    if "mesa" in lower or "freedreno" in lower or "kgsl" in lower or "adreno" in lower:
        return "mesa-adreno"
    if "mali" in lower or "bifrost" in lower or "valhall" in lower:
        return "mali"
    return "unknown"


BEHAVIORAL_WIRE_CONTRACTS: tuple[dict[str, str], ...] = (
    {
        "name": "oh:behavior:foreground-deadline-204",
        "adr_ref": "westlake#204",
        "description": "Foreground-report deadline before OH half-timeout stack dump",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:ability-lifecycle-timeouts",
        "adr_ref": "ADR-0010 L1.2",
        "description": "Ability lifecycle start/foreground/background/terminate timeout envelope",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:window-stacking-order",
        "adr_ref": "ADR-0010 L1.2",
        "description": "Sub-window and dialog stacking order vs. creation order",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:session-connect-and-teardown",
        "adr_ref": "ADR-0010 L1.2",
        "description": "ISession::Connect, avoid-area dispatch, and sub-window teardown",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:native-window-swapchain-fence",
        "adr_ref": "ADR-0010 L1.2",
        "description": "OHNativeWindow request/flush buffer swapchain and sync fence lifecycle",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:ohaudio-stream-lifecycle",
        "adr_ref": "ADR-0010 L1.2",
        "description": "OHAudio stream open, write, pause, stop, and release",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:avcodec-surface-decode",
        "adr_ref": "ADR-0010 L1.2",
        "description": "AVCodec hardware surface decode round-trip",
        "status": "not_implemented",
    },
)


def probe_device_liveness(runner: HdcRunner, *, device_label: str | None = None) -> dict[str, Any]:
    """Run fast read-only host liveness checks against a live OH board.

    IMPORTANT (ADR-0010 Review V10-2): these checks prove host service and
    library *liveness* only. The 7 behavioral host contracts (foreground
    deadline #204, lifecycle timeouts, window stacking, session teardown,
    swapchain/fence, OHAudio, AVCodec) are tracked separately under
    ``behavioral_contracts`` and remain ``not_implemented`` until each has a
    dedicated probe that would fail on a regressing firmware.
    """
    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool, detail: str, latency_ms: float | None = None) -> None:
        item: dict[str, Any] = {
            "name": name,
            "category": "liveness",
            "passed": passed,
            "detail": detail,
        }
        if latency_ms is not None:
            item["latency_ms"] = latency_ms
        checks.append(item)

    # 1. Firmware & GPU stack identity
    rc, id_out, ms = runner.shell(
        "echo FULLNAME=$(param get const.ohos.fullname 2>/dev/null); "
        "echo API=$(param get const.ohos.apiversion 2>/dev/null); "
        "echo MODEL=$(param get const.product.model 2>/dev/null); "
        "echo HARDWARE=$(param get ohos.boot.hardware 2>/dev/null); "
        "echo ARCH=$(uname -m 2>/dev/null); "
        "for p in /dev/mali* /dev/kgsl* /dev/dri/* /system/lib64/*mesa* /system/lib64/*mali* "
        "/vendor/lib64/*mali* /vendor/lib64/*mesa* /vendor/lib64/*gallium* "
        "/vendor/lib64/chipsetsdk/*mali* /vendor/lib64/chipsetsdk/*mesa*; do "
        "[ -e \"$p\" ] && echo GPU_PATH=$p; done",
        timeout=20,
    )
    info: dict[str, str] = {}
    gpu_paths: list[str] = []
    for line in id_out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kl = k.strip().lower()
            if kl == "gpu_path":
                gpu_paths.append(v.strip())
            else:
                info[kl] = v.strip()
    info["gpu_hint"] = " ".join(gpu_paths)
    gpu_stack = detect_gpu_stack(info["gpu_hint"] + " " + info.get("hardware", ""))
    info["gpu_stack"] = gpu_stack
    add_check(
        "oh:liveness:firmware-identity",
        rc == 0 and bool(info.get("fullname")),
        f"fullname={info.get('fullname', '?')} api={info.get('api', '?')} "
        f"model={info.get('model', '?')} gpu={gpu_stack}",
        ms,
    )

    # 2. Core OH host services alive (foundation, render_service, audio, media, net)
    rc, ps_out, ms = runner.shell("ps -ef 2>/dev/null || ps -A 2>/dev/null", timeout=20)
    required_services = ("foundation", "render_service")
    optional_services = ("audio_server", "av_codec_service", "netmanager", "oh_android_broker")
    present_req = [s for s in required_services if s in ps_out]
    missing_req = [s for s in required_services if s not in ps_out]
    present_opt = [s for s in optional_services if s in ps_out]
    add_check(
        "oh:liveness:host-services-alive",
        rc == 0 and not missing_req,
        f"required_ok={present_req} missing_required={missing_req} optional_alive={present_opt}",
        ms,
    )

    # 3. Ability Manager dump responsiveness (< 5000 ms)
    rc, aa_out, ms = runner.shell("aa dump -a 2>&1 | head -n 40", timeout=25)
    aa_ok = rc == 0 and ("Mission" in aa_out or "Ability" in aa_out or "bundle name" in aa_out.lower())
    add_check(
        "oh:liveness:ability-manager-dump",
        aa_ok and ms < 5000.0,
        f"rc={rc} lines={len(aa_out.splitlines())} elapsed_ms={ms}",
        ms,
    )

    # 4. WindowManagerService / SceneBoard dump responsiveness (< 5000 ms)
    rc, wm_out, ms = runner.shell("hidumper -s WindowManagerService -a -a 2>&1 | head -n 60", timeout=25)
    wm_ok = rc == 0 and ("WindowName" in wm_out or "DisplayId" in wm_out or "WinId" in wm_out)
    has_focus_or_z = ("Focus" in wm_out or "ZOrder" in wm_out or "WindowName" in wm_out)
    add_check(
        "oh:liveness:window-manager-dump",
        wm_ok and has_focus_or_z and ms < 5000.0,
        f"rc={rc} lines={len(wm_out.splitlines())} has_window_rows={has_focus_or_z} elapsed_ms={ms}",
        ms,
    )

    # 5. Core graphics / media / installer host libraries present
    located = _locate_device_libs(runner, list(CORE_OH_HOST_LIBS))
    core_required = ("libEGL.so", "libGLESv3.so", "libsurface.z.so", "libhilog.so")
    missing_core = [lib for lib in core_required if lib not in located]
    add_check(
        "oh:liveness:core-host-libs",
        not missing_core,
        f"found={len(located)}/{len(CORE_OH_HOST_LIBS)} missing_core={missing_core} "
        f"has_apk_installer={'libapk_installer.so' in located}",
    )

    # 6. NativeWindow library, render_service screen dump & GPU device node presence
    rc_rs, rs_out, ms_rs = runner.shell("hidumper -s 10 -a screen 2>&1 | head -n 25", timeout=20)
    gpu_dev_ok = any(tok in info.get("gpu_hint", "") for tok in ("/dev/mali", "/dev/dri/", "/dev/kgsl"))
    nw_ok = ("libnative_window.so" in located and "libsurface.z.so" in located and "render_service" in present_req)
    add_check(
        "oh:liveness:native-window-and-gpu-node",
        nw_ok and gpu_dev_ok and rc_rs == 0 and ms_rs < 5000.0,
        f"gpu={gpu_stack} gpu_dev={gpu_dev_ok} nw_libs={nw_ok} rs_lines={len(rs_out.splitlines())} elapsed_ms={ms_rs}",
        ms_rs,
    )

    # 7. OHAudio & AVCodec host service + NDK library presence
    audio_libs_ok = "libohaudio.so" in located
    codec_libs_ok = ("libnative_media_vdec.so" in located and "libnative_media_codecbase.so" in located)
    audio_svc = "audio_server" in present_opt
    codec_svc = "av_codec_service" in present_opt
    add_check(
        "oh:liveness:audio-and-avcodec-present",
        audio_libs_ok and codec_libs_ok and audio_svc and codec_svc,
        f"audio_server={audio_svc} av_codec_service={codec_svc} libohaudio={audio_libs_ok} avcodec_libs={codec_libs_ok}",
    )

    # 8. Split-APK installer library presence & size check (when present on device)
    installer_path = located.get("libapk_installer.so")
    if installer_path:
        rc, stat_out, ms = runner.shell(
            f"ls -la {shlex.quote(installer_path)} && sha256sum {shlex.quote(installer_path)} 2>/dev/null || true",
            timeout=20,
        )
        add_check(
            "oh:liveness:apk-installer-lib",
            rc == 0 and installer_path in stat_out,
            stat_out.strip().replace("\n", " | ")[:240],
            ms,
        )
    else:
        add_check(
            "oh:liveness:apk-installer-lib",
            True,
            "absent on this host image (expected on OH 6.1 D600 without native APK installer)",
        )

    liveness_passed = all(c["passed"] for c in checks)
    label = device_label or info.get("model") or "unknown"
    return {
        "generated_at": utc_now(),
        "device_label": label,
        "probe_scope": "liveness_only",
        "firmware_info": info,
        "liveness_passed": liveness_passed,
        "behavioral_gate_status": "not_implemented",
        "behavioral_contracts": [dict(c) for c in BEHAVIORAL_WIRE_CONTRACTS],
        "passed": liveness_passed,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checks": checks,
    }


# Backwards-compatible alias; reports explicitly carry probe_scope="liveness_only".
probe_device_behavior = probe_device_liveness


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_diff = sub.add_parser("diff", help="Diff two OH firmware ABI JSON manifests")
    p_diff.add_argument("--base", type=Path, required=True, help="Baseline manifest (e.g. oh61-firmware-abi.json)")
    p_diff.add_argument("--target", type=Path, required=True, help="Target manifest (e.g. oh70-firmware-abi.json)")
    p_diff.add_argument("--required", type=Path, help="Optional JSON mapping lib -> [required symbols]")
    p_diff.add_argument("--out", type=Path, help="Optional output JSON report path")

    p_cap = sub.add_parser("capture", help="Capture a live board's OH host library ABI manifest via hdc")
    p_cap.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_cap.add_argument("--serial", required=True, help="Device serial/target")
    p_cap.add_argument("--from-manifest", type=Path, help="Use the library list from an existing ABI manifest")
    p_cap.add_argument("--staging-dir", type=Path, help="Optional directory for pulling libs (useful under WSL)")
    p_cap.add_argument("--out", type=Path, required=True, help="Output firmware ABI JSON path")

    p_probe = sub.add_parser("probe-device", help="Run host liveness checks on a live OH board (behavioral contracts tracked separately)")
    p_probe.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_probe.add_argument("--serial", required=True, help="Device serial/target")
    p_probe.add_argument("--device-label", help="Human-readable label for reports (avoids publishing raw serials)")
    p_probe.add_argument("--out", type=Path, help="Optional output JSON report path")

    args = parser.parse_args(argv)

    if args.cmd == "diff":
        base = json.loads(args.base.read_text(encoding="utf-8"))
        target = json.loads(args.target.read_text(encoding="utf-8"))
        req = json.loads(args.required.read_text(encoding="utf-8")) if args.required else None
        report = diff_firmware_manifests(base, target, req)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        s = report["summary"]
        print(
            f"common={s['common_lib_count']} changed={s['changed_lib_count']} "
            f"cpp_changed={s['cpp_changed_lib_count']} cpp_removals={s['libs_with_cpp_removals_count']} "
            f"c_removals={s['libs_with_c_removals_count']} addition_only={s['addition_only_lib_count']} "
            f"missing_libs={s['missing_lib_count']} gate_passed={report['gate_passed']}"
        )
        return 0 if report["gate_passed"] else 1

    if args.cmd == "capture":
        runner = HdcRunner(args.hdc, args.serial)
        if args.from_manifest:
            ref = json.loads(args.from_manifest.read_text(encoding="utf-8"))
            lib_names = sorted((ref.get("firmware") or {}).keys())
        else:
            lib_names = list(CORE_OH_HOST_LIBS)
        manifest = capture_device_manifest(runner, lib_names, staging_dir=args.staging_dir)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"captured={manifest['captured_lib_count']}/{manifest['requested_lib_count']} "
            f"missing={len(manifest['missing_libs'])} device={manifest['device'].get('fullname', '?')}"
        )
        return 0

    if args.cmd == "probe-device":
        runner = HdcRunner(args.hdc, args.serial)
        report = probe_device_liveness(runner, device_label=args.device_label)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        for chk in report["checks"]:
            status = "PASS" if chk["passed"] else "FAIL"
            print(f"[{status}] {chk['name']}: {chk['detail']}")
        print(
            f"liveness={report['passed_count']}/{report['total_count']} passed={report['liveness_passed']} "
            f"behavioral_gate={report['behavioral_gate_status']} ({len(report['behavioral_contracts'])} contracts pending)"
        )
        return 0 if report["liveness_passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
