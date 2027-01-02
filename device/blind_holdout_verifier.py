#!/usr/bin/env python3
"""blind_holdout_verifier.py -- Zero-hardcoding Predict-First real-device blind-holdout verifier.

Executes unseen Android APKs on a live Westlake OH 7.0 board strictly from their frozen
`forecast.json` (generated BEFORE install by `harness/westlake_gap/predict_first.py`),
with ZERO per-app coordinate scripts or hardcoded app overrides:

  1. Pre-install runtime identity verification (reads live `/system/android/framework/oh-adapter-framework.jar`
     SHA-256 and verifies temporal ordering `frozen_at_utc <= trial_started_at_utc`).
  2. Fresh `bm install` + STRICT launcher-only launch (never bypasses splash via internal Activity).
  3. Launcher progression + Splash-stall detector (catches SplashScreen.OnExitAnimationListener hangs).
  4. ViewTree vs screenshot consistency oracle + poison/crash/tombstone/window-clip/blank-screen guards.
  5. Generic onboarding dismissal (`ui_state_driver.drive_to_live_content`) + dynamic ViewTree
     interactive control discovery and state-delta verification.
  6. Forecast-driven anti-false-PASS capability probes:
       - `audio_unmuted_hardware_stream`: 3-layer SA 3009 + SA 3001 HPAE + system MUSIC volume > 0
         (rejects muted speaker streams even when hardware frames advance!).
       - `vpn_capability_check`: probes VPN/root activation controls & verifies TUN/error state
         so VPN/root apps whose UI launches are honestly scored `ACTUAL_FAIL` on core functionality.
       - `exact_alarm_caveat`: never marks unverified background OS alarm wakeups as PASS.
  7. Same-PID BG/FG lifecycle continuity + non-blank/non-clipped redraw check.
  8. Clean uninstall after each holdout app + pure-ASCII visual contact sheet generation.

Usage:
    python3 device/blind_holdout_verifier.py \\
        --hdc hdc.exe \\
        --serial <DEVICE_SERIAL> \\
        --forecasts /path/to/frozen_forecasts.json \\
        --apk-map /path/to/apk_map.json \\
        --out /path/to/out_dir
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO_ROOT / "harness"))

import hk1000_journey as hk  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402
import ui_state_driver as uisd  # noqa: E402
from l4_journeys.common import (  # noqa: E402
    FunctionalDevice,
    bg_fg_check,
    center_of,
    finalize_app,
    launch_clean,
    region_rms_diff,
)
from westlake_gap import calibration_scorer as cs  # noqa: E402
from westlake_gap import predict_first as pf  # noqa: E402


# --- Pure, unit-tested anti-false-PASS helper logic ---

_DESTRUCTIVE_CTRL_RE = re.compile(
    r"\b(delete|remove|uninstall|reset all|clear all|logout|log out|sign out|"
    r"donate|buy|purchase|subscribe|upgrade|pro|premium|rate|share|exit|quit|close app|"
    r"privacy policy|terms of service|license|github|website|source code)\b",
    re.I,
)
_AUDIO_PLAY_CTRL_RE = re.compile(
    r"\b(play|start|listen|white noise|brown noise|pink noise|rain|birds|wind|waves|thunder|"
    r"stream|radio|meditat|preview|tone|sound|chime|campfire|coffee|forest|train)\b",
    re.I,
)
_VPN_ENABLE_CTRL_RE = re.compile(
    r"\b(vpn|root|enable|start|ad blocking|block ads|hosts|resume|paused|disabled|turn on)\b",
    re.I,
)
_VPN_FAILURE_TEXT_RE = re.compile(
    r"(root (is )?not (available|granted|detected)|no root|su not found|"
    r"vpn.*(not supported|failed|error|denied|unable|cannot|could not)|"
    r"failed to (start|create|establish).*vpn|requires root|device is not rooted|"
    r"cannot apply|unable to (write|modify).*hosts|permission denied)",
    re.I,
)
_SAFE_INTERACT_CLASSES = (
    "Button",
    "ImageButton",
    "FloatingActionButton",
    "Tab",
    "CheckBox",
    "Switch",
    "ToggleButton",
    "RadioButton",
    "TextView",
    "CardView",
    "LinearLayout",
    "RelativeLayout",
    "ConstraintLayout",
    "FrameLayout",
    "ComposeView",
    "View",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _count_unicode_words(text: str) -> int:
    """Count readable words across Latin, CJK, Arabic, Cyrillic, and other Unicode scripts."""
    return len(re.findall(r"[^\W\d_]{2,}|\d+", text or "", re.UNICODE))


def detect_splash_stall(
    *,
    vt_count_t1: int,
    vt_count_t2: int,
    ocr_t1: str,
    ocr_t2: str,
    vis_t2: dict[str, Any],
    rms_t1_t2: float | None,
) -> tuple[bool, str]:
    """Fail-closed Splash-stall detector (catches SplashScreen.OnExitAnimationListener hangs)."""
    words_t1 = _count_unicode_words(ocr_t1)
    words_t2 = _count_unicode_words(ocr_t2)
    std2 = float(vis_t2.get("content_stddev") or 0.0)
    static_screen = (rms_t1_t2 is None) or (rms_t1_t2 < 1.2)
    if vt_count_t1 <= 2 and vt_count_t2 <= 2 and words_t1 <= 2 and words_t2 <= 2 and std2 < 22.0 and static_screen:
        return True, f"stuck_on_splash(vt={vt_count_t1}->{vt_count_t2},words={words_t1}->{words_t2},std={std2:.1f})"
    if vis_t2.get("anomalous") and vt_count_t2 <= 1 and words_t2 <= 1:
        return True, f"blank_or_anomalous_launch({vis_t2.get('kind')})"
    return False, ""


def _is_minimal_rendered_app_ui(vis_anom: dict[str, Any], vt_count: int, ocr_words: int) -> bool:
    """Return True when `dead_white_void`, `blurred_wallpaper`, or low-stddev minimal screen is
    actually a healthy minimal light/solid app UI (e.g., FreeOTP+ light vault, GruenerPass solid-green
    PDF Wallet, or Hacki Flutter tab bar while feed loads) backed by live readable UI text."""
    kind = vis_anom.get("kind") or ""
    std = float(vis_anom.get("content_stddev") or 0.0)
    if kind == "dead_white_void":
        return (std >= 8.0 and vt_count >= 4 and ocr_words >= 3) or (std >= 6.5 and ocr_words >= 4)
    if kind == "blurred_wallpaper":
        return std >= 12.0 and vt_count >= 3 and ocr_words >= 2
    if not vis_anom.get("anomalous"):
        return std >= 6.5 and ocr_words >= 4
    return False


def check_viewtree_visual_consistency(
    *,
    vt_views: list[dict[str, Any]],
    ocr_text: str,
    vis_anom: dict[str, Any],
    ui_obs: uisd.UiStateObservation | None,
) -> dict[str, Any]:
    """Detect mismatches between Android ViewTree and actual rendered pixels."""
    issues: list[str] = []
    vt_count = len(vt_views)
    ocr_words = _count_unicode_words(ocr_text)
    minimal_ui_ok = _is_minimal_rendered_app_ui(vis_anom, vt_count, ocr_words)

    if vis_anom.get("anomalous") and not minimal_ui_ok:
        issues.append(f"visual_anomaly:{vis_anom.get('kind')}")
    if vt_count >= 5 and vis_anom.get("anomalous") and not minimal_ui_ok:
        issues.append(f"viewtree_present_but_pixels_anomalous(vt={vt_count},kind={vis_anom.get('kind')})")
    if ui_obs is not None and ui_obs.state == uisd.STATE_AD_INTERSTITIAL:
        issues.append("ad_interstitial_occluding_ui")
    if vt_count == 0 and ocr_words == 0 and float(vis_anom.get("content_stddev") or 0.0) < 10.0:
        issues.append("empty_viewtree_and_empty_pixels")

    return {
        "consistent": len(issues) == 0,
        "vt_count": vt_count,
        "ocr_words": ocr_words,
        "minimal_light_ui_override": minimal_ui_ok,
        "issues": issues,
    }


def _extract_view_bounds(v: dict[str, Any]) -> tuple[int, int, int, int] | None:
    """Extract (x1, y1, x2, y2) supporting both `dump_view_tree` (x,y,w,h) and `bounds` schemas."""
    if all(k in v for k in ("x", "y", "w", "h")):
        x, y, w, h = int(v["x"]), int(v["y"]), int(v["w"]), int(v["h"])
        return (x, y, x + w, y + h)
    b = v.get("bounds")
    if b and len(b) == 4:
        return (int(b[0]), int(b[1]), int(b[2]), int(b[3]))
    return None


def pick_dynamic_controls(
    views: list[dict[str, Any]],
    *,
    screen_w: int = 1080,
    screen_h: int = 2340,
    prefer_regex: re.Pattern[str] | None = None,
    ocr_boxes: list[dict[str, Any]] | None = None,
    max_controls: int = 3,
) -> list[dict[str, Any]]:
    """Select safe, non-destructive interactive controls dynamically from live ViewTree (with OCR-box fallback for Flutter/Canvas)."""
    scored: list[tuple[int, dict[str, Any]]] = []
    seen_buckets: set[tuple[int, int]] = set()

    for v in views:
        bounds = _extract_view_bounds(v)
        if bounds is None:
            continue
        x1, y1, x2, y2 = bounds
        # Reject off-screen ViewPager / scrolled-out views
        if x1 < -4 or y1 < -4 or x2 > screen_w + 4 or y2 > screen_h + 4:
            continue
        bw, bh = x2 - x1, y2 - y1
        if bw < 28 or bh < 28 or bw > screen_w * 0.96 or bh > screen_h * 0.65:
            continue
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        # Avoid status bar & bottom system gesture pill
        if cy < int(screen_h * 0.06) or cy > int(screen_h * 0.95):
            continue
        label = " ".join(
            s.strip()
            for s in (str(v.get("text") or ""), str(v.get("desc") or ""), str(v.get("id") or "").split("/")[-1])
            if s and s.strip()
        )
        if _DESTRUCTIVE_CTRL_RE.search(label):
            continue

        clickable = bool(v.get("clickable"))
        cls = str(v.get("cls") or "")
        cls_ok = any(c in cls for c in _SAFE_INTERACT_CLASSES)
        # Do not let non-clickable long prose TextViews masquerade as play/action controls
        prefer_match = bool(prefer_regex and len(label) <= 28 and prefer_regex.search(label))
        if not clickable and not prefer_match:
            continue
        if not cls_ok and not clickable:
            continue

        bucket = (cx // 64, cy // 64)
        if bucket in seen_buckets:
            continue
        seen_buckets.add(bucket)

        score = 0
        if prefer_match:
            score += 100
        if clickable:
            score += 30
        if any(k in cls for k in ("Button", "FloatingActionButton", "Switch", "Tab", "CheckBox")):
            score += 20
        if v.get("text") or v.get("desc"):
            score += 15
        if len(label) > 36:
            score -= 20
        # Prefer middle-to-lower interactive region over top toolbar icons
        if int(screen_h * 0.16) <= cy <= int(screen_h * 0.88):
            score += 10
        scored.append((score, {"cx": cx, "cy": cy, "label": label[:48], "cls": cls, "bounds": list(bounds)}))

    # OCR-box fallback when ViewTree yields no clickable controls (Flutter/Unity/Compose canvas apps)
    if not scored and ocr_boxes:
        for box in ocr_boxes:
            txt = str(box.get("text") or "").strip()
            if not txt or _DESTRUCTIVE_CTRL_RE.search(txt):
                continue
            cx = int(box.get("cx") or box.get("x") or 0)
            cy = int(box.get("cy") or box.get("y") or 0)
            if cx <= 16 or cx >= screen_w - 16 or cy < int(screen_h * 0.08) or cy > int(screen_h * 0.94):
                continue
            bucket = (cx // 72, cy // 72)
            if bucket in seen_buckets:
                continue
            seen_buckets.add(bucket)
            score = 25 + (100 if (prefer_regex and len(txt) <= 24 and prefer_regex.search(txt)) else 0)
            if re.search(r"(\+|\b(?:play|start|next|ok|continue|skip|go|add|new|open|search|scan|create|save|enable|english|later)\b)", txt, re.I):
                score += 45
            if len(txt) > 22:
                score -= 20
            if cy < int(screen_h * 0.14):
                score -= 20  # Deprioritize static top app-bar titles
            if cy >= int(screen_h * 0.65):
                score += 15  # Favor bottom FABs / primary CTA buttons
            scored.append((score, {"cx": cx, "cy": cy, "label": f"ocr:{txt[:40]}", "cls": "OCRBox", "bounds": [cx - 20, cy - 20, cx + 20, cy + 20]}))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:max_controls]]


_EMPTY_MEDIA_LIB_RE = re.compile(
    r"(add at least one folder|no (songs|tracks|audio|files|stations|podcasts|items|folders|media|books)\b|"
    r"select a folder|choose a folder|library is empty|nothing here yet|no internet|tap \+ to add|"
    r"bit empty here|add(?:ing)? a directory)",
    re.I,
)


def find_visual_cta_button(img_path: Path) -> dict[str, Any] | None:
    """Detect a prominent saturated/colored CTA pill or FAB in the lower 65% of the screen.

    Serves as a 3rd-tier interaction fallback for icon-only Jetpack Compose / Material3 /
    Flutter buttons (e.g., an icon-only blue Play pill or bottom-right FAB) when both
    Android ViewTree and OCR yield no tappable controls.
    """
    if not img_path.is_file():
        return None
    try:
        with Image.open(img_path) as im:
            w, h = im.size
            small = np.asarray(im.convert("RGB").resize((180, 390)), dtype=np.float32)
    except Exception:
        return None
    # Restrict to lower interactive body (y in 35%..92%, x in 8%..92%)
    y0, y1 = int(390 * 0.35), int(390 * 0.92)
    x0, x1 = int(180 * 0.08), int(180 * 0.92)
    roi = small[y0:y1, x0:x1, :]
    sat = roi.max(axis=2) - roi.min(axis=2)
    mask = sat >= 38.0
    if int(mask.sum()) < 45:
        return None
    # Find largest dense saturated cluster by simple 10x10 grid binning
    gh, gw = max(1, roi.shape[0] // 10), max(1, roi.shape[1] // 10)
    best_score, best_cell = 0, (0, 0)
    for r in range(gh):
        for c in range(gw):
            patch = mask[r * 10 : (r + 1) * 10, c * 10 : (c + 1) * 10]
            cnt = int(patch.sum())
            if cnt > best_score:
                best_score = cnt
                best_cell = (r, c)
    if best_score < 20:
        return None
    br, bc = best_cell
    cy_small = y0 + br * 10 + 5
    cx_small = x0 + bc * 10 + 5
    cx = int(round(cx_small * (w / 180.0)))
    cy = int(round(cy_small * (h / 390.0)))
    return {
        "cx": cx,
        "cy": cy,
        "label": f"visual_cta({cx},{cy})",
        "cls": "VisualCTA",
        "bounds": [max(0, cx - 40), max(0, cy - 40), min(w, cx + 40), min(h, cy + 40)],
    }


def adjudicate_blind_observation(
    *,
    forecast: dict[str, Any],
    launch_ok: bool,
    splash_stalled: bool,
    splash_reason: str,
    alive_after_interact: bool,
    same_pid: bool,
    has_fatal_errors: bool,
    poison_detected: bool,
    poison_detail: str,
    consistency: dict[str, Any],
    interact_deltas: list[float],
    vt_changed: bool,
    bg_fg: dict[str, Any],
    audio_probe: dict[str, Any] | None,
    vpn_probe: dict[str, Any] | None,
    os_priv_probe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure fail-closed adjudicator producing observed launch, core, and per-feature verdicts."""
    obs_features: dict[str, dict[str, Any]] = {}
    f_preds = forecast.get("feature_predictions") or {}

    # 1. Launch & Progression verdict
    launch_fail_reasons: list[str] = []
    if not launch_ok:
        launch_fail_reasons.append("process_failed_to_start")
    if splash_stalled:
        launch_fail_reasons.append(splash_reason or "splash_stalled")
    if has_fatal_errors:
        launch_fail_reasons.append("fatal_crash_or_tombstone")
    if poison_detected:
        launch_fail_reasons.append(f"poison_dialog:{poison_detail}")
    if not consistency.get("consistent", True):
        launch_fail_reasons.extend(consistency.get("issues") or [])

    obs_launch = cs.ACTUAL_PASS if not launch_fail_reasons else cs.ACTUAL_FAIL
    obs_features["launcher_activity_startup"] = {
        "outcome": obs_launch,
        "detail": "ok" if obs_launch == cs.ACTUAL_PASS else "; ".join(launch_fail_reasons),
    }

    # 2. UI render & dynamic interaction
    max_rms = max(interact_deltas) if interact_deltas else 0.0
    ui_responsive = (obs_launch == cs.ACTUAL_PASS) and alive_after_interact and (max_rms >= 2.0 or vt_changed)
    obs_features["ui_views_material_compose"] = {
        "outcome": cs.ACTUAL_PASS if ui_responsive else (cs.ACTUAL_DEGRADED if obs_launch == cs.ACTUAL_PASS else cs.ACTUAL_FAIL),
        "detail": f"max_rms={max_rms:.2f},vt_changed={vt_changed},alive={alive_after_interact}",
    }

    # 3. BG/FG continuity
    bg_ok = bool(bg_fg.get("same_pid") and bg_fg.get("non_blank") and not bg_fg.get("anomalous"))
    if "foreground_service_bg_audio" in f_preds:
        obs_features["foreground_service_bg_audio"] = {
            "outcome": cs.ACTUAL_PASS if bg_ok else cs.ACTUAL_FAIL,
            "detail": f"same_pid={bg_fg.get('same_pid')},non_blank={bg_fg.get('non_blank')}",
        }

    # 4. Audio playback (ANTI-FALSE-PASS: requires unmuted speaker + active stream!)
    audio_core_failed = False
    if "audio_playback_unmuted" in f_preds:
        if audio_probe is None:
            obs_features["audio_playback_unmuted"] = {
                "outcome": cs.ACTUAL_UNVERIFIED,
                "detail": "audio_probe_not_triggered",
            }
        elif not audio_probe.get("speaker_enabled", False):
            obs_features["audio_playback_unmuted"] = {
                "outcome": cs.ACTUAL_FAIL,
                "detail": f"muted_system_stream:{audio_probe.get('muted_reason', 'volume_zero')}",
            }
            audio_core_failed = True
        elif audio_probe.get("active"):
            obs_features["audio_playback_unmuted"] = {
                "outcome": cs.ACTUAL_PASS,
                "detail": f"sa3009_active=True,hpae={audio_probe.get('hpae_verified')},vol={audio_probe.get('system_volume', {}).get('level')}",
            }
        else:
            # App launched & UI responded, but generic tap didn't start audio OR audio failed
            triggered = bool(audio_probe.get("play_control_tapped"))
            empty_lib = bool(audio_probe.get("empty_media_library"))
            if empty_lib:
                obs_features["audio_playback_unmuted"] = {
                    "outcome": cs.ACTUAL_UNVERIFIED,
                    "detail": "empty_media_library_onboarding",
                }
            else:
                obs_features["audio_playback_unmuted"] = {
                    "outcome": cs.ACTUAL_UNVERIFIED if not triggered else cs.ACTUAL_FAIL,
                    "detail": f"play_tapped={triggered},active=False,streams={audio_probe.get('running_streams', 0)}",
                }
                if triggered and f_preds["audio_playback_unmuted"].get("core"):
                    audio_core_failed = True

    # 5. VPN / Root / OS-privilege capability checks (ANTI-FALSE-PASS: UI shell launching != capability works!)
    vpn_core_failed = False
    os_priv_core_failed = False
    if "vpn_service" in f_preds or "root_su_access" in f_preds:
        tun_active = bool((vpn_probe or {}).get("tun_active"))
        vpn_err = str((vpn_probe or {}).get("failure_text") or "")
        if "vpn_service" in f_preds:
            obs_features["vpn_service"] = {
                "outcome": cs.ACTUAL_PASS if tun_active else cs.ACTUAL_FAIL,
                "detail": "tun_active=True" if tun_active else (vpn_err or "no_tun_interface_after_probe"),
            }
            if not tun_active:
                vpn_core_failed = True
        if "root_su_access" in f_preds:
            root_ok = bool((vpn_probe or {}).get("root_granted"))
            obs_features["root_su_access"] = {
                "outcome": cs.ACTUAL_PASS if root_ok else cs.ACTUAL_FAIL,
                "detail": "root_granted=True" if root_ok else (vpn_err or "no_su_in_sandbox"),
            }
            if not root_ok:
                vpn_core_failed = True

    priv = os_priv_probe or {}
    if "accessibility_service" in f_preds:
        acc_ok = bool(priv.get("accessibility_bound"))
        obs_features["accessibility_service"] = {
            "outcome": cs.ACTUAL_PASS if acc_ok else cs.ACTUAL_FAIL,
            "detail": "accessibility_bound=True" if acc_ok else "no_android_accessibility_service_host_on_oh",
        }
        if not acc_ok and f_preds["accessibility_service"].get("core"):
            os_priv_core_failed = True
    if "device_admin_dpm" in f_preds:
        dpm_ok = bool(priv.get("device_admin_active"))
        obs_features["device_admin_dpm"] = {
            "outcome": cs.ACTUAL_PASS if dpm_ok else cs.ACTUAL_FAIL,
            "detail": "device_admin_active=True" if dpm_ok else "no_android_dpm_owner_host_on_oh",
        }
        if not dpm_ok and f_preds["device_admin_dpm"].get("core"):
            os_priv_core_failed = True
    if "manage_external_storage_intent" in f_preds:
        intent_blocked = bool(priv.get("manage_all_files_no_equiv"))
        if intent_blocked:
            obs_features["manage_external_storage_intent"] = {
                "outcome": cs.ACTUAL_FAIL if not alive_after_interact else cs.ACTUAL_DEGRADED,
                "detail": "hilog_observed:MANAGE_ALL_FILES_ACCESS_PERMISSION_NO_EQUIV",
            }
        elif f_preds["manage_external_storage_intent"].get("core"):
            obs_features["manage_external_storage_intent"] = {
                "outcome": cs.ACTUAL_DEGRADED,
                "detail": "oh_has_no_android_all_files_access_settings_activity",
            }
    if "godot_engine" in f_preds and not alive_after_interact:
        obs_features["godot_engine"] = {
            "outcome": cs.ACTUAL_FAIL,
            "detail": "godot_process_exited_after_launch",
        }

    # 6. Exact alarm / WorkManager / AppWidgets: NEVER falsely claim PASS when not verified!
    for unverified_cap in ("exact_alarm_wakeup", "workmanager_deferred", "app_widgets_homescreen",
                           "local_storage_sqlite_room", "network_http_tls", "keystore_basic_crypto",
                           "webview_rendering", "opengl_es_canvas", "flutter_engine", "unity_engine"):
        if unverified_cap in f_preds and unverified_cap not in obs_features:
            if unverified_cap == "app_widgets_homescreen":
                obs_features[unverified_cap] = {
                    "outcome": cs.ACTUAL_FAIL,
                    "detail": "oh_launcher_no_android_appwidget_host",
                }
                if f_preds[unverified_cap].get("core"):
                    os_priv_core_failed = True
            elif unverified_cap == "exact_alarm_wakeup" and f_preds[unverified_cap].get("core"):
                obs_features[unverified_cap] = {
                    "outcome": cs.ACTUAL_DEGRADED,
                    "detail": "in_process_ui_works_but_os_doze_wakeup_alarm_not_bridged",
                }
            else:
                obs_features[unverified_cap] = {
                    "outcome": cs.ACTUAL_UNVERIFIED,
                    "detail": "not_directly_exercised_by_generic_blind_probe",
                }

    # 7. Overall Core Functionality verdict (strictly fail-closed!)
    core_reasons: list[str] = []
    if obs_launch != cs.ACTUAL_PASS:
        obs_core = cs.ACTUAL_FAIL
        core_reasons.extend(launch_fail_reasons)
    elif vpn_core_failed:
        obs_core = cs.ACTUAL_FAIL
        core_reasons.append("core_vpn_or_root_unavailable_on_westlake")
    elif os_priv_core_failed:
        obs_core = cs.ACTUAL_FAIL
        core_reasons.append("core_accessibility_or_dpm_unavailable_on_westlake")
    elif audio_core_failed:
        obs_core = cs.ACTUAL_FAIL
        core_reasons.append("core_unmuted_audio_failed")
    elif not alive_after_interact or has_fatal_errors:
        obs_core = cs.ACTUAL_FAIL
        core_reasons.append("crashed_during_interaction")
    elif any(
        (f_preds.get(k) or {}).get("core") and (obs_features.get(k) or {}).get("outcome") == cs.ACTUAL_DEGRADED
        for k in f_preds
    ):
        obs_core = cs.ACTUAL_DEGRADED
        core_reasons.append("core_capability_degraded")
    elif not bg_ok:
        obs_core = cs.ACTUAL_DEGRADED
        core_reasons.append("bg_fg_continuity_degraded")
    elif not ui_responsive:
        obs_core = cs.ACTUAL_DEGRADED
        core_reasons.append("no_visual_or_viewtree_delta_on_interaction")
    else:
        obs_core = cs.ACTUAL_PASS

    why = "ok" if not core_reasons else "; ".join(core_reasons)
    return {
        "observed_launch_verdict": obs_launch,
        "observed_core_verdict": obs_core,
        "observed_features": obs_features,
        "why": why,
    }


