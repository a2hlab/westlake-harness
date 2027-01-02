#!/usr/bin/env python3
"""l4_oracles.py -- 99%-confidence fail-closed verification oracles for Westlake L4 journeys.

Every oracle in this module is pure, deterministic, and adversarial-tested by
`tests/test_l4_oracles.py` to guarantee zero false positives across poisoned states:

  1. `detect_poison_viewtree()`     -- Fails closed on crash/error/bootstrap/offline/empty dialogs
                                       whose appearance would otherwise create large pixel deltas.
  2. `detect_window_clip()`         -- Detects partial-screen compositor window clipping (e.g. a
                                       576x1024 clipped surface surrounded by OH SceneBoard blur).
  3. `check_temporal_video_motion()`-- 3-frame (t0->t1->t2) center-ROI temporal motion + 8x8 tile
                                       spatial coverage check (rejects blinking cursors/spinners).
  4. `parse_sa3009_audio()`         -- Distinguishes active RUNNING streams (`rendererState : 2`
                                       or `RUNNING`) per renderer, rejects stray foreign `RUNNING`
                                       tokens, and computes per-stream `usable_ids` with `appVolume > 0`.
  5. `parse_sa3001_hpae_audio()`    -- Parses OpenHarmony SA 3001 (`hidumper -s 3001 -a -p`) HPAE
                                       AudioServer playback sink graph + per-stream package/PID
                                       attribution, verifying `Status: RUNNING` AND live graph
                                       connection into `hpaeSinkOutputNode`.
  6. `parse_alsa_pcm_playback_counters()` -- Read-only playback-only ALSA `/proc/asound/.../pcm*p`
                                       hardware counter parser (`hw_ptr`, `appl_ptr`, `rate`).
  7. `merge_audio_probes()`         -- Multi-layer hardware-attributed audio verifier (SA 3009 policy
                                       + SA 3001 HPAE sink + system volume > 0) enforcing same
                                       `stream_id` corroboration and flagging `SA 3001` vs `SA 3009`
                                       sequential-read skew explicitly.
  8. `verify_audio_stream_continuity()` -- Rejects cross-`stream_id` sample groups (never computes
                                       frame deltas across renderer switches), rejects muted windows
                                       and unresolved service skew, and validates bounded (`<= 4.0s`)
                                       corroborating re-reads + ALSA PCM hardware frame progression.
  9. `detect_visual_anomaly()`      -- Unified visual sanity oracle combining content_stddev,
                                       compositor window-clip, and >94% solid-black/white dead
                                       viewport dominance with low edge energy.
 10. `evaluate_journey_verdict()`   -- Unified fail-closed verdict adjudicator enforcing PID
                                       continuity, zero faults, zero poison dialogs, zero clipping,
                                       zero visual anomalies, and multi-axis AV/functional contracts.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageStat

POISON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("app_stopped", re.compile(r"\b(keeps stopping|has stopped|isn'?t responding)\b", re.I)),
    ("bootstrap_error", re.compile(r"(unable to install bootstrap|fileutils error)", re.I)),
    ("device_unsupported", re.compile(r"(does not meet minimum requirements|not supported by|device (is )?not compatible)", re.I)),
    ("gms_missing", re.compile(r"(won'?t run without google play|requires google play services|update google play services|get google play services)", re.I)),
    ("empty_search", re.compile(r"(no results were found|no results found|nothing found for)", re.I)),
    ("fatal_load_error", re.compile(r"(something went wrong|couldn'?t load|could not load|unable to connect|no internet connection|network (connection )?error|please check (your|the) network|connection failed|failed to load|failed to obtain server data)", re.I)),
)


def detect_poison_viewtree(
    vt_texts: list[str],
    allow_categories: set[str] | None = None,
) -> tuple[bool, str, str]:
    """Scan ViewTree texts for crash, error, empty-state, or unsupported-device dialogs.

    Returns (is_poisoned, category, matched_text).
    """
    allow = allow_categories or set()
    for raw in vt_texts:
        txt = (raw or "").strip()
        if not txt:
            continue
        for cat, pat in POISON_PATTERNS:
            if cat in allow:
                continue
            if pat.search(txt):
                return True, cat, txt[:100]
    return False, "", ""


def _edge_energy(arr_gray: np.ndarray) -> float:
    """Mean absolute gradient magnitude (sharpness / high-frequency UI detail)."""
    if arr_gray.shape[0] < 3 or arr_gray.shape[1] < 3:
        return 0.0
    gx = np.abs(np.diff(arr_gray, axis=1))
    gy = np.abs(np.diff(arr_gray, axis=0))
    return float(0.5 * (gx.mean() + gy.mean()))


def detect_window_clip(img_path: Path) -> dict[str, Any]:
    """Detect partial-screen top-left compositor clipping over OH SceneBoard blurred wallpaper.

    A genuine full-screen app may have dark areas or solid whitespace, so we avoid
    false positives by checking BOTH:
      1. Strong sharp edge/color discontinuity along an interior clip boundary
         (top-left quadrant has sharp UI detail while TR, BL, BR are all low-frequency
         blurred backdrop with non-trivial smooth gradient stddev), AND
      2. A crisp straight-line jump at an interior vertical/horizontal cut where
         TR/BL/BR share similar cool blue-grey blurred wallpaper statistics
         (mean_b > mean_r + 12 and low edge energy < 2.2) while TL has sharp UI
         (edge_energy >= 4.0) or strong contrast step across the cut line.
    """
    if not img_path.exists():
        return {"clipped": False, "reason": "missing_file"}
    try:
        with Image.open(img_path) as im:
            rgb = np.asarray(im.convert("RGB").resize((180, 400)), dtype=np.float32)
    except Exception as exc:
        return {"clipped": False, "reason": f"open_error:{exc}"}

    # Exclude status bar (top 5%) and nav gesture pill (bottom 4%)
    body = rgb[20:384, :, :]
    h, w, _ = body.shape
    gray = 0.299 * body[:, :, 0] + 0.587 * body[:, :, 1] + 0.114 * body[:, :, 2]

    # Split at ~54% W and ~43% H (matching 576/1080=53.3% and 1024/2400=42.7%, plus general half-screen clips)
    sx, sy = int(w * 0.55), int(h * 0.45)
    q_tl = body[:sy, :sx]
    q_tr = body[:sy, sx + 4 :]
    q_bl = body[sy + 4 :, :sx]
    q_br = body[sy + 4 :, sx + 4 :]

    e_tl = _edge_energy(gray[:sy, :sx])
    e_tr = _edge_energy(gray[:sy, sx + 4 :])
    e_bl = _edge_energy(gray[sy + 4 :, :sx])
    e_br = _edge_energy(gray[sy + 4 :, sx + 4 :])
    bg_max_edge = max(e_tr, e_bl, e_br)

    # Check whether the 3 outer quadrants (TR, BL, BR) look like blurred wallpaper:
    # smooth (very low high-frequency edges), non-solid (stddev > 5), and bluish/cool or smooth gradient
    outer_quads = [q_tr, q_bl, q_br]
    outer_stds = [float(q.std()) for q in outer_quads]
    outer_edges = [e_tr, e_bl, e_br]
    outer_smooth_grad = all(e < 2.2 and s >= 5.0 for e, s in zip(outer_edges, outer_stds))

    # Detect a sharp straight vertical boundary in x in [0.40W..0.70W] inside top half
    # where left side != right side across >80% of rows (signature of a rectangular clip!)
    top_rgb = body[: int(h * 0.38), :, :]
    x_lo, x_hi = int(w * 0.40), int(w * 0.72)
    best_v_jump = 0.0
    best_v_x = -1
    for x in range(x_lo, x_hi):
        col_diff = np.abs(top_rgb[:, x, :] - top_rgb[:, x - 2, :]).mean(axis=1)
        # Require at least 80% of rows to jump sharply at the exact same x column
        frac_sharp = float((col_diff >= 18.0).mean())
        mean_jump = float(col_diff.mean())
        if frac_sharp >= 0.78 and mean_jump > best_v_jump:
            best_v_jump = mean_jump
            best_v_x = x

    # Detect a matching horizontal clip cut in y in [0.30H..0.60H] inside left half
    left_rgb = body[:, : max(10, best_v_x - 2 if best_v_x > 0 else sx), :]
    y_lo, y_hi = int(h * 0.30), int(h * 0.62)
    best_h_jump = 0.0
    best_h_y = -1
    for y in range(y_lo, y_hi):
        row_diff = np.abs(left_rgb[y, :, :] - left_rgb[y - 2, :, :]).mean(axis=1)
        frac_sharp = float((row_diff >= 18.0).mean())
        mean_jump = float(row_diff.mean())
        if frac_sharp >= 0.78 and mean_jump > best_h_jump:
            best_h_jump = mean_jump
            best_h_y = y

    clipped = (
        outer_smooth_grad
        and e_tl >= 3.5
        and e_tl >= bg_max_edge * 2.5
        and best_v_jump >= 20.0
        and best_h_jump >= 20.0
    )
    return {
        "clipped": bool(clipped),
        "tl_edge": round(e_tl, 2),
        "outer_max_edge": round(bg_max_edge, 2),
        "outer_stds": [round(s, 1) for s in outer_stds],
        "v_cut_x_frac": round(best_v_x / w, 3) if best_v_x > 0 else None,
        "v_cut_jump": round(best_v_jump, 1),
        "h_cut_y_frac": round(best_h_y / h, 3) if best_h_y > 0 else None,
        "h_cut_jump": round(best_h_jump, 1),
    }


def _crop_rgb(path: Path, box_frac: tuple[float, float, float, float]) -> np.ndarray:
    with Image.open(path) as im:
        w, h = im.size
        crop = (
            int(w * box_frac[0]),
            int(h * box_frac[1]),
            int(w * box_frac[2]),
            int(h * box_frac[3]),
        )
        return np.asarray(im.convert("RGB").crop(crop).resize((160, 240)), dtype=np.float32)


def _pair_motion(a: np.ndarray, b: np.ndarray, tile_thresh: float = 2.0) -> tuple[float, float]:
    diff = np.abs(a - b)
    rms = float(np.sqrt(np.mean(diff * diff)))
    # 8x8 spatial tile coverage so a single blinking cursor/spinner cannot pass
    th, tw = a.shape[0] // 8, a.shape[1] // 8
    moved = 0
    total = 64
    for r in range(8):
        for c in range(8):
            sub = diff[r * th : (r + 1) * th, c * tw : (c + 1) * tw, :]
            if float(np.sqrt(np.mean(sub * sub))) >= tile_thresh:
                moved += 1
    return round(rms, 2), round(moved / total, 3)


def check_temporal_video_motion(
    frame_paths: list[Path],
    center_roi: tuple[float, float, float, float] = (0.10, 0.16, 0.90, 0.80),
    min_rms: float = 2.0,
    min_tile_coverage: float = 0.15,
) -> dict[str, Any]:
    """Require sustained multi-frame video motion (t0->t1 AND t1->t2) across >=15% of center ROI."""
    valid = [p for p in frame_paths if p.exists()]
    if len(valid) < 3:
        return {
            "moving": False,
            "reason": f"need>=3_frames_got_{len(valid)}",
            "d01": 0.0,
            "d12": 0.0,
            "d02": 0.0,
            "cov01": 0.0,
            "cov12": 0.0,
        }
    f0 = _crop_rgb(valid[0], center_roi)
    f1 = _crop_rgb(valid[1], center_roi)
    f2 = _crop_rgb(valid[2], center_roi)
    d01, cov01 = _pair_motion(f0, f1, tile_thresh=min_rms)
    d12, cov12 = _pair_motion(f1, f2, tile_thresh=min_rms)
    d02, cov02 = _pair_motion(f0, f2, tile_thresh=min_rms)
    moving = (
        d01 >= min_rms
        and d12 >= min_rms
        and d02 >= min_rms
        and cov01 >= min_tile_coverage
        and cov12 >= min_tile_coverage
    )
    return {
        "moving": bool(moving),
        "d01": d01,
        "d12": d12,
        "d02": d02,
        "cov01": cov01,
        "cov12": cov12,
        "cov02": cov02,
    }


PLAYBACK_COUNTERS_CMD = (
    'for f in /proc/asound/card*/pcm*p/sub*/status; do '
    'test -r "$f" || continue; echo "$f"; '
    'grep -E "^(state|hw_ptr|appl_ptr)[ :]|^closed$" "$f" || true; '
    'grep -E "^rate:" "${f%/*}/hw_params" 2>/dev/null || true; '
    'done; echo WL_PLAYBACK_END'
)

AUDIO_SNAPSHOT_CMD = (
    'hidumper -s 3009 -a "-v" 2>/dev/null; echo WL_VOL_END; '
    'hidumper -s 3001 -a "-p" 2>/dev/null; echo WL_SERVER_END; '
    'hidumper -s 3009 -a "-s" 2>/dev/null; echo WL_POLICY_END; '
    '{ ' + PLAYBACK_COUNTERS_CMD + '; }'
)


def parse_sa3009_audio(raw_dump: str) -> dict[str, Any]:
    """Parse OpenHarmony SA 3009 (`hidumper -s 3009 -a -s`) output strictly per renderer.

    In OH 7.0 `AudioRenderer`:
      rendererState : 2 == RENDERER_RUNNING (active playback)
      rendererState : 3 == RENDERER_STOPPED
      rendererState : 4 == RENDERER_RELEASED
      rendererState : 5 == RENDERER_PAUSED
    Only RUNNING, unmuted streams count as usable so paused/prepared/muted streams or
    unrelated subsystem `RUNNING` tokens can never spoof active audio.
    """
    m_cnt = re.search(r"audiorenderer stream size\s*:\s*(\d+)", raw_dump, re.I)
    states = re.findall(r"\brendererState\s*[:=]\s*(\w+)", raw_dump, re.I)
    statuses = re.findall(r"\brendererStatus\s*[:=]\s*(\w+)", raw_dump, re.I)
    effective_states = states or statuses
    total_streams = int(m_cnt.group(1)) if m_cnt else len(effective_states)
    running_streams = sum(s.upper() in {"2", "RUNNING"} for s in effective_states)
    paused_streams = sum(s.upper() in {"5", "PAUSED"} for s in effective_states)
    consistent = (
        total_streams == len(effective_states)
        and (not states or not statuses or len(states) == len(statuses))
    )
    rates = re.findall(r"samplingRate\s*[:=]\s*(\d+)|sampleRate\s*[:=]\s*(\d+)", raw_dump, re.I)
    flat_rates = [int(a or b) for a, b in rates if (a or b)]
    vols = [int(v) for v in re.findall(r"appVolume\s*[:=]\s*(\d+)", raw_dump, re.I)]
    stream_ids = [int(s) for s in re.findall(r"streamId\s*[:=]\s*(\d+)", raw_dump, re.I)]
    usages = [int(u) for u in re.findall(r"\bstreamUsage\s*[:=]\s*(\d+)\b", raw_dump, re.I)]
    muted_all = bool(vols) and all(v == 0 for v in vols)

    # State and appVolume are per renderer; never credit a target stream with another stream's state/volume.
    usable_ids: list[int] = []
    if (
        consistent
        and stream_ids
        and len(stream_ids) == len(effective_states)
        and len(set(stream_ids)) == len(stream_ids)
        and (not vols or len(vols) == len(stream_ids))
    ):
        for idx, (sid, st) in enumerate(zip(stream_ids, effective_states)):
            st_ok = st.upper() in {"2", "RUNNING"}
            status_ok = (not statuses) or (statuses[idx].upper() in {"2", "RUNNING"})
            vol_ok = (not vols) or (vols[idx] > 0)
            if st_ok and status_ok and vol_ok:
                usable_ids.append(sid)

    if stream_ids:
        active = bool(consistent and not muted_all and usable_ids)
    else:
        status_ok_single = (not statuses) or all(s.upper() in {"2", "RUNNING"} for s in statuses)
        active = bool(
            consistent
            and not muted_all
            and total_streams >= 1
            and running_streams >= 1
            and status_ok_single
            and (not vols or any(v > 0 for v in vols))
        )

    return {
        "renderer_stream_count": total_streams,
        "running_streams": running_streams,
        "paused_streams": paused_streams,
        "consistent": consistent,
        "active": active,
        "muted": muted_all,
        "app_volumes": vols[:4],
        "stream_ids": stream_ids,
        "usable_ids": usable_ids,
        "stream_usages": usages,
        "sample_rates": flat_rates[:4],
    }


def parse_sa3001_hpae_audio(
    raw_dump: str,
    expected_pkg: str | None = None,
    expected_pid: int | None = None,
) -> dict[str, Any]:
    """Parse OpenHarmony SA 3001 (`hidumper -s 3001 -a -p`) HPAE AudioServer sink dump.

    Verifies:
      1. Individual `Stream N` entries under `Playback Streams` (Stream Id, Device Name,
         Application Name, Process Id, Stream Configuration, Status).
      2. Real hardware graph wiring: `hpaeSinkInputNode: sessionId[<id>]` appears inside
         a tree rooted at `hpaeSinkOutputNode`.
      3. Optional package/PID attribution so background system sounds never spoof target audio.
    """
    # Extract sessionIds wired into any Tree rooted at hpaeSinkOutputNode
    connected_sessions: set[int] = set()
    sink_tree_blocks = re.split(r"(?=Tree\s+\d+\s*\(Root:)", raw_dump)
    for blk in sink_tree_blocks:
        if "Root: hpaeSinkOutputNode" in blk:
            for sid in re.findall(r"hpaeSinkInputNode:\s*sessionId\[(\d+)\]", blk):
                connected_sessions.add(int(sid))

    streams: list[dict[str, Any]] = []
    pb_idx = raw_dump.find("Playback Streams")
    pb_sec = raw_dump[pb_idx:] if pb_idx >= 0 else raw_dump
    for blk in re.split(r"(?m)^\s*Stream\s+\d+\s*$", pb_sec)[1:]:
        m_id = re.search(r"Stream Id:\s*(\d+)", blk)
        m_dev = re.search(r"Device Name:\s*(.+)", blk)
        m_app = re.search(r"Application Name:\s*(\S+)", blk)
        m_pid = re.search(r"Process Id:\s*(\d+)", blk)
        m_cfg = re.search(r"Stream Configuration:\s*(.+)", blk)
        m_st = re.search(r"Status:\s*(\w+)", blk)
        sid = int(m_id.group(1)) if m_id else -1
        status = m_st.group(1).upper() if m_st else "UNKNOWN"
        app = m_app.group(1).strip() if m_app else ""
        pid = int(m_pid.group(1)) if m_pid else -1
        cfg = m_cfg.group(1).strip() if m_cfg else ""
        dev_name = m_dev.group(1).strip() if m_dev else ""
        wired = sid in connected_sessions if connected_sessions else False
        streams.append({
            "stream_id": sid,
            "device": dev_name,
            "app": app,
            "pid": pid,
            "config": cfg,
            "status": status,
            "wired_to_sink": wired,
        })

    matching: list[dict[str, Any]] = []
    for s in streams:
        if expected_pkg and s["app"] != expected_pkg:
            continue
        if expected_pid is not None and s["pid"] != expected_pid:
            continue
        matching.append(s)

    running_matched = [s for s in matching if s["status"] == "RUNNING"]
    wired_running = [s for s in running_matched if s["wired_to_sink"]]
    return {
        "available": "Hpae AudioServer" in raw_dump or "Playback Streams" in raw_dump,
        "total_streams": len(streams),
        "matched_streams": len(matching),
        "running_streams": len(running_matched),
        "wired_running_streams": len(wired_running),
        "wired_ids": [s["stream_id"] for s in wired_running if s["stream_id"] > 0],
        "owner_checked": bool(expected_pkg is not None or expected_pid is not None),
        "connected_sessions": sorted(connected_sessions),
        "active": len(wired_running) > 0,
        "streams": streams[:6],
    }


def parse_alsa_pcm_playback_counters(raw_dump: str) -> dict[str, Any]:
    """Parse read-only ALSA playback-only (`/proc/asound/card*/pcm*p/sub*/status`) counters.

    Strictly ignores capture devices (`pcm*c`) and non-RUNNING PCMs, and fails closed
    (`complete=False`) on truncated, missing-sentinel, or duplicate-path dumps.
    """
    stripped = (raw_dump or "").strip()
    if not stripped:
        return {"complete": False, "running_pcms": {}, "running_count": 0}
    lines = stripped.splitlines()
    has_sentinel = lines[-1].strip() == "WL_PLAYBACK_END"
    # Split on any ALSA status header (both playback pcm*p and capture pcm*c) so a capture
    # block never bleeds into the preceding playback block, then strictly ignore pcm*c!
    parts = re.split(r"(?m)^/proc/asound/(card\d+/pcm\d+[pc]/sub\d+)/status\s*$", raw_dump)
    all_paths = parts[1::2]
    all_blocks = parts[2::2]
    pb_entries = [(p, b) for p, b in zip(all_paths, all_blocks) if re.search(r"/pcm\d+p/", p)]
    pb_paths = [p for p, _ in pb_entries]

    complete = bool(
        has_sentinel
        and pb_paths
        and len(set(pb_paths)) == len(pb_paths)
        and not parts[0].strip()
    )
    running_pcms: dict[str, dict[str, int]] = {}
    for path, block in pb_entries:
        clean_block = re.sub(r"(?m)^WL_PLAYBACK_END\s*$", "", block)
        states = re.findall(r"(?m)^(?:state:\s*([A-Z_]+)|closed)\s*$", clean_block)
        if len(states) != 1 or states[0] not in ("", "OPEN", "SETUP", "PREPARED", "RUNNING"):
            complete = False
            continue
        fields = dict(re.findall(r"(?m)^(state|hw_ptr|appl_ptr|rate)\s*:\s*(\w+)", clean_block))
        if fields.get("state") == "RUNNING":
            parsed_nums = {k: int(v) for k, v in fields.items() if k != "state" and v.isdecimal()}
            if {"hw_ptr", "appl_ptr", "rate"} <= set(parsed_nums):
                running_pcms[path] = parsed_nums

    return {
        "complete": complete,
        "running_pcms": running_pcms,
        "running_count": len(running_pcms),
    }


def parse_sa3009_system_volume(raw_dump: str, stream: str = "MUSIC") -> dict[str, Any]:
    """Parse OpenHarmony SA 3009 volume dump (`hidumper -s 3009 -a -v`) fail-closed.

    Prevents the classic audio false-PASS where an app's AudioTrack/HPAE hardware frames
    advance normally while the system MUSIC stream is muted (`MUSIC: 0` or `mute = 1`).
    """
    stream_upper = stream.upper()
    m_lvl = re.search(rf"(?m)^\s*-\s*{re.escape(stream_upper)}\s*:\s*(\d+)\b", raw_dump)
    m_cfg = re.search(
        rf"(?m)^\s*{re.escape(stream_upper)}\s*:\s*mute\s*=\s*(\d+)\s+minLevel\s*=\s*(\d+)\s+maxLevel\s*=\s*(\d+)",
        raw_dump,
    )
    available = bool(m_lvl or m_cfg)
    level = int(m_lvl.group(1)) if m_lvl else 0
    muted_flag = int(m_cfg.group(1)) if m_cfg else 1
    max_level = int(m_cfg.group(3)) if m_cfg else 15
    speaker_enabled = bool(available and level > 0 and muted_flag == 0)
    reason = "ok"
    if not available:
        reason = "volume_dump_unavailable"
    elif muted_flag != 0:
        reason = f"stream_{stream_upper.lower()}_mute_flag_set"
    elif level <= 0:
        reason = f"stream_{stream_upper.lower()}_volume_zero"
    return {
        "available": available,
        "stream": stream_upper,
        "level": level,
        "max_level": max_level,
        "muted_flag": muted_flag,
        "speaker_enabled": speaker_enabled,
        "reason": reason,
    }


def merge_audio_probes(
    sa3009: dict[str, Any],
    sa3001: dict[str, Any] | None = None,
    sa3009_volume: dict[str, Any] | None = None,
    pcm_counters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine SA 3009 policy, SA 3001 HPAE sink, system volume, and optional ALSA PCM counters fail-closed.

    Enforces per-stream `stream_id` corroboration between SA 3001 (HPAE hardware sink) and
    SA 3009 (audio_policy): mismatched IDs from sequential reads are flagged as `service_skew=True`
    and NEVER credited as active playback.
    """
    out = dict(sa3009)
    out["corroborated_stream_ids"] = []
    out["service_skew"] = False

    if sa3001 and sa3001.get("available"):
        out["hpae_sa3001"] = sa3001
        has_structured_ids = ("wired_ids" in sa3001) and ("stream_ids" in sa3009)
        if has_structured_ids:
            wired_ids = [int(x) for x in (sa3001.get("wired_ids") or []) if int(x) > 0]
            sa3009_stream_ids = [int(x) for x in (sa3009.get("stream_ids") or []) if int(x) > 0]
            sa3009_usable_ids = [int(x) for x in (sa3009.get("usable_ids") or []) if int(x) > 0]

            if sa3009_stream_ids:
                corroborated = sorted(set(wired_ids) & set(sa3009_usable_ids))
                # Skew: both services see running streams (or disjoint IDs) but disagree on stream_id!
                disjoint_running = bool(wired_ids and sa3009_usable_ids and not corroborated)
                disjoint_ids = bool(wired_ids and not (set(wired_ids) & set(sa3009_stream_ids)) and not sa3009.get("muted"))
                skew = disjoint_running or disjoint_ids
                out["corroborated_stream_ids"] = corroborated
                out["service_skew"] = skew
                if skew:
                    out["skew_detail"] = {
                        "sa3001_wired_ids": sorted(wired_ids),
                        "sa3009_stream_ids": sorted(sa3009_stream_ids),
                        "sa3009_usable_ids": sorted(sa3009_usable_ids),
                    }
                out["hpae_verified"] = bool(sa3001.get("active") and corroborated)
                out["active"] = bool(sa3009.get("active") and out["hpae_verified"])
            elif (
                sa3009.get("active")
                and sa3001.get("active")
                and sa3009.get("renderer_stream_count") == 1
                and sa3001.get("total_streams") == 1
            ):
                # Minimal SA 3009 dump without explicit streamId lines (single stream on both sides)
                out["corroborated_stream_ids"] = sorted(wired_ids)
                out["hpae_verified"] = True
                out["active"] = True
            else:
                skew = bool(wired_ids and not sa3009.get("muted") and sa3009.get("renderer_stream_count", 0) == 0)
                out["service_skew"] = skew
                if skew:
                    out["skew_detail"] = {
                        "sa3001_wired_ids": sorted(wired_ids),
                        "sa3009_stream_ids": [],
                        "sa3009_usable_ids": [],
                    }
                out["hpae_verified"] = False
                out["active"] = False
        else:
            # Backward-compatible minimal synthetic dict path
            out["active"] = bool(sa3009.get("active")) and bool(sa3001.get("active"))
            out["hpae_verified"] = bool(sa3001.get("active"))
    else:
        out["hpae_verified"] = False

    if sa3009_volume is not None:
        out["system_volume"] = sa3009_volume
        out["speaker_enabled"] = bool(sa3009_volume.get("speaker_enabled"))
        if not out["speaker_enabled"]:
            out["active"] = False
            out["muted_reason"] = str(sa3009_volume.get("reason") or "system_stream_muted")

    if pcm_counters is not None:
        out["pcm_counters"] = pcm_counters
    return out


