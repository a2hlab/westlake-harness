#!/usr/bin/env python3
"""predict_first.py -- Fast, zero-per-app-hardcoding Predict-First APK capability analyzer & forecaster.

Given ANY raw Android APK (or split-APK directory) and a target Westlake runtime capability
profile, this module:
  1. Parses APK manifest metadata (`aapt2 dump badging` + `aapt2 dump xmltree`) for package,
     resolved MAIN/LAUNCHER activity, permissions, declared services/receivers/providers,
     hardware features, and native ABI libraries.
  2. Parses ALL `classes*.dex` files directly in pure Python (binary DEX string/type/method
     tables — ~0.2-1.0s per APK, zero external runtime dependencies) to detect concrete
     framework/subsystem contracts the app actually invokes.
  3. Intersects detected capabilities against the board's versioned capability truth table
     (`westlake_capabilities.json`) to emit an explicit, per-feature & overall prediction.
  4. Cryptographically freezes the prediction (`forecast_sha256`, `frozen_at_utc`,
     `apk_sha256`, `runtime_jar_sha256`) BEFORE the APK is installed on any device.

Usage:
    python3 harness/westlake_gap/predict_first.py \\
        --apk /path/to/app.apk \\
        --profile westlake_r6c_v3_op6t \\
        --out /path/to/forecast.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DEFAULT_CAPABILITIES_PATH = HERE / "westlake_capabilities.json"

PREDICT_PASS = "PREDICT_PASS"
PREDICT_DEGRADED = "PREDICT_DEGRADED"
PREDICT_FAIL = "PREDICT_FAIL"

DEX_ENTRY_RE = re.compile(r"^classes(?:\d+)?\.dex$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def freeze_forecast(payload: dict[str, Any]) -> dict[str, Any]:
    """Attach deterministic `forecast_sha256` over the canonical forecast payload."""
    body = {k: v for k, v in payload.items() if k != "forecast_sha256"}
    out = dict(body)
    out["forecast_sha256"] = _sha256_bytes(canonical_json_bytes(body))
    return out


def verify_forecast_digest(record: dict[str, Any]) -> bool:
    recorded = str(record.get("forecast_sha256") or "")
    if len(recorded) != 64:
        return False
    body = {k: v for k, v in record.items() if k != "forecast_sha256"}
    return _sha256_bytes(canonical_json_bytes(body)) == recorded


def find_aapt2() -> str | None:
    env_val = os.environ.get("AAPT2", "").strip()
    if env_val and Path(env_val).is_file():
        return env_val
    found = shutil.which("aapt2")
    if found:
        return found
    sdk_candidates = sorted(
        Path.home().glob("android-sdk/build-tools/*/aapt2"),
        reverse=True,
    )
    for c in sdk_candidates:
        if c.is_file():
            return str(c)
    return None


def _read_uleb128(buf: bytes, off: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = buf[off]
        off += 1
        result |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            return result, off
        shift += 7


def extract_dex_symbols(dex_bytes: bytes) -> tuple[set[str], set[str], set[str]]:
    """Fast pure-Python DEX parser extracting (strings, type_descriptors, class_dot_method).

    Parses standard DEX 035-041 header tables directly without external tools.
    Returns:
      - strings: all string_data entries (decoded UTF-8/MUTF-8 with replacement)
      - types: all type_ids descriptors (e.g., 'Landroid/media/AudioTrack;')
      - methods: 'Lpkg/Class;->methodName' references from method_ids table
    """
    if len(dex_bytes) < 112 or not dex_bytes.startswith(b"dex\n"):
        return set(), set(), set()

    str_size, str_off = struct.unpack_from("<II", dex_bytes, 56)
    type_size, type_off = struct.unpack_from("<II", dex_bytes, 64)
    meth_size, meth_off = struct.unpack_from("<II", dex_bytes, 88)

    strings_list: list[str] = []
    buf_len = len(dex_bytes)
    for i in range(str_size):
        entry_off = str_off + i * 4
        if entry_off + 4 > buf_len:
            break
        data_off = struct.unpack_from("<I", dex_bytes, entry_off)[0]
        if data_off >= buf_len:
            strings_list.append("")
            continue
        _, pos = _read_uleb128(dex_bytes, data_off)
        end = dex_bytes.find(b"\x00", pos)
        if end < 0:
            end = buf_len
        strings_list.append(dex_bytes[pos:end].decode("utf-8", errors="replace"))

    types_list: list[str] = []
    for i in range(type_size):
        entry_off = type_off + i * 4
        if entry_off + 4 > buf_len:
            break
        desc_idx = struct.unpack_from("<I", dex_bytes, entry_off)[0]
        types_list.append(strings_list[desc_idx] if desc_idx < len(strings_list) else "")

    methods: set[str] = set()
    for i in range(meth_size):
        entry_off = meth_off + i * 8
        if entry_off + 8 > buf_len:
            break
        cls_idx, _proto_idx, name_idx = struct.unpack_from("<HHI", dex_bytes, entry_off)
        if cls_idx < len(types_list) and name_idx < len(strings_list):
            methods.add(f"{types_list[cls_idx]}->{strings_list[name_idx]}")

    return set(strings_list), set(types_list), methods


def load_capability_profile(
    profile_name: str = "westlake_r6c_v3_op6t",
    capabilities_path: Path = DEFAULT_CAPABILITIES_PATH,
    *,
    gms_d2_override: bool | None = None,
) -> dict[str, Any]:
    raw = json.loads(capabilities_path.read_text(encoding="utf-8"))
    profiles = raw.get("profiles") or {}
    if profile_name not in profiles:
        raise KeyError(f"Unknown capability profile: {profile_name!r} (available: {sorted(profiles)})")
    prof = dict(profiles[profile_name])
    caps: dict[str, dict[str, Any]] = {}
    if "extends" in prof:
        parent = load_capability_profile(prof["extends"], capabilities_path)
        for k, v in (parent.get("capabilities") or {}).items():
            caps[k] = dict(v)
    for k, v in (prof.get("capabilities") or {}).items():
        caps[k] = dict(v)
    for k, v in (prof.get("overrides") or {}).items():
        caps[k] = dict(v)
    prof["capabilities"] = caps
    prof["profile_name"] = profile_name
    if gms_d2_override is not None:
        prof["gms_d2_enabled"] = bool(gms_d2_override)
    if prof.get("gms_d2_enabled") and "gms_core_required" in caps:
        caps["gms_core_required"] = {
            "status": "SUPPORTED",
            "evidence": "Device profile has gms_d2_enabled=true (live GMS D2 active)",
        }
    return prof


def _extract_launcher_from_xmltree(xmltree: str) -> str:
    """Resolve MAIN/LAUNCHER component from `aapt2 dump xmltree`, including `<activity-alias>`.

    Many modern apps (e.g. Fossify suite, Loop Habit Tracker, dynamic-icon apps) declare
    `android.intent.category.LAUNCHER` on `<activity-alias>` elements so `aapt2 dump badging`
    can omit `launchable-activity:`. Prefers an enabled entry, else falls back to `targetActivity`.
    """
    candidates: list[tuple[bool, str, str]] = []  # (enabled, name, target_activity)
    cur_kind = ""
    cur_name = ""
    cur_target = ""
    cur_enabled = True
    in_filter = False
    has_main = False
    has_launcher = False

    def _flush() -> None:
        if cur_kind in ("activity", "activity-alias") and has_main and has_launcher and (cur_name or cur_target):
            candidates.append((cur_enabled, cur_name, cur_target))

    for raw in xmltree.splitlines():
        s = raw.strip()
        if s.startswith("E: activity-alias "):
            _flush()
            cur_kind, cur_name, cur_target, cur_enabled = "activity-alias", "", "", True
            in_filter = has_main = has_launcher = False
        elif s.startswith("E: activity "):
            _flush()
            cur_kind, cur_name, cur_target, cur_enabled = "activity", "", "", True
            in_filter = has_main = has_launcher = False
        elif s.startswith("E: service ") or s.startswith("E: receiver ") or s.startswith("E: provider "):
            _flush()
            cur_kind = ""
            in_filter = has_main = has_launcher = False
        elif cur_kind and s.startswith("E: intent-filter"):
            if has_main and has_launcher:
                _flush()
            in_filter = True
            has_main = has_launcher = False
        elif cur_kind and not in_filter:
            if "android:name(" in s:
                m = re.search(r'="([^"]+)"', s)
                if m:
                    cur_name = m.group(1)
            elif "android:targetActivity(" in s:
                m = re.search(r'="([^"]+)"', s)
                if m:
                    cur_target = m.group(1)
            elif "android:enabled(" in s and "=false" in s.lower():
                cur_enabled = False
        elif cur_kind and in_filter:
            if '"android.intent.action.MAIN"' in s:
                has_main = True
            elif '"android.intent.category.LAUNCHER"' in s:
                has_launcher = True
    _flush()

    for enabled, name, target in candidates:
        if enabled:
            return target or name
    if candidates:
        return candidates[0][2] or candidates[0][1]
    return ""


def _parse_aapt2_manifest(apk_path: Path, aapt2: str | None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "package": "",
        "version_name": "",
        "version_code": "",
        "min_sdk": None,
        "target_sdk": None,
        "application_label": "",
        "launcher_activity": "",
        "permissions": [],
        "features": [],
        "declared_services": [],
        "declared_receivers": [],
        "declared_providers": [],
        "has_bind_vpn_service": False,
        "has_bind_accessibility_service": False,
        "has_bind_device_admin": False,
        "has_appwidget_receiver": False,
        "foreground_service_types": [],
    }
    if not aapt2:
        return info

    badging = subprocess.run(
        [aapt2, "dump", "badging", str(apk_path)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout

    m = re.search(r"package: name='([^']+)' versionCode='([^']*)' versionName='([^']*)'", badging)
    if m:
        info["package"], info["version_code"], info["version_name"] = m.group(1), m.group(2), m.group(3)
    m = re.search(r"sdkVersion:'(\d+)'", badging)
    if m:
        info["min_sdk"] = int(m.group(1))
    m = re.search(r"targetSdkVersion:'(\d+)'", badging)
    if m:
        info["target_sdk"] = int(m.group(1))
    m = re.search(r"application-label:'([^']*)'", badging)
    if m:
        info["application_label"] = m.group(1)
    m = re.search(r"launchable-activity: name='([^']+)'", badging)
    if m:
        info["launcher_activity"] = m.group(1)

    info["permissions"] = sorted(set(re.findall(r"uses-permission(?:-sdk-23)?: name='([^']+)'", badging)))
    info["features"] = sorted(set(re.findall(r"uses-feature(?:-not-required)?: name='([^']+)'", badging)))

    xmltree = subprocess.run(
        [aapt2, "dump", "xmltree", str(apk_path), "--file", "AndroidManifest.xml"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout

    if not info["launcher_activity"]:
        info["launcher_activity"] = _extract_launcher_from_xmltree(xmltree)

    if "android.permission.BIND_VPN_SERVICE" in xmltree or "android.net.VpnService" in xmltree:
        info["has_bind_vpn_service"] = True
    if "android.permission.BIND_ACCESSIBILITY_SERVICE" in xmltree:
        info["has_bind_accessibility_service"] = True
    if "android.permission.BIND_DEVICE_ADMIN" in xmltree:
        info["has_bind_device_admin"] = True
    if "android.appwidget.action.APPWIDGET_UPDATE" in xmltree:
        info["has_appwidget_receiver"] = True

    # Extract declared component names from xmltree
    current_tag = ""
    for line in xmltree.splitlines():
        s = line.strip()
        if s.startswith("E: service "):
            current_tag = "service"
        elif s.startswith("E: receiver "):
            current_tag = "receiver"
        elif s.startswith("E: provider "):
            current_tag = "provider"
        elif s.startswith("E: "):
            current_tag = ""
        elif current_tag and "android:name(" in s:
            nm = re.search(r'="([^"]+)"', s)
            if nm:
                key = f"declared_{current_tag}s"
                if nm.group(1) not in info[key]:
                    info[key].append(nm.group(1))
        elif current_tag == "service" and "foregroundServiceType(" in s:
            ft = re.search(r"=(0x[0-9a-fA-F]+|\d+)", s)
            if ft and ft.group(1) not in info["foreground_service_types"]:
                info["foreground_service_types"].append(ft.group(1))

    return info


def scan_apk_capabilities(apk_path: Path, *, aapt2: str | None = None) -> dict[str, Any]:
    """Extract manifest, ABI, native library, and DEX framework capability signals from an APK."""
    apk_path = apk_path.resolve()
    if not apk_path.is_file():
        raise FileNotFoundError(f"APK not found: {apk_path}")

    aapt2_bin = aapt2 if aapt2 is not None else find_aapt2()
    manifest = _parse_aapt2_manifest(apk_path, aapt2_bin)

    all_strings: set[str] = set()
    all_types: set[str] = set()
    all_methods: set[str] = set()
    dex_count = 0
    abis: set[str] = set()
    native_libs_by_abi: dict[str, list[str]] = {}

    with zipfile.ZipFile(apk_path, "r") as zf:
        for name in zf.namelist():
            if DEX_ENTRY_RE.match(name):
                dex_count += 1
                s_set, t_set, m_set = extract_dex_symbols(zf.read(name))
                all_strings.update(s_set)
                all_types.update(t_set)
                all_methods.update(m_set)
            elif name.startswith("lib/") and name.endswith(".so"):
                parts = name.split("/")
                if len(parts) == 3:
                    abi, libname = parts[1], parts[2]
                    abis.add(abi)
                    native_libs_by_abi.setdefault(abi, []).append(libname)

    all_native_libs = {lib for libs in native_libs_by_abi.values() for lib in libs}
    perms = set(manifest["permissions"])
    services = manifest["declared_services"]

    def _has_type_prefix(prefix: str) -> list[str]:
        return sorted(t for t in all_types if t.startswith(prefix))[:5]

    def _has_method_sub(substr: str) -> list[str]:
        return sorted(m for m in all_methods if substr in m)[:5]

    signals: dict[str, dict[str, Any]] = {}

    def _record(cap: str, *, severity: str, core: bool, evidence: list[str]) -> None:
        if evidence:
            signals[cap] = {
                "severity": severity,  # "startup" | "core" | "feature" | "optional"
                "core": core,
                "evidence": evidence[:6],
            }

    # 1. Launcher / Startup invariants
    if manifest["launcher_activity"]:
        _record("launcher_activity_startup", severity="startup", core=True, evidence=[manifest["launcher_activity"]])
    else:
        signals["no_launcher_activity"] = {
            "severity": "startup",
            "core": True,
            "evidence": ["No launchable MAIN/LAUNCHER activity declared in AndroidManifest.xml"],
        }

    # 2. ABI mismatch check (32-bit-only native .so with no arm64-v8a)
    if abis and "arm64-v8a" not in abis:
        _record(
            "abi_arm64_missing",
            severity="startup",
            core=True,
            evidence=[f"native_abis={sorted(abis)} (missing arm64-v8a)"],
        )

    # 3. SplashScreen.OnExitAnimationListener startup handoff
    splash_hits = (
        _has_method_sub("SplashScreen;->setOnExitAnimationListener")
        + _has_type_prefix("Landroidx/core/splashscreen/SplashScreen$OnExitAnimationListener")
        + _has_method_sub("SplashScreen;->setKeepOnScreenCondition")
    )
    if splash_hits:
        _record("splash_exit_listener", severity="startup", core=True, evidence=splash_hits)

    # 4. UI / Engine stacks
    ui_hits: list[str] = []
    if _has_type_prefix("Landroidx/compose/"):
        ui_hits.append("androidx.compose")
    if _has_type_prefix("Lcom/google/android/material/"):
        ui_hits.append("material_components")
    if "libflutter.so" in all_native_libs:
        _record("flutter_engine", severity="core", core=True, evidence=["libflutter.so"])
    if "libunity.so" in all_native_libs:
        _record("unity_engine", severity="core", core=True, evidence=["libunity.so"])
    if "libgodot_android.so" in all_native_libs:
        _record("godot_engine", severity="core", core=True, evidence=["libgodot_android.so"])
    if "android.permission.MANAGE_EXTERNAL_STORAGE" in perms and any(
        s in all_strings
        for s in (
            "android.settings.MANAGE_APP_ALL_FILES_ACCESS_PERMISSION",
            "android.settings.MANAGE_ALL_FILES_ACCESS_PERMISSION",
        )
    ):
        _record(
            "manage_external_storage_intent",
            severity="core",
            core=True,
            evidence=[
                "perm:MANAGE_EXTERNAL_STORAGE",
                "intent:MANAGE_APP_ALL_FILES_ACCESS_PERMISSION",
            ],
        )
    if _has_type_prefix("Landroid/opengl/GLES") or _has_type_prefix("Landroid/opengl/GLSurfaceView"):
        _record("opengl_es_canvas", severity="feature", core=False, evidence=_has_type_prefix("Landroid/opengl/GL"))
    _record("ui_views_material_compose", severity="core", core=True, evidence=ui_hits or ["android.app.Activity"])

    # 5. Local persistence (SQLite / Room / SharedPreferences)
    db_hits = (
        _has_type_prefix("Landroidx/room/")
        + _has_type_prefix("Landroid/database/sqlite/SQLiteOpenHelper")
        + _has_method_sub(";->getSharedPreferences")
    )
    if db_hits:
        _record("local_storage_sqlite_room", severity="feature", core=False, evidence=db_hits)

    # 6. Audio Playback (continuous streaming vs short SFX)
    stream_audio_hits = (
        _has_type_prefix("Lcom/google/android/exoplayer2/")
        + _has_type_prefix("Landroidx/media3/exoplayer/")
        + _has_type_prefix("Landroid/media/AudioTrack")
        + _has_type_prefix("Landroid/media/MediaPlayer")
    )
    sfx_hits = _has_type_prefix("Landroid/media/SoundPool")
    audio_hits = stream_audio_hits + sfx_hits
    if audio_hits:
        has_media_svc = any(
            any(k in s.lower() for k in ("media", "player", "audio", "sound", "radio", "playback", "music"))
            for s in services
        )
        pkg_l = manifest["package"].lower()
        is_alarm_only = ("alarm" in pkg_l or "clock" in pkg_l) and not has_media_svc
        audio_core = bool((has_media_svc or _has_type_prefix("Lcom/google/android/exoplayer2/") or _has_type_prefix("Landroidx/media3/exoplayer/")) and not is_alarm_only)
        _record("audio_playback_unmuted", severity="core" if audio_core else "feature", core=audio_core, evidence=audio_hits)

    # 7. Foreground Service / Background Audio Continuity
    fg_hits = _has_method_sub(";->startForeground") + ([f"perm:FOREGROUND_SERVICE"] if "android.permission.FOREGROUND_SERVICE" in perms else [])
    if fg_hits:
        _record("foreground_service_bg_audio", severity="feature", core=False, evidence=fg_hits)

    # 8. WebView
    wv_hits = _has_type_prefix("Landroid/webkit/WebView")
    if wv_hits:
        _record("webview_rendering", severity="feature", core=False, evidence=wv_hits)

    # 9. Network / HTTP / TLS
    net_hits = (
        (["perm:INTERNET"] if "android.permission.INTERNET" in perms else [])
        + _has_type_prefix("Lokhttp3/")
        + _has_type_prefix("Ljava/net/HttpURLConnection")
    )
    if net_hits:
        _record("network_http_tls", severity="feature", core=False, evidence=net_hits)

    # 10. Keystore & Hardware StrongBox
    ks_hits = _has_type_prefix("Landroid/security/keystore/KeyGenParameterSpec") + (
        ["AndroidKeyStore"] if "AndroidKeyStore" in all_strings else []
    )
    if ks_hits:
        _record("keystore_basic_crypto", severity="feature", core=False, evidence=ks_hits)
    sb_hits = _has_method_sub("setIsStrongBoxBacked")
    if sb_hits:
        _record("keystore_strongbox_attestation", severity="feature", core=False, evidence=sb_hits)

    # 11. Exact Alarms / WorkManager
    # Exclude generic androidx.core AlarmManagerCompat boilerplate unless the app actually
    # requests exact-alarm permissions or invokes setAlarmClock().
    alarm_perm_hits = (
        (["perm:SCHEDULE_EXACT_ALARM"] if "android.permission.SCHEDULE_EXACT_ALARM" in perms else [])
        + (["perm:USE_EXACT_ALARM"] if "android.permission.USE_EXACT_ALARM" in perms else [])
    )
    alarm_clock_hits = _has_method_sub("AlarmManager;->setAlarmClock")
    alarm_exact_hits = _has_method_sub("AlarmManager;->setExact") if (alarm_perm_hits or alarm_clock_hits) else []
    alarm_hits = alarm_clock_hits + alarm_perm_hits + alarm_exact_hits
    if alarm_hits:
        pkg_l = manifest["package"].lower()
        alarm_core = "alarm" in pkg_l or "clock" in pkg_l
        _record("exact_alarm_wakeup", severity="core" if alarm_core else "feature", core=alarm_core, evidence=alarm_hits)

    wm_hits = _has_type_prefix("Landroidx/work/WorkManager")
    if wm_hits:
        _record("workmanager_deferred", severity="feature", core=False, evidence=wm_hits)

    # 12. AppWidgets (CORE unsupported feature for dedicated widget apps; optional for general apps)
    if manifest["has_appwidget_receiver"]:
        pkg_l = manifest["package"].lower()
        lbl_l = manifest["application_label"].lower()
        widget_core = ("widget" in pkg_l) or ("widget" in lbl_l)
        _record(
            "app_widgets_homescreen",
            severity="core" if widget_core else "optional",
            core=widget_core,
            evidence=["manifest:APPWIDGET_UPDATE"],
        )

    # 13. HARD SYSTEM CAPABILITY GAPS (VPN, Root, Accessibility, DeviceAdmin, NFC, BLE, Play Integrity)
    if manifest["has_bind_vpn_service"]:
        vpn_ev = ["manifest:BIND_VPN_SERVICE"] + _has_type_prefix("Landroid/net/VpnService")
        _record("vpn_service", severity="core", core=True, evidence=vpn_ev)

    root_hits: list[str] = []
    if _has_type_prefix("Lcom/topjohnwu/superuser/") or _has_type_prefix("Lorg/sufficientlysecure/rootcommands/"):
        root_hits.extend(_has_type_prefix("Lcom/topjohnwu/superuser/") or _has_type_prefix("Lorg/sufficientlysecure/rootcommands/"))
    if any(s in all_strings for s in ("/system/etc/hosts", "su -c", "mount -o rw,remount /system")):
        root_hits.append("dex:root_su_or_hosts_patch")
    if root_hits:
        _record("root_su_access", severity="core", core=True, evidence=root_hits)

    if manifest["has_bind_accessibility_service"]:
        _record("accessibility_service", severity="core", core=True, evidence=["manifest:BIND_ACCESSIBILITY_SERVICE"])

    if manifest["has_bind_device_admin"]:
        _record("device_admin_dpm", severity="core", core=True, evidence=["manifest:BIND_DEVICE_ADMIN"])

    if "android.permission.NFC" in perms and _has_type_prefix("Landroid/nfc/NfcAdapter"):
        _record("nfc_hardware", severity="feature", core=False, evidence=["perm:NFC"] + _has_type_prefix("Landroid/nfc/NfcAdapter"))

    if ("android.permission.BLUETOOTH_CONNECT" in perms or "android.permission.BLUETOOTH" in perms) and _has_type_prefix("Landroid/bluetooth/BluetoothGatt"):
        _record("bluetooth_ble", severity="feature", core=False, evidence=_has_type_prefix("Landroid/bluetooth/BluetoothGatt"))

    if _has_type_prefix("Lcom/google/android/play/core/integrity/") or _has_type_prefix("Lcom/google/android/gms/safetynet/"):
        _record(
            "play_integrity_safetynet",
            severity="feature",
            core=False,
            evidence=_has_type_prefix("Lcom/google/android/play/core/integrity/") or _has_type_prefix("Lcom/google/android/gms/safetynet/"),
        )

    gms_hits = (
        _has_type_prefix("Lcom/google/android/gms/auth/")
        + _has_type_prefix("Lcom/google/android/gms/maps/")
        + _has_type_prefix("Lcom/google/firebase/messaging/")
    )
    if gms_hits:
        _record("gms_core_required", severity="feature", core=False, evidence=gms_hits)

    return {
        "apk_path": str(apk_path),
        "apk_name": apk_path.name,
        "apk_sha256": _sha256_file(apk_path),
        "apk_bytes": apk_path.stat().st_size,
        "dex_count": dex_count,
        "abis": sorted(abis),
        "native_lib_count": len(all_native_libs),
        "manifest": manifest,
        "signals": signals,
    }


def predict_apk(
    apk_path: Path,
    *,
    profile_name: str = "westlake_r6c_v3_op6t",
    capabilities_path: Path = DEFAULT_CAPABILITIES_PATH,
    gms_d2_override: bool | None = None,
    aapt2: str | None = None,
) -> dict[str, Any]:
    """Produce a cryptographically frozen Predict-First forecast for ANY APK before install."""
    profile = load_capability_profile(profile_name, capabilities_path, gms_d2_override=gms_d2_override)
    scan = scan_apk_capabilities(apk_path, aapt2=aapt2)
    caps_table = profile["capabilities"]
    signals = scan["signals"]

    feature_predictions: dict[str, dict[str, Any]] = {}
    startup_blockers: list[str] = []
    core_blockers: list[str] = []
    degraded_features: list[str] = []
    unsupported_optional_features: list[str] = []
    required_oracles: list[str] = ["launcher_progression", "viewtree_visual_consistency", "zero_crash_and_clip", "bg_fg_continuity"]

    if "no_launcher_activity" in signals:
        startup_blockers.append("no_launcher_activity")
        feature_predictions["launcher_activity_startup"] = {
            "prediction": PREDICT_FAIL,
            "severity": "startup",
            "core": True,
            "reason": "APK declares no MAIN/LAUNCHER activity",
            "apk_evidence": signals["no_launcher_activity"]["evidence"],
            "runtime_evidence": "Launcher-only entry invariant",
        }

    for cap_id, sig in sorted(signals.items()):
        if cap_id == "no_launcher_activity":
            continue
        cap_info = caps_table.get(cap_id, {"status": "SUPPORTED", "evidence": "default"})
        status = str(cap_info.get("status", "SUPPORTED")).upper()
        sev = sig["severity"]
        is_core = bool(sig["core"])

        if status == "UNSUPPORTED":
            pred = PREDICT_FAIL
            if sev == "startup":
                startup_blockers.append(cap_id)
            elif is_core:
                core_blockers.append(cap_id)
            else:
                unsupported_optional_features.append(cap_id)
        elif status == "DEGRADED":
            pred = PREDICT_DEGRADED
            if is_core:
                degraded_features.append(cap_id)
            else:
                degraded_features.append(cap_id)
        else:
            pred = PREDICT_PASS

        feature_predictions[cap_id] = {
            "prediction": pred,
            "severity": sev,
            "core": is_core,
            "runtime_status": status,
            "apk_evidence": sig["evidence"],
            "runtime_evidence": cap_info.get("evidence", ""),
        }

    # Automatically wire anti-false-PASS runtime oracles required for this APK
    if "audio_playback_unmuted" in signals:
        required_oracles.append("audio_unmuted_hardware_stream")
    if "vpn_service" in signals:
        required_oracles.append("vpn_capability_check")
    if "accessibility_service" in signals:
        required_oracles.append("accessibility_capability_check")
    if "device_admin_dpm" in signals:
        required_oracles.append("device_admin_capability_check")
    if "manage_external_storage_intent" in signals:
        required_oracles.append("manage_external_storage_check")
    if "exact_alarm_wakeup" in signals:
        required_oracles.append("exact_alarm_caveat")
    if "webview_rendering" in signals:
        required_oracles.append("webview_pixel_render")
    if "local_storage_sqlite_room" in signals:
        required_oracles.append("ui_state_interaction")

    # Overall launch prediction (will the app launch cleanly from launcher & render interactive UI?)
    launch_pred = PREDICT_FAIL if startup_blockers else PREDICT_PASS

    # Overall core functional prediction (will the app's primary purpose actually work?)
    if startup_blockers or core_blockers:
        core_pred = PREDICT_FAIL
    elif any(
        feature_predictions.get(cid, {}).get("core") and feature_predictions[cid]["prediction"] == PREDICT_DEGRADED
        for cid in feature_predictions
    ):
        core_pred = PREDICT_DEGRADED
    else:
        core_pred = PREDICT_PASS

    manifest = scan["manifest"]
    raw_forecast: dict[str, Any] = {
        "schema_version": "westlake-predict-first-forecast/v1",
        "frozen_at_utc": _utc_now(),
        "package": manifest["package"],
        "version_name": manifest["version_name"],
        "version_code": manifest["version_code"],
        "application_label": manifest["application_label"],
        "launcher_activity": manifest["launcher_activity"],
        "min_sdk": manifest["min_sdk"],
        "target_sdk": manifest["target_sdk"],
        "apk_name": scan["apk_name"],
        "apk_sha256": scan["apk_sha256"],
        "apk_bytes": scan["apk_bytes"],
        "dex_count": scan["dex_count"],
        "abis": scan["abis"],
        "native_lib_count": scan["native_lib_count"],
        "runtime_profile": profile["profile_name"],
        "runtime_jar_sha256": profile.get("runtime_jar_sha256", ""),
        "bridge_so_sha256": profile.get("bridge_so_sha256", ""),
        "gms_d2_enabled": bool(profile.get("gms_d2_enabled", False)),
        "overall_launch_prediction": launch_pred,
        "overall_core_prediction": core_pred,
        "startup_blockers": sorted(set(startup_blockers)),
        "core_blockers": sorted(set(core_blockers)),
        "degraded_features": sorted(set(degraded_features)),
        "unsupported_optional_features": sorted(set(unsupported_optional_features)),
        "required_runtime_oracles": required_oracles,
        "feature_predictions": feature_predictions,
    }
    return freeze_forecast(raw_forecast)


def main() -> int:
    ap = argparse.ArgumentParser(description="Freeze Predict-First APK capability forecast(s) before device install.")
    ap.add_argument("--apk", action="append", type=Path, required=True, help="APK file path (repeatable)")
    ap.add_argument("--profile", default="westlake_r6c_v3_op6t", help="Capability profile name")
    ap.add_argument("--capabilities", type=Path, default=DEFAULT_CAPABILITIES_PATH)
    ap.add_argument("--gms-d2", choices=["auto", "true", "false"], default="auto")
    ap.add_argument("--out", type=Path, required=True, help="Output JSON file (single forecast or cohort batch)")
    args = ap.parse_args()

    gms_override = None if args.gms_d2 == "auto" else (args.gms_d2 == "true")
    forecasts = [
        predict_apk(
            p,
            profile_name=args.profile,
            capabilities_path=args.capabilities,
            gms_d2_override=gms_override,
        )
        for p in args.apk
    ]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    if len(forecasts) == 1:
        payload: Any = forecasts[0]
    else:
        payload = freeze_forecast({
            "schema_version": "westlake-predict-first-cohort/v1",
            "frozen_at_utc": _utc_now(),
            "runtime_profile": args.profile,
            "count": len(forecasts),
            "forecasts": forecasts,
        })
    args.out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for fc in forecasts:
        print(
            f"[FROZEN] {fc['package'] or fc['apk_name']:40s} "
            f"launch={fc['overall_launch_prediction']:12s} "
            f"core={fc['overall_core_prediction']:16s} "
            f"blockers={fc['startup_blockers'] + fc['core_blockers']} "
            f"degraded={fc['degraded_features']} "
            f"sha={fc['forecast_sha256'][:12]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