# --- Live Device Helpers ---

def _query_device_runtime_hashes(dev: FunctionalDevice) -> dict[str, str]:
    out = dev.shell(
        "sha256sum /system/android/framework/oh-adapter-framework.jar "
        "/system/android/lib64/liboh_adapter_bridge.so 2>/dev/null",
        timeout=15,
    )
    res = {"runtime_jar_sha256": "", "bridge_so_sha256": ""}
    for line in out.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            if parts[1].endswith("oh-adapter-framework.jar"):
                res["runtime_jar_sha256"] = parts[0]
            elif parts[1].endswith("liboh_adapter_bridge.so"):
                res["bridge_so_sha256"] = parts[0]
    return res


def _install_apk_clean(dev: FunctionalDevice, apk_path: Path, pkg: str) -> tuple[bool, str, bool]:
    """Install APK freshly via `bm install -p`. Returns (ok, detail, was_preinstalled)."""
    already = hk.package_present(dev, pkg)
    if already is True:
        return True, "already_installed", True
    remote_dir = "/data/local/tmp/holdout_stage"
    remote_apk = f"{remote_dir}/{apk_path.name}"
    dev.shell(f"mkdir -p {remote_dir} && rm -f {remote_apk}", timeout=15)
    if not dev.send(apk_path, remote_apk, timeout=90):
        return False, "hdc_file_send_failed", False
    out = dev.shell(f"bm install -p {remote_apk} 2>&1; rm -f {remote_apk}", timeout=90)
    ok = "install bundle successfully" in out.lower() or hk.package_present(dev, pkg) is True
    return ok, out.strip()[-200:], False


