#!/usr/bin/env python3
"""l4_functional_journeys.py -- High-confidence L4 full-feature functional journeys on Westlake v2.

Unlike shallow launch/1-tap smoke checks, each journey executes real multi-step user
workflows using ADR-0012 ViewTree (`aa dump -c -i`), OH `uitest uiInput` text/key/touch
injection, live `hidumper -s 3009 -a -s` audio-stream inspection, and zero-touch video
frame-motion delta oracles:

  1. vlc_media_playback_e2e  -- Local H.264+AAC MP4 playback: real frame motion + active sa3009 audio stream
  2. wikipedia_search_read_e2e -- Onboarding skip + IME search ("Hong Kong") + open article + scroll
  3. firefox_web_e2e         -- URL bar IME input + live HTTPS page load + Gecko render + in-page scroll
  4. hkbus_transit_e2e       -- HK real-time bus ETA list + scroll + route detail navigation + stop scroll
  5. google_maps_gl_e2e      -- GL map render + pan/zoom + tab navigation + honest GMS error audit
  6. youtube_e2e             -- Truthful BLOCKED_GMS gate (when gms_d2=false) OR full Search + Video/Audio playback (when gms_d2=true)

Usage:
    python3 device/l4_functional_journeys.py --hdc hdc.exe --serial <device-serial> \
        --label op8t --out ./out/l4-functional
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageStat

# Reuse hardened device primitives & blocker classifiers from hk1000_journey.py
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hk1000_journey as hk  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402
import ui_state_driver  # noqa: E402

KEYCODE_ENTER = 2054

# Standard OH MMI KeyEvent::KEYCODE_* values for hardware keyboard bridge verification (oh_input_bridge.cpp)
OH_HW_KEYCODES: dict[str, int] = {
    "0": 2000, "1": 2001, "2": 2002, "3": 2003, "4": 2004,
    "5": 2005, "6": 2006, "7": 2007, "8": 2008, "9": 2009,
    "a": 2017, "b": 2018, "c": 2019, "d": 2020, "e": 2021, "f": 2022, "g": 2023,
    "h": 2024, "i": 2025, "j": 2026, "k": 2027, "l": 2028, "m": 2029, "n": 2030,
    "o": 2031, "p": 2032, "q": 2033, "r": 2034, "s": 2035, "t": 2036, "u": 2037,
    "v": 2038, "w": 2039, "x": 2040, "y": 2041, "z": 2042,
    ",": 2043, ".": 2044, " ": 2050, "\n": 2054, "-": 2057, "/": 2064,
}


OH_IME_QWERTY: dict[str, tuple[float, float]] = {
    # Exact key centers on OH 7.0 com.ohos.chineseinput English QWERTY layout (verified on 1080x2400)
    "q": (0.055, 0.735), "w": (0.155, 0.735), "e": (0.255, 0.735), "r": (0.355, 0.735), "t": (0.455, 0.735),
    "y": (0.545, 0.735), "u": (0.645, 0.735), "i": (0.745, 0.735), "o": (0.845, 0.735), "p": (0.945, 0.735),
    "a": (0.105, 0.805), "s": (0.205, 0.805), "d": (0.305, 0.805), "f": (0.405, 0.805), "g": (0.500, 0.805),
    "h": (0.600, 0.805), "j": (0.700, 0.805), "k": (0.795, 0.805), "l": (0.895, 0.805),
    "z": (0.205, 0.870), "x": (0.305, 0.870), "c": (0.405, 0.870), "v": (0.500, 0.870), "b": (0.600, 0.870),
    "n": (0.700, 0.870), "m": (0.795, 0.870),
    " ": (0.500, 0.935), ".": (0.680, 0.935), "\n": (0.880, 0.935),
}


def image_mean_luma(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        with Image.open(path) as im:
            g = im.convert("L").resize((90, 200))
            return round(float(ImageStat.Stat(g).mean[0]), 1)
    except Exception:
        return None


class FunctionalDevice(hk.OhDevice):
    def send(self, local: Path, remote: str, timeout: int = 45) -> bool:
        try:
            r = subprocess.run(
                self.base + ["file", "send", local.name, remote],
                cwd=str(local.parent),
                capture_output=True,
                text=True,
                timeout=timeout,
                errors="replace",
            )
            return r.returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def input_text(self, text: str, xy: tuple[int, int] | None = None, press_enter: bool = True) -> None:
        """Type ASCII text via the live OHOS soft keyboard (ImeTextListenerBridge -> Android InputConnection)."""
        if xy:
            self.tap(xy[0], xy[1])
            time.sleep(1.2)
        cmds = []
        seq = text.lower() + ("\n" if press_enter else "")
        for ch in seq:
            pos = OH_IME_QWERTY.get(ch)
            if not pos:
                continue
            kx, ky = int(self.width * pos[0]), int(self.height * pos[1])
            cmds.append(f"uinput -T -c {kx} {ky}")
        if cmds:
            # Brief inter-key settle (0.12s) so OHOS IME reliably commits every character
            self.shell("; sleep 0.12; ".join(cmds) + " >/dev/null 2>&1", timeout=35)

    def press_enter(self) -> None:
        kx, ky = int(self.width * 0.880), int(self.height * 0.935)
        self.tap(kx, ky)

    def input_hw_keys(self, text: str, press_enter: bool = True) -> None:
        """Type ASCII text via OH hardware keyboard events (uinput -K -> oh_input_bridge.cpp)."""
        cmds = []
        seq = text.lower() + ("\n" if press_enter else "")
        for ch in seq:
            kc = OH_HW_KEYCODES.get(ch)
            if kc is not None:
                cmds.append(f"uinput -K -d {kc} -u {kc}")
        if cmds:
            self.shell("; ".join(cmds) + " >/dev/null 2>&1", timeout=25)

    def dismiss_common_modals(self, views: list[dict[str, Any]], max_taps: int = 3) -> list[str]:
        """Dismiss common onboarding/consent/promo buttons using ViewTree exact bounds."""
        dismissed: list[str] = []
        rx = (
            r"^(skip|not now|no thanks|later|maybe later|dismiss|got it|continue|accept|agree|"
            r"allow|close|ok|start|get started|i agree|accept all|continue as guest|browse as guest|"
            r"跳過|跳过|暫不|暂不|稍後|稍后|知道了|同意|接受|繼續|继续|關閉|关闭|確定|确定)$"
        )
        for _ in range(max_taps):
            btn = self.find_vt(views, text_rx=rx, min_y=60)
            if not btn:
                break
            self.tap(*center_of(btn))
            dismissed.append(btn.get("text", "")[:24])
            time.sleep(1.5)
            self.allow_oh_permission_dialogs(max_dialogs=2)
            _, fg_id = self.foreground_info()
            views = self.dump_view_tree(fg_id)
        return dismissed

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 350) -> None:
        self.shell(f"uinput -T -m {x1} {y1} {x2} {y2} {ms} >/dev/null 2>&1", timeout=10)

    def dump_root_count(self, ability_id: int | None) -> int:
        if not ability_id:
            return 0
        out = self.shell(f"aa dump -c -i {ability_id}", timeout=12)
        return len(re.findall(r"VT ==== root\[\d+\] ====", out))

    @staticmethod
    def find_oh_permission_allow_button(layout: dict[str, Any]) -> tuple[int, int] | None:
        """Return (cx, cy) of the positive 'Allow' button inside an OHOS permissionDialog layout."""
        allow_rx = re.compile(
            r"^(allow while using the app|only while using the app|always allow|allow|"
            r"allow all the time|while using the app|仅使用期间允许|僅使用期間允許|"
            r"始终允许|始終允許|允许|允許)$",
            re.I,
        )
        bounds_rx = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
        candidates: list[tuple[int, tuple[int, int]]] = []

        def walk(node: dict[str, Any]) -> None:
            attrs = node.get("attributes") or {}
            txt = (attrs.get("text") or "").strip()
            if txt and allow_rx.match(txt):
                m = bounds_rx.search(attrs.get("bounds") or "")
                if m:
                    x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
                    if x2 > x1 and y2 > y1:
                        # Prefer "while using" / "always" over generic "allow" if both appear
                        prio = 0 if "while using" in txt.lower() or "使用期间" in txt or "使用期間" in txt else 1
                        if attrs.get("type") == "Button" or attrs.get("clickable") == "true":
                            prio -= 2
                        candidates.append((prio, ((x1 + x2) // 2, (y1 + y2) // 2)))
            for child in node.get("children") or []:
                if isinstance(child, dict):
                    walk(child)

        walk(layout)
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    def allow_oh_permission_dialogs(self, max_dialogs: int = 4) -> int:
        """Click 'Allow' on native OHOS com.ohos.permissionmanager system dialogs if present."""
        clicked = 0
        for _ in range(max_dialogs):
            wm = self.shell("hidumper -s WindowManagerService -a -a 2>/dev/null", timeout=10)
            aa = self.shell("aa dump -a 2>/dev/null", timeout=10)
            wm_l = wm.lower()
            has_perm = (
                "permissionmanager" in wm_l
                or "permissiondialog" in wm_l
                or "grant" in wm_l
                or "com.ohos.permissionmanager" in aa
            )
            if not has_perm:
                break
            tap_xy: tuple[int, int] | None = None
            remote = "/data/local/tmp/wl_oh_perm_layout.json"
            self.shell(f"rm -f {remote}; uitest dumpLayout -p {remote} >/dev/null 2>&1", timeout=10)
            try:
                with tempfile.TemporaryDirectory() as td:
                    local = Path(td) / "perm_layout.json"
                    r = subprocess.run(
                        self.base + ["file", "recv", remote, local.name],
                        cwd=td,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=12,
                        errors="replace",
                    )
                    if r.returncode == 0 and local.exists() and local.stat().st_size > 2:
                        layout = json.loads(local.read_text(encoding="utf-8", errors="replace"))
                        tap_xy = self.find_oh_permission_allow_button(layout)
            except Exception:
                tap_xy = None
            finally:
                self.shell(f"rm -f {remote}", timeout=6)
            if tap_xy is not None:
                self.tap(tap_xy[0], tap_xy[1])
            else:
                # Fallback for 2-button horizontal OHOS permission card (~72% W, 58% H)
                self.tap(int(self.width * 0.72), int(self.height * 0.58))
            clicked += 1
            time.sleep(1.6)
        return clicked

    def audio_streams_snapshot(
        self,
        expected_pkg: str | None = None,
        expected_pid: int | None = None,
    ) -> dict[str, Any]:
        out_3009 = self.shell("hidumper -s 3009 -a -s", timeout=12)
        sa3009 = oracles.parse_sa3009_audio(out_3009)
        out_3001 = self.shell("hidumper -s 3001 -a -p", timeout=12)
        sa3001 = oracles.parse_sa3001_hpae_audio(
            out_3001, expected_pkg=expected_pkg, expected_pid=expected_pid
        )
        parsed = oracles.merge_audio_probes(sa3009, sa3001)
        parsed["running_matches"] = parsed["running_streams"]
        parsed["raw_excerpt"] = "\n".join(out_3009.splitlines()[:35])
        parsed["hpae_excerpt"] = "\n".join(out_3001.splitlines()[:45])
        return parsed

    def find_vt(
        self,
        views: list[dict[str, Any]],
        text_rx: str | None = None,
        id_rx: str | None = None,
        cls_rx: str | None = None,
        clickable_only: bool = False,
        min_y: int = 60,
        max_y: int | None = None,
    ) -> dict[str, Any] | None:
        max_y = max_y or (self.height - 40)
        t_pat = re.compile(text_rx, re.I) if text_rx else None
        i_pat = re.compile(id_rx, re.I) if id_rx else None
        c_pat = re.compile(cls_rx, re.I) if cls_rx else None
        for v in views:
            if clickable_only and not v.get("clickable"):
                continue
            cx = v["x"] + v["w"] // 2
            cy = v["y"] + v["h"] // 2
            if not (10 <= cx <= self.width - 10 and min_y <= cy <= max_y):
                continue
            if t_pat and not t_pat.search(v.get("text", "")):
                continue
            if i_pat and not i_pat.search(v.get("id", "")):
                continue
            if c_pat and not c_pat.search(v.get("cls", "")):
                continue
            return v
        return None

    def find_vt_or_ocr(
        self,
        views: list[dict[str, Any]],
        shot_path: Path | None,
        text_rx: str,
        *,
        min_y: int = 60,
        max_y: int | None = None,
        prefer: str = "bottom",
        deny_rx: str | None = None,
    ) -> tuple[int, int, str] | None:
        """Locate a UI button via Android ViewTree first, then RapidOCR bounding-box fallback."""
        max_y_eff = max_y or (self.height - 30)
        btn = self.find_vt(views, text_rx=text_rx, min_y=min_y, max_y=max_y_eff)
        if btn:
            cx, cy = center_of(btn)
            return cx, cy, f"vt:{(btn.get('text') or '')[:28]}"
        if shot_path and shot_path.exists():
            box = l4_ocr.find_ocr_box(
                shot_path,
                text_rx,
                deny_pattern=deny_rx,
                min_x=16,
                max_x=self.width - 16,
                min_y=min_y,
                max_y=max_y_eff,
                prefer=prefer,
            )
            if box:
                return int(box["cx"]), int(box["cy"]), f"ocr:{box['text'][:28]}"
        return None

    def wait_gms_d2_ready(self, timeout_s: float = 14.0) -> dict[str, Any]:
        """Ensure com.google.android.gms is running AND its D2 IPC socket is accepting connections."""
        if not self.pid_of("com.google.android.gms"):
            self.shell(
                "aa start -b com.google.android.gms -a com.google.android.gms.app.settings.licenses.LicensesActivity >/dev/null 2>&1",
                timeout=12,
            )
        t0 = time.monotonic()
        gms_pid: int | None = None
        d2_sock = False
        while time.monotonic() - t0 < timeout_s:
            gms_pid = self.pid_of("com.google.android.gms")
            if gms_pid:
                socks = self.shell("grep -m 1 '@nhp.d2.v2.' /proc/net/unix 2>/dev/null || true", timeout=8)
                d2_sock = "@nhp.d2.v2." in socks
                if d2_sock:
                    break
            time.sleep(1.2)
        return {"gms_pid": gms_pid, "d2_socket_ready": d2_sock, "waited_s": round(time.monotonic() - t0, 1)}


def center_of(v: dict[str, Any]) -> tuple[int, int]:
    return v["x"] + v["w"] // 2, v["y"] + v["h"] // 2


def region_rms_diff(a: Path, b: Path, box_frac: tuple[float, float, float, float] = (0.05, 0.12, 0.95, 0.88)) -> float | None:
    """Compute RMS pixel delta inside a screen region (excluding status/nav bars)."""
    if not a.exists() or not b.exists():
        return None
    try:
        with Image.open(a) as ia, Image.open(b) as ib:
            w, h = ia.size
            crop = (int(w * box_frac[0]), int(h * box_frac[1]), int(w * box_frac[2]), int(h * box_frac[3]))
            ca = ia.convert("RGB").crop(crop).resize((160, 240))
            cb = ib.convert("RGB").crop(crop).resize((160, 240))
            diff = ImageChops.difference(ca, cb)
            rms = math.sqrt(sum(v * v for v in ImageStat.Stat(diff).rms) / 3.0)
            return round(rms, 2)
    except Exception:
        return None


def find_visual_button(
    shot: Path,
    color: str = "blue",
    box_frac: tuple[float, float, float, float] = (0.05, 0.15, 0.95, 0.95),
    min_pixels: int = 80,
) -> tuple[int, int] | None:
    """Locate a solid colored CTA button on non-ViewTree (Flutter/Unity/Canvas) surfaces.

    Downsamples the search ROI to a fast RGB grid and returns the (x, y) pixel
    centroid in native screen coordinates for the matching button pixels.
    """
    if not shot.exists():
        return None
    try:
        import numpy as np
        with Image.open(shot) as im:
            w, h = im.size
            x0, y0 = int(w * box_frac[0]), int(h * box_frac[1])
            x1, y1 = int(w * box_frac[2]), int(h * box_frac[3])
            roi = im.convert("RGB").crop((x0, y0, x1, y1))
            sw, sh = 216, max(48, int(216 * (y1 - y0) / max(1, (x1 - x0))))
            arr = np.asarray(roi.resize((sw, sh)), dtype=np.int16)
            r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
            if color == "blue":
                mask = (b > 165) & ((b - r) > 55) & (g > 55) & (g < 220)
            elif color == "green":
                mask = (g > 135) & ((g - r) > 30) & ((g - b) > 30)
            elif color == "orange":
                mask = (r > 190) & (g > 80) & (g < 185) & ((r - b) > 80)
            else:
                return None
            ys, xs = np.nonzero(mask)
            if len(xs) < min_pixels:
                return None
            # Pick median coordinates to resist stray icon pixels outside the main button pill
            mx = float(np.median(xs)) / sw
            my = float(np.median(ys)) / sh
            return int(x0 + mx * (x1 - x0)), int(y0 + my * (y1 - y0))
    except Exception:
        return None


def ensure_test_mp4(work_dir: Path) -> Path:
    mp4 = work_dir / "wl_l4_test.mp4"
    if mp4.exists() and mp4.stat().st_size > 10_000:
        return mp4
    work_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=25",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=25",
        "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.1",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "128k",
        str(mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    return mp4


def launch_clean(dev: FunctionalDevice, pkg: str, ability: str, marker: str, extra_args: str = "") -> tuple[int | None, int | None, bool, float]:
    dev.shell(
        f"aa force-stop {pkg} >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; "
        f"power-shell timeout -o 1800000 >/dev/null 2>&1; touch {marker}",
        timeout=12,
    )
    wms = dev.shell("hidumper -s WindowManagerService -a -a", timeout=10)
    top_wms = wms.split("---------------------------------------------------------------------------------------", 1)[0]
    if "SCBScreenLock" in top_wms:
        dev.shell("uinput -T -m 540 2000 540 500 200 >/dev/null 2>&1; sleep 1", timeout=12)
    time.sleep(0.8)
    t0 = time.monotonic()
    dev.shell(f"aa start -b '{pkg}' -a '{ability}' {extra_args} >/dev/null 2>&1", timeout=15)
    pid = None
    aid = None
    in_front = False
    for _ in range(12):
        time.sleep(1.2)
        pid = pid or dev.pid_of(pkg)
        fg_pkg, fg_id = dev.foreground_info()
        if fg_pkg == pkg:
            in_front = True
            aid = fg_id
        if pid and in_front:
            break
    return pid, aid, in_front, round(time.monotonic() - t0, 1)


def bg_fg_check(dev: FunctionalDevice, pkg: str, ability: str, orig_pid: int | None, out_shot: Path) -> dict[str, Any]:
    # Capture the live foreground ability's exact OHOS `main name [...]` BEFORE sending Home so
    # splash-trampoline apps (e.g. WeatherBug Typhoon -> MainActivity) resume the live mission cleanly.
    resume_ability = ability
    dump_before = dev.shell("aa dump -l", timeout=10)
    m_ab = re.search(
        rf"main name \[([^\]]+)\]\s+bundle name \[{re.escape(pkg)}\]",
        dump_before,
    )
    if m_ab and m_ab.group(1).strip():
        resume_ability = m_ab.group(1).strip()
    dev.home()
    time.sleep(2.5)
    dev.shell(f"aa start -b '{pkg}' -a '{resume_ability}' >/dev/null 2>&1", timeout=12)
    time.sleep(3.2)
    fg_pkg, fg_id = dev.foreground_info()
    # Retry once if SceneBoard home transition swallowed the first aa start while process is still alive
    if fg_pkg != pkg and (dev.pid_of(pkg) is not None):
        dev.shell(f"aa start -b '{pkg}' -a '{resume_ability}' >/dev/null 2>&1", timeout=12)
        time.sleep(3.2)
        fg_pkg, fg_id = dev.foreground_info()
        if fg_pkg != pkg and resume_ability != ability:
            dev.shell(f"aa start -b '{pkg}' -a '{ability}' >/dev/null 2>&1", timeout=12)
            time.sleep(3.0)
            fg_pkg, fg_id = dev.foreground_info()
    pid_ret = dev.pid_of(pkg)
    live_pids = dev.pids_of(pkg) if hasattr(dev, "pids_of") else ({pid_ret} if pid_ret else set())
    dev.screenshot(out_shot)
    std = hk.image_stddev(out_shot)
    bg_anom = oracles.detect_visual_anomaly(out_shot) if std is not None else {"anomalous": True, "kind": "empty"}
    if std is None or bg_anom.get("kind") in ("blurred_wallpaper", "dead_white_void", "blank_low_stddev", "dead_black_void"):
        # Retry up to 3 times if RenderService surface capture returned transiently empty, blurred
        # SceneBoard transition wallpaper, or a transient launcher-trampoline/black redraw during BG/FG resume
        # (heavy apps like Wikipedia can take ~7-8s in Fragment.dispatchResume before relayout VISIBLE).
        # Avoid re-sending aa start on attempt 0 when fg_pkg == pkg so we don't interrupt an active onResume.
        for _retry_i in range(3):
            if bg_anom.get("kind") == "blurred_wallpaper" and (_retry_i >= 1 or fg_pkg != pkg):
                dev.shell(f"aa start -b '{pkg}' -a '{resume_ability}' >/dev/null 2>&1", timeout=12)
            time.sleep(3.0)
            fg_pkg, fg_id = dev.foreground_info()
            dev.screenshot(out_shot)
            std = hk.image_stddev(out_shot)
            bg_anom = oracles.detect_visual_anomaly(out_shot) if std is not None else {"anomalous": True, "kind": "empty"}
            if std is not None and bg_anom.get("kind") not in ("blurred_wallpaper", "dead_white_void", "blank_low_stddev", "dead_black_void"):
                break
    same_pid = bool(orig_pid is not None and (pid_ret == orig_pid or orig_pid in live_pids))
    return {
        "in_front": fg_pkg == pkg,
        "fg_pkg": fg_pkg,
        "ability_id": fg_id,
        "alive": bool(pid_ret is not None or live_pids),
        "same_pid": same_pid,
        "stddev": std,
        "bg_anomaly_kind": bg_anom.get("kind", ""),
        "non_blank": bool(std is not None and std >= 6.0 and not bg_anom.get("anomalous")),
    }


def finalize_app(dev: FunctionalDevice, pkg: str, pid: int | None, marker: str, jdir: Path) -> tuple[dict[str, list[str]], list[str]]:
    hilog_txt = dev.hilog_for_pid(pid)
    (jdir / "hilog.txt").write_text(hilog_txt, encoding="utf-8", errors="replace")
    errs = hk.scan_hilog(hilog_txt)
    faults = dev.new_faults(pkg, marker)
    dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1", timeout=10)
    return errs, faults


# ---------------------------------------------------------------------------
# Journey 1: VLC Local H.264 + AAC Playback (Video Motion + sa3009 Audio Stream)
# ---------------------------------------------------------------------------


def build_sheet(results: list[dict[str, Any]], title: str, out_path: Path) -> None:
    cols = min(3, max(1, len(results)))
    rows = max(1, math.ceil(len(results) / cols))
    tw, th = 320, 620
    header = 60
    canvas = Image.new("RGB", (cols * tw, rows * (th + 56) + header), (20, 22, 26))
    draw = ImageDraw.Draw(canvas)
    draw.text((16, 18), title, fill=(240, 244, 248))

    colors = {
        "PASS_FULL_AV": (50, 225, 120),
        "PASS_FUNCTIONAL": (60, 210, 110),
        "PARTIAL_VIDEO_ONLY": (245, 200, 70),
        "PARTIAL_AUDIO_ONLY": (245, 200, 70),
        "PARTIAL_FUNCTIONAL": (245, 200, 70),
        "PARTIAL_GMS_DEGRADED": (255, 165, 60),
        "BLOCKED_GMS": (255, 120, 50),
        "FAIL_NO_PLAYBACK": (240, 80, 80),
        "FAIL_FUNCTIONAL": (240, 80, 80),
        "FAIL": (240, 60, 60),
    }

    for idx, r in enumerate(results):
        row, col = divmod(idx, cols)
        x0 = col * tw
        y0 = header + row * (th + 56)
        shot = Path(r.get("hero_shot", ""))
        if shot.exists():
            try:
                with Image.open(shot) as im:
                    im = im.convert("RGB").resize((tw - 12, th - 12))
                    canvas.paste(im, (x0 + 6, y0 + 6))
            except Exception:
                pass
        c = colors.get(r["verdict"], (200, 200, 200))
        draw.rectangle([x0 + 4, y0 + 4, x0 + tw - 5, y0 + th - 5], outline=c, width=4)
        draw.text((x0 + 8, y0 + th + 4), f"{r['journey']} [{r['verdict']}]", fill=c)
        draw.text((x0 + 8, y0 + th + 24), r["why"][:46], fill=(200, 205, 215))
        draw.text((x0 + 8, y0 + th + 40), r["why"][46:92], fill=(160, 165, 175))

    canvas.save(out_path, quality=88)


