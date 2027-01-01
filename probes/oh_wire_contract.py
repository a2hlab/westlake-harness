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
    {
        "name": "oh:behavior:audio-44100-48000-stutter-gate",
        "adr_ref": "ADR-0010 L1.2 / RC-61",
        "description": "2s 440Hz sine playback at 48kHz + 44.1kHz (AudioTrack + AAudio): Start ok, zero underruns, +-10% wall-clock, <=100ms head stall, zero OH StartAudioStream/HAL faults",
        "status": "not_implemented",
    },
    {
        "name": "oh:behavior:dmesg-gpu-fault-sentinel",
        "adr_ref": "ADR-0010 L1.2",
        "description": "120-frame GLES3 offscreen shader + texSubImage2D + FBO blit/swap stress with zero new dmesg/hilog adreno GPU faults, hangcheck recover, EGL_BAD_SURFACE, or context resets",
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


# ---------------------------------------------------------------------------
# Behavioral OH Host Wire Contracts (ADR-0010 L1.2 / Review V10-2)
# ---------------------------------------------------------------------------

def parse_aa_bundle_state(aa_dump_text: str, bundle: str) -> str:
    """Return the OH AbilityManager state (e.g. FOREGROUND, BACKGROUND, INITIAL) for `bundle`, or 'absent'."""
    if not bundle:
        return "absent"
    needle = f"bundle name [{bundle}]"
    lines = aa_dump_text.splitlines()
    for idx, line in enumerate(lines):
        if needle in line:
            window = "\n".join(lines[idx : idx + 12])
            m = re.search(r"state\s+#([A-Z_]+)", window)
            return m.group(1) if m else "present"
    return "absent"


def parse_wms_windows(wms_dump_text: str) -> list[dict[str, str]]:
    """Parse `hidumper -s WindowManagerService -a -a` rows into {window_name, display_id, win_id, z_order, raw}."""
    rows: list[dict[str, str]] = []
    for line in wms_dump_text.splitlines():
        s = line.strip()
        if not s or s.startswith("-") or s.startswith("WindowName") or s.startswith("Focus window"):
            continue
        parts = s.split()
        if len(parts) < 4:
            continue
        # Typical OH WMS table row: WindowName DisplayId Pid WinId Type Mode Flag ZOrder [Rect]
        if not parts[1].lstrip("-").isdigit():
            continue
        rows.append({
            "window_name": parts[0],
            "display_id": parts[1],
            "pid": parts[2] if len(parts) > 2 else "",
            "win_id": parts[3] if len(parts) > 3 else "",
            "z_order": parts[7] if len(parts) > 7 else "",
            "raw": s[:200],
        })
    return rows


def parse_oh_audio_devices(hidumper_3009_text: str) -> dict[str, list[str]]:
    """Parse `hidumper -s 3009 -a -d` output into active output and input device names."""
    outputs: list[str] = []
    inputs: list[str] = []
    section = ""
    for line in hidumper_3009_text.splitlines():
        low = line.lower()
        if "output device" in low:
            section = "output"
        elif "input device" in low:
            section = "input"
        m_name = re.search(r"\b(SPEAKER|EARPIECE|WIRED_HEADSET|BLUETOOTH_[A-Z0-9_]+|USB_HEADSET|MIC|HDMI)\b", line)
        if m_name:
            dev = m_name.group(1)
            if "role" in low and "input" in low or dev == "MIC" or section == "input":
                if dev not in inputs:
                    inputs.append(dev)
            else:
                if dev not in outputs:
                    outputs.append(dev)
    return {"outputs": outputs, "inputs": inputs}



DMESG_GPU_FAULT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"adreno.*gpu\s*fault", re.IGNORECASE),
    re.compile(r"msm.*gpu\s*fault", re.IGNORECASE),
    re.compile(r"a6xx.*fault", re.IGNORECASE),
    re.compile(r"kgsl.*gpu\s*fault", re.IGNORECASE),
    re.compile(r"mali.*gpu\s*fault", re.IGNORECASE),
    re.compile(r"hangcheck\s+recover", re.IGNORECASE),
    re.compile(r"gpu\s+hang", re.IGNORECASE),
    re.compile(r"arm-smmu.*unhandled\s+context\s+fault", re.IGNORECASE),
    re.compile(r"EGL_BAD_SURFACE", re.IGNORECASE),
    re.compile(r"GL_(?:INNOCENT|GUILTY|UNKNOWN)_CONTEXT_RESET_KHR", re.IGNORECASE),
    re.compile(r"resetStatus=0x825[345]", re.IGNORECASE),
)

AUDIO_HAL_FAULT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"StartAudioStream\]Start call server failed:4231987170"),
    re.compile(r"Policy start client failed,\s*reason:\s*-62980126"),
    re.compile(r"RenderGetVolThresholdImpl.*SndElementReadRange fail"),
    re.compile(r"ProcessOutputPipeNew\]Invalid paIndex:\s*4294967295"),
    re.compile(r"RenderSinkInit\]audioRendererSink_ init failed"),
    re.compile(r"OH_AudioTrack:.*OH Start failed"),
)

_DMESG_TS_RE = re.compile(r"^\[\s*([0-9]+\.[0-9]+)\]")


def parse_dmesg_timestamp(line: str) -> float | None:
    """Extract monotonic seconds from a kernel dmesg line `[ 1234.567890] ...`."""
    m = _DMESG_TS_RE.match(line.strip())
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def diff_new_dmesg_lines(before_text: str, after_text: str) -> list[str]:
    """Return kernel dmesg lines emitted strictly after `before_text`."""
    before_lines = [ln for ln in before_text.splitlines() if ln.strip()]
    after_lines = [ln for ln in after_text.splitlines() if ln.strip()]
    if not before_lines:
        return after_lines
    last_ts: float | None = None
    for ln in reversed(before_lines):
        ts = parse_dmesg_timestamp(ln)
        if ts is not None:
            last_ts = ts
            break
    before_tail = set(before_lines[-64:])
    out: list[str] = []
    for ln in after_lines:
        ts = parse_dmesg_timestamp(ln)
        if last_ts is not None and ts is not None:
            if ts < last_ts:
                continue
            if ts == last_ts and ln in before_tail:
                continue
            out.append(ln)
        elif ln not in before_tail:
            out.append(ln)
    return out


def find_gpu_fault_signatures(lines: list[str]) -> list[str]:
    """Scan dmesg/hilog lines for Adreno/Mesa/EGL/GLES GPU fault or context-reset signatures."""
    hits: list[str] = []
    for ln in lines:
        if "ExecuteCommand cmd:" in ln or "HDC_LOG:" in ln:
            continue
        if any(pat.search(ln) for pat in DMESG_GPU_FAULT_PATTERNS):
            hits.append(ln.strip()[:240])
    return hits