def _resolve_oh_launcher_ability(dev: FunctionalDevice, pkg: str, fallback_activity: str) -> str:
    """Resolve the OH mainAbility registered by Westlake BMS (strictly launcher entry)."""
    resolved = dev.resolve_main_ability(pkg)
    if resolved:
        return resolved
    return fallback_activity


def _current_views(dev: FunctionalDevice, pkg: str, fallback_aid: int | None) -> tuple[int | None, list[dict[str, Any]]]:
    fg_pkg, fg_id = dev.foreground_info()
    aid = fg_id if fg_pkg == pkg and fg_id is not None else fallback_aid
    return aid, dev.dump_view_tree(aid)


def _probe_audio_single_snapshot(dev: FunctionalDevice, pkg: str, pid: int | None) -> dict[str, Any]:
    """Capture SA 3009 volume, SA 3001 HPAE sink, SA 3009 policy, and ALSA PCM counters in ONE shell call."""
    raw = dev.shell(oracles.AUDIO_SNAPSHOT_CMD, timeout=20)
    at = time.monotonic()
    parts = re.split(r"(?m)^WL_(VOL|SERVER|POLICY)_END\s*$", raw)
    if parts[1::2] == ["VOL", "SERVER", "POLICY"] and len(parts) >= 7:
        vol_raw, s3001_raw, s3009_raw, pcm_raw = parts[0], parts[2], parts[4], parts[6]
    else:
        # Fallback to individual reads if shell output was split unexpectedly
        vol_raw = dev.shell('hidumper -s 3009 -a "-v" 2>/dev/null', timeout=15)
        s3001_raw = dev.shell('hidumper -s 3001 -a "-p" 2>/dev/null', timeout=15)
        s3009_raw = dev.shell('hidumper -s 3009 -a "-s" 2>/dev/null', timeout=15)
        pcm_raw = dev.shell(oracles.PLAYBACK_COUNTERS_CMD, timeout=15)
        at = time.monotonic()

    vol_info = oracles.parse_sa3009_system_volume(vol_raw, stream="MUSIC")
    sa3009 = oracles.parse_sa3009_audio(s3009_raw)
    sa3001 = oracles.parse_sa3001_hpae_audio(s3001_raw, expected_pkg=pkg, expected_pid=pid)
    pcm = oracles.parse_alsa_pcm_playback_counters(pcm_raw)
    merged = oracles.merge_audio_probes(
        sa3009,
        sa3001,
        sa3009_volume=vol_info,
        pcm_counters=pcm if pcm.get("complete") else None,
    )
    merged["at"] = round(at, 3)
    return merged