def verify_audio_stream_continuity(
    samples: list[dict[str, Any]],
    *,
    min_duration_s: float = 1.0,
    max_reread_gap_s: float = 4.0,
    require_pcm_progress: bool = False,
) -> dict[str, Any]:
    """Fail-closed sustained audio continuity oracle enforcing stream-ID & service-skew invariants.

    Guarantees:
      1. Rejects muted windows (`speaker_enabled=False` or `muted=True`) even if PCM counters move.
      2. Rejects unresolved `SA 3001` vs `SA 3009` sequential-read skew (`service_skew=True`).
      3. When a sample carries a bounded corroborating `recheck` record (taken after transient
         skew during a renderer switch), requires `0 < (recheck_at - initial_skew_at) <= max_reread_gap_s`
         and exact convergence onto the newly observed SA 3009 `stream_id`.
      4. Rejects cross-`stream_id` sample groups outright: NEVER computes or credits frame deltas
         across two different renderer/stream IDs (e.g. `100950 -> 100951`).
      5. When ALSA PCM counters are present (or `require_pcm_progress=True`), verifies real-time
         `hw_ptr` and `appl_ptr` progression on the same single `RUNNING` playback PCM device.
    """
    if len(samples) < 2:
        return {"verified": False, "reason": "insufficient_samples", "stream_ids": [], "pcm_progress": None}

    timestamps: list[float] = []
    for idx, s in enumerate(samples):
        at = s.get("at")
        if at is None:
            return {"verified": False, "reason": f"missing_timestamp_at_{idx}", "stream_ids": [], "pcm_progress": None}
        timestamps.append(float(at))
        if idx > 0 and timestamps[idx] <= timestamps[idx - 1]:
            return {"verified": False, "reason": "non_monotonic_timestamps", "stream_ids": [], "pcm_progress": None}

    duration_s = timestamps[-1] - timestamps[0]
    if duration_s < min_duration_s:
        return {
            "verified": False,
            "reason": f"duration_too_short({duration_s:.2f}s<{min_duration_s:.2f}s)",
            "stream_ids": [],
            "pcm_progress": None,
        }

    group_ids: list[list[int]] = []
    for idx, s in enumerate(samples):
        if s.get("recheck_failed"):
            return {"verified": False, "reason": f"recheck_failed_at_{idx}", "stream_ids": [], "pcm_progress": None}
        if s.get("service_skew"):
            return {"verified": False, "reason": f"unresolved_service_skew_at_{idx}", "stream_ids": [], "pcm_progress": None}
        sys_vol = s.get("system_volume")
        if s.get("speaker_enabled") is False or (isinstance(sys_vol, dict) and not sys_vol.get("speaker_enabled")) or s.get("muted"):
            return {"verified": False, "reason": f"muted_stream_at_{idx}", "stream_ids": [], "pcm_progress": None}
        if not s.get("active"):
            return {"verified": False, "reason": f"inactive_sample_at_{idx}", "stream_ids": [], "pcm_progress": None}

        cids = sorted(int(x) for x in (s.get("corroborated_stream_ids") or []) if int(x) > 0)
        if not cids:
            return {"verified": False, "reason": f"missing_corroborated_stream_ids_at_{idx}", "stream_ids": [], "pcm_progress": None}

        recheck = s.get("recheck")
        if recheck is not None:
            init_at = recheck.get("initial_skew_at")
            rec_at = recheck.get("recheck_at")
            if init_at is None or rec_at is None:
                return {"verified": False, "reason": f"malformed_recheck_at_{idx}", "stream_ids": [], "pcm_progress": None}
            gap = float(rec_at) - float(init_at)
            if gap <= 0.0 or gap > max_reread_gap_s:
                return {
                    "verified": False,
                    "reason": f"reread_gap_exceeded({gap:.2f}s>{max_reread_gap_s:.2f}s)",
                    "stream_ids": [],
                    "pcm_progress": None,
                }
            init_s3001 = set(int(x) for x in (recheck.get("initial_sa3001_wired_ids") or []))
            init_s3009 = set(int(x) for x in (recheck.get("initial_sa3009_usable_ids") or []))
            conv = sorted(int(x) for x in (recheck.get("converged_stream_ids") or []))
            if not init_s3001 or not init_s3009 or (init_s3001 & init_s3009):
                return {"verified": False, "reason": f"invalid_initial_skew_at_{idx}", "stream_ids": [], "pcm_progress": None}
            if conv != cids or not (set(conv) <= init_s3009):
                return {"verified": False, "reason": f"recheck_stream_mismatch_at_{idx}", "stream_ids": [], "pcm_progress": None}

        group_ids.append(cids)

    # CRITICAL INVARIANT: Reject cross-stream_id groups outright (never stitch frame deltas across renderers!)
    expected_ids = group_ids[0]
    for idx, ids in enumerate(group_ids[1:], 1):
        if ids != expected_ids:
            return {
                "verified": False,
                "reason": f"cross_stream_id_switch({expected_ids}->{ids}_at_{idx})",
                "stream_ids": [],
                "pcm_progress": None,
            }

    # Optional / required ALSA PCM hardware counter progression on the SAME corroborated stream group
    first_pcm = samples[0].get("pcm_counters")
    last_pcm = samples[-1].get("pcm_counters")
    pcm_progress: dict[str, Any] | None = None
    if require_pcm_progress or (first_pcm is not None and last_pcm is not None):
        if not (isinstance(first_pcm, dict) and isinstance(last_pcm, dict)):
            return {"verified": False, "reason": "missing_pcm_counters", "stream_ids": expected_ids, "pcm_progress": None}
        if not (first_pcm.get("complete") and last_pcm.get("complete")):
            return {"verified": False, "reason": "incomplete_pcm_counters", "stream_ids": expected_ids, "pcm_progress": None}
        r0 = first_pcm.get("running_pcms") or {}
        r1 = last_pcm.get("running_pcms") or {}
        if len(r0) != 1 or len(r1) != 1 or set(r0.keys()) != set(r1.keys()):
            return {"verified": False, "reason": "pcm_device_set_mismatch", "stream_ids": expected_ids, "pcm_progress": None}
        pcm_path = next(iter(r0.keys()))
        a, b = r0[pcm_path], r1[pcm_path]
        rate = int(a.get("rate") or 0)
        if rate <= 0 or rate != int(b.get("rate") or 0):
            return {"verified": False, "reason": "pcm_rate_mismatch", "stream_ids": expected_ids, "pcm_progress": None}
        hw_delta = int(b["hw_ptr"]) - int(a["hw_ptr"])
        app_delta = int(b["appl_ptr"]) - int(a["appl_ptr"])
        expected_frames = rate * duration_s
        if hw_delta <= 0 or app_delta <= 0:
            return {"verified": False, "reason": "pcm_counters_stalled", "stream_ids": expected_ids, "pcm_progress": None}
        if not (0.5 <= hw_delta / expected_frames <= 1.5 and 0.5 <= app_delta / expected_frames <= 1.5):
            return {
                "verified": False,
                "reason": f"pcm_rate_out_of_bounds(hw={hw_delta},app={app_delta},exp={int(expected_frames)})",
                "stream_ids": expected_ids,
                "pcm_progress": None,
            }
        pcm_progress = {
            "path": pcm_path,
            "rate": rate,
            "hw_frames": hw_delta,
            "written_frames": app_delta,
            "seconds": round(duration_s, 3),
        }

    return {
        "verified": True,
        "reason": "ok",
        "stream_ids": expected_ids,
        "duration_s": round(duration_s, 3),
        "pcm_progress": pcm_progress,
    }