def find_audio_hal_faults(hilog_lines: list[str]) -> list[str]:
    """Scan hilog lines for OH audio_host / audio_server StartAudioStream or sink-init faults."""
    hits: list[str] = []
    for ln in hilog_lines:
        if "ExecuteCommand cmd:" in ln or "HDC_LOG:" in ln:
            continue
        if any(pat.search(ln) for pat in AUDIO_HAL_FAULT_PATTERNS):
            hits.append(ln.strip()[:240])
    return hits


def run_audio_stutter_and_gpu_fault_probes(
    runner: HdcRunner,
    *,
    media_apk: Path | None = None,
    gl_apk: Path | None = None,
    timeout_s: int = 45,
) -> dict[str, Any]:
    """Live-execute Probe 1 (media:audio-44100-48000-stutter-gate) and Probe 2 (gl:dmesg-gpu-fault-sentinel)."""
    checks: list[dict[str, Any]] = []

    def send_apk(local_apk: Path, remote_apk: str) -> bool:
        proc = subprocess.run(
            runner.base_cmd + ["file", "send", local_apk.name, remote_apk],
            cwd=str(local_apk.parent),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
        return proc.returncode == 0 and "Fail" not in (proc.stdout + proc.stderr)

    # ---- Probe 1: media:audio-44100-48000-stutter-gate ----
    if media_apk is not None and media_apk.is_file():
        pkg = "org.westlake.probe.media"
        remote_dir = "/data/local/tmp/wl_l1_audio_gate"
        remote_apk = f"{remote_dir}/{media_apk.name}"
        runner.shell(f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; rm -rf {remote_dir} && mkdir -p {remote_dir}", timeout=20)
        sent = send_apk(media_apk, remote_apk)
        inst_ok = False
        if sent:
            _, inst_out, _ = runner.shell(f"bm uninstall -n {pkg} >/dev/null 2>&1 || true; bm install -p {remote_apk}", timeout=90)
            inst_ok = "successfully" in inst_out.lower()
        ability = _resolve_main_ability(runner, pkg) or f"{pkg}.MainActivity"
        contract_line = ""
        audio_faults: list[str] = []
        pipe_count = -1
        if inst_ok:
            runner.shell("hilog -r >/dev/null 2>&1 || true", timeout=15)
            runner.shell(f"aa start -b {pkg} -a {shlex.quote(ability)}", timeout=30)
            deadline = time.monotonic() + timeout_s
            hilog_text = ""
            while time.monotonic() < deadline:
                time.sleep(2.0)
                _, hilog_text, _ = runner.shell("hilog -x 2>/dev/null", timeout=30)
                for ln in hilog_text.splitlines():
                    if "[WL-CONTRACT] media:audio-44100-48000-stutter-gate " in ln and "HDC_LOG" not in ln:
                        contract_line = ln.strip()
                if contract_line and ("[WL-CONTRACT] done" in hilog_text):
                    break
            audio_faults = find_audio_hal_faults(hilog_text.splitlines())
            _, ap_out, _ = runner.shell("hidumper -s 3009 -a -ap 2>/dev/null", timeout=15)
            m_pipe = re.search(r"TotalPipeNums:\s*(\d+)", ap_out)
            if m_pipe:
                pipe_count = int(m_pipe.group(1))
            runner.shell(f"aa force-stop {pkg} >/dev/null 2>&1 || true; bm uninstall -n {pkg} >/dev/null 2>&1 || true; rm -rf {remote_dir}", timeout=30)
        passed = bool(contract_line) and (" PASS " in contract_line) and (len(audio_faults) == 0)
        checks.append({
            "name": "oh:behavior:audio-44100-48000-stutter-gate",
            "category": "behavioral",
            "status": "pass" if passed else "fail",
            "passed": passed,
            "pipe_count": pipe_count,
            "audio_hal_fault_count": len(audio_faults),
            "audio_hal_fault_sample": audio_faults[:6],
            "contract_line": contract_line[:400],
            "detail": (
                f"contract={'PASS' if ' PASS ' in contract_line else 'FAIL'} "
                f"oh_audio_pipes={pipe_count} hal_faults={len(audio_faults)} "
                f"line={contract_line[-220:]}"
            ),
        })

    # ---- Probe 2: gl:dmesg-gpu-fault-sentinel ----
    if gl_apk is not None and gl_apk.is_file():
        pkg = "org.westlake.probe.glcontracts"
        remote_dir = "/data/local/tmp/wl_l1_gl_sentinel"
        remote_apk = f"{remote_dir}/{gl_apk.name}"
        runner.shell(f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; rm -rf {remote_dir} && mkdir -p {remote_dir}", timeout=20)
        sent = send_apk(gl_apk, remote_apk)
        inst_ok = False
        if sent:
            _, inst_out, _ = runner.shell(f"bm uninstall -n {pkg} >/dev/null 2>&1 || true; bm install -p {remote_apk}", timeout=90)
            inst_ok = "successfully" in inst_out.lower()
        ability = _resolve_main_ability(runner, pkg) or f"{pkg}.MainActivity"
        stress_line = ""
        verdict_line = ""
        new_dmesg_count = 0
        dmesg_faults: list[str] = []
        hilog_faults: list[str] = []
        if inst_ok:
            _, dmesg_before, _ = runner.shell("dmesg 2>/dev/null", timeout=20)
            runner.shell("hilog -r >/dev/null 2>&1 || true", timeout=15)
            runner.shell(f"aa start -b {pkg} -a {shlex.quote(ability)}", timeout=30)
            deadline = time.monotonic() + timeout_s
            hilog_text = ""
            while time.monotonic() < deadline:
                time.sleep(2.0)
                _, hilog_text, _ = runner.shell("hilog -x 2>/dev/null", timeout=30)
                for ln in hilog_text.splitlines():
                    if "HDC_LOG" in ln:
                        continue
                    if "[WL-GL-PROBE] check=gles3-fbo-stress " in ln:
                        stress_line = ln.strip()
                    if "[WL-GL-PROBE] verdict=" in ln:
                        verdict_line = ln.strip()
                if stress_line and verdict_line:
                    break
            _, dmesg_after, _ = runner.shell("dmesg 2>/dev/null", timeout=20)
            new_dmesg = diff_new_dmesg_lines(dmesg_before, dmesg_after)
            new_dmesg_count = len(new_dmesg)
            dmesg_faults = find_gpu_fault_signatures(new_dmesg)
            hilog_faults = find_gpu_fault_signatures(hilog_text.splitlines())
            runner.shell(f"aa force-stop {pkg} >/dev/null 2>&1 || true; bm uninstall -n {pkg} >/dev/null 2>&1 || true; rm -rf {remote_dir}", timeout=30)
        stress_ok = "verdict=PASS" in stress_line
        passed = stress_ok and (len(dmesg_faults) == 0) and (len(hilog_faults) == 0)
        checks.append({
            "name": "oh:behavior:dmesg-gpu-fault-sentinel",
            "category": "behavioral",
            "status": "pass" if passed else "fail",
            "passed": passed,
            "new_dmesg_lines": new_dmesg_count,
            "dmesg_gpu_fault_count": len(dmesg_faults),
            "hilog_gpu_fault_count": len(hilog_faults),
            "dmesg_gpu_fault_sample": dmesg_faults[:6],
            "hilog_gpu_fault_sample": hilog_faults[:6],
            "stress_line": stress_line[:400],
            "verdict_line": verdict_line[:240],
            "detail": (
                f"gles3_stress={'PASS' if stress_ok else 'FAIL'} "
                f"new_dmesg_lines={new_dmesg_count} dmesg_gpu_faults={len(dmesg_faults)} "
                f"hilog_gpu_faults={len(hilog_faults)} {stress_line[-180:]}"
            ),
        })

    return {
        "generated_at": utc_now(),
        "passed": all(c["passed"] for c in checks) and bool(checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checks": checks,
    }


def _index_l2_results(l2_doc: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    idx: dict[str, dict[str, Any]] = {}
    if not l2_doc:
        return idx
    for row in l2_doc.get("results") or []:
        name = str(row.get("probe") or "")
        if name:
            idx[name] = row
    return idx


def _resolve_main_ability(runner: HdcRunner, bundle: str) -> str | None:
    _rc, out, _ms = runner.shell(f"bm dump -n {shlex.quote(bundle)} 2>/dev/null", timeout=20)
    for pat in (
        r'"mainElementName"\s*:\s*"([^"]+)"',
        r'"mainAbility"\s*:\s*"([^"]+)"',
        r'"name"\s*:\s*"([^"]*Activity[^"]*)"',
    ):
        m = re.search(pat, out)
        if m and m.group(1):
            return m.group(1)
    return None


def _detect_screen_size(runner: HdcRunner) -> tuple[int, int]:
    _rc, out, _ms = runner.shell("hidumper -s RenderService -a screen 2>/dev/null | grep -oE '[0-9]{3,4}x[0-9]{3,4}' | head -n 1", timeout=15)
    sz = out.strip()
    if "x" in sz:
        try:
            w, h = (int(v) for v in sz.split("x", 1))
            if w >= 400 and h >= 400:
                return w, h
        except ValueError:
            pass
    return 1080, 2400


def evaluate_behavioral_from_l2(
    l2_doc: dict[str, Any] | None,
    *,
    audio_devices: dict[str, list[str]] | None = None,
    live_wms_active: int = 0,
    live_wms_leaked: int = 0,
    live_wms_sample: str = "",
) -> list[dict[str, Any]]:
    """Evaluate the 5 graphics/window/audio/codec behavioral contracts from live WMS/SA3009 + L2 probe evidence.

    Pure/unit-testable helper: any unexercised contract stays `status="not_run"` with `passed=False`
    (never a fake PASS).
    """
    idx = _index_l2_results(l2_doc)
    checks: list[dict[str, Any]] = []

    # 3. Window stacking order (dialog-before-window + live Rosen WMS rows)
    dbw = idx.get("dialog-before-window")
    if dbw is not None:
        ok = bool(dbw.get("passed")) and live_wms_active >= 1
        checks.append({
            "name": "oh:behavior:window-stacking-order",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": (
                f"dialog-before-window={'PASS' if dbw.get('passed') else 'FAIL'} "
                f"({str(dbw.get('verdict', ''))[:100]}); live_wms_active={live_wms_active} {live_wms_sample}"
            ).strip(),
        })
    elif live_wms_active >= 1:
        checks.append({
            "name": "oh:behavior:window-stacking-order",
            "category": "behavioral",
            "status": "partial",
            "passed": False,
            "detail": f"live_wms_active={live_wms_active} ({live_wms_sample}), but dialog-before-window L2 probe result not supplied",
        })
    else:
        checks.append({
            "name": "oh:behavior:window-stacking-order",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "neither live WMS window session nor dialog-before-window L2 probe available",
        })

    # 4. ISession::Connect, avoid-area dispatch & sub-window teardown
    wms_rows = [v for k, v in idx.items() if k.startswith("wms-contracts/")]
    wms_parent = idx.get("wms-contracts")
    if wms_rows or wms_parent is not None:
        wms_failed = [r["probe"] for r in wms_rows if not r.get("passed")]
        wms_ok = (wms_parent.get("passed") if wms_parent is not None else not wms_failed) and not wms_failed
        teardown_ok = live_wms_active >= 1 and live_wms_leaked == 0
        ok = bool(wms_ok and teardown_ok)
        checks.append({
            "name": "oh:behavior:session-connect-and-teardown",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": (
                f"wms-contracts={'PASS' if wms_ok else 'FAIL'} "
                f"(sub={len(wms_rows)}, failed={wms_failed}); "
                f"live_session_connect={live_wms_active} leaked_after_stop={live_wms_leaked}"
            ),
        })
    elif live_wms_active >= 1:
        ok = live_wms_leaked == 0
        checks.append({
            "name": "oh:behavior:session-connect-and-teardown",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": f"live_session_connect={live_wms_active} leaked_after_stop={live_wms_leaked} (wms-contracts L2 not supplied)",
        })
    else:
        checks.append({
            "name": "oh:behavior:session-connect-and-teardown",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "live window connect/teardown not observed and wms-contracts not supplied",
        })

    # 5. OHNativeWindow swapchain and sync fence lifecycle (gl-contracts)
    gl = idx.get("gl-contracts")
    if gl is not None:
        ok = bool(gl.get("passed"))
        checks.append({
            "name": "oh:behavior:native-window-swapchain-fence",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": f"gl-contracts={'PASS' if ok else 'FAIL'}: {str(gl.get('verdict', ''))[:160]}",
        })
    else:
        checks.append({
            "name": "oh:behavior:native-window-swapchain-fence",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "gl-contracts L2 probe result not supplied",
        })

    # 6. OHAudio stream & device-port lifecycle (SA 3009 + framework-contracts/svc:audio or media-contracts audio gate)
    devs = audio_devices or {"outputs": [], "inputs": []}
    sa3009_ok = bool(devs.get("outputs"))
    svc_audio = idx.get("framework-contracts/svc:audio")
    fw_parent = idx.get("framework-contracts")
    media_audio = (
        idx.get("media-contracts/media:audio-44100-48000-stutter-gate")
        or idx.get("media-contracts/media:audio-track")
    )
    if svc_audio is not None:
        ok = sa3009_ok and bool(svc_audio.get("passed"))
        checks.append({
            "name": "oh:behavior:ohaudio-stream-lifecycle",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": (
                f"sa3009_outputs={devs.get('outputs')} inputs={devs.get('inputs')}; "
                f"svc:audio={'PASS' if svc_audio.get('passed') else 'FAIL'} ({str(svc_audio.get('verdict', ''))[:120]})"
            ),
        })
    elif fw_parent is not None:
        # framework-contracts ran but aborted before reaching svc:audio (e.g. am:start-unresolved)
        checks.append({
            "name": "oh:behavior:ohaudio-stream-lifecycle",
            "category": "behavioral",
            "status": "fail",
            "passed": False,
            "detail": (
                f"sa3009_outputs={devs.get('outputs')} inputs={devs.get('inputs')}; "
                f"framework-contracts aborted before svc:audio ({str(fw_parent.get('verdict', ''))[:120]})"
            ),
        })
    elif media_audio is not None:
        ok = sa3009_ok and bool(media_audio.get("passed"))
        checks.append({
            "name": "oh:behavior:ohaudio-stream-lifecycle",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": (
                f"sa3009_outputs={devs.get('outputs')} inputs={devs.get('inputs')}; "
                f"{media_audio.get('probe', 'media-audio')}={'PASS' if media_audio.get('passed') else 'FAIL'} "
                f"({str(media_audio.get('verdict', ''))[:120]})"
            ),
        })
    else:
        checks.append({
            "name": "oh:behavior:ohaudio-stream-lifecycle",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": f"sa3009_outputs={devs.get('outputs')} inputs={devs.get('inputs')}; svc:audio probe result not supplied",
        })

    # 7. AVCodec hardware/surface decode round-trip (media-contracts)
    media_sub = [
        idx[k] for k in (
            "media-contracts/media:decode-hw",
            "media-contracts/media:decode-surface",
            "media-contracts/media:decode-file",
            "media-contracts/media:decode-audio",
        )
        if k in idx
    ]
    media_parent = idx.get("media-contracts")
    if media_sub or media_parent is not None:
        failed_m = [r["probe"].split("/", 1)[-1] for r in media_sub if not r.get("passed")]
        # When AVCodec sub-contracts are present, judge them directly so an unrelated audio stutter
        # failure in media-contracts does not cross-contaminate AVCodec decode status.
        ok = (not failed_m) if media_sub else bool(media_parent.get("passed"))
        checks.append({
            "name": "oh:behavior:avcodec-surface-decode",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": (
                f"media-contracts={'PASS' if ok else 'FAIL'} "
                f"(sub_checked={len(media_sub)}, failed={failed_m}; "
                f"{str((media_parent or {}).get('verdict', ''))[:120]})"
            ),
        })
    else:
        checks.append({
            "name": "oh:behavior:avcodec-surface-decode",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "media-contracts L2 probe result not supplied",
        })

    # 8. Audio 44.1kHz + 48kHz stutter & StartAudioStream gate
    stutter = idx.get("media-contracts/media:audio-44100-48000-stutter-gate")
    if stutter is not None:
        ok = bool(stutter.get("passed"))
        checks.append({
            "name": "oh:behavior:audio-44100-48000-stutter-gate",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": f"stutter-gate={'PASS' if ok else 'FAIL'}: {str(stutter.get('verdict', ''))[:200]}",
        })
    else:
        checks.append({
            "name": "oh:behavior:audio-44100-48000-stutter-gate",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "media-contracts/media:audio-44100-48000-stutter-gate L2 result not supplied",
        })

    # 9. GLES3 FBO stress + host dmesg GPU fault sentinel
    gl_stress = idx.get("gl-contracts")
    if gl_stress is not None:
        verdict_txt = str(gl_stress.get("verdict", ""))
        ok = bool(gl_stress.get("passed")) and not find_gpu_fault_signatures([verdict_txt])
        checks.append({
            "name": "oh:behavior:dmesg-gpu-fault-sentinel",
            "category": "behavioral",
            "status": "pass" if ok else "fail",
            "passed": ok,
            "detail": f"gl-contracts={'PASS' if ok else 'FAIL'} ({verdict_txt[:160]})",
        })
    else:
        checks.append({
            "name": "oh:behavior:dmesg-gpu-fault-sentinel",
            "category": "behavioral",
            "status": "not_run",
            "passed": False,
            "detail": "gl-contracts L2 result not supplied",
        })

    return checks