def _probe_audio_3layer(
    dev: FunctionalDevice,
    pkg: str,
    pid: int | None,
    *,
    max_reread_gap_s: float = 4.0,
) -> dict[str, Any]:
    """Read 3-layer corroborated audio; if SA 3001 vs SA 3009 skew occurs, perform one bounded re-read."""
    first = _probe_audio_single_snapshot(dev, pkg, pid)
    if not first.get("service_skew"):
        return first

    skew_detail = first.get("skew_detail") or {}
    init_s3001 = list(skew_detail.get("sa3001_wired_ids") or [])
    init_s3009 = list(skew_detail.get("sa3009_usable_ids") or [])
    fresh = _probe_audio_single_snapshot(dev, pkg, pid)
    gap = float(fresh["at"]) - float(first["at"])
    conv = list(fresh.get("corroborated_stream_ids") or [])
    if (
        0.0 < gap <= max_reread_gap_s
        and not fresh.get("service_skew")
        and fresh.get("active")
        and conv
        and init_s3009
        and set(conv) <= set(init_s3009)
    ):
        fresh["recheck"] = {
            "initial_skew_at": first["at"],
            "recheck_at": fresh["at"],
            "gap_s": round(gap, 3),
            "initial_sa3001_wired_ids": init_s3001,
            "initial_sa3009_usable_ids": init_s3009,
            "converged_stream_ids": conv,
        }
        return fresh

    first["recheck_failed"] = True
    first["active"] = False
    return first