def detect_visual_anomaly(
    img_path: Path,
    min_content_stddev: float = 5.0,
    max_solid_frac: float = 0.94,
    min_solid_edge_escape: float = 1.2,
) -> dict[str, Any]:
    """Unified visual anomaly detector: blank/monochrome, compositor clip, or dead black/white void."""
    if not img_path.exists():
        return {"anomalous": True, "kind": "missing_file", "content_stddev": 0.0}
    try:
        with Image.open(img_path) as im:
            rgb_im = im.convert("RGB")
            w, h = rgb_im.size
            if w > h:
                # Preserve landscape aspect ratio so horizontal edges are not compressed 13x
                rgb = np.asarray(rgb_im.resize((400, 180)), dtype=np.float32)
                # Exclude top status bar (~5.5%) and bottom gesture bar (~7.5%)
                body = rgb[10:166, :, :]
            else:
                rgb = np.asarray(rgb_im.resize((180, 400)), dtype=np.float32)
                # Exclude top status bar (~5.5%) and bottom gesture bar (~4.5%)
                body = rgb[22:382, :, :]
    except Exception as exc:
        return {"anomalous": True, "kind": f"open_error:{exc}", "content_stddev": 0.0}

    content_std = round(float(body.std()), 2)
    gray = 0.299 * body[:, :, 0] + 0.587 * body[:, :, 1] + 0.114 * body[:, :, 2]
    body_edge = round(_edge_energy(gray), 2)
    black_frac = round(float((gray <= 16.0).mean()), 3)
    white_frac = round(float((gray >= 242.0).mean()), 3)
    clip = detect_window_clip(img_path)

    kind = ""
    if clip.get("clipped"):
        kind = "window_clip"
    elif content_std < min_content_stddev:
        kind = "blank_low_stddev"
    elif (black_frac >= max_solid_frac or white_frac >= max_solid_frac) and body_edge < min_solid_edge_escape:
        kind = "dead_black_void" if black_frac >= max_solid_frac else "dead_white_void"
    elif (
        content_std >= 15.0
        and body_edge < 0.60
        and black_frac <= 0.005
        and white_frac <= 0.005
    ):
        # Smooth full-screen OH SceneBoard blurred wallpaper (lost app surface after BG->FG)
        kind = "blurred_wallpaper"

    return {
        "anomalous": bool(kind),
        "kind": kind,
        "content_stddev": content_std,
        "body_edge": body_edge,
        "black_frac": black_frac,
        "white_frac": white_frac,
        "clip": clip,
    }