def probe_device_behavioral(
    runner: HdcRunner,
    *,
    device_label: str | None = None,
    sample_package: str | None = None,
    l2_results: dict[str, Any] | None = None,
    fg_deadline_ms: float = 5000.0,
    transition_deadline_ms: float = 6000.0,
) -> dict[str, Any]:
    """Run all 8 host liveness checks PLUS all 7 behavioral OH host wire-contract probes (ADR-0010 L1.2 / V10-2)."""
    report = probe_device_liveness(runner, device_label=device_label)
    l2_idx = _index_l2_results(l2_results)

    # Pick a real installed lightweight GMS-independent Android bundle first so host
    # AbilityManager/WMS timing is not conflated with missing-GMS or heavy multi-APK cold-starts.
    bundle = sample_package
    if not bundle:
        for cand in (
            "com.k.todo",
            "com.simplemobiletools.calculator",
            "org.westlake.probe.compat",
            "org.videolan.vlc",
            "org.mozilla.firefox",
            "com.duolingo",
            "com.google.android.apps.maps",
            "com.ohos.settings",
        ):
            if _resolve_main_ability(runner, cand):
                bundle = cand
                break

    ability = _resolve_main_ability(runner, bundle) if bundle else None
    w, h = _detect_screen_size(runner)

    behavioral_checks: list[dict[str, Any]] = []
    live_wms_active = 0
    live_wms_leaked = 0
    live_wms_sample = ""

    if bundle and ability:
        runner.shell(f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; aa force-stop {shlex.quote(bundle)} >/dev/null 2>&1; hilog -r >/dev/null 2>&1", timeout=20)
        _rc_lk, _wm_lk, _ = runner.shell("hidumper -s WindowManagerService -a -a 2>/dev/null", timeout=15)
        if any(("ScreenLock" in r["window_name"] or "Keyguard" in r["window_name"]) and r["z_order"].lstrip("-").isdigit() and int(r["z_order"]) >= 0 for r in parse_wms_windows(_wm_lk)):
            runner.shell(f"uinput -T -m {w // 2} {int(h * 0.85)} {w // 2} {int(h * 0.25)} 250 >/dev/null 2>&1", timeout=15)
            time.sleep(0.8)
        time.sleep(0.5)

        # 1. Foreground deadline (#204): measure true device-side wall-clock latency
        #    (via /proc/uptime in a single shell invocation so multi-second host HDC
        #    TCP round-trips do not inflate on-device launch latency) to #FOREGROUND
        #    plus zero half-timeout dumps.
        b_q = shlex.quote(bundle)
        a_q = shlex.quote(ability)
        max_wait_s = max(int(fg_deadline_ms * 2.0 / 1000.0), 10)
        dev_probe_cmd = (
            "read U0 _ < /proc/uptime; "
            f"aa start -b {b_q} -a {a_q} 2>&1; RC=$?; "
            "echo __AA_START_RC__=$RC; "
            "STATE=absent; U1=$U0; "
            f"I=0; MAXI=$(( {max_wait_s} * 4 )); "
            "while [ $I -lt $MAXI ]; do "
            "  OUT=$(aa dump -a 2>/dev/null); "
            f"  if echo \"$OUT\" | grep -A 8 -F {b_q} | grep -q '#FOREGROUND'; then "
            "    read U1 _ < /proc/uptime; STATE=FOREGROUND; break; "
            "  fi; "
            "  I=$((I+1)); sleep 0.25; "
            "done; "
            "echo __FG_UP0__=$U0; echo __FG_UP1__=$U1; echo __FG_STATE__=$STATE"
        )
        t0 = time.monotonic()
        _rc_cmd, dev_out, _ = runner.shell(dev_probe_cmd, timeout=max_wait_s + 20)
        rc_start = 1
        fg_ms: float | None = None
        state = "absent"
        u0_val: float | None = None
        u1_val: float | None = None
        for ln in dev_out.splitlines():
            s = ln.strip()
            if s.startswith("__AA_START_RC__="):
                try:
                    rc_start = int(s.split("=", 1)[1])
                except ValueError:
                    pass
            elif s.startswith("__FG_UP0__="):
                try:
                    u0_val = float(s.split("=", 1)[1])
                except ValueError:
                    pass
            elif s.startswith("__FG_UP1__="):
                try:
                    u1_val = float(s.split("=", 1)[1])
                except ValueError:
                    pass
            elif s.startswith("__FG_STATE__="):
                state = s.split("=", 1)[1]
        if state == "FOREGROUND":
            if u0_val is not None and u1_val is not None and u1_val >= u0_val:
                fg_ms = round((u1_val - u0_val) * 1000.0, 1)
            else:
                fg_ms = round((time.monotonic() - t0) * 1000.0, 1)

        _rc_hl, hl_out, _ = runner.shell(
            "hilog -z 2000 2>/dev/null | grep -E 'LIFECYCLE_HALF_TIMEOUT|THREAD_BLOCK_3S|APP_INPUT_BLOCK' | tail -n 5",
            timeout=15,
        )
        timeout_faults = [ln.strip() for ln in hl_out.splitlines() if bundle in ln]
        compat_fg = l2_idx.get("compat-contracts/compat:lifecycle-foreground-deadline")
        compat_fg_ok = True if compat_fg is None else bool(compat_fg.get("passed"))
        fg_ok = (
            rc_start == 0
            and fg_ms is not None
            and fg_ms <= fg_deadline_ms
            and not timeout_faults
            and compat_fg_ok
        )
        behavioral_checks.append({
            "name": "oh:behavior:foreground-deadline-204",
            "category": "behavioral",
            "status": "pass" if fg_ok else "fail",
            "passed": fg_ok,
            "latency_ms": fg_ms,
            "detail": (
                f"bundle={bundle} state={state} fg_ms={fg_ms} (limit={fg_deadline_ms}ms) "
                f"half_timeout_faults={len(timeout_faults)}"
                + (f" l2_fg={'PASS' if compat_fg_ok else 'FAIL'}" if compat_fg is not None else "")
            ),
        })

        # Capture live WMS windows while bundle is FOREGROUND (match by PID or 14-char truncated bundle prefix)
        time.sleep(1.2)
        _rc_pid, pid_out, _ = runner.shell(f"pidof {shlex.quote(bundle)} 2>/dev/null", timeout=10)
        bundle_pids = {tok for tok in pid_out.split() if tok.isdigit()}
        prefix = bundle[:14]
        _rc_wm, wm_live, _ = runner.shell("hidumper -s WindowManagerService -a -a 2>/dev/null", timeout=20)
        live_rows = [
            r for r in parse_wms_windows(wm_live)
            if (r["pid"] in bundle_pids)
            or (prefix in r["window_name"])
            or (bundle in r["raw"])
        ]
        live_wms_active = len(live_rows)
        if live_rows:
            live_wms_sample = f"win={live_rows[0]['window_name']}(pid={live_rows[0]['pid']},z={live_rows[0]['z_order']})"

        # 2. Ability lifecycle transitions: FOREGROUND -> Home(BG) -> relaunch(FG) -> force-stop(absent)
        t_bg = time.monotonic()
        runner.shell(f"uinput -T -m {w // 2} {h - 12} {w // 2} {h * 4 // 7} 300 >/dev/null 2>&1", timeout=15)
        bg_ms: float | None = None
        bg_state = state
        while (time.monotonic() - t_bg) * 1000.0 < transition_deadline_ms:
            _rc_aa, aa_out, _ = runner.shell("aa dump -a 2>/dev/null", timeout=15)
            bg_state = parse_aa_bundle_state(aa_out, bundle)
            if bg_state != "FOREGROUND":
                bg_ms = round((time.monotonic() - t_bg) * 1000.0, 1)
                break
            time.sleep(0.3)

        t_rel = time.monotonic()
        runner.shell(f"aa start -b {shlex.quote(bundle)} -a {shlex.quote(ability)} >/dev/null 2>&1", timeout=20)
        rel_ms: float | None = None
        rel_state = "absent"
        while (time.monotonic() - t_rel) * 1000.0 < transition_deadline_ms:
            _rc_aa, aa_out, _ = runner.shell("aa dump -a 2>/dev/null", timeout=15)
            rel_state = parse_aa_bundle_state(aa_out, bundle)
            if rel_state == "FOREGROUND":
                rel_ms = round((time.monotonic() - t_rel) * 1000.0, 1)
                break
            time.sleep(0.3)

        t_stop = time.monotonic()
        runner.shell(f"aa force-stop {shlex.quote(bundle)} >/dev/null 2>&1", timeout=20)
        stop_ms: float | None = None
        stop_state = "present"
        while (time.monotonic() - t_stop) * 1000.0 < transition_deadline_ms:
            _rc_aa, aa_out, _ = runner.shell("aa dump -a 2>/dev/null", timeout=15)
            stop_state = parse_aa_bundle_state(aa_out, bundle)
            if stop_state == "absent":
                stop_ms = round((time.monotonic() - t_stop) * 1000.0, 1)
                break
            time.sleep(0.3)

        lc_ok = (fg_ms is not None) and (bg_ms is not None) and (rel_ms is not None) and (stop_ms is not None)
        behavioral_checks.append({
            "name": "oh:behavior:ability-lifecycle-timeouts",
            "category": "behavioral",
            "status": "pass" if lc_ok else "fail",
            "passed": lc_ok,
            "detail": (
                f"bundle={bundle} fg={fg_ms}ms bg={bg_ms}ms({bg_state}) "
                f"relaunch={rel_ms}ms({rel_state}) stop={stop_ms}ms({stop_state})"
            ),
        })

        # Verify zero leaked WMS windows after force-stop
        time.sleep(0.5)
        _rc_wm2, wm_after, _ = runner.shell("hidumper -s WindowManagerService -a -a 2>/dev/null", timeout=20)
        leaked_rows = [
            r for r in parse_wms_windows(wm_after)
            if (r["pid"] in bundle_pids)
            or (prefix in r["window_name"])
            or (bundle in r["raw"])
        ]
        live_wms_leaked = len(leaked_rows)
    else:
        for name in ("oh:behavior:foreground-deadline-204", "oh:behavior:ability-lifecycle-timeouts"):
            behavioral_checks.append({
                "name": name,
                "category": "behavioral",
                "status": "not_run",
                "passed": False,
                "detail": "no launchable sample bundle found on device",
            })

    # Inspect SA 3009 audio endpoints live on device
    _rc_a, audio_out, _ = runner.shell("hidumper -s 3009 -a -d 2>/dev/null", timeout=20)
    audio_devs = parse_oh_audio_devices(audio_out)

    behavioral_checks.extend(
        evaluate_behavioral_from_l2(
            l2_results,
            audio_devices=audio_devs,
            live_wms_active=live_wms_active,
            live_wms_leaked=live_wms_leaked,
            live_wms_sample=live_wms_sample,
        )
    )

    not_run_cnt = sum(1 for c in behavioral_checks if c["status"] in ("not_run", "partial"))
    beh_passed_cnt = sum(1 for c in behavioral_checks if c["passed"])
    beh_failed_cnt = sum(1 for c in behavioral_checks if not c["passed"])
    beh_status = "evaluated" if not_run_cnt == 0 else "partial"

    all_checks = list(report["checks"]) + behavioral_checks
    report.update({
        "probe_scope": "liveness_and_behavioral",
        "behavioral_gate_status": beh_status,
        "behavioral_passed": beh_failed_cnt == 0 and len(behavioral_checks) == len(BEHAVIORAL_WIRE_CONTRACTS),
        "behavioral_passed_count": beh_passed_cnt,
        "behavioral_total_count": len(behavioral_checks),
        "behavioral_contracts": behavioral_checks,
        "passed": report["liveness_passed"] and beh_failed_cnt == 0,
        "passed_count": sum(1 for c in all_checks if c["passed"]),
        "total_count": len(all_checks),
        "checks": all_checks,
    })
    return report


def probe_device_gms_d2(
    runner: HdcRunner,
    *,
    device_label: str | None = None,
    require_gms_d2: bool = False,
) -> dict[str, Any]:
    """L1.3 Wire Contract: verify P27 GMS D2 param, 3-layer BMS RDB symbol closure, and GMS Triad invariants."""
    checks: list[dict[str, Any]] = []

    # 1. persist.oh.adapter.gms_d2 param vs zygote prop file consistency
    _rc1, p_out, _ = runner.shell("param get persist.oh.adapter.gms_d2 2>/dev/null", timeout=15)
    _rc2, f_out, _ = runner.shell("cat /data/service/el1/public/zygote/props/persist.oh.adapter.gms_d2 2>/dev/null || echo ABSENT", timeout=15)
    param_val = p_out.strip().lower()
    if "fail!" in param_val or "errnum" in param_val:
        param_val = ""
    file_val = f_out.strip().lower()
    d2_enabled = param_val == "true"
    consistent = (file_val == "absent" and not d2_enabled) or (file_val == param_val) or (not param_val and file_val == "absent")
    p_ok = consistent and (d2_enabled if require_gms_d2 else True)
    checks.append({
        "name": "oh:gms_d2:param-and-prop-consistent",
        "category": "gms_d2",
        "status": "pass" if p_ok else "fail",
        "passed": p_ok,
        "gms_d2_enabled": d2_enabled,
        "detail": f"param={param_val or '<unset>'} prop_file={file_val} require_d2={require_gms_d2}",
    })

    # 2. BMS RDB restore gate is NOT stuck pending (would block all bm install/uninstall with 8522314)
    _rc3, pend_out, _ = runner.shell(
        "if [ -e /data/service/el1/public/bms/bundle_manager_service/bmsdb.db.adapter-restore-pending ]; then echo STUCK_PENDING; else echo CLEAR; fi",
        timeout=15,
    )
    _rc4, bound_out, _ = runner.shell(
        "if [ -e /data/service/el1/public/bms/bundle_manager_service/bmsdb.db.adapter-restore-bound ]; then echo BOUND; else echo UNBOUND; fi",
        timeout=15,
    )
    gate_clear = "CLEAR" in pend_out
    checks.append({
        "name": "oh:gms_d2:rdb-restore-gate-clear",
        "category": "gms_d2",
        "status": "pass" if gate_clear else "fail",
        "passed": gate_clear,
        "detail": f"pending={pend_out.strip()} bound={bound_out.strip()}",
    })

    # 3. 3-layer OHOS system library symbol closure (prevents partial-patch deployment skew!)
    closure_cmd = (
        "has() { strings $2 2>/dev/null | grep -Fq $1 && echo 1 || echo 0; }; "
        "echo bms_rdb=$(has bms_restore_same_object /system/lib64/libbms.z.so) "
        "native_rdb=$(has bms_restore_same_object /system/lib64/platformsdk/libnative_rdb.z.so) "
        "bms_apk=$(has oh_adapter_verify_apk_install_set /system/lib64/libbms.z.so) "
        "apk_inst=$(has oh_adapter_verify_apk_install_set /system/lib64/libapk_installer.so) "
        "bms_at=$(has DeleteGmsTokenTransactional /system/lib64/libbms.z.so) "
        "at_sdk=$(has DeleteGmsTokenTransactional /system/lib64/chipset-sdk/libaccesstoken_sdk.z.so) "
        "at_q=$(has QueryHapTokenID /system/lib64/chipset-sdk/libaccesstoken_sdk.z.so)"
    )
    _rc5, cl_out, _ = runner.shell(closure_cmd, timeout=20)
    kv = dict(re.findall(r"(\w+)=(\d)", cl_out))
    mismatches: list[str] = []
    if kv.get("bms_rdb") == "1" and kv.get("native_rdb") != "1":
        mismatches.append("libbms expects bms_restore_same_object but libnative_rdb.z.so lacks it")
    if kv.get("bms_apk") == "1" and kv.get("apk_inst") != "1":
        mismatches.append("libbms expects oh_adapter_verify_apk_install_set but libapk_installer.so lacks it")
    if kv.get("bms_at") == "1" and (kv.get("at_sdk") != "1" or kv.get("at_q") != "1"):
        mismatches.append("libbms expects DeleteGmsTokenTransactional/QueryHapTokenID but libaccesstoken_sdk.z.so lacks it")
    closure_ok = len(mismatches) == 0 and len(kv) >= 6
    checks.append({
        "name": "oh:gms_d2:ohos-patch-symbol-closure",
        "category": "gms_d2",
        "status": "pass" if closure_ok else "fail",
        "passed": closure_ok,
        "symbols": kv,
        "mismatches": mismatches,
        "detail": f"flags={kv} mismatches={mismatches}",
    })

    # 4 & 5. GMS Triad SHA-256 fingerprints & Shared GSF/GMS UID
    triad_pkgs = ("com.google.android.gsf", "com.google.android.gms", "com.android.vending")
    triad_info: dict[str, dict[str, Any]] = {}
    hex64_re = re.compile(r"^[0-9a-fA-F]{64}$")
    for pkg in triad_pkgs:
        _rcp, dump_out, _ = runner.shell(f"bm dump -n {pkg} 2>/dev/null", timeout=20)
        m_uid = re.search(r'"uid"\s*:\s*(\d+)', dump_out)
        m_fp = re.search(r'"fingerprint"\s*:\s*"([^"]*)"', dump_out)
        installed = bool(m_uid)
        fp = m_fp.group(1) if m_fp else ""
        triad_info[pkg] = {
            "installed": installed,
            "uid": int(m_uid.group(1)) if m_uid else None,
            "fingerprint_len": len(fp),
            "fingerprint_valid_sha256": bool(hex64_re.match(fp)),
        }

    enforce_triad = d2_enabled or require_gms_d2
    all_fp_ok = all(triad_info[p]["installed"] and triad_info[p]["fingerprint_valid_sha256"] for p in triad_pkgs)
    gsf_uid = triad_info["com.google.android.gsf"]["uid"]
    gms_uid = triad_info["com.google.android.gms"]["uid"]
    shared_uid_ok = gsf_uid is not None and gsf_uid == gms_uid

    checks.append({
        "name": "oh:gms_d2:triad-sha256-fingerprints",
        "category": "gms_d2",
        "status": "pass" if all_fp_ok else ("fail" if enforce_triad else "skipped_d2_off"),
        "passed": all_fp_ok if enforce_triad else True,
        "triad": triad_info,
        "detail": (
            f"enforced={enforce_triad} "
            + " ".join(
                f"{p.split('.')[-1]}=(inst={triad_info[p]['installed']},fp64={triad_info[p]['fingerprint_valid_sha256']})"
                for p in triad_pkgs
            )
        ),
    })
    checks.append({
        "name": "oh:gms_d2:shared-gms-uid",
        "category": "gms_d2",
        "status": "pass" if shared_uid_ok else ("fail" if enforce_triad else "skipped_d2_off"),
        "passed": shared_uid_ok if enforce_triad else True,
        "detail": f"enforced={enforce_triad} gsf_uid={gsf_uid} gms_uid={gms_uid} match={shared_uid_ok}",
    })

    # 6. BMS vending-source patch presence (catches silent base_bundle_installer.vending-source drop)
    _rc6, vend_out, _ = runner.shell(
        "strings /system/lib64/libbms.z.so 2>/dev/null | grep -Fq 'APK install refused:' && echo PRESENT || echo MISSING",
        timeout=20,
    )
    vending_patch_ok = "PRESENT" in vend_out
    checks.append({
        "name": "oh:gms_d2:bms-vending-source-patch",
        "category": "gms_d2",
        "status": "pass" if vending_patch_ok else ("fail" if enforce_triad else "skipped_d2_off"),
        "passed": vending_patch_ok if enforce_triad else True,
        "detail": f"enforced={enforce_triad} libbms_vending_source={vend_out.strip()}",
    })

    # 7. Live GMS Core survival + @nhp.d2.v2.<gms_uid> socket + zero 0x20000081 (8521226 DENIED) crash
    # Prevents a silently dropped bundle_mgr_host_impl.gms-auth-read.cpp.patch from ever passing L1!
    gms_alive_ok = True
    gms_alive_detail = f"enforced={enforce_triad} skipped (gms_d2 off)"
    if enforce_triad:
        gms_uid_str = str(gms_uid) if gms_uid is not None else ""
        sock_pat = f"@nhp.d2.v2.{gms_uid_str}" if gms_uid_str else "@nhp.d2.v2."
        live_cmd = (
            f"GMS_PID=$(pidof com.google.android.gms 2>/dev/null); "
            f"SOCK=$(grep -Fo '{sock_pat}' /proc/net/unix 2>/dev/null | head -n 1); "
            f"STARTED=0; "
            f"if [ -z \"$GMS_PID\" ] || [ -z \"$SOCK\" ]; then "
            f"  STARTED=1; "
            f"  hilog -r >/dev/null 2>&1 || true; "
            f"  aa start -b com.google.android.gms -a com.google.android.gms.app.settings.licenses.LicensesActivity >/dev/null 2>&1 || true; "
            f"  for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18; do "
            f"    sleep 1; "
            f"    GMS_PID=$(pidof com.google.android.gms 2>/dev/null); "
            f"    SOCK=$(grep -Fo '{sock_pat}' /proc/net/unix 2>/dev/null | head -n 1); "
            f"    [ -n \"$GMS_PID\" ] && [ -n \"$SOCK\" ] && break; "
            f"  done; "
            f"fi; "
            f"DENIED=$(hilog -x 2>/dev/null | grep -v 'HDC_LOG' | grep -E '[f] 536871041 error: 8521226|[A]uthenticated BMS package unavailable: DENIED' | tail -n 1); "
            f"if [ \"$STARTED\" = \"1\" ]; then aa force-stop com.google.android.gms >/dev/null 2>&1 || true; fi; "
            f"echo \"PID=$GMS_PID\"; echo \"SOCK=$SOCK\"; echo \"DENIED=$DENIED\"; echo \"CLEANED=$STARTED\""
        )
        _rc7, live_out, _ = runner.shell(live_cmd, timeout=45)
        pid_m = re.search(r"^PID=(.*)$", live_out, re.M)
        sock_m = re.search(r"^SOCK=(.*)$", live_out, re.M)
        den_m = re.search(r"^DENIED=(.*)$", live_out, re.M)
        gms_pid = (pid_m.group(1).strip() if pid_m else "")
        gms_sock = (sock_m.group(1).strip() if sock_m else "")
        gms_denied = (den_m.group(1).strip() if den_m else "")
        gms_alive_ok = bool(gms_pid) and bool(gms_sock) and not bool(gms_denied)
        gms_alive_detail = (
            f"enforced=True pid={gms_pid or 'DEAD'} sock={gms_sock or 'ABSENT'} "
            f"bms_auth_denied={'YES: ' + gms_denied[:120] if gms_denied else 'NONE'}"
        )
    checks.append({
        "name": "oh:gms_d2:gms-d2-socket-alive",
        "category": "gms_d2",
        "status": "pass" if gms_alive_ok else "fail",
        "passed": gms_alive_ok,
        "detail": gms_alive_detail,
    })

    passed = all(c["passed"] for c in checks)
    return {
        "generated_at": utc_now(),
        "device_label": device_label or "unknown",
        "probe_scope": "gms_d2_and_rdb_closure",
        "gms_d2_enabled": d2_enabled,
        "passed": passed,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_count": len(checks),
        "checks": checks,
    }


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

    p_probe = sub.add_parser("probe-device", help="Run host liveness checks (and optional behavioral wire contracts) on a live OH board")
    p_probe.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_probe.add_argument("--serial", required=True, help="Device serial/target")
    p_probe.add_argument("--device-label", help="Human-readable label for reports (avoids publishing raw serials)")
    p_probe.add_argument("--include-behavior", action="store_true", help="Also execute the 7 behavioral OH host wire contracts (V10-2)")
    p_probe.add_argument("--sample-package", help="Installed OH/Android bundle used to exercise foreground/lifecycle/WMS timings")
    p_probe.add_argument("--l2-results", type=Path, help="Optional L2 probe-results.json from run_suite.py for GL/WMS/Audio/AVCodec behavioral checks")
    p_probe.add_argument("--out", type=Path, help="Optional output JSON report path")

    p_ag = sub.add_parser("probe-audio-gpu", help="Run live Probe 1 (media:audio-44100-48000-stutter-gate) and Probe 2 (gl:dmesg-gpu-fault-sentinel)")
    p_ag.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_ag.add_argument("--serial", required=True, help="Device serial/target")
    p_ag.add_argument("--media-apk", type=Path, help="Path to media-contracts-probe.apk with stutter gate")
    p_ag.add_argument("--gl-apk", type=Path, help="Path to gl-contracts-probe.apk with GLES3 FBO stress")
    p_ag.add_argument("--timeout", type=int, default=45, help="Per-probe timeout seconds")
    p_ag.add_argument("--out", type=Path, help="Optional output JSON report path")

    p_beh = sub.add_parser("probe-behavior", help="Run liveness + all 7 behavioral OH host wire-contract probes (ADR-0010 L1.2)")
    p_beh.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_beh.add_argument("--serial", required=True, help="Device serial/target")
    p_beh.add_argument("--device-label", help="Human-readable label for reports (avoids publishing raw serials)")
    p_beh.add_argument("--sample-package", help="Installed OH/Android bundle used to exercise foreground/lifecycle/WMS timings")
    p_beh.add_argument("--l2-results", type=Path, help="Optional L2 probe-results.json from run_suite.py for GL/WMS/Audio/AVCodec behavioral checks")
    p_beh.add_argument("--out", type=Path, help="Optional output JSON report path")

    p_d2 = sub.add_parser("probe-gms-d2", help="Run L1.3 P27 GMS D2 & 3-layer BMS RDB symbol closure checks")
    p_d2.add_argument("--hdc", required=True, help="hdc executable or wrapper command")
    p_d2.add_argument("--serial", required=True, help="Device serial/target")
    p_d2.add_argument("--device-label", help="Human-readable label for reports")
    p_d2.add_argument("--require-gms-d2", action="store_true", help="Fail unless persist.oh.adapter.gms_d2=true and official Triad has valid SHA-256 + shared UID")
    p_d2.add_argument("--out", type=Path, help="Optional output JSON report path")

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

    if args.cmd == "probe-audio-gpu":
        runner = HdcRunner(args.hdc, args.serial)
        report = run_audio_stutter_and_gpu_fault_probes(
            runner,
            media_apk=args.media_apk,
            gl_apk=args.gl_apk,
            timeout_s=args.timeout,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        for chk in report["checks"]:
            status = "PASS" if chk["passed"] else "FAIL"
            print(f"[{status}] {chk['name']}: {chk['detail']}")
        print(f"audio_gpu_probes={report['passed_count']}/{report['total_count']} passed={report['passed']}")
        return 0 if report["passed"] else 1

    if args.cmd == "probe-gms-d2":
        runner = HdcRunner(args.hdc, args.serial)
        report = probe_device_gms_d2(
            runner,
            device_label=args.device_label,
            require_gms_d2=args.require_gms_d2,
        )
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        for chk in report["checks"]:
            st = chk.get("status", "fail").upper()
            print(f"[{st}] {chk['name']}: {chk['detail']}")
        print(f"gms_d2_checks={report['passed_count']}/{report['total_count']} gms_d2_enabled={report['gms_d2_enabled']} passed={report['passed']}")
        return 0 if report["passed"] else 1

    if args.cmd in ("probe-device", "probe-behavior"):
        runner = HdcRunner(args.hdc, args.serial)
        run_beh = args.cmd == "probe-behavior" or getattr(args, "include_behavior", False)
        if run_beh:
            l2_doc = json.loads(args.l2_results.read_text(encoding="utf-8")) if args.l2_results else None
            report = probe_device_behavioral(
                runner,
                device_label=args.device_label,
                sample_package=args.sample_package,
                l2_results=l2_doc,
            )
        else:
            report = probe_device_liveness(runner, device_label=args.device_label)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        for chk in report["checks"]:
            st = chk.get("status")
            status = "PASS" if chk["passed"] else (st.upper() if st else "FAIL")
            print(f"[{status}] {chk['name']}: {chk['detail']}")
        if run_beh:
            print(
                f"liveness={report['liveness_passed']} "
                f"behavioral={report['behavioral_passed_count']}/{report['behavioral_total_count']} "
                f"({report['behavioral_gate_status']}) overall_passed={report['passed']}"
            )
            return 0 if report["passed"] else 1
        print(
            f"liveness={report['passed_count']}/{report['total_count']} passed={report['liveness_passed']} "
            f"behavioral_gate={report['behavioral_gate_status']} ({len(report['behavioral_contracts'])} contracts pending)"
        )
        return 0 if report["liveness_passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