def run_blind_trial(
    dev: FunctionalDevice,
    forecast: dict[str, Any],
    apk_path: Path,
    out_dir: Path,
    runtime_hashes: dict[str, str],
) -> dict[str, Any]:
    """Run one zero-hardcoding Predict-First blind-holdout trial on live device."""
    pkg = str(forecast.get("package") or "")
    tdir = out_dir / (pkg or apk_path.stem)
    tdir.mkdir(parents=True, exist_ok=True)
    trial_started = utc_now_iso()
    t0 = time.monotonic()

    ok_inst, inst_detail, was_preinstalled = _install_apk_clean(dev, apk_path, pkg)
    if not ok_inst:
        return {
            "package": pkg,
            "version_name": forecast.get("version_name", ""),
            "apk_sha256": forecast.get("apk_sha256", ""),
            "runtime_jar_sha256": runtime_hashes.get("runtime_jar_sha256", ""),
            "trial_started_at_utc": trial_started,
            "trial_finished_at_utc": utc_now_iso(),
            "elapsed_s": round(time.monotonic() - t0, 1),
            "observed_launch_verdict": cs.ACTUAL_FAIL,
            "observed_core_verdict": cs.ACTUAL_FAIL,
            "observed_features": {
                "launcher_activity_startup": {"outcome": cs.ACTUAL_FAIL, "detail": f"install_failed:{inst_detail}"}
            },
            "why": f"install_failed:{inst_detail}",
            "hero_shot": "",
        }

    ability = _resolve_oh_launcher_ability(dev, pkg, str(forecast.get("launcher_activity") or ""))
    marker = f"WL_BLIND_{pkg.replace('.', '_')}_{int(time.time())}"

    shot_t1 = tdir / "01_launch_t1.jpeg"
    shot_t2 = tdir / "02_launch_t2.jpeg"
    shot_live = tdir / "03_live_after_driver.jpeg"
    shot_int1 = tdir / "04_interact_1.jpeg"
    shot_int2 = tdir / "05_interact_2.jpeg"
    shot_bgfg = tdir / "06_bg_fg.jpeg"

    pid = None
    try:
        pid, aid, launch_ok, _ = launch_clean(dev, pkg, ability, marker)
        time.sleep(4.0)
        dev.screenshot(shot_t1)
        aid, vt1 = _current_views(dev, pkg, aid)
        ocr1, _ = l4_ocr.extract_ocr_text(shot_t1) if shot_t1.exists() else ("", "")

        # Wait 4s and re-sample to detect splash-screen stalls
        time.sleep(4.0)
        dev.screenshot(shot_t2)
        aid, vt2 = _current_views(dev, pkg, aid)
        ocr2, _ = l4_ocr.extract_ocr_text(shot_t2) if shot_t2.exists() else ("", "")
        vis2 = oracles.detect_visual_anomaly(shot_t2)
        rms_12 = region_rms_diff(shot_t1, shot_t2)
        splash_stalled, splash_reason = detect_splash_stall(
            vt_count_t1=len(vt1),
            vt_count_t2=len(vt2),
            ocr_t1=ocr1,
            ocr_t2=ocr2,
            vis_t2=vis2,
            rms_t1_t2=rms_12,
        )

        # Generic onboarding dismissal (zero per-app coordinate hacks)
        drv_dir = tdir / "driver"
        drv_dir.mkdir(parents=True, exist_ok=True)
        drv_outcome = uisd.run_device_ui_driver(
            dev,
            pkg,
            aid,
            drv_dir,
            ocr_module=l4_ocr,
            max_steps=5,
            post_action_sleep_s=2.0,
        )
        time.sleep(1.5)
        dev.screenshot(shot_live)
        aid, vt_live = _current_views(dev, pkg, aid)
        ocr_live, _ = l4_ocr.extract_ocr_text(shot_live) if shot_live.exists() else ("", "")
        vis_live = oracles.detect_visual_anomaly(shot_live)
        vt_texts_live = [str(v.get("text") or v.get("desc") or "") for v in vt_live]
        poison_detected, poison_cat, poison_txt = oracles.detect_poison_viewtree(vt_texts_live)
        consistency = check_viewtree_visual_consistency(
            vt_views=vt_live,
            ocr_text=ocr_live,
            vis_anom=vis_live,
            ui_obs=drv_outcome.last_observation,
        )

        # Re-evaluate splash stall & visual anomaly after driver + interaction settle
        # (prevents false kills on slow cold-start dark-mode apps like BreezyWeather that
        # take ~10-12s to finish initial render before displaying live interactive UI).
        if splash_stalled and len(vt_live) >= 4 and not vis_live.get("anomalous"):
            splash_stalled, splash_reason = False, ""
        if vis_live.get("anomalous") and vis_live.get("kind") in ("dead_black_void", "blurred_wallpaper"):
            time.sleep(3.5)
            dev.screenshot(shot_live)
            aid, vt_live = _current_views(dev, pkg, aid)
            ocr_live, _ = l4_ocr.extract_ocr_text(shot_live) if shot_live.exists() else ("", "")
            vis_live = oracles.detect_visual_anomaly(shot_live)
            vt_texts_live = [str(v.get("text") or v.get("desc") or "") for v in vt_live]
            poison_detected, poison_cat, poison_txt = oracles.detect_poison_viewtree(vt_texts_live)
            consistency = check_viewtree_visual_consistency(
                vt_views=vt_live,
                ocr_text=ocr_live,
                vis_anom=vis_live,
                ui_obs=drv_outcome.last_observation,
            )
            if splash_stalled and not vis_live.get("anomalous") and (len(vt_live) >= 3 or len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]+", ocr_live or "")) >= 3):
                splash_stalled, splash_reason = False, ""

        # Dynamic ViewTree (+ OCR-box fallback) interactive probing (re-reads UI after each tap!)
        req_oracles = set(forecast.get("required_runtime_oracles") or [])
        prefer_re = None
        if "audio_unmuted_hardware_stream" in req_oracles:
            prefer_re = _AUDIO_PLAY_CTRL_RE
        elif "vpn_capability_check" in req_oracles:
            prefer_re = _VPN_ENABLE_CTRL_RE

        interact_deltas: list[float] = []
        tapped_labels: list[str] = []
        tapped_buckets: set[tuple[int, int]] = set()
        prev_shot = shot_live
        cur_vt = vt_live
        prev_texts = set(t.strip() for t in vt_texts_live if t.strip())
        vt_changed = False
        audio_probe: dict[str, Any] | None = None
        vpn_probe: dict[str, Any] | None = None

        max_taps = 3 if "audio_unmuted_hardware_stream" in req_oracles else 2
        for idx in range(max_taps):
            cands = pick_dynamic_controls(
                cur_vt,
                screen_w=dev.width,
                screen_h=dev.height,
                prefer_regex=prefer_re,
                ocr_boxes=None,
                max_controls=5,
            )
            ctrl = next((c for c in cands if (c["cx"] // 64, c["cy"] // 64) not in tapped_buckets), None)
            # Fallback to OCR boxes whenever ViewTree yields no clickable controls
            # (covers both Flutter/Unity empty ViewTrees AND Jetpack Compose non-clickable wrappers!)
            if ctrl is None and prev_shot.exists() and hasattr(l4_ocr, "extract_ocr_boxes"):
                try:
                    cur_boxes, _ = l4_ocr.extract_ocr_boxes(prev_shot)
                except Exception:
                    cur_boxes = []
                ocr_cands = pick_dynamic_controls(
                    [],
                    screen_w=dev.width,
                    screen_h=dev.height,
                    prefer_regex=prefer_re,
                    ocr_boxes=cur_boxes,
                    max_controls=5,
                )
                ctrl = next((c for c in ocr_cands if (c["cx"] // 64, c["cy"] // 64) not in tapped_buckets), None)
            # 3rd-tier fallback: colored visual CTA pill / FAB (handles icon-only Compose/Material3 buttons)
            if ctrl is None and prev_shot.exists():
                v_cta = find_visual_cta_button(prev_shot)
                if v_cta and (v_cta["cx"] // 64, v_cta["cy"] // 64) not in tapped_buckets:
                    ctrl = v_cta
            if ctrl is None:
                break
            tapped_buckets.add((ctrl["cx"] // 64, ctrl["cy"] // 64))
            out_shot = shot_int1 if idx == 0 else (shot_int2 if idx == 1 else (tdir / f"05_interact_{idx + 1}.jpeg"))
            dev.tap(ctrl["cx"], ctrl["cy"])
            tapped_labels.append(ctrl["label"] or f"({ctrl['cx']},{ctrl['cy']})")
            time.sleep(2.5)
            dev.screenshot(out_shot)
            rms = region_rms_diff(prev_shot, out_shot)
            if rms is not None:
                interact_deltas.append(rms)
            aid, vt_after = _current_views(dev, pkg, aid)
            after_texts = set(str(v.get("text") or v.get("desc") or "").strip() for v in vt_after if (v.get("text") or v.get("desc")))
            if after_texts != prev_texts:
                vt_changed = True
            prev_shot = out_shot
            cur_vt = vt_after
            prev_texts = after_texts

            # If audio oracle required, sample 3-layer corroborated audio right after tapping a control!
            if "audio_unmuted_hardware_stream" in req_oracles:
                cur_audio = _probe_audio_3layer(dev, pkg, pid)
                clean_lbl = ctrl["label"].removeprefix("ocr:")
                cur_audio["play_control_tapped"] = bool(prefer_re and len(clean_lbl) <= 28 and prefer_re.search(clean_lbl))
                if audio_probe is None or cur_audio.get("active"):
                    audio_probe = cur_audio
                if cur_audio.get("active"):
                    # Hold 2s and verify same-stream_id continuity (rejects cross-stream stitching & skew!)
                    time.sleep(2.0)
                    cur_audio_2 = _probe_audio_3layer(dev, pkg, pid)
                    cont = oracles.verify_audio_stream_continuity([cur_audio, cur_audio_2], min_duration_s=1.0, max_reread_gap_s=4.0)
                    # If a looping track legitimately switched stream_id right between s1 and s2 while s2 is
                    # cleanly corroborated, re-measure on [s2, s3] rather than stitching across stream IDs.
                    if not cont["verified"] and str(cont.get("reason", "")).startswith("cross_stream_id_switch") and cur_audio_2.get("active"):
                        time.sleep(2.0)
                        cur_audio_3 = _probe_audio_3layer(dev, pkg, pid)
                        cont = oracles.verify_audio_stream_continuity([cur_audio_2, cur_audio_3], min_duration_s=1.0, max_reread_gap_s=4.0)
                    audio_probe["continuity"] = cont
                    audio_probe["sustained_2s"] = bool(cont["verified"])
                    audio_probe["active"] = bool(cont["verified"])
                    if audio_probe["active"]:
                        break

        # If taps yielded zero screen delta (e.g., swipe-only intro carousel like "Swipe to start"),
        # try one clean horizontal swipe-left gesture before concluding UI is non-responsive.
        if (not interact_deltas or max(interact_deltas) < 2.0) and not vt_changed:
            swipe_shot = tdir / "05_interact_swipe.jpeg"
            dev.swipe(int(dev.width * 0.85), int(dev.height * 0.52), int(dev.width * 0.15), int(dev.height * 0.52), ms=320)
            tapped_labels.append("swipe_left")
            time.sleep(2.0)
            dev.screenshot(swipe_shot)
            s_rms = region_rms_diff(prev_shot, swipe_shot)
            if s_rms is not None:
                interact_deltas.append(s_rms)
            aid, vt_sw = _current_views(dev, pkg, aid)
            sw_texts = set(str(v.get("text") or v.get("desc") or "").strip() for v in vt_sw if (v.get("text") or v.get("desc")))
            if sw_texts != prev_texts:
                vt_changed = True
            prev_shot = swipe_shot
            prev_texts = sw_texts

        # Fallback: if no interactive control matched audio directly, still capture 3-layer audio state
        if "audio_unmuted_hardware_stream" in req_oracles:
            if audio_probe is None:
                audio_probe = _probe_audio_3layer(dev, pkg, pid)
                audio_probe["play_control_tapped"] = False
            ocr_media_chk = ocr_live + " " + " ".join(prev_texts)
            if _EMPTY_MEDIA_LIB_RE.search(ocr_media_chk) and not audio_probe.get("active"):
                audio_probe["empty_media_library"] = True

        # If VPN / Root oracle required, check TUN interface & any failure banner in ViewTree/OCR
        if "vpn_capability_check" in req_oracles:
            tun_out = dev.shell("ip link show 2>/dev/null | grep -E 'tun[0-9]|vpn' || true", timeout=10)
            ocr_after, _ = l4_ocr.extract_ocr_text(prev_shot) if prev_shot.exists() else ("", "")
            combined_txt = " ".join(prev_texts) + " " + ocr_after
            m_err = _VPN_FAILURE_TEXT_RE.search(combined_txt)
            vpn_probe = {
                "tun_active": bool(tun_out.strip()),
                "root_granted": False,
                "failure_text": m_err.group(0) if m_err else "",
                "tapped_controls": tapped_labels,
            }

        # If interactive tapping drove a major live screen transition (e.g., Flutter language picker),
        # the app is clearly NOT stuck on a frozen splash screen.
        if splash_stalled and interact_deltas and max(interact_deltas) >= 15.0:
            splash_stalled, splash_reason = False, ""

        # Check process liveness + BG/FG continuity (with minimal single-color UI reconciliation)
        cur_pids = dev.pids_of(pkg)
        alive_after = bool(cur_pids)
        same_pid_now = bool(pid is not None and pid in cur_pids)
        bg_fg = bg_fg_check(dev, pkg, ability, pid, shot_bgfg) if alive_after else {
            "same_pid": False, "non_blank": False, "anomalous": True,
        }
        if bg_fg.get("same_pid") and not bg_fg.get("non_blank") and shot_bgfg.exists():
            bg_vis = oracles.detect_visual_anomaly(shot_bgfg)
            _, bg_vt = _current_views(dev, pkg, aid)
            bg_ocr, _ = l4_ocr.extract_ocr_text(shot_bgfg)
            bg_words = _count_unicode_words(bg_ocr)
            if _is_minimal_rendered_app_ui(bg_vis, len(bg_vt), bg_words):
                bg_fg["non_blank"] = True
                bg_fg["anomalous"] = False
                bg_fg["minimal_light_ui_override"] = True

        hilog_errs, faults = finalize_app(dev, pkg, pid, marker, tdir)
        has_fatal = bool(
            faults
            or hilog_errs.get("fatal")
            or hilog_errs.get("anr")
            or hilog_errs.get("native_crash")
        )

        # Inspect captured hilog for OS-privilege / MANAGE_ALL_FILES_ACCESS_PERMISSION gaps
        hilog_file = tdir / "hilog.txt"
        hilog_raw = hilog_file.read_text(encoding="utf-8", errors="ignore") if hilog_file.is_file() else ""
        os_priv_probe = {
            "accessibility_bound": False,
            "device_admin_active": False,
            "manage_all_files_no_equiv": bool(
                "MANAGE_APP_ALL_FILES_ACCESS_PERMISSION" in hilog_raw
                or "MANAGE_ALL_FILES_ACCESS_PERMISSION" in hilog_raw
            ),
        }

        verdict = adjudicate_blind_observation(
            forecast=forecast,
            launch_ok=launch_ok,
            splash_stalled=splash_stalled,
            splash_reason=splash_reason,
            alive_after_interact=alive_after,
            same_pid=same_pid_now,
            has_fatal_errors=has_fatal,
            poison_detected=poison_detected,
            poison_detail=f"{poison_cat}:{poison_txt}" if poison_detected else "",
            consistency=consistency,
            interact_deltas=interact_deltas,
            vt_changed=vt_changed,
            bg_fg=bg_fg,
            audio_probe=audio_probe,
            vpn_probe=vpn_probe,
            os_priv_probe=os_priv_probe,
        )

        hero = shot_int1 if shot_int1.exists() else (shot_live if shot_live.exists() else shot_t2)
        return {
            "package": pkg,
            "version_name": forecast.get("version_name", ""),
            "apk_sha256": forecast.get("apk_sha256", ""),
            "runtime_jar_sha256": runtime_hashes.get("runtime_jar_sha256", ""),
            "trial_started_at_utc": trial_started,
            "trial_finished_at_utc": utc_now_iso(),
            "elapsed_s": round(time.monotonic() - t0, 1),
            "ability_launched": ability,
            "pid": pid,
            "tapped_controls": tapped_labels,
            "interact_rms_deltas": [round(x, 2) for x in interact_deltas],
            "vt_changed": vt_changed,
            "consistency": consistency,
            "bg_fg": bg_fg,
            "audio_probe": audio_probe,
            "vpn_probe": vpn_probe,
            "hilog_errors": hilog_errs,
            "faults": faults,
            "hero_shot": str(hero),
            "bg_fg_shot": str(shot_bgfg) if shot_bgfg.exists() else "",
            **verdict,
        }
    finally:
        dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1 || true", timeout=15)
        if not was_preinstalled:
            dev.shell(f"bm uninstall -n {pkg} >/dev/null 2>&1 || true", timeout=30)


def build_holdout_contact_sheet(
    observations: list[dict[str, Any]],
    calibration_rows: list[dict[str, Any]],
    title: str,
    out_path: Path,
) -> None:
    """Render a pure-ASCII visual contact sheet pairing hero shots with forecast vs observed cells."""
    by_pkg = {r["package"]: r for r in calibration_rows}
    cols = min(5, max(1, len(observations)))
    rows = max(1, math.ceil(len(observations) / cols))
    tw, th = 260, 520
    header = 56
    canvas = Image.new("RGB", (cols * tw, rows * (th + 64) + header), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    draw.text((14, 16), title.encode("ascii", "replace").decode("ascii"), fill=(240, 244, 248))

    for idx, obs in enumerate(observations):
        r_i, c_i = divmod(idx, cols)
        x0, y0 = c_i * tw, header + r_i * (th + 64)
        shot = Path(obs.get("hero_shot") or "")
        if shot.is_file():
            try:
                with Image.open(shot) as im:
                    canvas.paste(im.convert("RGB").resize((tw - 10, th - 10)), (x0 + 5, y0 + 5))
            except Exception:
                pass
        cal = by_pkg.get(obs["package"], {})
        l_cell = cal.get("launch_cell", "?")
        c_cell = cal.get("core_cell", "?")
        ok = (l_cell in ("TP", "TN")) and (c_cell in ("TP", "TN"))
        color = (55, 220, 120) if ok else (245, 95, 75)
        draw.rectangle([x0 + 3, y0 + 3, x0 + tw - 4, y0 + th - 4], outline=color, width=4)
        short_pkg = obs["package"].split(".")[-1][:24]
        line1 = f"{short_pkg} L:{l_cell} C:{c_cell}".encode("ascii", "replace").decode("ascii")
        line2 = f"P:{cal.get('predicted_core','?').replace('PREDICT_','')} O:{obs.get('observed_core_verdict','?').replace('ACTUAL_','')}".encode("ascii", "replace").decode("ascii")
        line3 = str(obs.get("why") or "ok")[:34].encode("ascii", "replace").decode("ascii")
        draw.text((x0 + 6, y0 + th + 4), line1, fill=color)
        draw.text((x0 + 6, y0 + th + 22), line2, fill=(215, 220, 230))
        draw.text((x0 + 6, y0 + th + 40), line3, fill=(165, 170, 180))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, quality=88)


def main() -> int:
    ap = argparse.ArgumentParser(description="Run zero-hardcoding Predict-First blind-holdout trials on live device.")
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--forecasts", required=True, type=Path, help="Frozen forecast cohort JSON")
    ap.add_argument("--apk-map", required=True, type=Path, help="JSON mapping package -> local APK path")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    f_raw = json.loads(args.forecasts.read_text(encoding="utf-8"))
    forecasts = f_raw["forecasts"] if isinstance(f_raw, dict) and "forecasts" in f_raw else [f_raw]
    apk_map: dict[str, str] = json.loads(args.apk_map.read_text(encoding="utf-8"))

    dev = FunctionalDevice(args.hdc, args.serial)
    dev.shell("power-shell wakeup >/dev/null 2>&1; power-shell setmode 602 >/dev/null 2>&1 || true", timeout=10)
    runtime_hashes = _query_device_runtime_hashes(dev)

    observations: list[dict[str, Any]] = []
    for i, fc in enumerate(forecasts, 1):
        pkg = fc["package"]
        apk_path = Path(apk_map[pkg])
        print(
            f"[{i}/{len(forecasts)}] {pkg} (frozen: launch={fc['overall_launch_prediction']} "
            f"core={fc['overall_core_prediction']}) ...",
            flush=True,
        )
        obs = run_blind_trial(dev, fc, apk_path, args.out / "trials", runtime_hashes)
        observations.append(obs)
        print(
            f"  -> obs_launch={obs['observed_launch_verdict']} obs_core={obs['observed_core_verdict']} "
            f"({obs['elapsed_s']}s) | {obs['why']}",
            flush=True,
        )

    dev.shell("power-shell timeout -r >/dev/null 2>&1 || true", timeout=10)

    obs_path = args.out / "observations.json"
    obs_path.write_text(json.dumps({"observations": observations}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary = cs.score_cohort(forecasts, observations)
    cal_json = args.out / "calibration_summary.json"
    cal_md = args.out / "CALIBRATION_REPORT.md"
    cal_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    cal_md.write_text(cs.render_markdown_report(summary), encoding="utf-8")

    sheet_path = args.out / "blind_holdout_sheet.jpg"
    prof_label = str(forecasts[0].get("runtime_profile") or "westlake") if forecasts else "westlake"
    build_holdout_contact_sheet(
        observations,
        summary["rows"],
        f"Westlake Predict-First Blind Holdout [{prof_label}] ({args.serial}, N={len(observations)})",
        sheet_path,
    )

    lc = summary["launch_calibration"]
    cc = summary["core_calibration"]
    print(
        f"\nCALIBRATION DONE: N={summary['apps_scored']} integrity={summary['integrity_all_ok']} | "
        f"launch_acc={lc['accuracy_pct']}% (TP={lc['tp']} TN={lc['tn']} FP={lc['fp']} FN={lc['fn']}) | "
        f"core_acc={cc['accuracy_pct']}% (TP={cc['tp']} TN={cc['tn']} FP={cc['fp']} FN={cc['fn']})",
        flush=True,
    )
    print(f"Report: {cal_md}")
    print(f"Sheet:  {sheet_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
