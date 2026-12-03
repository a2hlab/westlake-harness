#!/usr/bin/env python3
"""Parallel L3 Cluster-Derived Fast-Gate Fleet Runner & Unified Scorecard (ADR-0010 Phase 2).

Runs real functional journeys across the cluster-derived reference set (default:
``corpus/l3-fast-gate-hk1000.json``) in parallel across one or more OpenHarmony boards
(Mali D600 + Mesa/Adreno OH 7.0 phones), with optional stock Android oracle delta
attribution.

Per-app journey (unified across Westlake & OH 7.0 native hosts):
  0. Ensure installed (supports both single .apk and multi-split .xapk/.apkm via bm install -p).
  1. Launch via ``aa start`` (or ``journey.py`` icon mode for Westlake managed boards), measure cold start & RSS.
  2. First screen capture + blank-screen wait + consent tap.
  3. Bounded interactive explore (uitest dumpLayout safe taps, grid/scroll/Back fallback, perceptual screen diffs).
  4. Home -> 5s background hidden-CPU check -> relaunch return check.
  5. Crash forensics (faultlog cppcrash + hilog tells) -> grade (works / login-gated / degraded / fails).

Outputs:
  <out>/l3-scorecard.json   Structured scorecard by grade, cluster, tier, and GPU stack
  <out>/REPORT.md           Human-readable Markdown scorecard
  <out>/contact-sheet.jpg   Labeled grid of live screenshots (ground truth)
  <out>/<package>/...       Per-app journey.json and screenshots
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from explore import DENY, DENY_ID, TEXT_INPUT, View, choose, grid_points, screen_of  # noqa: E402
from journey import ERROR, LOGIN, flat  # noqa: E402

CONSENT_BTN = re.compile(
    r"^(agree|accept|allow|continue|get started|start|next|ok|got it|i agree|accept all|allow all|"
    r"同意|接受|允许|允許|继续|繼續|开始|開始|知道了|好的|确定|確定)$",
    re.I,
)
BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
CONFLICTING_32BIT_SPLIT_RE = re.compile(r"(^|[._-])(armeabi|armeabi_v7a|armeabi-v7a|x86|mips)([._-]|$)", re.I)

POLICY_PAT = re.compile(
    r"(play integrity|device is not certified|uncertified|rooted|root detected|widevine|drm|"
    r"tamper|pairip|secneo|tersafe|dexhelper|integrity verdict|safetynet|security policy|"
    r"设备未认证|检测到root|安全风险)",
    re.I,
)
REGION_PAT = re.compile(
    r"(not available in your (country|region)|unavailable in your region|geo.?blocked|"
    r"region (is )?not supported|service unavailable in your area|当前地区不支持|暂不支持您所在的地区)",
    re.I,
)
_BENIGN_HILOG_RE = re.compile(
    r"(histogramClient|OH_NARGuard.*using .*fallback|RsFrameReportExt.*libframe_ui_intf|FrameSched.*libframe_ui_intf)",
    re.I,
)

FORENSICS_HILOG_RE = (
    "OH_ConnJni.*ret=201|LIFECYCLE_HALF_TIMEOUT|LIFECYCLE_TIMEOUT|UnsatisfiedLinkError|"
    "FATAL EXCEPTION|FATAL:|NativeWindowRequestBuffer.*ret:|SIGSEGV|SIGABRT|SIGTRAP|SIGBUS|"
    "JNI DETECTED ERROR|InvalidDisplayException|BadTokenException|EGL_BAD_|EglManager::swapBuffers|"
    "MediaExtractor|MediaMetadataRetriever|MediaPlayer\\._prepare|assertStateLocked|"
    "Abort message|Fatal signal|dlopen failed|cannot locate symbol|Error relocating|"
    "NoClassDefFoundError|NoSuchMethodError|OutOfMemoryError|VerifyError"
)
POLICY_TELEMETRY_RE = (
    "MediaDrm|edef8ba9-79d6-4ace-a3c8-27dcd51d21ed|widevine|DRM_ERROR|CRYPTO_ERROR|"
    "PlayIntegrity|StandardIntegrity|IntegrityManager|IntegrityService|SafetyNet|"
    "pairip|LicenseClient|apiguard|RootBeer|anti.?tamper"
)
_RT_WIDEVINE_RE = re.compile(r"(MediaDrm|edef8ba9-79d6-4ace-a3c8-27dcd51d21ed|widevine|DRM_ERROR|CRYPTO_ERROR)", re.I)
_RT_INTEGRITY_RE = re.compile(r"(PlayIntegrity|StandardIntegrity|IntegrityManager|IntegrityService|SafetyNet)", re.I)
_RT_ANTITAMPER_RE = re.compile(r"(pairip|LicenseClient|apiguard|RootBeer|anti.?tamper)", re.I)


def parse_faultlog_entry(filename: str, text: str) -> dict[str, Any]:
    """Parse an OH faultlogger or Android tombstone stacktrace file header into structured metadata."""
    base = Path(filename).name
    kind = "unknown"
    for prefix in ("cppcrash", "stacktrace", "sysfreeze", "appfreeze", "jscrash"):
        if base.startswith(prefix):
            kind = prefix
            break

    process = ""
    for pat in (
        r"^Cmdline:\s*(.+)$",
        r"^Process name:\s*(.+)$",
        r"^Module name:\s*(.+)$",
        r"^PACKAGE_NAME:\s*(.+)$",
    ):
        m = re.search(pat, text, re.M)
        if m and m.group(1).strip():
            process = m.group(1).strip().split()[0]
            break

    pid_str = ""
    for pat in (r"^pid:\s*(\d+)", r"^Pid:\s*(\d+)", r"^PID:\s*(\d+)"):
        m = re.search(pat, text, re.M)
        if m:
            pid_str = m.group(1)
            break

    reason = ""
    for pat in (
        r"^Abort message:\s*(.+)$",
        r"^Reason:\s*(.+)$",
        r"^STRINGID:\s*(.+)$",
        r"^(signal \d+ \([^)]+\)[^\n]*)$",
    ):
        m = re.search(pat, text, re.M)
        if m and m.group(1).strip():
            reason = m.group(1).strip()[:160]
            break

    frames: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^#0[0-7]\s+pc\s+", s):
            frames.append(s[:180])
            if len(frames) >= 5:
                break

    top_frame = ""
    for fr in frames:
        # Prefer first non-libc/libart/liblog/libbinder frame as diagnostic anchor
        if not any(lib in fr for lib in ("/libc.so", "/libart.so", "/liblog.so", "/libbinder.so")):
            top_frame = fr
            break
    if not top_frame and frames:
        top_frame = frames[0]

    non_fatal_sample = (kind == "stacktrace") and bool(
        re.search(r"signal 35 \(<debuggerd signal>\)|SIGUSR1", reason, re.I)
    )
    summary_parts = [p for p in (base, process or None, reason or None) if p]
    if top_frame:
        summary_parts.append(top_frame[:120])
    return {
        "file": base,
        "kind": kind,
        "process": process,
        "pid": pid_str,
        "reason": reason or "unknown",
        "non_fatal_sample": non_fatal_sample,
        "frames": frames,
        "top_frame": top_frame,
        "summary": " | ".join(summary_parts)[:260],
    }


def classify_root_causes(result: dict[str, Any]) -> list[str]:
    """Map captured journey faults, faultlogs, and lifecycle metrics to canonical RC clusters (or NEW-RC)."""
    grade = result.get("grade") or ""
    why = result.get("why") or ""
    crashes = list(result.get("crashes") or [])
    bg_crashes = list(result.get("background_crashes") or [])
    hilog_faults = list(result.get("hilog_faults") or [])
    forensics = list(result.get("forensics_sample") or [])
    steps = result.get("steps") or {}
    kr_ok = (steps.get("kill_restore") or {}).get("ok")
    ret_step = steps.get("return") or {}
    hidden_cpu = ret_step.get("hidden_cpu_pct")

    app_blob = "\n".join(crashes + hilog_faults + forensics + [why])
    bg_blob = "\n".join(bg_crashes)
    rcs: list[str] = []

    def add(tag: str) -> None:
        if tag not in rcs:
            rcs.append(tag)

    # Known canonical clusters (RC-01..RC-24)
    if re.search(r"EGL_BAD_NATIVE_WINDOW|0x300b|EglManager::swapBuffers|SkiaOpenGLPipeline::getFra|NativeWindowRequestBuffer", app_blob, re.I):
        add("RC-01:egl-bad-native-window")
    if re.search(r"MediaExtractor|MediaMetadataRetriever|MediaPlayer\._prepare", app_blob, re.I):
        add("RC-02:media-extractor-player")
    if re.search(r"SensorManager::assertStateLocked", app_blob, re.I):
        add("RC-03:libsensor-assert-abort")
    elif re.search(r"SensorManager::assertStateLocked", bg_blob, re.I):
        add("RC-03:bg-gms-libsensor-abort")
    if re.search(r"LIFECYCLE_HALF_TIMEOUT|LIFECYCLE_TIMEOUT|signal 35 \(<debuggerd signal>\)", app_blob, re.I):
        add("RC-05:lifecycle-timeout")
    if re.search(r"InvalidDisplayException", app_blob, re.I):
        add("RC-08:invalid-display")
    if re.search(r"UnsatisfiedLinkError|Error relocating|cannot locate symbol|dlopen failed", app_blob, re.I):
        add("RC-09:native-symbol-loader")
    if re.search(r"RSRenderServiceConnectHub::~RSRender", app_blob + "\n" + bg_blob, re.I):
        add("RC-10:oh-kit-rs-shutdown-segv")
    if re.search(r"libwebviewchromium\.so.*SIGTRAP|SIGTRAP.*libwebviewchromium\.so", app_blob, re.I):
        add("RC-12:webview-chromium-trap")
    if re.search(r"SecurityException:\s*Package\s+\S+\s+does not belong to\s+\d+", app_blob, re.I):
        add("RC-17:appops-uid-package-mismatch")
    if re.search(r"OFFICEASSERT|files/data/applibs|files/fastdeploy", app_blob, re.I):
        add("RC-18:office-split-assets")
    if re.search(r"bundle manager service is died|9568391", app_blob + "\n" + str((result.get("install") or {}).get("detail", "")), re.I):
        add("RC-20:bms-foundation-crash")
    if re.search(r"WindowId\.equals|WindowIdApi18", app_blob, re.I):
        add("RC-21:window-id-null")
    if re.search(r"libgallium.*unsafe_free", app_blob, re.I):
        add("RC-22:mesa-gallium-segv")
    if re.search(r"MediaDrm\.isCryptoSchemeSupported|Failed to query crypto scheme support", app_blob, re.I):
        add("RC-23:mediadrm-query-throw")
    if re.search(r"Error receiving broadcast", app_blob, re.I) and re.search(r"NullPointerException", app_blob, re.I):
        add("RC-24:broadcast-receiver-npe")
    if re.search(r"ActivityNotFoundException.*android\.intent\.action\.VIEW.*https?://", app_blob, re.I):
        add("RC-25:intent-view-web-missing")
    if re.search(r"scudo::reportMisalignedPointer|sqlite3_free", app_blob, re.I):
        add("RC-26:libsqlite-scudo-abort")
    if re.search(r"libttcrypto\.so.*SIGSEGV|SIGSEGV.*libttcrypto\.so", app_blob, re.I):
        add("RC-27:mali-libttcrypto-segv")
    if (result.get("runtime_policy_hits") or {}).get("anti_tamper") and grade == "fails" and not crashes and not hilog_faults:
        add("POLICY:pairip-or-anti-tamper")
    if kr_ok is False or "kill/restore failed" in why:
        add("RC-06:h3-kill-restore")
    if (isinstance(hidden_cpu, (int, float)) and hidden_cpu > 25.0) or "hidden CPU high" in why:
        add("RC-06b:h6-hidden-cpu")

    # Detect unrecognized crash / fatal Java exception signatures as NEW-RC candidates
    if re.search(r"10106102|device screen is locked", app_blob + "\n" + str(((steps.get("launch") or {}).get("start_out", ""))), re.I):
        add("HARNESS-ENV:screen-locked-after-bms-restart")
    if grade in ("fails", "degraded") and not any(
        r.startswith(("RC-01", "RC-02", "RC-03:lib", "RC-05", "RC-08", "RC-09", "RC-10", "RC-12", "RC-17", "RC-18", "RC-20", "RC-21", "RC-22", "RC-23", "RC-24", "RC-25", "RC-26", "RC-27", "POLICY:", "NEW-RC:", "HARNESS-ENV:"))
        for r in rcs
    ):
        caused = re.search(r"Caused by:\s*([a-zA-Z0-9_.$]+(?:Exception|Error))", app_blob)
        exc_m = caused or re.search(r"\b([a-zA-Z0-9_.]*(?:Exception|Error|SIGSEGV|SIGABRT|SIGTRAP|SIGBUS|SIGILL))\b", app_blob)
        if exc_m and (crashes or hilog_faults or forensics):
            sig = exc_m.group(1).split(".")[-1]
            add(f"NEW-RC:{sig}")
        elif "did not return to foreground" in why:
            add("RC-06:h3-return-to-foreground")
        elif "blank first screen" in why:
            add("RC-14:blank-first-screen")
        elif "process died" in why or "no process started" in why:
            add("RC-14:silent-process-exit")
        elif "fewer than 2 distinct screens" in why:
            add("RC-15:single-screen-stall")

    return rcs


def detect_runtime_policy_hits(log_lines: list[str], texts: list[str] | None = None) -> dict[str, Any]:
    """Detect whether an app actually exercised Widevine DRM, Play Integrity, or anti-tamper at runtime (V10-4)."""
    blob = "\n".join(list(log_lines) + list(texts or []))
    wv = bool(_RT_WIDEVINE_RE.search(blob))
    pi = bool(_RT_INTEGRITY_RE.search(blob))
    at = bool(_RT_ANTITAMPER_RE.search(blob))
    samples = [
        ln.strip()[:160]
        for ln in log_lines
        if _RT_WIDEVINE_RE.search(ln) or _RT_INTEGRITY_RE.search(ln) or _RT_ANTITAMPER_RE.search(ln)
    ][:5]
    return {
        "widevine_drm": wv,
        "play_integrity": pi,
        "anti_tamper": at,
        "any_hit": wv or pi or at,
        "samples": samples,
    }

GRADE_ORDER = ("works", "login-gated", "degraded", "fails", "install-failed", "invalid")

ANDROID_VT_RE = re.compile(
    r'VT\s+(\S+) id=(\S+) rect=\[(-?\d+),(-?\d+) (\d+)x(\d+)\] c=(\d) en=(\d) .*?itm=\d+ (?:"(.*?)"(?=\s|$))?'
)
OH_CHROME_TYPES = {"StatusBar", "NavigationBar", "SystemUI"}
OH_CHROME_TEXT_RE = re.compile(r"^\d{1,2}:\d{2}$|^(5G|4G|LTE|Wi-?Fi|\d{1,3}%)$", re.I)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_device_spec(spec: str) -> dict[str, str]:
    """Parse ``serial[:label[:gpu[:mode]]]`` device descriptor."""
    parts = spec.split(":")
    serial = parts[0].strip()
    if not serial:
        raise ValueError(f"Empty device serial in spec: {spec!r}")
    label = parts[1].strip() if len(parts) > 1 and parts[1].strip() else serial
    gpu = parts[2].strip() if len(parts) > 2 and parts[2].strip() else "unknown"
    mode = parts[3].strip() if len(parts) > 3 and parts[3].strip() else "oh-native"
    return {"serial": serial, "label": label, "gpu": gpu, "mode": mode}


def shard_apps_balanced(apps: list[dict[str, Any]], device_count: int) -> list[list[dict[str, Any]]]:
    """Greedy LPT size-balanced sharding so heavy bundles do not pile onto one board."""
    if device_count <= 0:
        return []
    buckets: list[list[dict[str, Any]]] = [[] for _ in range(device_count)]
    weights = [0.0] * device_count
    ordered = sorted(apps, key=lambda a: (-float(a.get("size_mb") or 50.0), a.get("package") or ""))
    for app in ordered:
        idx = min(range(device_count), key=lambda i: (weights[i], len(buckets[i])))
        buckets[idx].append(app)
        weights[idx] += float(app.get("size_mb") or 50.0) + 40.0
    return buckets


def select_install_splits(apk_names: list[str]) -> list[str]:
    """Choose arm64-compatible split APKs from an XAPK/APKM archive."""
    apks = [n for n in apk_names if n.lower().endswith(".apk")]
    has_arm64 = any("arm64" in n.lower() for n in apks)
    selected: list[str] = []
    for name in sorted(apks):
        low = Path(name).name.lower()
        if has_arm64 and "arm64" not in low and CONFLICTING_32BIT_SPLIT_RE.search(low):
            continue
        selected.append(name)
    return selected


def parse_android_vt_lines(text: str) -> list[View]:
    """Parse Westlake runtime Android view-tree dump lines (`VT ...`) matching `device/explore.py`."""
    blocks = [b for b in text.split("VT ==== root[")[1:]] or [text]
    roots: list[list[View]] = []
    for block in blocks:
        views: list[View] = []
        for m in ANDROID_VT_RE.finditer(block):
            cls, vid, x, y, w, h, c, en, txt = m.groups()
            wi, hi = int(w), int(h)
            if wi > 4 and hi > 4:
                views.append(View(cls, vid, int(x), int(y), wi, hi, c == "1" and en == "1", (txt or "").strip()))
        if views:
            roots.append(views)
    tappable = [r for r in roots if any(v.clickable for v in r)]
    if tappable:
        return tappable[-1]
    return roots[-1] if roots else []


def filter_oh_chrome_views(views: list[View], screen_h: int = 2400) -> list[View]:
    """Remove OH system status-bar / empty root-container nodes from `uitest dumpLayout`.

    Prevents an Android-blind `uitest` dump (returning only OH status-bar clock/battery
    or a single empty root surface) from inflating `view_screens` (ADR-0010 Review V10-7).
    """
    kept: list[View] = []
    status_bar_y = max(90, int(screen_h * 0.055))
    for v in views:
        if v.cls in OH_CHROME_TYPES or v.cls.lower() == "root":
            continue
        if v.y + v.h <= status_bar_y and (not v.text or OH_CHROME_TEXT_RE.match(v.text)):
            continue
        if not v.text and not v.clickable and v.vid in ("", "-"):
            continue
        kept.append(v)
    return kept


def parse_uitest_views(tree: dict[str, Any]) -> list[View]:
    """Convert OH ``uitest dumpLayout`` JSON tree into ``explore.View`` instances."""
    out: list[View] = []
    stack = [tree]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        attrs = node.get("attributes") or {}
        bounds = attrs.get("bounds") or ""
        m = BOUNDS_RE.search(bounds)
        if m:
            x1, y1, x2, y2 = (int(v) for v in m.groups())
            w, h = x2 - x1, y2 - y1
            if w > 4 and h > 4:
                cls = str(attrs.get("type") or "View")
                vid = str(attrs.get("id") or "-")
                text = str(attrs.get("text") or attrs.get("description") or "").strip()
                clickable = str(attrs.get("clickable") or "").lower() == "true" or cls in {"Button", "Image"}
                out.append(View(cls, vid, x1, y1, w, h, clickable, text))
        children = node.get("children")
        if isinstance(children, list):
            stack.extend(reversed(children))
    return out


def image_dhash(image: Path) -> str | None:
    """Compute a 64-bit difference hash (dHash) to detect visual screen transitions."""
    try:
        from PIL import Image

        with Image.open(image) as im:
            g = im.convert("L").resize((9, 8))
            px = list(g.get_flattened_data()) if hasattr(g, "get_flattened_data") else list(g.getdata())
        bits = 0
        for row in range(8):
            base = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if px[base + col] > px[base + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return None


def hamming_hex(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 0
    return (int(a, 16) ^ int(b, 16)).bit_count()


def oh_blind_tap_points(w: int, h: int) -> list[tuple[str, int, int]]:
    """High-yield tap coordinates when OH uitest cannot inspect inside an Android surface.

    Targets common consent/modal/CTA positions first (lower-center CTA 71%, bottom-right Agree 93%,
    bottom-center Continue 91%, center dialog 58%, 80%) before falling back to explore.grid_points.
    """
    priority = [
        ("cta-71", w // 2, h * 71 // 100),
        ("cta-84", w // 2, h * 84 // 100),
        ("agree-br", w * 75 // 100, h * 93 // 100),
        ("cta-91", w // 2, h * 91 // 100),
        ("dlg-58", w // 2, h * 58 // 100),
        ("cta-80", w // 2, h * 80 // 100),
        ("dlg-50", w // 2, h * 50 // 100),
    ]
    return priority + grid_points(w, h)


def compute_delta(oh_grade: str, android_grade: str | None) -> str:
    """Attribute OH grade relative to a stock Android reference oracle."""
    if oh_grade == "invalid" or android_grade == "invalid":
        return "invalid"
    if not android_grade:
        return "no-oracle"
    if android_grade in {"fails", "install-failed"} and oh_grade in {"fails", "install-failed"}:
        return "both-fail"
    if oh_grade == android_grade:
        return "parity"
    if oh_grade in {"works", "login-gated"} and android_grade in {"works", "login-gated"}:
        return "parity"
    if android_grade in {"works", "login-gated"} and oh_grade in {"degraded", "fails", "install-failed"}:
        return "westlake-gap"
    if oh_grade in {"works", "login-gated"} and android_grade in {"degraded", "fails"}:
        return "oh-better"
    return "delta-other"


def attribute_failure(
    grade: str,
    why: str,
    *,
    texts: list[str] | None = None,
    hilog_faults: list[str] | None = None,
    crashes: list[str] | None = None,
    login_gate: list[str] | None = None,
    app_meta: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """ADR-0010 H5 failure attribution into: none | invalid | human_step | policy | region | gap."""
    if grade == "works":
        return "none", ""
    if grade == "invalid":
        return "invalid", why or "invalid measurement (0 screenshots captured)"
    if grade == "login-gated" or (login_gate and not crashes and not hilog_faults and grade == "degraded"):
        return "human_step", f"login/auth gate ({login_gate[0]})" if login_gate else "human interaction required"
    joined_text = "\n".join((texts or []) + (hilog_faults or []) + [why or ""])
    if REGION_PAT.search(joined_text):
        return "region", "region/geo restriction text observed"
    if POLICY_PAT.search(joined_text):
        return "policy", "play integrity / DRM / anti-tamper policy wall"
    # If app died early with no crash/hilog fault and carries a known anti-tamper packer, note policy suspicion only when confirmed; otherwise default to runtime gap.
    if crashes:
        return "gap", f"native crash: {crashes[0]}"
    if hilog_faults:
        return "gap", f"runtime fault: {hilog_faults[0]}"
    meta = app_meta or {}
    if meta.get("policy_wall") and grade == "fails" and "no process started" not in (why or ""):
        return "policy", f"known policy wall ({meta['policy_wall']})"
    return "gap", why or "runtime/harness functional gap"


def grade_journey(
    *,
    installed: bool,
    pid: int | None,
    first_flat: bool | None,
    visual_screens: int,
    view_screens: int,
    died_at: float | None,
    crashes: list[str],
    errors: list[str],
    login_gate: list[str],
    return_ok: bool | None,
    hilog_faults: list[str],
    kill_restore_ok: bool | None = None,
    hidden_cpu_pct: float | None = None,
    hidden_cpu_threshold: float = 25.0,
    shots_captured: int | None = None,
) -> tuple[str, str]:
    """Deterministic L3 functional grading (ADR-0010 Reviews V10-7 & V10-8)."""
    if not installed:
        return "install-failed", "bundle install failed"
    if not pid:
        return "fails", "no process started"
    if died_at is not None:
        return "fails", f"process died at {died_at}s from launch"
    if crashes:
        return "fails", f"native crash ({crashes[0]})"
    if shots_captured == 0 or (visual_screens == 0 and first_flat is None):
        return "invalid", "no screenshots captured (display asleep or snapshot_display failed)"
    if first_flat is True:
        return "fails", "blank first screen"
    effective_screens = max(visual_screens, view_screens)
    if hilog_faults:
        return "degraded", f"hilog tell: {hilog_faults[0]}"
    if effective_screens < 2 and login_gate and not errors and return_ok is not False and kill_restore_ok is not False:
        return "login-gated", f"stops at: {login_gate[0]}"
    if errors:
        return "degraded", f"error dialog: {errors[0]}"
    if return_ok is False:
        return "degraded", "did not return to foreground after Home"
    if kill_restore_ok is False:
        return "degraded", "kill/restore failed"
    if hidden_cpu_pct is not None and hidden_cpu_pct > hidden_cpu_threshold:
        return "degraded", f"hidden CPU high ({hidden_cpu_pct:.1f}% > {hidden_cpu_threshold:.0f}%)"
    if effective_screens < 2:
        return "degraded", "fewer than 2 distinct screens reached"
    return "works", ""


class HdcBoard:
    """Resilient OH device transport over hdc / hdc_wsl.sh."""

    def __init__(self, hdc: str, serial: str, transfer_dir: Path | None = None):
        cmd_parts = shlex.split(hdc)
        if cmd_parts and ("/" in cmd_parts[0] or Path(cmd_parts[0]).exists()):
            cmd_parts[0] = str(Path(cmd_parts[0]).resolve())
        self.base_cmd = cmd_parts + ["-t", serial]
        self.serial = serial
        self.transfer_dir = transfer_dir
        self.width, self.height = 1080, 2400

    def _invalidate_wsl_cache(self) -> None:
        cache = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"wl-wsl-interop-{os.getuid()}"
        try:
            cache.unlink(missing_ok=True)
        except OSError:
            pass

    def shell(self, command: str, timeout: int = 30) -> tuple[int, str]:
        last_rc, last_out = 1, ""
        for attempt in range(3):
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
                last_rc, last_out = 124, ""
                self._invalidate_wsl_cache()
                time.sleep(0.4)
                continue
            out = proc.stdout.replace("\r", "")
            err = proc.stderr.replace("\r", "")
            last_rc, last_out = proc.returncode, out
            if "UtilAcceptVsock" in (out + err):
                self._invalidate_wsl_cache()
                time.sleep(0.4)
                continue
            if proc.returncode == 0 or out.strip():
                return proc.returncode, out
            if attempt < 2:
                time.sleep(0.4)
        return last_rc, last_out

    def send_file(self, local_file: Path, remote_path: str, timeout: int = 180) -> bool:
        staged: Path | None = None
        src = local_file
        if self.transfer_dir is not None and local_file.parent.resolve() != self.transfer_dir.resolve():
            self.transfer_dir.mkdir(parents=True, exist_ok=True)
            staged = self.transfer_dir / f"s_{self.serial[-8:]}_{os.getpid()}_{int(time.time() * 1000)}_{local_file.name}"
            shutil.copy2(local_file, staged)
            src = staged
        try:
            for attempt in range(3):
                try:
                    proc = subprocess.run(
                        self.base_cmd + ["file", "send", src.name, remote_path],
                        cwd=str(src.parent),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=timeout,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    self._invalidate_wsl_cache()
                    time.sleep(0.5)
                    continue
                if proc.returncode == 0 and "Fail" not in (proc.stdout + proc.stderr):
                    return True
                if "UtilAcceptVsock" in (proc.stdout + proc.stderr):
                    self._invalidate_wsl_cache()
                time.sleep(0.5)
            return False
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def recv_file(self, remote_path: str, local_file: Path, timeout: int = 60) -> bool:
        local_file.parent.mkdir(parents=True, exist_ok=True)
        local_file.unlink(missing_ok=True)
        staged: Path | None = None
        dst = local_file
        if self.transfer_dir is not None and local_file.parent.resolve() != self.transfer_dir.resolve():
            self.transfer_dir.mkdir(parents=True, exist_ok=True)
            staged = self.transfer_dir / f"r_{self.serial[-8:]}_{os.getpid()}_{int(time.time() * 1000)}_{local_file.name}"
            staged.unlink(missing_ok=True)
            dst = staged
        try:
            for attempt in range(3):
                try:
                    proc = subprocess.run(
                        self.base_cmd + ["file", "recv", remote_path, dst.name],
                        cwd=str(dst.parent),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=timeout,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    self._invalidate_wsl_cache()
                    time.sleep(0.5)
                    continue
                if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                    if staged is not None:
                        shutil.copy2(staged, local_file)
                    return True
                if "UtilAcceptVsock" in (proc.stdout + proc.stderr):
                    self._invalidate_wsl_cache()
                time.sleep(0.5)
            return False
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def detect_profile(self) -> dict[str, str]:
        _rc, out = self.shell(
            "echo MODEL=$(param get const.product.model 2>/dev/null); "
            "echo FW=$(param get const.ohos.fullname 2>/dev/null); "
            "echo API=$(param get const.ohos.apiversion 2>/dev/null); "
            "echo SIZE=$(hidumper -s RenderService -a screen 2>/dev/null | grep -oE '[0-9]{3,4}x[0-9]{3,4}' | head -n 1); "
            "if [ -e /system/lib64/libapk_installer.so ]; then echo RUNTIME_BASE=nanhaiplus; "
            "elif [ -d /data/service/el1/public/appspawnx ] || [ -d /data/westlake ]; then echo RUNTIME_BASE=westlake; "
            "else echo RUNTIME_BASE=unknown; fi",
            timeout=25,
        )
        info: dict[str, str] = {}
        for line in out.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                info[k.strip().lower()] = v.strip()
        sz = info.get("size", "")
        if "x" in sz:
            try:
                w, h = (int(x) for x in sz.split("x", 1))
                if w >= 400 and h >= 400:
                    self.width, self.height = w, h
            except ValueError:
                pass
        return info

    def keep_awake(self) -> None:
        self.shell("power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1", 15)

    def screenshot(self, local_target: Path, remote_tag: str) -> bool:
        remote = f"/data/local/tmp/l3_shot_{remote_tag}.jpeg"
        self.shell(
            f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; "
            f"rm -f {remote}; snapshot_display -f {remote} >/dev/null 2>&1",
            35,
        )
        ok = self.recv_file(remote, local_target, timeout=45)
        self.shell(f"rm -f {remote}", 15)
        return ok

    def dump_android_views(self, pid: int | None, local_json: Path, remote_tag: str) -> tuple[list[View], str]:
        """Prefer Westlake's Android view-tree dump (`noice_tap` `'v'`), falling back to filtered OH `uitest`.

        Fixes ADR-0010 Review V10-7: `uitest dumpLayout` cannot see Android views
        rendered inside a Westlake/OH surface, returning only OH status-bar chrome.
        """
        if pid is not None:
            log = f"/data/service/el1/public/appspawnx/adapter_child_{pid}.stderr"
            rc_sz, sz_out = self.shell(f"[ -f {log} ] && wc -c < {log}", 15)
            sz_s = sz_out.strip()
            if rc_sz == 0 and sz_s.isdigit():
                start = int(sz_s) + 1
                mailbox = f"/proc/{pid}/root/data/local/tmp/noice_tap.{pid}"
                self.shell(f"echo 'v' > {mailbox} 2>/dev/null; echo 'v' > /data/local/tmp/noice_tap 2>/dev/null", 15)
                time.sleep(1.2)
                _rc_vt, vt_out = self.shell(f"tail -c +{start} {log} 2>/dev/null | grep 'VT '", 30)
                if vt_out.strip():
                    vt_views = parse_android_vt_lines(vt_out)
                    if vt_views:
                        return vt_views, "westlake-vt"

        remote = f"/data/local/tmp/l3_ui_{remote_tag}.json"
        self.shell(f"rm -f {remote}; uitest dumpLayout -p {remote} >/dev/null 2>&1", 25)
        if not self.recv_file(remote, local_json, timeout=30):
            return [], "oh-uitest-empty"
        self.shell(f"rm -f {remote}", 15)
        try:
            tree = json.loads(local_json.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            return [], "oh-uitest-empty"
        raw_views = parse_uitest_views(tree)
        filtered = filter_oh_chrome_views(raw_views, self.height)
        return filtered, ("oh-uitest" if filtered else "oh-uitest-blind")

    def dump_views(self, local_json: Path, remote_tag: str) -> list[View]:
        views, _src = self.dump_android_views(None, local_json, remote_tag)
        return views

    def tap(self, x: int, y: int) -> None:
        self.shell(f"uinput -T -c {x} {y} >/dev/null 2>&1", 15)

    def scroll(self) -> None:
        cx = self.width // 2
        self.shell(f"uinput -T -m {cx} {self.height * 3 // 4} {cx} {self.height // 4} 300 >/dev/null 2>&1", 15)

    def back(self) -> None:
        self.shell("uinput -K -d 2 -u 2 >/dev/null 2>&1", 15)

    def home(self) -> None:
        cx = self.width // 2
        self.shell(f"uinput -T -m {cx} {self.height - 12} {cx} {self.height * 4 // 7} 300 >/dev/null 2>&1", 15)

    def pid_of(self, package: str) -> int | None:
        _rc, out = self.shell(f"pidof {shlex.quote(package)} 2>/dev/null", 15)
        toks = out.split()
        if toks and toks[0].isdigit():
            return int(toks[0])
        # Fallback for renamed processes (Review V10-9): check `aa dump -a` ability block.
        _rc2, aa = self.shell(
            f"aa dump -a 2>/dev/null | grep -A 8 -F {shlex.quote('bundle name [' + package + ']')}",
            20,
        )
        m_pid = re.search(r"\bpid\s*\[?(\d+)\]?", aa, re.I)
        if m_pid:
            return int(m_pid.group(1))
        return None

    def ability_state(self, package: str) -> str:
        _rc, aa = self.shell(
            f"aa dump -a 2>/dev/null | grep -A 8 -F {shlex.quote('bundle name [' + package + ']')}",
            20,
        )
        m = re.search(r"state\s+#([A-Z_]+)", aa)
        return m.group(1) if m else "absent"

    def foreground_bundle(self) -> str:
        _rc, out = self.shell('aa dump -a 2>/dev/null | grep -B3 "state #FOREGROUND"', 20)
        m = re.search(r"bundle name \[([^\]]+)\]", out)
        return m.group(1) if m else ""

    def rss_kb(self, pid: int) -> int | None:
        _rc, out = self.shell(f"grep -m1 '^VmRSS:' /proc/{pid}/status 2>/dev/null", 10)
        m = re.search(r"(\d+)", out)
        return int(m.group(1)) if m else None

    def sample_cpu_pct(self, pid: int, window_s: float = 2.0) -> float | None:
        def read_jiffies() -> int | None:
            _rc, out = self.shell(f"cat /proc/{pid}/stat 2>/dev/null", 10)
            parts = out.rsplit(")", 1)[-1].split()
            if len(parts) < 13:
                return None
            try:
                return int(parts[11]) + int(parts[12])
            except ValueError:
                return None

        j0 = read_jiffies()
        if j0 is None:
            return None
        time.sleep(window_s)
        j1 = read_jiffies()
        if j1 is None:
            return None
        # Standard Linux USER_HZ=100 -> 100 jiffies/sec per core.
        return round(max(0.0, (j1 - j0) / window_s), 1)


def _find_main_ability(board: HdcBoard, package: str) -> str | None:
    _rc, out = board.shell(f"bm dump -n {shlex.quote(package)} 2>/dev/null", 25)
    if not out.strip() or "error:" in out.lower():
        return None
    for pat in (
        r'"mainElementName"\s*:\s*"([^"]+)"',
        r'"mainAbility"\s*:\s*"([^"]+)"',
        r'"name"\s*:\s*"([^"]*Activity[^"]*)"',
    ):
        m = re.search(pat, out)
        if m and m.group(1):
            return m.group(1)
    return None


def _ensure_installed(
    board: HdcBoard,
    package: str,
    apk_path: Path | None,
    staging_root: Path,
) -> tuple[bool, bool, str]:
    """Return (is_installed, installed_by_us, detail)."""
    if _find_main_ability(board, package):
        return True, False, "already installed"
    if apk_path is None or not apk_path.exists():
        return False, False, f"not installed and bundle missing ({apk_path})"

    safe_pkg = re.sub(r"[^A-Za-z0-9_.-]+", "_", package)
    remote_dir = f"/data/local/tmp/l3inst_{safe_pkg}"
    board.shell(f"rm -rf {remote_dir} && mkdir -p {remote_dir}", 20)

    local_stage = staging_root / f"stage_{safe_pkg}_{int(time.time())}"
    local_stage.mkdir(parents=True, exist_ok=True)
    try:
        suffix = apk_path.suffix.lower()
        split_files: list[Path] = []
        if suffix == ".apk":
            dst = local_stage / "base.apk"
            shutil.copy2(apk_path, dst)
            split_files = [dst]
        else:
            with zipfile.ZipFile(apk_path) as zf:
                chosen = select_install_splits(zf.namelist())
                if not chosen:
                    return False, False, "bundle has no compatible arm64 APK splits"
                for inner in chosen:
                    out_file = local_stage / Path(inner).name
                    with zf.open(inner) as src, out_file.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                    split_files.append(out_file)

        for sf in split_files:
            if not board.send_file(sf, f"{remote_dir}/{sf.name}", timeout=240):
                return False, False, f"hdc file send failed for {sf.name}"

        _rc, inst_out = board.shell(f"bm install -p {remote_dir} 2>&1", timeout=240)
        ok = "successfully" in inst_out.lower()
        if not ok and ("9568391" in inst_out or "bundle manager service is died" in inst_out.lower()):
            # Record RC-20 BMS crash, wait for foundation to recover & unlock screen, then retry install once
            time.sleep(12.0)
            board.shell(
                "power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; "
                "uinput -T -m 540 1900 540 600 200 >/dev/null 2>&1",
                20,
            )
            _rc2, inst_out2 = board.shell(f"bm install -p {remote_dir} 2>&1", timeout=240)
            ok = "successfully" in inst_out2.lower()
            combined = f"BMS_CRASH_RECOVERED(9568391) -> {inst_out2.strip()}"
            return ok, ok, combined.replace("\n", " | ")[:240]
        return ok, ok, inst_out.strip().replace("\n", " | ")[:240]
    finally:
        shutil.rmtree(local_stage, ignore_errors=True)
        board.shell(f"rm -rf {remote_dir}", 20)


def run_oh_native_journey(
    hdc: str,
    device: dict[str, str],
    app: dict[str, Any],
    apk_dir: Path | None,
    out_dir: Path,
    staging_root: Path,
    seconds: int = 35,
    cleanup: bool = False,
    lifecycle_kill_restore: bool = False,
) -> dict[str, Any]:
    package = app["package"]
    app_out = out_dir / package
    app_out.mkdir(parents=True, exist_ok=True)
    safe_tag = re.sub(r"[^A-Za-z0-9]+", "_", f"{device['serial']}_{package}")[-36:]
    board = HdcBoard(hdc, device["serial"], transfer_dir=staging_root)
    profile = board.detect_profile()

    apk_path = (apk_dir / app["filename"]) if (apk_dir and app.get("filename")) else None
    installed, installed_by_us, install_detail = _ensure_installed(board, package, apk_path, staging_root)
    public_device = {k: v for k, v in {**device, **profile}.items() if k != "serial"}
    install_path = "oh-bms-apk" if installed_by_us else ("preinstalled" if installed else "install-failed")
    result: dict[str, Any] = {
        "package": package,
        "device": public_device,
        "runtime_base": profile.get("runtime_base") or "unknown",
        "install_path": install_path,
        "primary_cluster": app.get("primary_cluster"),
        "clusters": app.get("clusters") or [],
        "tier": app.get("tier"),
        "install": {"ok": installed, "installed_by_us": installed_by_us, "path": install_path, "detail": install_detail},
        "steps": {},
        "errors": [],
        "login_gate": [],
        "crashes": [],
        "hilog_faults": [],
    }
    if not installed:
        result["grade"], result["why"] = grade_journey(
            installed=False, pid=None, first_flat=None, visual_screens=0, view_screens=0,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=None, hilog_faults=[],
        )
        (app_out / "journey.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        return result

    ability = _find_main_ability(board, package) or f"{package}.MainActivity"
    marker = f"/data/local/tmp/l3_mark_{safe_tag}"
    board.shell(
        f"aa force-stop {shlex.quote(package)} >/dev/null 2>&1; "
        f"power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; touch {marker}",
        20,
    )

    launch_t0 = time.monotonic()
    _rc, start_out = board.shell(f"aa start -b {shlex.quote(package)} -a {shlex.quote(ability)} 2>&1", 25)
    if "10106102" in start_out or "screen is locked" in start_out.lower():
        board.shell(
            "power-shell setmode 602 >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; "
            "uinput -T -m 540 1900 540 600 200 >/dev/null 2>&1",
            20,
        )
        time.sleep(1.5)
        launch_t0 = time.monotonic()
        _rc, start_out = board.shell(f"aa start -b {shlex.quote(package)} -a {shlex.quote(ability)} 2>&1", 25)
    pid: int | None = None
    front = ""
    for _ in range(10):
        time.sleep(2.0)
        pid = pid or board.pid_of(package)
        front = board.foreground_bundle()
        if pid and front == package:
            break
    cold_start_s = round(time.monotonic() - launch_t0, 1)
    aa_state = board.ability_state(package)
    rss_kb = board.rss_kb(pid) if pid else None
    result["steps"]["launch"] = {
        "ability": ability,
        "pid": pid,
        "in_front": front == package,
        "aa_state": aa_state,
        "cold_start_s": cold_start_s,
        "rss_kb": rss_kb,
        "start_out": start_out.strip()[:160],
    }

    visual_hashes: list[str] = []
    view_screens: set[str] = set()
    all_texts: list[str] = []
    first_flat: bool | None = None
    died_at: float | None = None
    died_phase: str | None = None
    return_ok: bool | None = None
    kill_restore_ok: bool | None = None
    hidden_cpu_pct: float | None = None
    shots_captured = 0
    view_source = "none"
    steps_log: list[dict[str, Any]] = []

    if pid:
        # First screen + blank wait (up to 18s for Unity/Unreal/Superpack cold init)
        time.sleep(4.0)
        waited = 4.0
        first_shot = app_out / "first.jpeg"
        first_views: list[View] = []
        while True:
            if board.screenshot(first_shot, safe_tag):
                shots_captured += 1
            first_flat = flat(first_shot)
            cur_pid = board.pid_of(package)
            first_views, view_source = board.dump_android_views(cur_pid or pid, app_out / "first_ui.json", safe_tag)
            if cur_pid is None:
                died_at = round(time.monotonic() - launch_t0, 1)
                died_phase = "first_screen"
                break
            if first_flat is False or waited >= 18.0:
                break
            time.sleep(4.5)
            waited += 4.5
        dh = image_dhash(first_shot)
        if dh:
            visual_hashes.append(dh)
        if first_views:
            view_screens.add(screen_of(first_views))
            all_texts.extend(v.text for v in first_views if v.text)

        # Consent auto-accept
        consent_tapped = None
        if died_at is None:
            for v in first_views:
                if v.text and CONSENT_BTN.match(v.text.strip()) and not DENY.search(v.text):
                    cx, cy = v.centre()
                    board.tap(cx, cy)
                    consent_tapped = v.text.strip()
                    time.sleep(2.5)
                    break
        result["steps"]["first"] = {
            "flat": first_flat,
            "views": len(first_views),
            "view_source": view_source,
            "waited_s": waited,
            "consent_tapped": consent_tapped,
        }

        # Interactive explore
        ex_t0 = time.monotonic()
        tried: set[str] = set()
        scrolled: dict[str, int] = {}
        grid_idx = 0
        gpts = oh_blind_tap_points(board.width, board.height)
        step_n = 0
        empty_uitest_streak = 0 if first_views else 1
        while died_at is None and (time.monotonic() - ex_t0 < seconds):
            cur_pid = board.pid_of(package)
            if cur_pid is None:
                died_at = round(time.monotonic() - launch_t0, 1)
                died_phase = "explore"
                break
            if empty_uitest_streak >= 2 and view_source != "westlake-vt":
                views = []
            else:
                views, vsrc = board.dump_android_views(cur_pid, app_out / f"ui_{step_n:02d}.json", safe_tag)
                if vsrc != "none":
                    view_source = vsrc
            if views:
                empty_uitest_streak = 0
                sc = screen_of(views)
                view_screens.add(sc)
                all_texts.extend(v.text for v in views if v.text)
            else:
                empty_uitest_streak += 1
                sc = f"empty-{step_n}"

            target = choose(views, tried) if views else None
            if target is not None:
                tried.add(target.key())
                x, y = target.centre()
                board.tap(x, y)
                act: dict[str, Any] = {"tap": [x, y], "text": target.text[:60]}
            elif grid_idx < len(gpts) and (not views or scrolled.get(sc, 0) >= 1):
                lbl, gx, gy = gpts[grid_idx]
                grid_idx += 1
                board.tap(gx, gy)
                act = {"grid_tap": [gx, gy], "grid": lbl}
            elif scrolled.get(sc, 0) < 1:
                scrolled[sc] = scrolled.get(sc, 0) + 1
                board.scroll()
                act = {"scroll": True}
            else:
                board.back()
                act = {"back": True}

            steps_log.append({"step": step_n, "t": round(time.monotonic() - launch_t0, 1), "views": len(views), **act})
            step_n += 1
            time.sleep(2.0)
            if step_n in (2, 4, 7) or (time.monotonic() - ex_t0 >= seconds):
                shot = app_out / f"step-{step_n:02d}.jpeg"
                if board.screenshot(shot, safe_tag):
                    shots_captured += 1
                    sdh = image_dhash(shot)
                    if sdh and all(hamming_hex(sdh, prev) >= 6 for prev in visual_hashes):
                        visual_hashes.append(sdh)

        final_shot = app_out / "final.jpeg"
        if board.screenshot(final_shot, safe_tag):
            shots_captured += 1
            fdh = image_dhash(final_shot)
            if fdh and all(hamming_hex(fdh, prev) >= 6 for prev in visual_hashes):
                visual_hashes.append(fdh)

        result["steps"]["explore"] = {
            "seconds": round(time.monotonic() - ex_t0, 1),
            "steps": len(steps_log),
            "view_screens": len(view_screens),
            "view_source": view_source,
            "visual_screens": len(visual_hashes),
            "shots_captured": shots_captured,
            "died_at": died_at,
            "died_phase": died_phase,
        }

        # Catch processes that died right at the end of explore before lifecycle checks
        if died_at is None and board.pid_of(package) is None:
            died_at = round(time.monotonic() - launch_t0, 1)
            died_phase = "post_explore"
            result["steps"]["explore"]["died_at"] = died_at
            result["steps"]["explore"]["died_phase"] = died_phase

        # H3 Lifecycle Step 1: Back key stability check (must stay alive and non-blank)
        back_ok: bool | None = None
        if died_at is None and board.pid_of(package) is not None:
            board.back()
            time.sleep(2.0)
            b_pid = board.pid_of(package)
            b_shot = app_out / "back.jpeg"
            if board.screenshot(b_shot, safe_tag):
                shots_captured += 1
            b_flat = flat(b_shot)
            back_ok = (b_pid is not None) and (b_flat is not True)
            result["steps"]["back"] = {"ok": back_ok, "alive": b_pid is not None, "flat": b_flat}
            if b_pid is None:
                return_ok = False

        # H3 Lifecycle Step 2: Home -> Hidden CPU -> Relaunch return check
        if died_at is None and board.pid_of(package) is not None:
            board.home()
            time.sleep(3.0)
            bg_pid = board.pid_of(package)
            if bg_pid is not None:
                hidden_cpu_pct = board.sample_cpu_pct(bg_pid, window_s=2.0)
            board.shell(f"aa start -b {shlex.quote(package)} -a {shlex.quote(ability)} >/dev/null 2>&1", 20)
            time.sleep(4.0)
            ret_pid = board.pid_of(package)
            ret_front = board.foreground_bundle()
            return_ok = (ret_pid is not None) and (ret_front == package)
            if board.screenshot(app_out / "return.jpeg", safe_tag):
                shots_captured += 1
            result["steps"]["return"] = {
                "ok": return_ok,
                "same_pid": ret_pid == pid,
                "hidden_cpu_pct": hidden_cpu_pct,
                "hidden_cpu_high": (hidden_cpu_pct is not None and hidden_cpu_pct > 25.0),
                "rss_kb_after": board.rss_kb(ret_pid) if ret_pid else None,
            }

        # H3 Lifecycle Step 3 (optional): Kill / restore check
        if lifecycle_kill_restore and died_at is None:
            board.shell(f"aa force-stop {shlex.quote(package)} >/dev/null 2>&1", 15)
            time.sleep(1.5)
            board.shell(f"aa start -b {shlex.quote(package)} -a {shlex.quote(ability)} >/dev/null 2>&1", 20)
            restored_pid: int | None = None
            for _ in range(6):
                time.sleep(2.0)
                restored_pid = board.pid_of(package)
                if restored_pid is not None:
                    break
            r_shot = app_out / "restore.jpeg"
            r_flat: bool | None = None
            if restored_pid is not None:
                # Allow initial frame to render past blank splash (parity with launch settle)
                time.sleep(4.0)
                for _attempt in range(3):
                    if board.screenshot(r_shot, safe_tag):
                        shots_captured += 1
                    r_flat = flat(r_shot)
                    if r_flat is False:
                        break
                    if board.pid_of(package) is None:
                        restored_pid = None
                        break
                    time.sleep(2.5)
            else:
                if board.screenshot(r_shot, safe_tag):
                    shots_captured += 1
                r_flat = flat(r_shot)
            kill_restore_ok = (restored_pid is not None and r_flat is not True)
            result["steps"]["kill_restore"] = {
                "ok": kill_restore_ok,
                "pid": restored_pid,
                "flat": r_flat,
            }

    # H4 Deep Bug Capture: faultlog/temp (cppcrash + OH 7.0 stacktrace tombstones) + faultlogger (sysfreeze/appfreeze/cppcrash/jscrash)
    _rc, crash_names = board.shell(
        f"find /data/log/faultlog/temp /data/log/faultlog/faultlogger -maxdepth 1 -newer {marker} "
        r"\( -name 'cppcrash-*' -o -name 'stacktrace-*' -o -name 'sysfreeze-*' -o -name 'appfreeze-*' -o -name 'jscrash-*' \) "
        "2>/dev/null | head -n 30",
        25,
    )
    crashes_found: list[str] = []
    freeze_samples: list[str] = []
    background_crashes: list[str] = []
    faultlog_blocks: list[str] = []
    for cname in crash_names.split():
        _rc2, head = board.shell(f"head -n 45 {shlex.quote(cname)} 2>/dev/null", 15)
        if not head.strip():
            continue
        parsed = parse_faultlog_entry(cname, head)
        proc = parsed["process"]
        f_pid = parsed["pid"]
        is_app = (
            (proc and (proc == package or proc.startswith(f"{package}:")))
            or (pid is not None and f_pid == str(pid))
            or (f"-{package}-" in Path(cname).name)
        )
        if is_app:
            if parsed.get("non_fatal_sample") and died_at is None:
                freeze_samples.append(parsed["summary"])
                faultlog_blocks.append(f"=== APP FREEZE/STACK SAMPLE (NON-FATAL): {cname} ===\n{head.strip()}")
            else:
                crashes_found.append(parsed["summary"])
                faultlog_blocks.append(f"=== APP FAULTLOG: {cname} ===\n{head.strip()}")
        elif proc and not parsed.get("non_fatal_sample"):
            background_crashes.append(parsed["summary"])
            faultlog_blocks.append(f"=== BG/SYSTEM FAULTLOG: {cname} ===\n{head.strip()}")
    if faultlog_blocks:
        (app_out / "faultlog_traces.txt").write_text("\n\n".join(faultlog_blocks) + "\n", encoding="utf-8")

    hilog_faults: list[str] = []
    forensics_lines: list[str] = []
    if pid:
        _rc3, hlog = board.shell(
            f"hilog -x -P {pid} 2>/dev/null | grep -v 'histogramClient' | grep -A 16 -E {shlex.quote(FORENSICS_HILOG_RE)} | head -n 50",
            20,
        )
        forensics_lines = [
            line.strip()[:220]
            for line in hlog.splitlines()
            if line.strip() and line.strip() != "--" and "HDC_LOG:" not in line and not _BENIGN_HILOG_RE.search(line)
        ]
        hilog_faults = [ln for ln in forensics_lines if re.search(FORENSICS_HILOG_RE, ln)][:8]
    if not forensics_lines and (pid is None or died_at is not None or first_flat is True):
        # Silent-exit / early-death fallback: search recent hilog mentioning this package or PID (including AAFWK/AndroidRuntime/OhZygote)
        pid_pat = f"| {pid} " if pid else ""
        _rc3, hlog = board.shell(
            f"hilog -x 2>/dev/null | grep -v 'histogramClient' | grep -E {shlex.quote(re.escape(package) + pid_pat)} "
            "| grep -iE ' (E|F) |FATAL|Exception|Error|LIFECYCLE|timeout|died|exit|kill|SIG|abort|InvalidDisplay|EGL_BAD|Bufferqueue|assert' | tail -n 30",
            20,
        )
        forensics_lines = [
            line.strip()[:220]
            for line in hlog.splitlines()
            if line.strip() and "HDC_LOG:" not in line and not _BENIGN_HILOG_RE.search(line)
        ]
        hilog_faults = [
            ln for ln in forensics_lines
            if re.search(FORENSICS_HILOG_RE, ln)
        ][:8]
    if forensics_lines or crashes_found or background_crashes:
        out_forensics = list(crashes_found) + list(forensics_lines)
        if background_crashes:
            out_forensics.append("--- background_crashes ---")
            out_forensics.extend(background_crashes[:8])
        (app_out / "forensics.txt").write_text("\n".join(out_forensics) + "\n", encoding="utf-8")

    policy_log_lines: list[str] = []
    if pid:
        _rc_p, plog = board.shell(
            f"hilog -x -P {pid} 2>/dev/null | grep -iE {shlex.quote(POLICY_TELEMETRY_RE)} | head -n 15",
            15,
        )
        policy_log_lines = [ln.strip()[:220] for ln in plog.splitlines() if ln.strip() and "HDC_LOG:" not in ln]
    result["runtime_policy_hits"] = detect_runtime_policy_hits(policy_log_lines + forensics_lines, all_texts)
    result["static_policy_refs"] = app.get("policy_walls") or {}

    errors = sorted({t for t in all_texts if ERROR.search(t)})[:6]
    login_gate = sorted({t for t in all_texts if LOGIN.search(t.strip())})[:5]
    result["errors"] = errors
    result["login_gate"] = login_gate
    result["crashes"] = crashes_found
    result["freeze_samples"] = freeze_samples[:6]
    result["background_crashes"] = background_crashes[:10]
    result["hilog_faults"] = hilog_faults
    result["forensics_sample"] = forensics_lines[:10]
    result["grade"], result["why"] = grade_journey(
        installed=installed,
        pid=pid,
        first_flat=first_flat,
        visual_screens=len(visual_hashes),
        view_screens=len(view_screens),
        died_at=died_at,
        crashes=crashes_found,
        errors=errors,
        login_gate=login_gate,
        return_ok=return_ok,
        hilog_faults=hilog_faults,
        kill_restore_ok=kill_restore_ok,
        hidden_cpu_pct=hidden_cpu_pct,
        shots_captured=shots_captured,
    )
    result["root_causes"] = classify_root_causes(result)
    attr_kind, attr_detail = attribute_failure(
        result["grade"],
        result["why"],
        texts=all_texts,
        hilog_faults=forensics_lines,
        crashes=crashes_found,
        login_gate=login_gate,
        app_meta=app,
    )
    result["attribution"] = {"kind": attr_kind, "detail": attr_detail}

    board.shell(f"aa force-stop {shlex.quote(package)} >/dev/null 2>&1; rm -f {marker}", 15)
    if cleanup and installed_by_us:
        board.shell(f"bm uninstall -n {shlex.quote(package)} >/dev/null 2>&1", 45)
    (app_out / "journey.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return result


def build_scorecard(
    results: list[dict[str, Any]],
    gate_doc: dict[str, Any],
    android_oracle: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Roll up per-app journey results into the ADR-0010 unified scorecard."""
    oracle = android_oracle or {}
    grades = Counter()
    deltas = Counter()
    by_cluster: dict[str, Counter[str]] = defaultdict(Counter)
    by_gpu: dict[str, Counter[str]] = defaultdict(Counter)
    by_tier: dict[str, Counter[str]] = defaultdict(Counter)

    rows: list[dict[str, Any]] = []
    for r in sorted(results, key=lambda x: (GRADE_ORDER.index(x["grade"]) if x["grade"] in GRADE_ORDER else 9, x["package"])):
        pkg = r["package"]
        grade = r["grade"]
        android_grade = oracle.get(pkg)
        delta = compute_delta(grade, android_grade)
        grades[grade] += 1
        deltas[delta] += 1
        gpu = (r.get("device") or {}).get("gpu") or "unknown"
        by_gpu[gpu][grade] += 1
        by_tier[f"tier_{r.get('tier', '?')}"][grade] += 1
        for c in r.get("clusters") or ():
            by_cluster[c][grade] += 1
        rows.append(
            {
                "package": pkg,
                "device": (r.get("device") or {}).get("label") or "unknown",
                "firmware": (r.get("device") or {}).get("fw") or "unknown",
                "gpu": gpu,
                "runtime_base": r.get("runtime_base") or (r.get("device") or {}).get("runtime_base") or "unknown",
                "install_path": r.get("install_path") or (r.get("install") or {}).get("path") or "unknown",
                "view_source": (r.get("steps") or {}).get("explore", {}).get("view_source") or "unknown",
                "tier": r.get("tier"),
                "primary_cluster": r.get("primary_cluster"),
                "clusters": r.get("clusters") or [],
                "grade": grade,
                "why": r.get("why") or "",
                "android_grade": android_grade,
                "delta": delta,
                "cold_start_s": (r.get("steps") or {}).get("launch", {}).get("cold_start_s"),
                "rss_kb": (r.get("steps") or {}).get("launch", {}).get("rss_kb"),
                "visual_screens": (r.get("steps") or {}).get("explore", {}).get("visual_screens"),
                "view_screens": (r.get("steps") or {}).get("explore", {}).get("view_screens"),
                "return_ok": (r.get("steps") or {}).get("return", {}).get("ok"),
                "back_ok": (r.get("steps") or {}).get("back", {}).get("ok"),
                "kill_restore_ok": (r.get("steps") or {}).get("kill_restore", {}).get("ok"),
                "hidden_cpu_pct": (r.get("steps") or {}).get("return", {}).get("hidden_cpu_pct"),
                "attribution": (r.get("attribution") or {}).get("kind", "none"),
                "crashes": len(r.get("crashes") or ()),
                "background_crashes": len(r.get("background_crashes") or ()),
                "root_causes": list(r.get("root_causes") or classify_root_causes(r)),
                "static_policy_refs": r.get("static_policy_refs") or {},
                "runtime_policy_hits": r.get("runtime_policy_hits") or {},
            }
        )

    attributions = Counter(row["attribution"] for row in rows if row["attribution"] != "none")
    rc_counts: Counter[str] = Counter()
    rc_apps: dict[str, list[str]] = defaultdict(list)
    new_rc_counts: Counter[str] = Counter()
    for row in rows:
        for rc in row.get("root_causes") or ():
            rc_counts[rc] += 1
            if row["package"] not in rc_apps[rc]:
                rc_apps[rc].append(row["package"])
            if rc.startswith("NEW-RC:"):
                new_rc_counts[rc] += 1
    # V10-4: compare static APK references vs live runtime invocations across the cohort
    rt_summary: dict[str, dict[str, int]] = {}
    for key, static_key in (
        ("widevine_drm", "widevine_drm"),
        ("play_integrity", "play_integrity"),
        ("anti_tamper", "anti_cheat_or_packer"),
    ):
        static_cnt = sum(1 for row in rows if bool((row.get("static_policy_refs") or {}).get(static_key)))
        rt_cnt = sum(1 for row in rows if bool((row.get("runtime_policy_hits") or {}).get(key)))
        rt_summary[key] = {"static_referenced": static_cnt, "runtime_hit": rt_cnt}

    return {
        "generated_at": utc_now(),
        "total_apps": len(rows),
        "populated_clusters": gate_doc.get("populated_cluster_count", len(by_cluster)),
        "grades": {g: grades[g] for g in GRADE_ORDER if grades[g]},
        "attributions": dict(sorted(attributions.items())),
        "deltas": dict(sorted(deltas.items())),
        "root_cause_clusters": {
            rc: {"count": cnt, "apps": sorted(rc_apps[rc])}
            for rc, cnt in sorted(rc_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        },
        "new_root_causes": dict(sorted(new_rc_counts.items())),
        "runtime_policy_summary": rt_summary,
        "by_gpu": {gpu: dict(sorted(cnt.items())) for gpu, cnt in sorted(by_gpu.items())},
        "by_tier": {t: dict(sorted(cnt.items())) for t, cnt in sorted(by_tier.items())},
        "by_cluster": {c: dict(sorted(cnt.items())) for c, cnt in sorted(by_cluster.items())},
        "apps": rows,
    }


def render_markdown(scorecard: dict[str, Any]) -> str:
    has_oracle = any(a.get("android_grade") for a in scorecard.get("apps") or [])
    oracle_banner = "PAIRED ANDROID ORACLE" if has_oracle else "NO ORACLE (unpaired OH run; deltas not attributed)"
    lines = [
        f"# Westlake L3 Cluster-Derived Fast-Gate Scorecard ({oracle_banner})",
        "",
        f"Generated: `{scorecard['generated_at']}` · Apps: **{scorecard['total_apps']}** · "
        f"Referenced-API clusters sampled: **{len(scorecard['by_cluster'])}/{scorecard['populated_clusters']}**",
        "",
        "## Overall Grades",
        "",
        "| Grade | Count |",
        "|---|---:|",
    ]
    for g, n in scorecard["grades"].items():
        lines.append(f"| `{g}` | {n} |")

    lines += ["", "## By GPU Stack (Note: compare stacks only on matched app sets)", "", "| GPU Stack | " + " | ".join(GRADE_ORDER) + " |", "|---|" + "---:|" * len(GRADE_ORDER)]
    for gpu, cnt in scorecard["by_gpu"].items():
        lines.append(f"| `{gpu}` | " + " | ".join(str(cnt.get(g, 0)) for g in GRADE_ORDER) + " |")

    lines += [
        "",
        "## Journeys of Apps Referencing Technical Clusters (Multi-Label — Reference Only, Not Feature Coverage)",
        "",
        "| Referenced Cluster | " + " | ".join(GRADE_ORDER) + " |",
        "|---|" + "---:|" * len(GRADE_ORDER),
    ]
    for c, cnt in scorecard["by_cluster"].items():
        lines.append(f"| `{c}` | " + " | ".join(str(cnt.get(g, 0)) for g in GRADE_ORDER) + " |")

    rc_clusters = scorecard.get("root_cause_clusters") or {}
    if rc_clusters:
        lines += [
            "",
            "## Captured Root-Cause Clusters (Deep Bug Capture)",
            "",
            "| Root Cause Cluster | Journeys | Apps |",
            "|---|---:|---|",
        ]
        for rc, info in rc_clusters.items():
            apps_str = ", ".join(f"`{p}`" for p in (info.get("apps") or [])[:8])
            lines.append(f"| `{rc}` | {info.get('count', 0)} | {apps_str} |")

    lines += [
        "",
        "## Per-App Journey Results",
        "",
        "| App | Device / GPU / Base | Referenced Cluster | Grade | Root Causes | Why | Start (s) | Screens (vis/ui) | Return | Kill/Restore | Hidden CPU% | Crashes |",
        "|---|---|---|---|---|---|---:|---|---:|---:|---:|---:|",
    ]
    for a in scorecard["apps"]:
        screens = f"{a['visual_screens'] or 0}/{a['view_screens'] or 0}"
        ret = "yes" if a["return_ok"] is True else ("no" if a["return_ok"] is False else "-")
        kr = "yes" if a.get("kill_restore_ok") is True else ("no" if a.get("kill_restore_ok") is False else "-")
        cpu = f"{a['hidden_cpu_pct']:.1f}" if isinstance(a["hidden_cpu_pct"], (int, float)) else "-"
        st = f"{a['cold_start_s']:.1f}" if isinstance(a["cold_start_s"], (int, float)) else "-"
        base = a.get("runtime_base") or "unknown"
        rcs = ", ".join(f"`{r}`" for r in (a.get("root_causes") or [])) or "-"
        lines.append(
            f"| `{a['package']}` | {a['device']} (`{a['gpu']}`, `{base}`) | `{a['primary_cluster']}` | "
            f"**{a['grade']}** | {rcs} | {a['why']} | {st} | {screens} | {ret} | {kr} | {cpu} | {a['crashes']} |"
        )
    return "\n".join(lines) + "\n"


def render_contact_sheet(out_dir: Path, rows: list[dict[str, Any]], dest: Path) -> bool:
    """Create a labeled contact sheet from each app's best screenshot (final -> first -> return)."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return False
    tiles: list[tuple[str, str, Path]] = []
    for row in rows:
        pkg = row["package"]
        app_dir = out_dir / pkg
        chosen = next((p for p in (app_dir / "final.jpeg", app_dir / "first.jpeg", app_dir / "return.jpeg") if p.exists()), None)
        if chosen is not None:
            tiles.append((pkg, row["grade"], chosen))
    if not tiles:
        return False
    cols = min(4, len(tiles))
    nrows = (len(tiles) + cols - 1) // cols
    tw, th, bar = 270, 560, 44
    canvas = Image.new("RGB", (cols * tw, nrows * (th + bar)), (20, 22, 26))
    draw = ImageDraw.Draw(canvas)
    colors = {"works": (46, 160, 67), "login-gated": (47, 129, 247), "degraded": (210, 153, 34), "fails": (248, 81, 73)}
    for idx, (pkg, grade, path) in enumerate(tiles):
        r, c = divmod(idx, cols)
        x0, y0 = c * tw, r * (th + bar)
        try:
            with Image.open(path) as im:
                im_r = im.convert("RGB").resize((tw - 8, th - 8))
                canvas.paste(im_r, (x0 + 4, y0 + bar + 4))
        except Exception:
            pass
        col = colors.get(grade, (130, 130, 130))
        draw.rectangle([x0 + 2, y0 + 2, x0 + tw - 2, y0 + bar - 2], fill=col)
        draw.text((x0 + 8, y0 + 6), f"{pkg[:30]}", fill=(255, 255, 255))
        draw.text((x0 + 8, y0 + 22), f"{grade}", fill=(245, 245, 245))
    canvas.save(dest, quality=85)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gate", type=Path, default=REPO_ROOT / "corpus" / "l3-fast-gate-hk1000.json")
    parser.add_argument("--apk-dir", type=Path, help="Directory holding APK/XAPK/APKM files for installation")
    parser.add_argument("--hdc", required=True, help="hdc executable or wrapper script")
    parser.add_argument(
        "--devices",
        required=True,
        help="Comma-separated serial[:label[:gpu[:mode]]] list to shard the gate across in parallel",
    )
    parser.add_argument("--out", type=Path, required=True, help="Output directory for journeys & scorecard")
    parser.add_argument("--staging-dir", type=Path, help="Optional host staging directory for split extraction (WSL-friendly)")
    parser.add_argument("--seconds", type=int, default=35, help="Interactive explore duration per app in seconds")
    parser.add_argument("--tiers", help="Optional comma-separated tier numbers to filter (e.g. 1,2)")
    parser.add_argument("--lifecycle-kill-restore", action="store_true", help="Include H3 kill/restore lifecycle check")
    parser.add_argument("--limit", type=int, help="Optional limit on number of apps from the gate manifest")
    parser.add_argument("--android-oracle", type=Path, help="Optional JSON mapping package -> Android reference grade")
    parser.add_argument("--cleanup", action="store_true", help="Uninstall apps installed by this run afterward")
    args = parser.parse_args(argv)

    gate_doc = json.loads(args.gate.read_text(encoding="utf-8"))
    apps = list(gate_doc.get("apps") or [])
    if args.tiers:
        wanted = {int(t.strip()) for t in args.tiers.split(",") if t.strip().isdigit()}
        apps = [a for a in apps if a.get("tier") in wanted]
    if args.limit is not None:
        apps = apps[: args.limit]
    devices = [parse_device_spec(s) for s in args.devices.split(",") if s.strip()]
    if not devices:
        raise SystemExit("No devices specified")

    args.out.mkdir(parents=True, exist_ok=True)
    staging = args.staging_dir or (args.out / "_stage")
    staging.mkdir(parents=True, exist_ok=True)

    shards = shard_apps_balanced(apps, len(devices))
    results: list[dict[str, Any]] = []

    def run_shard(dev: dict[str, str], shard: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for app in shard:
            t0 = time.monotonic()
            res = run_oh_native_journey(
                args.hdc,
                dev,
                app,
                args.apk_dir,
                args.out,
                staging,
                seconds=args.seconds,
                cleanup=args.cleanup,
                lifecycle_kill_restore=args.lifecycle_kill_restore,
            )
            print(
                f"[{dev['label']}] {app['package']}: {res['grade']} ({res.get('why', '')}) "
                f"in {time.monotonic() - t0:.1f}s",
                flush=True,
            )
            out.append(res)
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(devices)) as pool:
        futs = [pool.submit(run_shard, dev, shard) for dev, shard in zip(devices, shards) if shard]
        for fut in concurrent.futures.as_completed(futs):
            results.extend(fut.result())

    oracle = json.loads(args.android_oracle.read_text(encoding="utf-8")) if args.android_oracle else None
    scorecard = build_scorecard(results, gate_doc, android_oracle=oracle)
    (args.out / "l3-scorecard.json").write_text(json.dumps(scorecard, indent=2, ensure_ascii=False) + "\n")
    (args.out / "REPORT.md").write_text(render_markdown(scorecard), encoding="utf-8")
    render_contact_sheet(args.out, scorecard["apps"], args.out / "contact-sheet.jpg")
    print(f"SCORECARD: {json.dumps(scorecard['grades'])}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