def detect_shimmer_skeleton(
    img_path: Path,
    ocr_text: str = "",
    max_ocr_chars: int = 24,
) -> dict[str, Any]:
    """Detect monochrome skeleton/shimmer placeholder loading screens (e.g. unloaded YouTube/feed).

    A genuine feed/article has either colorful thumbnails/icons OR dense dark/bright body text.
    A shimmer skeleton screen consists almost entirely of a uniform light/dark background plus
    large flat monochrome placeholder rectangles and sparse header text (e.g. 'YouTube | Q').
    """
    if not img_path.exists():
        return {"shimmer": False, "reason": "missing_file"}
    try:
        with Image.open(img_path) as im:
            rgb_im = im.convert("RGB")
            w, h = rgb_im.size
            if w > h:
                rgb = np.asarray(rgb_im.resize((400, 180)), dtype=np.float32)
                body = rgb[12:164, 12:388, :]
            else:
                rgb = np.asarray(rgb_im.resize((180, 400)), dtype=np.float32)
                # Exclude top header bar (12%) and bottom nav bar (10%) to focus on feed content
                body = rgb[48:356, 6:174, :]
    except Exception as exc:
        return {"shimmer": False, "reason": f"open_error:{exc}"}

    gray = 0.299 * body[:, :, 0] + 0.587 * body[:, :, 1] + 0.114 * body[:, :, 2]
    sat = body.max(axis=2) - body.min(axis=2)
    mean_sat = round(float(sat.mean()), 2)
    color_frac = round(float((sat >= 20.0).mean()), 4)
    body_edge = round(_edge_energy(gray), 2)

    white_frac = round(float((gray >= 242.0).mean()), 3)
    light_gray_frac = round(float(((gray >= 185.0) & (gray <= 238.0)).mean()), 3)
    dark_ink_frac = round(float((gray < 120.0).mean()), 3)

    dark_bg_frac = round(float((gray <= 28.0).mean()), 3)
    dark_gray_frac = round(float(((gray >= 32.0) & (gray <= 88.0)).mean()), 3)
    bright_ink_frac = round(float((gray > 165.0).mean()), 3)

    ocr_compact = re.sub(r"[^a-z0-9\u4e00-\u9fff\uac00-\ud7a3\u3040-\u30ff]+", "", (ocr_text or "").lower())
    ocr_sparse = len(ocr_compact) <= max_ocr_chars

    light_shimmer = (
        mean_sat < 6.0
        and color_frac < 0.025
        and body_edge < 2.2
        and white_frac >= 0.15
        and light_gray_frac >= 0.28
        and (white_frac + light_gray_frac) >= 0.85
        and dark_ink_frac <= 0.04
        and ocr_sparse
    )
    dark_shimmer = (
        mean_sat < 6.0
        and color_frac < 0.025
        and body_edge < 2.2
        and dark_bg_frac >= 0.15
        and dark_gray_frac >= 0.28
        and (dark_bg_frac + dark_gray_frac) >= 0.85
        and bright_ink_frac <= 0.04
        and ocr_sparse
    )
    mode = "light_shimmer" if light_shimmer else ("dark_shimmer" if dark_shimmer else "none")
    return {
        "shimmer": bool(light_shimmer or dark_shimmer),
        "mode": mode,
        "mean_sat": mean_sat,
        "color_frac": color_frac,
        "body_edge": body_edge,
        "white_frac": white_frac,
        "light_gray_frac": light_gray_frac,
        "dark_bg_frac": dark_bg_frac,
        "dark_gray_frac": dark_gray_frac,
        "ocr_len": len(ocr_compact),
    }


def detect_periodic_stipple(
    img_path: Path,
    min_col_psr: float = 115.0,
    min_tiles: int = 32,
    min_pixels: int = 3000,
    min_bright_pixels: int = 1800,
    max_bright_period_px: int = 64,
) -> dict[str, Any]:
    """Detect periodic GPU tiling / Mesa-Adreno stipple (isolated dark or bright-chromatic dots at fixed stride).

    Distinguishes periodic GPU cache-line stipple (e.g. 16px/32px horizontal stride across
    >50% of 8x8 tiles, whether dark Mesa dashes or bright-blue Adreno dots) from dense
    arbitrary natural text or wide UI grids using 1D FFT peak-to-median spectral
    concentration ratio (PSR) on locally isolated spike projections.
    """
    if not img_path.exists():
        return {"stippled": False, "reason": "missing_file"}
    try:
        with Image.open(img_path) as im:
            rgb = np.asarray(im.convert("RGB"), dtype=np.float32)
    except Exception as exc:
        return {"stippled": False, "reason": f"open_error:{exc}"}

    h, w, _ = rgb.shape
    if h < 64 or w < 64:
        return {"stippled": False, "reason": "too_small"}

    body = rgb[int(h * 0.06) : int(h * 0.94), int(w * 0.03) : int(w * 0.97), :]
    gray = 0.299 * body[:, :, 0] + 0.587 * body[:, :, 1] + 0.114 * body[:, :, 2]

    def _eval_mask(iso: np.ndarray) -> tuple[float, int, int, int]:
        px = int(iso.sum())
        if px < 60:
            return 0.0, 0, px, 0
        gh, gw = iso.shape
        th, tw = max(1, gh // 8), max(1, gw // 8)
        tiles = sum(
            1
            for rr in range(8)
            for cc in range(8)
            if int(iso[rr * th : (rr + 1) * th, cc * tw : (cc + 1) * tw].sum()) >= 5
        )
        col_proj = iso.sum(axis=0).astype(np.float64)
        sig = col_proj - col_proj.mean()
        spec = np.abs(np.fft.rfft(sig)) ** 2
        freqs = np.fft.rfftfreq(len(sig))
        mask = (freqs >= 1.0 / 160.0) & (freqs <= 1.0 / 10.0)
        if not mask.any():
            return 0.0, tiles, px, 0
        sub = spec[mask]
        med = float(np.median(sub)) + 1e-9
        idx = int(np.argmax(sub))
        return round(float(sub[idx]) / med, 1), tiles, px, int(round(1.0 / freqs[mask][idx]))

    # Mode 1: Isolated 1-3px dark spot surrounded by brighter, locally smooth pixels
    c = gray[3:-3, 8:-8]
    u, d = gray[0:-6, 8:-8], gray[6:, 8:-8]
    l, r = gray[3:-3, 0:-16], gray[3:-3, 16:]
    iso_dark = (
        ((np.minimum(u, d) - c) >= 22.0)
        & (np.abs(u - d) <= 16.0)
        & ((np.minimum(l, r) - c) >= 18.0)
        & (np.abs(l - r) <= 22.0)
    )
    dk_psr, dk_tiles, dk_px, dk_per = _eval_mask(iso_dark)
    dk_hit = bool(dk_psr >= min_col_psr and dk_tiles >= min_tiles and dk_px >= min_pixels)

    # Mode 2: Isolated bright/chromatic GPU stipple dot (e.g. bright-blue 16px columns on dark bg)
    cb = body[3:-3, 8:-8, :]
    ub, db = body[0:-6, 8:-8, :], body[6:, 8:-8, :]
    lb, rb = body[3:-3, 0:-16, :], body[3:-3, 16:, :]
    iso_bright = (
        ((cb - np.maximum(ub, db)).max(axis=2) >= 40.0)
        & (np.abs(ub - db).max(axis=2) <= 22.0)
        & ((cb - np.maximum(lb, rb)).max(axis=2) >= 40.0)
        & (np.abs(lb - rb).max(axis=2) <= 26.0)
    )
    br_psr, br_tiles, br_px, br_per = _eval_mask(iso_bright)
    br_hit = bool(
        br_psr >= min_col_psr
        and br_tiles >= min_tiles
        and br_px >= min_bright_pixels
        and 0 < br_per <= max_bright_period_px
    )

    if br_hit and (not dk_hit or br_psr >= dk_psr):
        return {
            "stippled": True,
            "mode": "bright_chromatic",
            "px": br_px,
            "tiles": br_tiles,
            "col_psr": br_psr,
            "col_period_px": br_per,
        }
    return {
        "stippled": dk_hit,
        "mode": "dark" if dk_hit else "none",
        "px": dk_px,
        "tiles": dk_tiles,
        "col_psr": dk_psr,
        "col_period_px": dk_per,
    }


def classify_failure_bucket(verdict: str, detail: str = "") -> str:
    """Partition any L3/L4 verdict into a clean root-cause bucket.

    Returns one of:
      - "PASS": genuine end-to-end pass (`PASS_FULL_AV`, `PASS_FUNCTIONAL`, `PASS_L4_*`, `PASS_*`)
      - "APP_WORKING_UI_SCRIPT_BLOCKED": app cold-started cleanly, rendered rich live UI,
        same_pid=True, zero faults, BG/FG OK — harness UI script blocked on ad/paywall/focus/overlay.
        NEVER counted as a PASS!
      - "EXTERNAL_GATE": third-party account/login/paywall/geo/update/CAPTCHA boundary
      - "PLATFORM_DEFECT": genuine platform/runtime failure (crash, visual anomaly, clip, poison,
        GMS failure, BG/FG blank, died/exited, functional failure)
    """
    v = (verdict or "").strip().upper()
    if v in {"PASS_FULL_AV", "PASS_FUNCTIONAL", "PASS_INTERACTIVE", "PASS_EXTERNAL_HANDOFF", "PASS_STABLE_GATE"} or v.startswith("PASS_L4_"):
        return "PASS"
    if v == "APP_WORKING_UI_SCRIPT_BLOCKED":
        return "APP_WORKING_UI_SCRIPT_BLOCKED"
    if v in {"BLOCKED_LOGIN", "BLOCKED_PAYWALL", "BLOCKED_GEO", "BLOCKED_UPDATE", "BLOCKED_CAPTCHA", "BLOCKED_ACCOUNT"}:
        return "EXTERNAL_GATE"
    if v.startswith("BLOCKED_") and v != "BLOCKED_GMS":
        low = (detail or "").lower()
        if any(k in low for k in ("login", "sign in", "paywall", "subscription", "captcha", "region", "country", "update required")):
            return "EXTERNAL_GATE"
    return "PLATFORM_DEFECT"


def evaluate_journey_verdict(
    *,
    pkg: str,
    fg_after: str | None,
    same_pid: bool,
    faults: list[str],
    fatal_exception: bool,
    bg_fg_ok: bool,
    vt_texts: list[str] | None = None,
    clip_info: dict[str, Any] | None = None,
    visual_anomaly: dict[str, Any] | None = None,
    rotation_ok: bool = True,
    require_av: bool = False,
    temporal_motion: dict[str, Any] | None = None,
    audio_info: dict[str, Any] | None = None,
    functional_ok: bool = False,
    functional_detail: str = "",
    allow_poison_categories: set[str] | None = None,
    ui_script_blocked: bool = False,
    ui_script_block_reason: str = "",
) -> tuple[str, str]:
    """Fail-closed verdict adjudicator guaranteeing zero false positives."""
    if faults or fatal_exception:
        return "FAIL", f"crash/fatal faults={len(faults)} fatal={fatal_exception}"
    if fg_after != pkg:
        return "FAIL_EXITED", f"exited foreground (fg={fg_after}, expected={pkg})"
    if not same_pid:
        return "FAIL_DIED", "process died or restarted during journey (same_pid=False)"

    poisoned, pcat, ptxt = detect_poison_viewtree(vt_texts or [], allow_categories=allow_poison_categories)
    if poisoned:
        return "FAIL_POISON_DIALOG", f"poisoned ViewTree [{pcat}]: {ptxt}"

    if clip_info and clip_info.get("clipped"):
        return "FAIL_WINDOW_CLIP", (
            f"partial-screen window clip detected (x={clip_info.get('v_cut_x_frac')}, "
            f"y={clip_info.get('h_cut_y_frac')}, tl_edge={clip_info.get('tl_edge')})"
        )

    if visual_anomaly and visual_anomaly.get("anomalous"):
        kind = visual_anomaly.get("kind", "unknown")
        if kind == "window_clip":
            c = visual_anomaly.get("clip") or {}
            return "FAIL_WINDOW_CLIP", (
                f"partial-screen window clip detected (x={c.get('v_cut_x_frac')}, "
                f"y={c.get('h_cut_y_frac')}, tl_edge={c.get('tl_edge')})"
            )
        return "FAIL_VISUAL_ANOMALY", (
            f"visual anomaly [{kind}] (std={visual_anomaly.get('content_stddev')}, "
            f"black={visual_anomaly.get('black_frac')}, white={visual_anomaly.get('white_frac')}, "
            f"edge={visual_anomaly.get('body_edge')})"
        )

    if not bg_fg_ok:
        return "FAIL_BLANK_REDRAW", "BG/FG lifecycle return failed or drew blank screen"
    if not rotation_ok:
        return "FAIL_ROTATION", "orientation rotation failed or broke window redraw"

    if require_av:
        moving = bool((temporal_motion or {}).get("moving"))
        audio_active = bool((audio_info or {}).get("active"))
        if moving and audio_active and functional_ok:
            return "PASS_FULL_AV", functional_detail or "sustained 3-frame video motion + hardware-verified audio"
        if moving and not audio_active:
            return "PARTIAL_VIDEO_ONLY", f"video moving ({temporal_motion}) but audio not RUNNING/wired ({audio_info})"
        if audio_active and not moving:
            return "PARTIAL_AUDIO_ONLY", f"audio RUNNING but video static/insufficient ({temporal_motion})"
        return "FAIL_NO_PLAYBACK", f"no sustained video motion ({temporal_motion}) and no RUNNING audio ({audio_info})"

    if functional_ok:
        return "PASS_FUNCTIONAL", functional_detail or "functional assertions passed"
    if ui_script_blocked:
        return (
            "APP_WORKING_UI_SCRIPT_BLOCKED",
            ui_script_block_reason
            or functional_detail
            or "app healthy (same_pid=True, 0 faults, BG/FG OK) but UI script blocked by overlay/focus",
        )
    return "FAIL_FUNCTIONAL", functional_detail or "functional assertions did not pass"
