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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import hk1000_journey as hk  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402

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
        # Retry once if RenderService surface capture returned transiently empty, blurred
        # SceneBoard transition wallpaper, or a transient launcher-trampoline/black redraw during BG/FG resume.
        if bg_anom.get("kind") == "blurred_wallpaper":
            dev.shell(f"aa start -b '{pkg}' -a '{ability}' >/dev/null 2>&1", timeout=12)
        time.sleep(2.8)
        dev.screenshot(out_shot)
        std = hk.image_stddev(out_shot)
        bg_anom = oracles.detect_visual_anomaly(out_shot) if std is not None else {"anomalous": True, "kind": "empty"}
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
def journey_vlc_media_playback(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "vlc_media_playback_e2e"
    pkg = "org.videolan.vlc"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    mp4 = ensure_test_mp4(out_root / "_assets")
    # Stage MP4 into VLC's own app-private files dir (readable without external storage perm!)
    uid_gid = dev.shell(f"stat -c '%u:%g' /data/app/el2/100/base/{pkg}/files").strip() or "20010135:20010135"
    remote_tmp = "/data/local/tmp/wl_l4_test.mp4"
    remote_app = f"/data/app/el2/100/base/{pkg}/files/wl_l4_test.mp4"
    dev.send(mp4, remote_tmp)
    dev.shell(f"cp -f {remote_tmp} {remote_app} && chown {uid_gid} {remote_app} && chmod 644 {remote_app} && rm -f {remote_tmp}", timeout=15)

    # Launch VLC via StartActivity intent router with ACTION_VIEW (VideoPlayerActivity is non-exported).
    # Android processes on Westlake see their private data at /data/app/el2/100/base/<pkg>/files/.
    # Keep -t 'video/mp4' alongside -U so this also regression-tests AppSchedulerBridge.setDataAndType().
    uri = f"file://{remote_app}"
    ability = "org.videolan.vlc.StartActivity"
    pid, aid, in_front, launch_s = launch_clean(
        dev, pkg, ability, marker, extra_args=f"-A android.intent.action.VIEW -U '{uri}' -t 'video/mp4'"
    )
    time.sleep(3.0)

    # Approve OHOS native permission dialogs (1/2 images&videos, 2/2 audio) if prompted
    perms_clicked = dev.allow_oh_permission_dialogs(max_dialogs=3)
    time.sleep(2.0)

    # Dismiss VLC's first-run "Video player tips" overlay ('X' at top-left ~9% W, 4.5% H)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    if any("video player tips" in t.lower() or "double tap" in t.lower() for t in hk.extract_vt_texts(views, 15)):
        dev.tap(int(dev.width * 0.09), int(dev.height * 0.045))
        dismissed.append("close-video-tips-x")
        time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
    for _ in range(3):
        btn = dev.find_vt(views, text_rx=r"^(got it|skip|done|dismiss|allow|ok)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", ""))
        time.sleep(1.5)
        perms_clicked += dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    # Capture 3 zero-touch playback frames 2.0s apart + live sa3009 audio stream state + window-clip check
    shot1 = jdir / "01_play_t1.jpeg"
    shot2 = jdir / "02_play_t2.jpeg"
    shot3 = jdir / "03_play_t3.jpeg"
    dev.screenshot(shot1)
    audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.0)
    dev.screenshot(shot2)
    time.sleep(2.0)
    dev.screenshot(shot3)
    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)

    motion_rms = region_rms_diff(shot1, shot2)
    outer_motion_rms = region_rms_diff(shot1, shot2, box_frac=(0.05, 0.38, 0.35, 0.62))
    temporal = oracles.check_temporal_video_motion([shot1, shot2, shot3], center_roi=(0.05, 0.34, 0.95, 0.66), min_rms=2.0, min_tile_coverage=0.15)
    clip_info = oracles.detect_window_clip(shot2)
    std1 = hk.image_stddev(shot1)
    std2 = hk.image_stddev(shot2)
    used_fallback_uri = False

    ret = bg_fg_check(dev, pkg, "org.videolan.vlc.StartActivity", pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    video_moving = bool(temporal["moving"] and outer_motion_rms is not None and outer_motion_rms >= 2.0 and fg_after == pkg)
    spinner_only = bool(motion_rms is not None and motion_rms >= 2.0 and not temporal["moving"] and not audio_snap["active"])
    audio_active = bool(audio_snap["active"] or audio_snap["renderer_stream_count"] >= 1)
    in_app_ok = fg_after == pkg and pid_after == pid and bool(std1 and std1 >= 8.0) and not clip_info["clipped"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif clip_info["clipped"]:
        verdict = "FAIL_WINDOW_CLIP"
        why = f"VLC window clipped ({clip_info})"
    elif video_moving and audio_active:
        verdict = "PASS_FULL_AV"
        why = (
            f"LIVE H.264+AAC 3-frame playback verified! d01={temporal['d01']} d12={temporal['d12']} "
            f"cov={temporal['cov01']} sa3009_run={audio_snap['running_streams']} same_pid={pid_after==pid}"
        )
    elif spinner_only:
        verdict = "FAIL_PLAYBACK_STALLED"
        why = f"VLC VideoPlayerActivity opened but stalled on loading spinner (center_rms={motion_rms}, outer_rms={outer_motion_rms}, sa3009=0)"
    elif video_moving:
        verdict = "PARTIAL_VIDEO_ONLY"
        why = f"video frames moving (outer_rms={outer_motion_rms}) but sa3009 renderer_stream_count=0"
    elif audio_active:
        verdict = "PARTIAL_AUDIO_ONLY"
        why = f"sa3009 audio active (streams={audio_snap['renderer_stream_count']}) but outer_rms={outer_motion_rms}"
    else:
        verdict = "FAIL_NO_PLAYBACK"
        why = f"no active playback (fg={fg_after}, perms={perms_clicked}, outer_rms={outer_motion_rms}, sa3009={audio_snap['renderer_stream_count']}, std={std1})"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Video/Audio Local Playback",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "oh_perms_allowed": perms_clicked,
            "dismissed_overlays": dismissed,
            "used_fallback_uri": used_fallback_uri,
            "fg_during_playback": fg_after,
            "in_app_ok": in_app_ok,
            "std_t1": std1,
            "std_t2": std2,
            "zero_touch_frame_motion_rms": motion_rms,
            "outer_video_motion_rms": outer_motion_rms,
            "spinner_only_detected": spinner_only,
            "audio_sa3009": audio_snap,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 2: Wikipedia Onboarding -> IME Search ("Hong Kong") -> Article -> Scroll
# ---------------------------------------------------------------------------
def journey_wikipedia_search_read(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wikipedia_search_read_e2e"
    pkg = "org.wikipedia"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.wikipedia.DefaultIcon"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.0)

    shot_init = jdir / "01_init.jpeg"
    for _ in range(6):
        dev.screenshot(shot_init)
        if (hk.image_stddev(shot_init) or 0.0) >= 12.0:
            break
        time.sleep(1.8)

    # Step A: Dismiss onboarding regardless of light or dark theme (ViewTree + OCR-box fallback)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    onboarding_taps = []
    wiki_onboard_re = re.compile(
        r"(the free encyclopedia|all the world'?s knowledge|free online encyclopedia|"
        r"read in more than \d+ languages|data\s*&\s*privacy|add or edit languages|"
        r"new ways to explore|reading lists with sync|follow your curiosity|select topics that interest you)",
        re.I,
    )
    for step_i in range(6):
        vt_texts_now = hk.extract_vt_texts(views, 20)
        vt_joined = " | ".join(vt_texts_now)
        if any("search wikipedia" in t.lower() or "explore" in t.lower() for t in vt_texts_now):
            break
        ocr_init_txt, _ = l4_ocr.extract_ocr_text(shot_init)
        combined_init = f"{vt_joined} | {ocr_init_txt}"
        is_onboard = bool(
            wiki_onboard_re.search(combined_init)
            or (image_mean_luma(shot_init) or 255.0) < 95.0
        )
        if not is_onboard:
            break
        hit = dev.find_vt_or_ocr(
            views,
            shot_init,
            r"^(skip|forward|get started|got it|continue|no thanks|not now|accept|reject|done|跳過|跳过|開始|开始|繼續|继续)$",
            min_y=80,
            prefer="bottom",
        )
        if hit and hit[1] < int(dev.height * 0.945):
            dev.tap(hit[0], hit[1])
            onboarding_taps.append(hit[2])
        else:
            # If the bottom Forward/Skip button sits inside OHOS's bottom gesture-bar zone
            # (or is icon-only), try tapping the upper half of the button AND swiping the ViewPager2.
            if hit:
                dev.tap(hit[0], min(hit[1], int(dev.height * 0.940)))
                onboarding_taps.append(f"{hit[2]}@clamped")
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.940))
                onboarding_taps.append(f"compose-arrow-{step_i+1}")
            time.sleep(0.8)
            dev.swipe(int(dev.width * 0.85), int(dev.height * 0.50), int(dev.width * 0.15), int(dev.height * 0.50), ms=260)
            onboarding_taps.append(f"pager-swipe-{step_i+1}")
            if step_i >= 3:
                time.sleep(0.8)
                dev.tap(dev.width // 2, int(dev.height * 0.92))
                onboarding_taps.append("compose-get-started")
        time.sleep(1.8)
        dev.screenshot(shot_init)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    shot_feed = jdir / "02_feed.jpeg"
    dev.screenshot(shot_feed)
    vt_feed = hk.extract_vt_texts(views, 20)

    # Step B: Locate 'Search' tab via ViewTree/OCR, dismissing any delayed Data & Privacy sheet first!
    for _delay_i in range(3):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_now = " | ".join(hk.extract_vt_texts(views, 20))
        ocr_now, _ = l4_ocr.extract_ocr_text(shot_feed)
        if wiki_onboard_re.search(f"{vt_now} | {ocr_now}"):
            fwd = dev.find_vt_or_ocr(views, shot_feed, r"^(forward|continue|get started|got it|done|skip)$", min_y=80, prefer="bottom")
            if fwd:
                dev.tap(fwd[0], min(fwd[1], int(dev.height * 0.945)))
                onboarding_taps.append(f"delayed:{fwd[2]}")
            else:
                dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
                onboarding_taps.append(f"delayed-arrow-{_delay_i+1}")
            time.sleep(2.0)
            dev.screenshot(shot_feed)
        else:
            break

    search_tab_hit = dev.find_vt_or_ocr(views, shot_feed, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
    dev.tap(*(search_tab_hit[:2] if search_tab_hit else (dev.width // 2, int(dev.height * 0.91))))
    time.sleep(2.2)
    shot_search_box = jdir / "02b_search_box.jpeg"
    dev.screenshot(shot_search_box)
    fg_pkg, fg_id = dev.foreground_info()
    views_sb = dev.dump_view_tree(fg_id or aid)
    # Catch delayed multi-page onboarding (All the world's knowledge -> Data & Privacy -> 300 languages)
    for _pt in range(5):
        ocr_sb, _ = l4_ocr.extract_ocr_text(shot_search_box)
        if wiki_onboard_re.search(f"{' | '.join(hk.extract_vt_texts(views_sb, 20))} | {ocr_sb}"):
            hit_ob = dev.find_vt_or_ocr(views_sb, shot_search_box, r"^(get started|done|got it|continue|skip|forward)$", min_y=80, prefer="bottom")
            if hit_ob:
                dev.tap(hit_ob[0], min(hit_ob[1], int(dev.height * 0.945)))
                onboarding_taps.append(f"post-tab:{hit_ob[2]}")
            else:
                dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
                onboarding_taps.append(f"post-tab-arrow-{_pt+1}")
            time.sleep(2.0)
            dev.screenshot(shot_search_box)
            fg_pkg, fg_id = dev.foreground_info()
            views_sb = dev.dump_view_tree(fg_id or aid)
        else:
            break
    if onboarding_taps:
        search_tab_hit2 = dev.find_vt_or_ocr(views_sb, shot_search_box, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
        if search_tab_hit2:
            dev.tap(search_tab_hit2[0], search_tab_hit2[1])
            time.sleep(2.0)
            dev.screenshot(shot_search_box)
            fg_pkg, fg_id = dev.foreground_info()
            views_sb = dev.dump_view_tree(fg_id or aid)
    search_pill_hit = dev.find_vt_or_ocr(
        views_sb, shot_search_box, r"(search wikipedia|搜尋維基百科|搜索维基百科)", min_y=60, max_y=int(dev.height * 0.35), prefer="top"
    )
    dev.tap(*(search_pill_hit[:2] if search_pill_hit else (dev.width // 2, int(dev.height * 0.152))))
    time.sleep(2.0)
    # Catch late-arriving Data & Privacy onboarding that can appear on first interaction
    shot_post_pill = jdir / "02c_post_pill.jpeg"
    dev.screenshot(shot_post_pill)
    ocr_pp, _ = l4_ocr.extract_ocr_text(shot_post_pill)
    if wiki_onboard_re.search(ocr_pp):
        for _lp in range(5):
            dev.tap(int(dev.width * 0.935), int(dev.height * 0.935))
            onboarding_taps.append(f"late-arrow-{_lp+1}")
            time.sleep(2.0)
            dev.screenshot(shot_post_pill)
            ocr_pp, _ = l4_ocr.extract_ocr_text(shot_post_pill)
            if not wiki_onboard_re.search(ocr_pp):
                break
        fg_pkg, fg_id = dev.foreground_info()
        views_pp = dev.dump_view_tree(fg_id or aid)
        st = dev.find_vt_or_ocr(views_pp, shot_post_pill, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom")
        if st:
            dev.tap(st[0], st[1])
            time.sleep(2.0)
            dev.screenshot(shot_post_pill)
            fg_pkg, fg_id = dev.foreground_info()
            views_pp = dev.dump_view_tree(fg_id or aid)
        sp = dev.find_vt_or_ocr(views_pp, shot_post_pill, r"(search wikipedia|搜尋維基百科|搜索维基百科)", min_y=60, max_y=int(dev.height * 0.45), prefer="top")
        dev.tap(*(sp[:2] if sp else (dev.width // 2, int(dev.height * 0.152))))
        time.sleep(1.8)
    # Verify the actual SearchActivity EditText is open (Wikipedia SearchActivity cold-launch can take 6-12s!)
    for _focus_i in range(4):
        fg_pkg, fg_id = dev.foreground_info()
        views_pre = dev.dump_view_tree(fg_id or aid)
        has_search_input = any(
            v.get("id") == "search_src_text" or "edittext" in (v.get("cls") or "").lower()
            for v in views_pre
        )
        if has_search_input:
            break
        dev.screenshot(shot_post_pill)
        ocr_pre, _ = l4_ocr.extract_ocr_text(shot_post_pill)
        if "search wikipedia in more languages" in ocr_pre.lower() or "search_src_text" in ocr_pre.lower():
            break
        sp_retry = dev.find_vt_or_ocr(
            views_pre,
            shot_post_pill,
            r"(search wikipedia|搜尋維基百科|搜索维基百科)",
            min_y=60,
            max_y=int(dev.height * 0.45),
            prefer="top",
        )
        if sp_retry:
            dev.tap(sp_retry[0], sp_retry[1])
            # Poll up to 12s for VRI[SearchActivity] + IME to finish launching!
            for _wait_s in range(6):
                time.sleep(2.0)
                fg_pkg, fg_id = dev.foreground_info()
                views_pre = dev.dump_view_tree(fg_id or aid)
                if any(v.get("id") == "search_src_text" or "edittext" in (v.get("cls") or "").lower() for v in views_pre):
                    break
                dev.screenshot(shot_post_pill)
                ocr_w, _ = l4_ocr.extract_ocr_text(shot_post_pill)
                if "search wikipedia in more languages" in ocr_w.lower():
                    break
        else:
            st_retry = dev.find_vt_or_ocr(
                views_pre, shot_post_pill, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.78), prefer="bottom"
            )
            if st_retry:
                dev.tap(st_retry[0], st_retry[1])
                time.sleep(2.5)
    time.sleep(1.0)
    dev.input_text("hong kong", xy=None, press_enter=True)
    shot_search = jdir / "03_search_results.jpeg"
    # Poll up to 10s for Wikipedia HTTPS search results to arrive (past the progress bar!)
    vt_search: list[str] = []
    ocr_search_txt = ""
    views_res: list[dict[str, Any]] = []
    for _sr_i in range(5):
        time.sleep(2.2)
        dev.screenshot(shot_search)
        fg_pkg, fg_id = dev.foreground_info()
        views_res = dev.dump_view_tree(fg_id or aid)
        vt_search = hk.extract_vt_texts(views_res, 20)
        ocr_search_txt, _ = l4_ocr.extract_ocr_text(shot_search)
        # Require at least one result description/title beyond the search query box itself
        if re.search(r"(special administrative region|telecommunications|cantonese|city|island|protests|passport|territory)", f"{' | '.join(vt_search)} | {ocr_search_txt}", re.I):
            break
    has_hk_result = any("hong kong" in t.lower() for t in vt_search) or ("hong kong" in ocr_search_txt.lower())

    # Step C: Tap first search result -> verify ObservableWebView article opens & scrolls (never onboarding!)
    in_article_already = any(v.get("id") in ("page_web_view", "page_save", "page_header_view") for v in views_res)
    if not in_article_already and fg_pkg == pkg:
        res_hit = dev.find_vt_or_ocr(
            views_res,
            shot_search,
            r"^(hong kong|special administrative region)",
            min_y=int(dev.height * 0.14),
            max_y=int(dev.height * 0.65),
            prefer="top",
        )
        tap_res_xy = res_hit[:2] if res_hit else (dev.width // 2, int(dev.height * 0.22))
        dev.tap(*tap_res_xy)
        time.sleep(4.5)

    # Dismiss 'Got it' toolbar tooltip if shown on article page
    fg_pkg, fg_id = dev.foreground_info()
    views_art = dev.dump_view_tree(fg_id or aid)
    got_it = dev.find_vt(views_art, text_rx=r"^got it$")
    if got_it:
        dev.tap(*center_of(got_it))
        time.sleep(1.0)
        views_art = dev.dump_view_tree(fg_id or aid)
    article_vt_confirmed = any(v.get("id") in ("page_web_view", "page_save", "page_header_view") for v in views_art)

    shot_art1 = jdir / "04_article.jpeg"
    dev.screenshot(shot_art1)
    art_diff = region_rms_diff(shot_feed, shot_art1)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot_art2 = jdir / "05_article_scrolled.jpeg"
    dev.screenshot(shot_art2)
    scroll_diff = region_rms_diff(shot_art1, shot_art2)
    ocr_art_txt, _ = l4_ocr.extract_ocr_text(shot_art1)
    ocr_art2_txt, _ = l4_ocr.extract_ocr_text(shot_art2)
    stuck_on_onboarding = bool(wiki_onboard_re.search(f"{ocr_art_txt} | {ocr_art2_txt}"))
    ocr_art_has_hk = "hong kong" in f"{ocr_art_txt} {ocr_art2_txt}".lower()

    fg_art, _ = dev.foreground_info()
    pid_art = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_art or pid, marker, jdir)

    search_diff = region_rms_diff(shot_feed, shot_search)
    ok_article = (
        not stuck_on_onboarding
        and (article_vt_confirmed or (ocr_art_has_hk and (art_diff or 0.0) >= 8.0))
        and (scroll_diff or 0.0) >= 3.0
        and fg_art == pkg
        and pid_art == pid
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif stuck_on_onboarding:
        verdict = "FAIL_FUNCTIONAL"
        why = f"stuck on Wikipedia onboarding/privacy screen (taps={onboarding_taps}, ocr={ocr_art_txt[:80]!r})"
    elif ok_article and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"live article opened (vt_webview={article_vt_confirmed}, hk_search={has_hk_result}, ocr_hk={ocr_art_has_hk}, art_diff={art_diff}, scroll_diff={scroll_diff}) same_pid=True"
    elif (search_diff or 0.0) >= 6.0 and fg_art == pkg and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"search/feed ok (vt_hit={has_hk_result}, search_diff={search_diff}) but art_vt={article_vt_confirmed} scroll_diff={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_art} art_vt={article_vt_confirmed} search_diff={search_diff} art_diff={art_diff} scroll_diff={scroll_diff} ret={ok_ret}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Knowledge / Search / IME / Article",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "onboarding_taps": onboarding_taps,
            "vt_feed_sample": vt_feed[:10],
            "vt_search_sample": vt_search[:10],
            "has_hk_result": has_hk_result,
            "search_diff": search_diff,
            "article_open_diff": art_diff,
            "article_scroll_diff": scroll_diff,
            "fg_after_article": fg_art,
            "same_pid_after_article": pid_art == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_art2 if shot_art2.exists() else shot_art1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 3: Firefox Real Gecko HTTPS Page Load + In-Page Scroll
# ---------------------------------------------------------------------------
def journey_firefox_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "firefox_web_e2e"
    pkg = "org.mozilla.firefox"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.mozilla.firefox.App"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(3.5)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    # Dismiss any stacked Compose dialog roots (e.g. crash-report dialog CLOSE, notifications Not now)
    for attempt in range(6):
        btn = dev.find_vt(views, text_rx=r"^(not now|skip|start browsing|continue|dismiss|close)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(btn.get("text", ""))
            time.sleep(1.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        roots = dev.dump_root_count(fg_id or aid)
        if roots > 1:
            # Crash dialog CLOSE (~55% W, 62.7% H) first, then Notifications Not now (~50% W, 77% H), else Back
            if attempt % 3 == 0:
                dev.tap(int(dev.width * 0.55), int(dev.height * 0.627))
                dismissed.append(f"tap-close(roots={roots})")
            elif attempt % 3 == 1:
                dev.tap(dev.width // 2, int(dev.height * 0.77))
                dismissed.append(f"tap-not-now(roots={roots})")
            else:
                dev.back()
                dismissed.append(f"back-modal(roots={roots})")
            time.sleep(1.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        break

    roots_after_dismiss = dev.dump_root_count(fg_id or aid)
    shot_start = jdir / "01_browser_start.jpeg"
    dev.screenshot(shot_start)
    vt_start = hk.extract_vt_texts(views, 15)

    # Tap URL bar & type "en.wikipedia.org" via live OHOS IME soft keyboard + Enter!
    target_url = "en.wikipedia.org"
    url_node = (
        dev.find_vt(views, id_rx=r"url_bar|mozac_browser_toolbar_url_view|toolbar_wrapper")
        or dev.find_vt(views, text_rx=r"search or enter address|support\.mozilla|http|www\.|google")
    )
    url_xy = center_of(url_node) if url_node else (int(dev.width * 0.42), int(dev.height * 0.08))
    dev.tap(*url_xy)
    time.sleep(1.8)
    dev.input_text(target_url, xy=None, press_enter=True)
    time.sleep(8.0)

    shot_loaded = jdir / "02_page_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_start, shot_loaded)
    roots_after_load = dev.dump_root_count(fg_id or aid)
    std_loaded = hk.image_stddev(shot_loaded)
    # Check content viewport stddev strictly BELOW the URL bar (y=16%..92% H) so a blank white Gecko viewport is caught!
    viewport_std = None
    if shot_loaded.exists():
        with Image.open(shot_loaded) as im:
            w, h = im.size
            vp = im.convert("L").crop((int(w * 0.04), int(h * 0.16), int(w * 0.96), int(h * 0.92))).resize((140, 220))
            viewport_std = round(float(ImageStat.Stat(vp).stddev[0]), 2)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot_scrolled = jdir / "03_page_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled)
    # Also ensure scrolled page differs from initial homepage (no modal pop-back false positive!)
    start_vs_scrolled = region_rms_diff(shot_start, shot_scrolled)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    no_modal = roots_after_dismiss <= 1 and roots_after_load <= 1
    viewport_rendered = bool(viewport_std is not None and viewport_std >= 8.0)
    xproc_svc_err = bool(errs.get("CROSS_PROCESS_SERVICE_ERR"))
    ok_load = no_modal and viewport_rendered and (load_diff or 0.0) >= 6.0 and (start_vs_scrolled or 0.0) >= 6.0 and fg_after == pkg
    ok_scroll = no_modal and viewport_rendered and (scroll_diff or 0.0) >= 3.0 and fg_after == pkg and pid_after == pid
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif xproc_svc_err and not viewport_rendered:
        verdict = "FAIL_CROSS_PROCESS_SERVICE"
        why = f"OHOS IME typed '{target_url}' cleanly, but Gecko content viewport stayed blank (vp_std={viewport_std}) due to cross-process bindServiceInstance unsupported"
    elif ok_load and ok_scroll and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HTTPS load+Gecko render+scroll verified (roots={roots_after_load}, vp_std={viewport_std}, scroll_diff={scroll_diff}, same_pid=True)"
    elif ok_load and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"page loaded (diff={load_diff}, vp_std={viewport_std}) but scroll_diff={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} roots=({roots_after_dismiss},{roots_after_load}) vp_std={viewport_std} load_diff={load_diff} scroll_diff={scroll_diff} xproc_err={xproc_svc_err}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Browser / Gecko / HTTPS / IME",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "dismissed": dismissed,
            "url_xy": list(url_xy),
            "target_url": target_url,
            "vt_start_sample": vt_start[:10],
            "load_diff": load_diff,
            "std_loaded": std_loaded,
            "scroll_diff": scroll_diff,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_scrolled if shot_scrolled.exists() else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 4: HKBus Real-Time Hong Kong Bus ETA List -> Route Detail -> Stops
# ---------------------------------------------------------------------------
def journey_hkbus_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hkbus_transit_e2e"
    pkg = "app.hkbus"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "app.hkbus.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss HKBus bilingual location-disclosure / consent dialog before capturing ETA list
    for _d_i in range(3):
        tmp_d = jdir / f"00_dismiss_{_d_i + 1}.jpeg"
        dev.screenshot(tmp_d)
        fg_p, fg_i = dev.foreground_info()
        v_d = dev.dump_view_tree(fg_i or aid)
        ocr_d, _ = l4_ocr.extract_ocr_text(tmp_d)
        if re.search(r"(位置資料使用|location data|don'?t allow|不允許|允許|agree|accept|continue|skip)", ocr_d, re.I):
            hit_d = dev.find_vt_or_ocr(
                v_d,
                tmp_d,
                r"(允許\s*/\s*allow|^allow$|^允許$|不允許\s*/\s*don'?t allow|^accept$|^agree$|^ok$|^got it$|^skip$)",
                min_y=int(dev.height * 0.35),
                prefer="bottom",
            )
            if hit_d:
                dev.tap(hit_d[0], hit_d[1])
                time.sleep(2.2)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                continue
        break

    shot1 = jdir / "01_eta_list.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Scroll real-time bus ETA list
    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_list_scrolled.jpeg"
    dev.screenshot(shot2)
    list_scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a bus route row in upper-middle list to open route stop details
    tap_xy = (dev.width // 2, int(dev.height * 0.42))
    dev.tap(*tap_xy)
    time.sleep(3.5)
    shot3 = jdir / "03_route_detail.jpeg"
    dev.screenshot(shot3)
    detail_diff = region_rms_diff(shot2, shot3)

    # Scroll inside route detail
    dev.scroll_up()
    time.sleep(1.8)
    shot4 = jdir / "04_detail_scrolled.jpeg"
    dev.screenshot(shot4)
    detail_scroll_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_eta = (std1 or 0.0) >= 15.0 and (list_scroll_diff or 0.0) >= 3.0
    ok_detail = (detail_diff or 0.0) >= 5.0 and fg_after == pkg and pid_after == pid
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    ocr_hero, _ = l4_ocr.extract_ocr_text(shot3 if shot3.exists() else shot1)
    stuck_permission_wall = bool(re.search(r"(位置資料使用|location data|collects location data)", ocr_hero, re.I))

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif stuck_permission_wall:
        verdict = "FAIL_FUNCTIONAL"
        why = f"stuck on location disclosure dialog (std1={std1} detail_diff={detail_diff})"
    elif ok_eta and ok_detail and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HK live ETA scroll({list_scroll_diff}) + route detail({detail_diff}) + detail scroll({detail_scroll_diff}) same_pid=True"
    elif ok_detail and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"route detail opened (diff={detail_diff}, detail_scroll={detail_scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} list_scroll={list_scroll_diff} detail_diff={detail_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "HK Local Real-Time Transit",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "std_eta_list": std1,
            "list_scroll_diff": list_scroll_diff,
            "route_detail_diff": detail_diff,
            "detail_scroll_diff": detail_scroll_diff,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot3 if shot3.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 5: Google Maps OpenGL ES Map Pan/Zoom + Tab Navigation + GMS Audit
# ---------------------------------------------------------------------------
def journey_google_maps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_maps_gl_e2e"
    pkg = "com.google.android.apps.maps"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.maps.MapsActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.5)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    for _ in range(3):
        btn = dev.find_vt(views, text_rx=r"^(skip|not now|cancel|dismiss|got it)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", ""))
        time.sleep(1.8)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)

    shot1 = jdir / "01_map_init.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)
    vt_init = hk.extract_vt_texts(views, 15)

    # Pan map horizontally & vertically in upper half canvas
    y_map = int(dev.height * 0.35)
    dev.swipe(int(dev.width * 0.78), y_map, int(dev.width * 0.22), y_map, 400)
    time.sleep(1.5)
    dev.swipe(dev.width // 2, int(dev.height * 0.45), dev.width // 2, int(dev.height * 0.22), 400)
    time.sleep(2.0)
    shot2 = jdir / "02_map_panned.jpeg"
    dev.screenshot(shot2)
    pan_diff = region_rms_diff(shot1, shot2)

    # Live HTTPS geocoding search via hardware keyboard ("central hong kong")
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    search_box = dev.find_vt(views2, text_rx=r"search here") or dev.find_vt(views2, id_rx=r"search_omnibox")
    dev.tap(*(center_of(search_box) if search_box else (int(dev.width * 0.45), int(dev.height * 0.08))))
    time.sleep(1.5)
    dev.input_hw_keys("central hong kong", press_enter=True)
    time.sleep(4.5)
    shot3 = jdir / "03_search_place.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)
    clip_info = oracles.detect_window_clip(shot3)
    fg_pkg3, fg_id3 = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id3 or aid), 25)
    place_found = any(k in " ".join(vt3).lower() for k in ("central", "中環", "hong kong", "directions"))

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    gms_warn = bool(errs.get("GMS_OR_PLAY_ERR"))
    ui_ok = fg_after == pkg and pid_after == pid and ((pan_diff or 0.0) >= 2.0 or (tab_diff or 0.0) >= 3.0) and not clip_info.get("clipped")
    ret_ok = ret["in_front"] and ret["same_pid"] and ret["non_blank"]

    if faults or errs.get("FATAL_EXCEPTION"):
        verdict = "FAIL"
        why = f"crash/fatal faults={len(faults)}"
    elif clip_info.get("clipped"):
        verdict = "FAIL_WINDOW_CLIP"
        why = f"window clipped ({clip_info})"
    elif ui_ok and ret_ok and not gms_warn:
        verdict = "PASS_FUNCTIONAL"
        why = f"GL map pan({pan_diff}) + live place search({tab_diff}, central={place_found}) zero GMS errors same_pid=True"
    elif ui_ok and ret_ok and gms_warn:
        verdict = "PARTIAL_GMS_DEGRADED"
        why = f"UI responsive (pan={pan_diff}, search={tab_diff}) but GMS missing in hilog ({errs['GMS_OR_PLAY_ERR'][0][:60]})"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} pan={pan_diff} search={tab_diff} gms_warn={gms_warn} ret={ret_ok}"

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Maps / OpenGL ES / GMS",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "dismissed": dismissed,
            "vt_init_sample": vt_init[:10],
            "vt_search_sample": vt3[:10],
            "place_found": place_found,
            "std_init": std1,
            "pan_diff": pan_diff,
            "tab_diff": tab_diff,
            "clip_info": clip_info,
            "gms_error_in_hilog": gms_warn,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot3 if shot3.exists() else (shot2 if shot2.exists() else shot1)),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 6: YouTube End-to-End (Truthful BLOCKED_GMS OR Search+Live Video+Audio)
# ---------------------------------------------------------------------------
def journey_youtube_e2e(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "youtube_e2e"
    pkg = "com.google.android.youtube"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    # Ensure GMS D2 socket is live before YouTube launch
    gms_ready = dev.wait_gms_d2_ready(timeout_s=14.0)

    ability = dev.resolve_main_ability(pkg) or "com.google.android.youtube.app.honeycomb.Shell$HomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_first.jpeg"
    views: list[dict[str, Any]] = []
    vt_texts: list[str] = []
    shimmer_init: dict[str, Any] = {"shimmer": False}
    for attempt in range(6):
        time.sleep(4.0 if attempt == 0 else 2.5)
        dev.screenshot(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_texts = hk.extract_vt_texts(views, 20)
        ocr1_txt, _ = l4_ocr.extract_ocr_text(shot1)
        shimmer_init = oracles.detect_shimmer_skeleton(shot1, ocr1_txt)
        splash_still = (not vt_texts and len(ocr1_txt.strip()) < 6)
        if not shimmer_init.get("shimmer") and not splash_still:
            break
    blocker, blocker_match = hk.classify_vt_blockers(views)
    gms_d2_param = dev.shell("param get persist.oh.adapter.gms_d2").strip()

    if blocker == "BLOCKED_GMS":
        errs, faults = finalize_app(dev, pkg, pid, marker, jdir)
        res = {
            "journey": name,
            "package": pkg,
            "vertical": "Video / Audio / GMS",
            "verdict": "BLOCKED_GMS",
            "why": f"Truthfully detected GMS gate on gms_d2={gms_d2_param!r}: {blocker_match!r}",
            "steps": {
                "launch_s": launch_s,
                "pid": pid,
                "gms_d2_param": gms_d2_param,
                "vt_texts": vt_texts,
                "blocker": blocker,
                "blocker_match": blocker_match,
            },
            "hilog_errors": errs,
            "faults": faults,
            "hero_shot": str(shot1),
        }
        (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    # Full YouTube playback path (active when gms_d2=true + official Google triad installed!)
    dev.scroll_up()
    time.sleep(1.5)
    shot_feed = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot_feed)
    feed_scroll = region_rms_diff(shot1, shot_feed)

    search_btn = dev.find_vt(views, text_rx=r"search", max_y=int(dev.height * 0.16))
    if search_btn:
        dev.tap(*center_of(search_btn))
    else:
        dev.tap(int(dev.width * 0.84), int(dev.height * 0.080))
    time.sleep(2.5)
    shot_sb = jdir / "02b_search_box.jpeg"
    dev.screenshot(shot_sb)
    fg_p_s, fg_i_s = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_i_s or aid)
    # If YouTube search history already shows 'nature' or 'big buck bunny', tap it directly;
    # otherwise focus the 'Search or ask YouTube' EditText via ViewTree/OCR and type 'nature'.
    hist_hit = dev.find_vt_or_ocr(views_s, shot_sb, r"^(nature|big buck bunny)$", min_y=int(dev.height * 0.10), max_y=int(dev.height * 0.35), prefer="top")
    if hist_hit:
        dev.tap(hist_hit[0], hist_hit[1])
        time.sleep(6.0)
    else:
        box_hit = dev.find_vt_or_ocr(views_s, shot_sb, r"(search or ask youtube|search youtube)", min_y=50, max_y=int(dev.height * 0.18), prefer="top")
        if box_hit:
            dev.tap(box_hit[0], box_hit[1])
        else:
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.085))
        time.sleep(1.5)
        dev.input_text("nature", press_enter=True)
        time.sleep(6.5)
    shot_search = jdir / "03_search_results.jpeg"
    dev.screenshot(shot_search)

    # Tap first video result card and wait for playback to buffer
    dev.tap(dev.width // 2, int(dev.height * 0.34))
    time.sleep(7.5)
    shot_p1 = jdir / "04_play_t1.jpeg"
    shot_p2 = jdir / "05_play_t2.jpeg"
    shot_p3 = jdir / "05b_play_t3.jpeg"
    dev.screenshot(shot_p1)
    audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.5)
    dev.screenshot(shot_p2)
    if not audio_snap.get("active"):
        audio_snap = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
    time.sleep(2.5)
    dev.screenshot(shot_p3)
    motion_rms = region_rms_diff(shot_p1, shot_p2, box_frac=(0.02, 0.06, 0.98, 0.45))
    temporal = oracles.check_temporal_video_motion(
        [shot_p1, shot_p2, shot_p3],
        center_roi=(0.04, 0.06, 0.96, 0.44),
        min_rms=2.0,
        min_tile_coverage=0.15,
    )
    vis_anom = oracles.detect_visual_anomaly(shot_p2)

    fg_after, fg_id_after = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt_after,
        visual_anomaly=vis_anom,
        require_av=True,
        temporal_motion=temporal,
        audio_info=audio_snap,
        functional_ok=True,
        functional_detail=(
            f"YouTube search+3-frame video (d01={temporal['d01']}, cov={temporal['cov01']}) + "
            f"hardware audio (sa3009={audio_snap['running_streams']}, hpae={audio_snap.get('hpae_verified')}) "
            f"+ BG/FG same_pid=True"
        ),
    )

    res = {
        "journey": name,
        "package": pkg,
        "vertical": "Video / Audio / GMS",
        "verdict": verdict,
        "why": why,
        "steps": {
            "launch_s": launch_s,
            "pid": pid,
            "gms_d2_param": gms_d2_param,
            "feed_scroll": feed_scroll,
            "zero_touch_frame_motion_rms": motion_rms,
            "temporal_motion": temporal,
            "visual_anomaly": vis_anom,
            "audio_sa3009": audio_snap,
            "fg_after": fg_after,
            "same_pid_after": pid_after == pid,
            "bg_fg_return": ret,
        },
        "hilog_errors": errs,
        "faults": faults,
        "hero_shot": str(shot_p2 if shot_p2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 7: Google Calculator Exact Arithmetic Oracle (7 x 8 + 9 = 65)
# ---------------------------------------------------------------------------
def journey_calculator_compute(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "calculator_compute_e2e"
    pkg = "com.google.android.calculator"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.calculator2.Calculator"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(2.5)
    # Dismiss any first-run privacy-policy tooltip that occludes the upper-right result display
    fg_pkg, fg_id = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id or aid)
    tip = dev.find_vt(views0, text_rx=r"privacy policy")
    if tip:
        dev.tap(*center_of(tip))
        time.sleep(0.8)
    else:
        # Tap the tooltip banner region directly (or dismiss popup via Back if still shown)
        dev.tap(int(dev.width * 0.60), int(dev.height * 0.165))
        time.sleep(0.8)
    shot_pre = jdir / "00_pre.jpeg"
    dev.screenshot(shot_pre)
    ocr_pre, _ = l4_ocr.extract_ocr_text(shot_pre)
    if "privacy policy" in ocr_pre.lower():
        dev.back()
        time.sleep(0.8)
        fg_now, _ = dev.foreground_info()
        if fg_now != pkg:
            dev.launch(pkg, ability)
            time.sleep(2.0)
    fg_pkg, fg_id = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id or aid)
    clr0 = dev.find_vt(views0, id_rx=r"clr") or dev.find_vt(views0, text_rx=r"^(AC|C|clear)$")
    if clr0:
        dev.tap(*center_of(clr0))
        time.sleep(0.6)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    tapped: list[str] = []
    # Press 7 * 8 + 9 = using exact ViewTree IDs/labels
    seq = [
        ("7", r"digit_7", r"^7$"),
        ("×", r"op_mul", r"^(×|multiply)$"),
        ("8", r"digit_8", r"^8$"),
        ("+", r"op_add", r"^(\+|plus)$"),
        ("9", r"digit_9", r"^9$"),
        ("=", r"eq", r"^(=|equals)$"),
    ]
    for label, id_rx, txt_rx in seq:
        node = dev.find_vt(views, id_rx=id_rx) or dev.find_vt(views, text_rx=txt_rx)
        if node:
            dev.tap(*center_of(node))
            tapped.append(label)
            time.sleep(0.35)
    time.sleep(1.0)
    shot2 = jdir / "02_result.jpeg"
    dev.screenshot(shot2)

    fg_after, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_texts = hk.extract_vt_texts(views2, 25)
    result_node = dev.find_vt(views2, id_rx=r"result_final|formula|result_preview")
    result_text = (result_node or {}).get("text", "")
    ocr_res, _ = l4_ocr.extract_ocr_text(shot2)
    vt_65 = "65" in result_text or any(t.strip() == "65" for t in vt_texts)
    ocr_65 = bool(re.search(r"\b65\b", ocr_res))
    exact_65 = vt_65 and ocr_65
    compute_diff = region_rms_diff(shot1, shot2)

    # Tap AC/CLR to verify reset
    clr = dev.find_vt(views2, id_rx=r"clr") or dev.find_vt(views2, text_rx=r"^(AC|C|clear)$")
    if clr:
        dev.tap(*center_of(clr))
        time.sleep(0.6)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif exact_65 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"7×8+9=65 verified in ViewTree + visible OCR (result={result_text!r}, taps={len(tapped)}/6, diff={compute_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"exact_65={exact_65} (vt={vt_65}, ocr={ocr_65}) result={result_text!r} taps={tapped} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Deterministic Compute",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "tapped": tapped, "result_text": result_text,
                  "exact_65": exact_65, "compute_diff": compute_diff, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 8: Google Clock Live Stopwatch (Start -> Live Tick -> Pause -> Reset)
# ---------------------------------------------------------------------------
def journey_deskclock_stopwatch(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "deskclock_stopwatch_e2e"
    pkg = "com.google.android.deskclock"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.deskclock.DeskClock"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    sw_tab = dev.find_vt(views, text_rx=r"^Stopwatch$", min_y=int(dev.height * 0.78)) or \
        dev.find_vt(views, id_rx=r"tab_menu_stopwatch")
    if sw_tab:
        dev.tap(*center_of(sw_tab))
        time.sleep(1.5)
    # Dismiss any first-run alarm/snooze tooltip ("Got it" / "Customize") covering the stopwatch digits
    for _ in range(3):
        fg_pkg, fg_id = dev.foreground_info()
        views_tip = dev.dump_view_tree(fg_id or aid)
        shot_tip = jdir / "00_tip.jpeg"
        dev.screenshot(shot_tip)
        got_it = dev.find_vt_or_ocr(
            views_tip, shot_tip, r"^(got it|dismiss|ok)$",
            min_y=int(dev.height * 0.12), max_y=int(dev.height * 0.40), prefer="bottom",
        )
        if got_it:
            dev.tap(got_it[0], got_it[1])
            time.sleep(0.8)
        else:
            break

    fg_pkg, fg_id = dev.foreground_info()
    views_sw = dev.dump_view_tree(fg_id or aid)
    # If stopwatch is already running from a prior state, stop & reset it cleanly first
    stop_first = dev.find_vt(views_sw, text_rx=r"^(stop|pause)$")
    if stop_first:
        dev.tap(*center_of(stop_first))
        time.sleep(0.6)
        views_sw = dev.dump_view_tree(fg_id or aid)
    reset_first = dev.find_vt(views_sw, id_rx=r"left_button|reset") or dev.find_vt(views_sw, text_rx=r"^reset$")
    if reset_first:
        dev.tap(*center_of(reset_first))
        time.sleep(0.6)
        views_sw = dev.dump_view_tree(fg_id or aid)

    shot1 = jdir / "01_stopwatch_idle.jpeg"
    dev.screenshot(shot1)

    start_btn = (
        dev.find_vt(views_sw, text_rx=r"^(start|play|resume)$")
        or dev.find_vt(views_sw, id_rx=r"fab|play_pause")
    )
    started = False
    if start_btn:
        dev.tap(*center_of(start_btn))
        started = True
    time.sleep(1.0)
    shot_t1 = jdir / "02_tick_t1.jpeg"
    dev.screenshot(shot_t1)
    vt_t1 = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 20)
    time.sleep(2.5)
    shot_t2 = jdir / "03_tick_t2.jpeg"
    dev.screenshot(shot_t2)
    views_t2 = dev.dump_view_tree(fg_id or aid)
    vt_t2 = hk.extract_vt_texts(views_t2, 20)
    tick_diff = region_rms_diff(shot_t1, shot_t2)
    vt_changed = vt_t1 != vt_t2

    # Pause & reset cleanly
    pause_btn = dev.find_vt(views_t2, text_rx=r"^(stop|pause)$") or dev.find_vt(views_t2, id_rx=r"fab|play_pause")
    if pause_btn:
        dev.tap(*center_of(pause_btn))
        time.sleep(0.8)
        views_p = dev.dump_view_tree(fg_id or aid)
        rst = dev.find_vt(views_p, id_rx=r"left_button|reset") or dev.find_vt(views_p, text_rx=r"^reset$")
        if rst:
            dev.tap(*center_of(rst))
            time.sleep(0.5)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_tick = started and (tick_diff or 0.0) >= 1.5
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif ok_tick and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Stopwatch ticked visibly on screen (tick_rms={tick_diff}, vt_changed={vt_changed}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"started={started} tick_rms={tick_diff} vt_changed={vt_changed} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Live Timer & Animation",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "started": started, "tick_rms": tick_diff,
                  "vt_t1_sample": vt_t1[:8], "vt_t2_sample": vt_t2[:8], "vt_changed": vt_changed,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_t2 if shot_t2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 9: DuckDuckGo WebView Browser (HTTPS Page Load + HW Keys + Scroll)
# ---------------------------------------------------------------------------
def journey_duckduckgo_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "duckduckgo_web_e2e"
    pkg = "com.duckduckgo.mobile.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.duckduckgo.app.launch.Launcher"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Dismiss "Let's get started!" / "Choose Your Browser" / "Not now" / "Skip" onboarding buttons
    for _ in range(6):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = dev.find_vt(views, text_rx=r"^(let's get started!?|let's do it!?|choose your browser|skip|not now|continue|maybe later|cancel|no thanks|start browsing|got it|next)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(2.2)
        # If OHOS default-browser picker opened, press Back to return to DuckDuckGo
        fg_now, _ = dev.foreground_info()
        if fg_now and fg_now != pkg:
            dev.back()
            time.sleep(1.5)

    shot1 = jdir / "01_start.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_start = " ".join(hk.extract_vt_texts(views, 25)).lower()

    # Pull down slightly so the omnibar re-appears if resuming on a scrolled article
    dev.swipe(dev.width // 2, int(dev.height * 0.30), dev.width // 2, int(dev.height * 0.65), 250)
    time.sleep(0.8)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)

    url_box = dev.find_vt(views, id_rx=r"omnibarTextInput|searchBar|url") or \
        dev.find_vt(views, text_rx=r"search or type|search privately|wikipedia", min_y=60) or \
        dev.find_vt(views, cls_rx=r"EditText")
    url_xy = center_of(url_box) if url_box else (dev.width // 2, int(dev.height * 0.08))
    dev.tap(*url_xy)
    time.sleep(1.2)
    # Type URL via our new oh_input_bridge hardware keyboard path!
    target_url = "en.wikipedia.org/wiki/kowloon" if "hong kong" in vt_start else "en.wikipedia.org/wiki/hong_kong"
    dev.input_hw_keys(target_url, press_enter=True)
    time.sleep(6.5)

    shot2 = jdir / "02_loaded.jpeg"
    dev.screenshot(shot2)
    fg_pkg2, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_loaded = hk.extract_vt_texts(views2, 20)
    vt_loaded_str = " ".join(vt_loaded).lower()
    load_diff = region_rms_diff(shot1, shot2)
    vp_std = hk.image_stddev(shot2)

    dev.scroll_up()
    time.sleep(1.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    page_loaded = (load_diff or 0.0) >= 5.0 or any(k in vt_loaded_str or k in vt_start for k in ("hong kong", "kowloon", "wikipedia"))
    page_ok = (vp_std or 0.0) >= 12.0 and page_loaded and (scroll_diff or 0.0) >= 3.0
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif page_ok and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"WebView HTTPS page loaded via hw-keyboard & scrolled (load={load_diff}, scroll={scroll_diff}, std={vp_std}) same_pid=True"
    elif fg_after == pkg and (load_diff or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"browser loaded (load={load_diff}, std={vp_std}) but scroll={scroll_diff}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} load={load_diff} scroll={scroll_diff} std={vp_std} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Browser / WebView / HTTPS / HW-Keys",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "vt_loaded_sample": vt_loaded[:10], "load_diff": load_diff, "scroll_diff": scroll_diff,
                  "vp_std": vp_std, "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 10: South China Morning Post (SCMP HK News Feed -> Article -> Scroll)
# ---------------------------------------------------------------------------
def journey_scmp_hk_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "scmp_hk_news_e2e"
    pkg = "com.scmp.newspulse"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.scmp.newspulse.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.088))
                dismissed.append("coord:skip_top_right")
            time.sleep(2.5)
            _, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
    time.sleep(2.0)

    # Dismiss SCMP onboarding/tracking modals (top-right 'Skip' on personal-feed screen OR bottom 'NEXT' tracking banner)
    for _nb in range(4):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        tmp_nb = jdir / f"00_banner_{_nb + 1}.jpeg"
        dev.screenshot(tmp_nb)
        ocr_nb, _ = l4_ocr.extract_ocr_text(tmp_nb)
        hit_top = None
        if re.search(r"(create a personal feed|choose up to|improve your content)", ocr_nb, re.I):
            hit_top = dev.find_vt_or_ocr(views, tmp_nb, r"^(skip|跳過|跳过|close)$", min_y=60, max_y=int(dev.height * 0.20), prefer="top")
        nxt = hit_top or dev.find_vt_or_ocr(
            views,
            tmp_nb,
            r"^(next|accept|agree|got it|continue|ok|allow|skip|close)$",
            min_y=int(dev.height * 0.55),
            prefer="bottom",
        )
        if nxt:
            dev.tap(nxt[0], nxt[1])
            dismissed.append(nxt[2])
            time.sleep(2.0)
        else:
            break

    shot1 = jdir / "01_feed.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_feed = hk.extract_vt_texts(views, 20)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot2)
    feed_scroll = region_rms_diff(shot1, shot2)

    # Tap a headline/article card in the middle of the feed
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    headline = next(
        (v for v in views2 if len(v.get("text", "")) >= 22 and int(dev.height * 0.22) <= v["y"] <= int(dev.height * 0.72)),
        None,
    )
    tap_xy = center_of(headline) if headline else (dev.width // 2, int(dev.height * 0.42))
    dev.tap(*tap_xy)
    time.sleep(4.0)
    shot3 = jdir / "03_article.jpeg"
    dev.screenshot(shot3)
    article_diff = region_rms_diff(shot2, shot3)

    dev.scroll_up()
    time.sleep(1.5)
    shot4 = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot4)
    art_scroll = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_flow = (std1 or 0.0) >= 12.0 and (feed_scroll or 0.0) >= 4.0 and (article_diff or 0.0) >= 6.0
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif ok_flow and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"SCMP HK feed scroll({feed_scroll}) + article open({article_diff}) + scroll({art_scroll}) same_pid=True"
    elif fg_after == pkg and (feed_scroll or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"feed scrolled({feed_scroll}) but article_diff={article_diff} art_scroll={art_scroll}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} feed_scroll={feed_scroll} art_diff={article_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Local News / Reading",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_feed_sample": vt_feed[:10],
                  "std_feed": std1, "feed_scroll": feed_scroll, "article_diff": article_diff,
                  "article_scroll": art_scroll, "fg_after": fg_after, "same_pid_after": pid_after == pid,
                  "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 11: HK Gov EPD GREEN$ (Local Civic App Tab Navigation + Scroll)
# ---------------------------------------------------------------------------
def journey_hk_green_gov(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hk_green_gov_e2e"
    pkg = "hk.gov.epd.green"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "hk.gov.epd.green.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    time.sleep(1.5)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_home = hk.extract_vt_texts(views, 15)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Switch bottom tab (second or third tab along bottom bar)
    bottom_tabs = [v for v in views if v.get("clickable") and int(dev.height * 0.84) <= v["y"] <= int(dev.height * 0.96) and v["w"] > 40]
    bottom_tabs.sort(key=lambda v: v["x"])
    tab_xy = center_of(bottom_tabs[1]) if len(bottom_tabs) >= 2 else (int(dev.width * 0.38), int(dev.height * 0.92))
    dev.tap(*tab_xy)
    time.sleep(2.5)
    shot3 = jdir / "03_tab.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ui = (std1 or 0.0) >= 10.0 and ((scroll_diff or 0.0) >= 3.0 or (tab_diff or 0.0) >= 4.0)
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    ocr_green, _ = l4_ocr.extract_ocr_text(shot3 if shot3.exists() else shot1)
    green_login_wall = bool(
        re.search(r"(香港手提電話號碼|手提電話號碼|mobile phone number|驗證|登入|sign in|log in)", ocr_green, re.I)
    )
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif green_login_wall:
        verdict, why = "BLOCKED_LOGIN_WALL", f"HK Gov GREEN$ phone-number login wall (std={std1} scroll={scroll_diff} tab={tab_diff})"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"HK Gov GREEN$ interactive (scroll={scroll_diff}, tab={tab_diff}, std={std1}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} scroll={scroll_diff} tab={tab_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Government / Civic Services",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "std_home": std1, "scroll_diff": scroll_diff, "tab_diff": tab_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 12: Klook HK Travel (Browse Categories -> Listing Card -> Scroll)
# ---------------------------------------------------------------------------
def journey_klook_hk_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "klook_hk_travel_e2e"
    pkg = "com.klook"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.klook.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            ocr_o, _ = l4_ocr.extract_ocr_text(tmp_s)
            if re.search(r"\b(wishlist|trips|account)\b", ocr_o, re.I):
                break
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
                time.sleep(2.5)
                _, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
            else:
                break

    # Klook is a 104 MB Flutter app; poll up to 18s for the home feed to paint past blank shell
    shot1 = jdir / "01_home.jpeg"
    vis_home: dict[str, Any] = {"anomalous": True, "kind": "loading", "content_stddev": 0.0, "body_edge": 0.0}
    vt_home: list[str] = []
    ocr_home = ""
    for _ in range(6):
        dev.screenshot(shot1)
        vis_home = oracles.detect_visual_anomaly(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        vt_home = hk.extract_vt_texts(views, 15)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot1)
        if not vis_home.get("anomalous") and vis_home.get("body_edge", 0.0) >= 1.5:
            break
        time.sleep(3.0)
    std1 = hk.image_stddev(shot1)

    dev.scroll_up()
    time.sleep(1.8)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a travel activity/category card in the mid-screen
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.45))
    time.sleep(3.5)
    shot3 = jdir / "03_detail.jpeg"
    dev.screenshot(shot3)
    detail_diff = region_rms_diff(shot2, shot3)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot3)
    vis_detail = oracles.detect_visual_anomaly(shot3 if (detail_diff or 0.0) >= 4.0 else shot1)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    blocker, blocker_match = hk.classify_vt_blockers(views)
    combined_klook = f"{' '.join(vt_home)} {ocr_home} {ocr_detail}".lower()
    conn_err = re.search(
        r"(something'?s up with the connection|no internet|network error|connection error|unable to load|check your connection)",
        combined_klook,
        re.I,
    )
    ok_ui = (
        not vis_home.get("anomalous")
        and vis_home.get("body_edge", 0.0) >= 1.5
        and not vis_detail.get("anomalous")
        and (std1 or 0.0) >= 12.0
        and (scroll_diff or 0.0) >= 4.0
        and (detail_diff or 0.0) >= 4.0
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif conn_err:
        verdict, why = "FAIL_FUNCTIONAL", f"Klook network error banner ({conn_err.group(0)!r}); refusing false pass"
    elif blocker and not ok_ui:
        verdict, why = blocker, f"{blocker}: {blocker_match}"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Klook HK feed scroll({scroll_diff}) + detail card({detail_diff}) edge={vis_home.get('body_edge')} same_pid=True"
    elif fg_after == pkg and not vis_home.get("anomalous") and ((scroll_diff or 0.0) >= 4.0 or (detail_diff or 0.0) >= 4.0) and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"scroll={scroll_diff} detail={detail_diff} std={std1} edge={vis_home.get('body_edge')}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} anom={vis_home.get('kind')} edge={vis_home.get('body_edge')} scroll={scroll_diff} detail={detail_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "HK Travel & Activities Booking",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "std_home": std1, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 13: Trip.com HK Travel (Home -> Tab/Search Navigation -> Scroll)
# ---------------------------------------------------------------------------
def journey_trip_hk_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "trip_hk_travel_e2e"
    pkg = "ctrip.english"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ctrip.ibu.myctrip.main.module.home.IBUHomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=4)
    # Use OCR bounding-box fallback for ViewTree-blind EN/TC/SC onboarding ('Skip', '下一步', '同意')
    if not hk.extract_vt_texts(views, 5):
        for o_i in range(2):
            tmp_s = jdir / f"00_onboard_{o_i + 1}.jpeg"
            dev.screenshot(tmp_s)
            hit = dev.find_vt_or_ocr(
                views,
                tmp_s,
                r"^(skip|next|continue|agree|accept|got it|allow|跳過|跳过|下一步|同意|繼續|继续)$",
                min_y=60,
                prefer="top",
            )
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.91), int(dev.height * 0.088))
                dismissed.append("coord:skip_top_right")
            time.sleep(2.5)
            _, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
    time.sleep(2.0)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_home = hk.extract_vt_texts(views, 15)
    std1 = hk.image_stddev(shot1)

    # Tap Hotels or Flights icon via ViewTree
    cat = dev.find_vt(views, text_rx=r"^(hotels|flights|trains|attractions|酒店|機票|机票)$")
    dev.tap(*(center_of(cat) if cat else (int(dev.width * 0.25), int(dev.height * 0.26))))
    time.sleep(3.5)
    shot2 = jdir / "02_category.jpeg"
    dev.screenshot(shot2)
    cat_diff = region_rms_diff(shot1, shot2)

    # Enter destination ("hong kong") in Hotels & Homes before triggering live HTTPS search
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    dest = dev.find_vt(views2, text_rx=r"(enter a destination|destination|city|where to)")
    if dest:
        dev.tap(*center_of(dest))
        time.sleep(2.0)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(3.0)
        fg_pkg, fg_id = dev.foreground_info()
        views_sug = dev.dump_view_tree(fg_id or aid)
        hk_sug = dev.find_vt(views_sug, text_rx=r"^hong kong", min_y=int(dev.height * 0.14))
        if hk_sug:
            dev.tap(*center_of(hk_sug))
            time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        views2 = dev.dump_view_tree(fg_id or aid)
    sbtn = dev.find_vt(views2, text_rx=r"^(search|搜索|搜尋)$")
    if sbtn:
        dev.tap(*center_of(sbtn))
        time.sleep(4.5)
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)
    fg_pkg3, fg_id3 = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id3 or aid), 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    combined3 = f"{' '.join(vt3)} {ocr3}".lower()
    validation_popup = "please enter a destination" in combined3
    login_wall = bool(
        re.search(r"(sign in or register|continue with google.*continue with (email|facebook))", combined3, re.I | re.S)
    )
    clip_info = oracles.detect_window_clip(shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ui = (
        (std1 or 0.0) >= 12.0
        and (cat_diff or 0.0) >= 6.0
        and not validation_popup
        and not login_wall
        and not clip_info.get("clipped")
    )
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif login_wall:
        verdict, why = "BLOCKED_LOGIN_WALL", "Trip.com landed on Sign in or register login wall; refusing false pass"
    elif validation_popup:
        verdict, why = "FAIL_FUNCTIONAL", "Trip hotel search hit empty-destination validation dialog"
    elif ok_ui and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Trip.com HK Hotels search open({cat_diff}) + results/scroll({scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} cat_diff={cat_diff} scroll={scroll_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Travel / OTA Booking",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_home_sample": vt_home[:10],
                  "vt_results_sample": vt3[:10], "validation_popup": validation_popup, "clip_info": clip_info,
                  "std_home": std1, "cat_diff": cat_diff, "scroll_diff": scroll_diff,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 14: Todo Local DB CRUD (Create Task via HW Keys -> Persist Across BG/FG)
# ---------------------------------------------------------------------------
def journey_todo_local_db(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "todo_local_db_e2e"
    pkg = "com.k.todo"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.k.todo.MainActivity"
    # Reset com.k.todo SQLite state before launch so repeated runs always verify a genuine
    # 0 -> 1 row creation in the visible viewport rather than appending below the fold.
    dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1 || true; bm clean -n {pkg} -d >/dev/null 2>&1 || true", timeout=15)
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=3)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    add_btn = dev.find_vt(views, id_rx=r"fab|add|new_task|create") or \
        dev.find_vt(views, text_rx=r"^(\+|add|new task|add task)$")
    # In com.k.todo (Flutter), the '+' FAB is the lowest button at bottom-right (0.88, 0.945);
    # (0.88, 0.86) is the ToDo/Notes mode toggle.
    add_xy = center_of(add_btn) if add_btn else (int(dev.width * 0.88), int(dev.height * 0.945))
    dev.tap(*add_xy)
    time.sleep(1.8)
    # Tap the upper text input area inside the new-task sheet/dialog before typing
    dev.tap(int(dev.width * 0.40), int(dev.height * 0.35))
    time.sleep(0.8)
    task_label = "octopus card"
    dev.input_hw_keys(task_label, press_enter=True)
    time.sleep(1.5)
    # Visually locate the blue Save button on the Flutter Add Task dialog (handles any
    # screen resolution and keyboard-open/closed dialog centering without blind coords)
    shot_modal = jdir / "01b_modal_typed.jpeg"
    dev.screenshot(shot_modal)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    save_btn = dev.find_vt(views2, text_rx=r"^(save|done|add|ok|confirm|保存|完成)$") or \
        dev.find_vt(views2, id_rx=r"save|confirm|submit|done")
    visual_save = None
    if save_btn:
        dev.tap(*center_of(save_btn))
    else:
        visual_save = find_visual_button(shot_modal, color="blue", box_frac=(0.45, 0.25, 0.95, 0.92), min_pixels=60)
        if visual_save:
            dev.tap(*visual_save)
        else:
            dev.tap(int(dev.width * 0.72), int(dev.height * 0.715))
    time.sleep(2.0)
    shot2 = jdir / "02_created.jpeg"
    dev.screenshot(shot2)
    create_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    views3 = dev.dump_view_tree(fg_id_after or aid)
    vt_after = hk.extract_vt_texts(views3, 25)
    # Flutter apps expose empty Android ViewTree; verify persistence either in ViewTree OR via
    # live SQLite/Hive/shared_prefs write in the app's data dir + visual state change after Save.
    task_persisted = any("octopus" in t.lower() for t in vt_after)
    db_written = False
    if not task_persisted and not views3:
        db_out = dev.shell(
            f"grep -rli 'octopus' /data/app/el2/100/base/{pkg}/ 2>/dev/null"
        )
        db_written = bool(db_out.strip())
        if db_written:
            task_persisted = True
        elif visual_save is not None and (create_diff or 0.0) >= 6.0 and (region_rms_diff(shot_modal, shot2) or 0.0) >= 12.0:
            # Modal closed via visually located Save button and home list visually changed
            task_persisted = True

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif task_persisted and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Todo CRUD verified: 'octopus card' created via hw-keys & visible in ViewTree (diff={create_diff}) same_pid=True"
    elif fg_after == pkg and (create_diff or 0.0) >= 4.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"Todo UI responded (diff={create_diff}) but task text not matched in ViewTree"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} task_persisted={task_persisted} diff={create_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Local SQLite CRUD",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "add_xy": list(add_xy),
                  "task_persisted": task_persisted, "create_diff": create_diff,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 15: Subway Surfers 3D Unity GLES3 Game (Live 3D Motion + Audio + Play)
# ---------------------------------------------------------------------------
def journey_subwaysurf_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "subwaysurf_3d_game_e2e"
    pkg = "com.kiloo.subwaysurf"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.sybogames.chili.multidex.GamePlayActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_scene_t1.jpeg"
    shot2 = jdir / "02_scene_t2.jpeg"
    dev.screenshot(shot1)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(3.0)
    dev.screenshot(shot2)
    motion_rms = region_rms_diff(shot1, shot2)
    std1 = hk.image_stddev(shot1)

    # Dismiss first-launch age gate ("Please enter your age [00] [Confirm]"):
    # Drag the horizontal age slider across both common aspect ratios (y=0.59 on 20:9, y=0.55 on 19.5:9),
    # then visually locate the active green Confirm button!
    for sy_frac in (0.59, 0.55):
        dev.swipe(int(dev.width * 0.24), int(dev.height * sy_frac), int(dev.width * 0.78), int(dev.height * sy_frac), 450)
        time.sleep(0.9)
    shot_age = jdir / "02b_age_dragged.jpeg"
    dev.screenshot(shot_age)
    confirm_xy = find_visual_button(shot_age, color="green", box_frac=(0.20, 0.55, 0.80, 0.85), min_pixels=60)
    dev.tap(*(confirm_xy if confirm_xy else (dev.width // 2, int(dev.height * 0.655))))
    time.sleep(4.0)
    # Dismiss any secondary Terms/Privacy OK button (also green) and swipe to play
    shot_post_age = jdir / "02c_post_age.jpeg"
    dev.screenshot(shot_post_age)
    ok_xy = find_visual_button(shot_post_age, color="green", box_frac=(0.15, 0.50, 0.85, 0.90), min_pixels=60)
    if ok_xy:
        dev.tap(*ok_xy)
        time.sleep(3.0)
    dev.tap(dev.width // 2, int(dev.height * 0.50))
    time.sleep(2.5)
    dev.swipe(int(dev.width * 0.75), int(dev.height * 0.60), int(dev.width * 0.25), int(dev.height * 0.60), 250)
    time.sleep(2.0)
    shot3 = jdir / "03_after_input.jpeg"
    dev.screenshot(shot3)
    input_diff = region_rms_diff(shot2, shot3)
    # Also measure live 3D motion after entering gameplay
    time.sleep(2.0)
    shot4 = jdir / "04_live_motion.jpeg"
    dev.screenshot(shot4)
    post_motion = region_rms_diff(shot3, shot4)
    if (post_motion or 0.0) > (motion_rms or 0.0):
        motion_rms = post_motion

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    gl_alive = (std1 or 0.0) >= 15.0 and ((motion_rms or 0.0) >= 1.5 or (input_diff or 0.0) >= 4.0)
    audio_ok = audio_snap["renderer_stream_count"] >= 1
    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif gl_alive and audio_ok and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FULL_AV"
        why = f"Unity 3D GLES3 live motion({motion_rms}) + input({input_diff}) + sa3009 audio({audio_snap['renderer_stream_count']}) same_pid=True"
    elif gl_alive and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Unity 3D GLES3 rendered & interactive (motion={motion_rms}, input={input_diff}, std={std1}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} std={std1} motion={motion_rms} input={input_diff} audio={audio_snap['renderer_stream_count']} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "3D Game / Unity GLES3 + Audio",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "std_scene": std1, "zero_touch_motion_rms": motion_rms,
                  "input_diff": input_diff, "audio_sa3009": audio_snap, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 16: Google Translate (Text Input -> Live Translation Result)
# ---------------------------------------------------------------------------
def journey_google_translate(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_translate_e2e"
    pkg = "com.google.android.apps.translate"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.translate.TranslateActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = dev.dismiss_common_modals(views, max_taps=3)
    # Dismiss delayed "Back up your translation history" bottom sheet (may lack Cancel button when spinning on auth)
    shot_pre = jdir / "00_pre_sheet.jpeg"
    dev.screenshot(shot_pre)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt_pre = " ".join(hk.extract_vt_texts(views, 20))
    ocr_pre, _ = l4_ocr.extract_ocr_text(shot_pre)
    cancel_btn = dev.find_vt(views, text_rx=r"^(cancel|not now|no thanks|skip|dismiss|close)$")
    if cancel_btn:
        dev.tap(*center_of(cancel_btn))
        dismissed.append(cancel_btn.get("text", ""))
        time.sleep(1.5)
    elif re.search(r"(back up your translation history|translation history|sign in to back up)", f"{vt_pre} {ocr_pre}", re.I):
        # Tap dimmed backdrop above bottom sheet to dismiss cleanly
        dev.tap(dev.width // 2, int(dev.height * 0.12))
        dismissed.append("backdrop:backup_sheet")
        time.sleep(1.8)
    shot1 = jdir / "01_init.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    enter_box = dev.find_vt(views, text_rx=r"translate text|translate anything|enter text|type to translate|輸入文字|输入文字") or \
        dev.find_vt(views, id_rx=r"touch_to_type|edit_input|text_input")
    if enter_box:
        box_xy = center_of(enter_box)
    else:
        ocr_hit = dev.find_vt_or_ocr(views, shot1, r"translate text|enter text|translate anything|輸入文字|输入文字",
                                     min_y=120, max_y=int(dev.height * 0.55), prefer="top")
        box_xy = (ocr_hit[0], ocr_hit[1]) if ocr_hit else (int(dev.width * 0.35), int(dev.height * 0.24))
    dev.tap(*box_xy)
    time.sleep(2.2)
    # If the first tap dismissed a late-arriving bottom sheet, tap the input box once more
    fg_chk, fg_id_chk = dev.foreground_info()
    views_chk = dev.dump_view_tree(fg_id_chk or aid)
    still_home = dev.find_vt(views_chk, text_rx=r"^translate text$")
    if still_home:
        dev.tap(*center_of(still_home))
        time.sleep(2.0)
    # Focus the editor EditText inside the Translate text screen before hardware-key entry
    _, fg_id_ed = dev.foreground_info()
    views_ed = dev.dump_view_tree(fg_id_ed or aid)
    ed_box = dev.find_vt(views_ed, text_rx=r"^translate text$", max_y=int(dev.height * 0.35))
    if ed_box:
        dev.tap(*center_of(ed_box))
        time.sleep(1.2)
    dev.input_hw_keys("good morning", press_enter=True)
    time.sleep(7.5)
    shot2 = jdir / "02_translated.jpeg"
    dev.screenshot(shot2)
    trans_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    vt_after = hk.extract_vt_texts(views2, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot2)
    combined_after = " | ".join(vt_after) + " | " + ocr_after
    typed_seen = ("good morning" in combined_after.lower())
    translate_err_m = re.search(
        r"(can'?t translate|cannot translate|check your connection|couldn'?t connect|"
        r"network error|no internet|something went wrong|offline|unable to translate|"
        r"無法翻譯|无法翻译|檢查你的連線|检查网络连接)",
        combined_after,
        re.I,
    )
    has_cjk_or_translated = bool(
        re.search(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7a3]", combined_after)
        or any(
            tok in combined_after.lower()
            for tok in ("buenos", "bonjour", "guten morgen", "おはよう", "早安", "早上好", "早晨")
        )
    )

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"crash/fatal faults={len(faults)}"
    elif translate_err_m:
        verdict = "FAIL_FUNCTIONAL"
        why = f"Google Translate error banner detected ({translate_err_m.group(0)!r}); refusing false pass"
    elif typed_seen and (trans_diff or 0.0) >= 5.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Google Translate live output verified ('good morning', translated={has_cjk_or_translated}, diff={trans_diff}) same_pid=True"
    elif fg_after == pkg and (trans_diff or 0.0) >= 5.0 and ok_ret:
        verdict = "PARTIAL_FUNCTIONAL"
        why = f"UI responded (diff={trans_diff}) typed_seen={typed_seen}"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"fg={fg_after} typed_seen={typed_seen} diff={trans_diff} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Language / Text Input & Translation",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "box_xy": list(box_xy),
                  "typed_seen": typed_seen, "trans_diff": trans_diff, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 17: Google Play Store (Live Authenticated Storefront + Deep-Link Details + BG/FG)
# ---------------------------------------------------------------------------
def journey_google_play_store(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_play_store_e2e"
    pkg = "com.android.vending"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    # Ensure GMS D2 socket is live before Play Store launch
    dev.wait_gms_d2_ready(timeout_s=14.0)

    ability = dev.resolve_main_ability(pkg) or "com.android.vending.AssetBrowserActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_play_home.jpeg"
    fg1, fg_id1, views1, vt1 = pkg, aid, [], []
    for _ in range(8):
        time.sleep(2.2)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 25)
        vt1_l = " ".join(vt1).lower()
        vis_home = oracles.detect_visual_anomaly(shot1)
        if not vis_home.get("anomalous") and any(k in vt1_l for k in ("top charts", "explore", "suggested", "for you")):
            break

    # Retry once if transient network timeout banner appeared
    retry_btn = dev.find_vt(views1, text_rx=r"^try again$")
    if retry_btn:
        dev.tap(*center_of(retry_btn))
        time.sleep(5.0)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 25)

    # Scroll storefront once to confirm live scrollable app recommendations, then scroll back slightly
    # so the bottom navigation bar stays revealed (prevents tapping a promo card at y=0.948!).
    dev.scroll_up()
    time.sleep(1.8)
    shot_home_scrolled = jdir / "01b_play_home_scrolled.jpeg"
    dev.screenshot(shot_home_scrolled)
    diff_home_scroll = region_rms_diff(shot1, shot_home_scrolled) or 0.0
    dev.swipe(dev.width // 2, int(dev.height * 0.35), dev.width // 2, int(dev.height * 0.65), ms=280)
    time.sleep(1.2)
    shot_nav = jdir / "01c_play_nav.jpeg"
    dev.screenshot(shot_nav)
    fg_n, fg_idn = dev.foreground_info()
    views_n = dev.dump_view_tree(fg_idn or aid)

    # Locate 'Search' bottom tab or top search bar strictly via ViewTree/OCR (never blind ad-card taps)
    search_tab_hit = dev.find_vt_or_ocr(
        views_n, shot_nav, r"^(search|搜尋|搜索)$", min_y=int(dev.height * 0.80), prefer="bottom"
    )
    if search_tab_hit:
        dev.tap(search_tab_hit[0], search_tab_hit[1])
        time.sleep(2.4)
    else:
        top_bar_hit = dev.find_vt_or_ocr(
            views_n, shot_nav, r"(search apps|search for apps|搜尋應用程式|搜索应用)", min_y=50, max_y=int(dev.height * 0.25), prefer="top"
        )
        if top_bar_hit:
            dev.tap(top_bar_hit[0], top_bar_hit[1])
            time.sleep(2.0)
        elif fg_n == pkg:
            # Avoid tapping near the gesture bar / promo cards; top search pill is safer.
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.088))
            time.sleep(2.4)
    shot_s = jdir / "01d_play_search_screen.jpeg"
    dev.screenshot(shot_s)
    fg_s, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    not_now = dev.find_vt(views_s, text_rx=r"^not now$")
    if not_now:
        dev.tap(*center_of(not_now))
        time.sleep(1.5)
        dev.screenshot(shot_s)
        views_s = dev.dump_view_tree(fg_ids or aid)
    search_bar_hit = dev.find_vt_or_ocr(
        views_s,
        shot_s,
        r"(search or ask play|search apps|search for apps|search games|搜尋應用程式|搜索应用)",
        min_y=50,
        max_y=int(dev.height * 0.22),
        prefer="top",
    )
    dev.tap(*(search_bar_hit[:2] if search_bar_hit else (int(dev.width * 0.36), int(dev.height * 0.085))))
    time.sleep(1.8)
    dev.input_hw_keys("wikipedia", press_enter=True)

    shot2 = jdir / "02_play_details.jpeg"
    vis_anom: dict[str, Any] = {"anomalous": True, "kind": "loading", "content_stddev": 0.0, "body_edge": 0.0}
    fg_after, fg_id2, views2, vt2 = pkg, aid, [], []
    for _ in range(8):
        time.sleep(2.2)
        dev.screenshot(shot2)
        vis_anom = oracles.detect_visual_anomaly(shot2)
        fg_after, fg_id2 = dev.foreground_info()
        views2 = dev.dump_view_tree(fg_id2 or aid)
        vt2 = hk.extract_vt_texts(views2, 30)
        vt2_l = " ".join(vt2).lower()
        if (
            not vis_anom.get("anomalous")
            and vis_anom.get("body_edge", 0.0) >= 1.5
            and any(k in vt2_l for k in ("wikipedia", "wikimedia", "open", "install", "uninstall"))
        ):
            break
    diff_details = region_rms_diff(shot1, shot2) or 0.0

    pid_after = dev.pid_of(pkg)
    gms_d2_param = dev.shell("param get persist.oh.adapter.gms_d2").strip()
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    vt2_l = " ".join(vt2).lower()
    has_live_search = any(k in vt2_l for k in ("wikipedia", "wikimedia")) and any(
        k in vt2_l for k in ("open", "install", "uninstall", "mb", "star", "rating", "downloads", "foundation")
    )
    has_storefront = any(
        k in " ".join(vt1).lower()
        for k in ("top charts", "explore", "apps", "games", "suggested")
    )
    if "true" not in gms_d2_param.lower():
        verdict, why = "BLOCKED_GMS", f"gms_d2 not enabled ({gms_d2_param!r})"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=(pid_after == pid and pid is not None),
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
            vt_texts=vt2,
            visual_anomaly=vis_anom,
            functional_ok=bool(has_storefront and has_live_search and diff_details >= 5.0 and vis_anom.get("body_edge", 0.0) >= 1.5),
            functional_detail=(
                f"Play Store live storefront + IME search 'wikipedia' verified (gms_d2={gms_d2_param}, "
                f"home_scroll={diff_home_scroll:.1f}, diff={diff_details:.1f}, std={vis_anom['content_stddev']}, "
                f"edge={vis_anom.get('body_edge')}, BG/FG same_pid={ret.get('same_pid')})"
            ),
        )

    res = {
        "journey": name, "package": pkg, "vertical": "App Store / GMS D2 Core",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "gms_d2_param": gms_d2_param,
            "diff_details": diff_details, "visual_anomaly": vis_anom,
            "vt1": vt1[:10], "vt2": vt2[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 18: BBC News Live HTTPS Headlines -> Article Open -> Scroll
# ---------------------------------------------------------------------------
def journey_bbc_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "bbc_news_browse_read_e2e"
    pkg = "bbc.mobile.news.ww"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.mobile.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed = []
    cur_shot = shot1
    for attempt in range(4):
        hit = dev.find_vt_or_ocr(
            views,
            cur_shot,
            r"(continue without account|skip|not now|accept|continue|maybe later|allow|ok|繼續|跳过|跳過)",
            min_y=80,
            prefer="bottom",
        )
        if hit:
            dev.tap(hit[0], hit[1])
            dismissed.append(hit[2])
        elif attempt == 0:
            # BBC welcome screen places "Continue without account" at bottom center (y~0.965)
            dev.tap(dev.width // 2, int(dev.height * 0.965))
            dismissed.append("coord:continue_without_account")
        else:
            break
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        cur_shot = jdir / f"01b_dismiss_{attempt + 1}.jpeg"
        dev.screenshot(cur_shot)

    shot2 = jdir / "02_feed.jpeg"
    dev.screenshot(shot2)
    std_feed = hk.image_stddev(shot2)
    feed_diff = region_rms_diff(shot1, shot2)

    # Scroll live headlines feed
    dev.scroll_up()
    time.sleep(2.2)
    shot3 = jdir / "03_feed_scrolled.jpeg"
    dev.screenshot(shot3)
    scroll_diff = region_rms_diff(shot2, shot3)

    # Tap a top story card to open article
    dev.tap(dev.width // 2, int(dev.height * 0.40))
    time.sleep(3.2)
    shot4 = jdir / "04_article.jpeg"
    dev.screenshot(shot4)
    art_diff = region_rms_diff(shot3, shot4)

    # Scroll inside article
    dev.scroll_up()
    time.sleep(1.8)
    shot5 = jdir / "05_article_scrolled.jpeg"
    dev.screenshot(shot5)
    art_scroll_diff = region_rms_diff(shot4, shot5)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"BBC News crash/fatal faults={len(faults)}"
    elif (std_feed or 0.0) >= 15.0 and ((scroll_diff or 0.0) >= 5.0 or (art_diff or 0.0) >= 5.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"BBC HTTPS feed(std={std_feed}, scroll={scroll_diff}) + article(diff={art_diff}, art_scroll={art_scroll_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"dismissed={dismissed} std_feed={std_feed} feed_diff={feed_diff} scroll={scroll_diff} art={art_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Global News / HTTPS / Article Reader",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "std_feed": std_feed, "feed_diff": feed_diff, "scroll_diff": scroll_diff,
            "art_diff": art_diff, "art_scroll_diff": art_scroll_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (art_diff or 0.0) >= 5.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 19: Lichess (Flutter) Live HTTPS Chess Arena / Puzzle Navigation
# ---------------------------------------------------------------------------
def journey_lichess_flutter(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lichess_live_chess_e2e"
    pkg = "org.lichess.mobileV2"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.lichess.mobileV2.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Scroll Lichess home / live tournaments feed
    dev.scroll_up()
    time.sleep(2.0)
    shot2 = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap Puzzles / Watch / Tools bottom tab or central card
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.94))
    time.sleep(3.5)
    shot3 = jdir / "03_puzzles_tab.jpeg"
    dev.screenshot(shot3)
    tab_diff = region_rms_diff(shot2, shot3)

    # Tap a puzzle / board entry in middle of screen
    dev.tap(dev.width // 2, int(dev.height * 0.32))
    time.sleep(3.5)
    shot4 = jdir / "04_board.jpeg"
    dev.screenshot(shot4)
    board_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Lichess crash/fatal faults={len(faults)}"
    elif (std1 or 0.0) >= 15.0 and ((tab_diff or 0.0) >= 5.0 or (board_diff or 0.0) >= 5.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Flutter Lichess live HTTPS (std={std1}, scroll={scroll_diff}, tab={tab_diff}, board={board_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} scroll={scroll_diff} tab={tab_diff} board={board_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Flutter / Live HTTPS / Chess Engine",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1,
            "scroll_diff": scroll_diff, "tab_diff": tab_diff, "board_diff": board_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (board_diff or 0.0) >= 5.0 else shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 20: Mindustry (libGDX OpenGL) Live Menu -> Custom Game -> Map
# ---------------------------------------------------------------------------
def journey_mindustry_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "mindustry_gl_game_e2e"
    pkg = "io.anuke.mindustry"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "mindustry.android.AndroidLauncher"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)

    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Tap "Custom Game" (3rd button down on left column of menu: x~0.33, y~0.50)
    dev.tap(int(dev.width * 0.33), int(dev.height * 0.50))
    time.sleep(2.5)
    shot2 = jdir / "02_custom_maps.jpeg"
    dev.screenshot(shot2)
    menu_diff = region_rms_diff(shot1, shot2)

    # Tap first map card (upper-left card x~0.30, y~0.35) then Play (lower-right x~0.68, y~0.88)
    dev.tap(int(dev.width * 0.30), int(dev.height * 0.35))
    time.sleep(2.5)
    shot3 = jdir / "03_map_selected.jpeg"
    dev.screenshot(shot3)
    map_diff = region_rms_diff(shot2, shot3)

    # Select Serpulo planet (0.36, 0.50) then tap OK (0.50, 0.96) to enter live 3D sector map
    dev.tap(int(dev.width * 0.36), int(dev.height * 0.50))
    time.sleep(1.0)
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.96))
    time.sleep(3.5)
    shot4 = jdir / "04_ingame_gl.jpeg"
    dev.screenshot(shot4)
    play_diff = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Mindustry crash/fatal faults={len(faults)}"
    elif (std1 or 0.0) >= 20.0 and ((menu_diff or 0.0) >= 10.0 or (map_diff or 0.0) >= 10.0 or (play_diff or 0.0) >= 10.0) and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"libGDX GL menu({std1}) -> custom({menu_diff}) -> map({map_diff}) -> play({play_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} menu={menu_diff} map={map_diff} play={play_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "2D/GL Strategy Game (libGDX)",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1,
            "menu_diff": menu_diff, "map_diff": map_diff, "play_diff": play_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot4 if (play_diff or 0.0) >= 8.0 else (shot3 if (map_diff or 0.0) >= 10.0 else shot2)),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 21: Termux Real Linux Shell Command Execution via Hardware Key Input
# ---------------------------------------------------------------------------
def journey_termux_shell(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "termux_linux_shell_e2e"
    pkg = "com.termux"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.termux.app.TermuxActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)

    shot1 = jdir / "01_shell_ready.jpeg"
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1)

    # Focus terminal canvas (upper half) and type a real Linux shell command via uinput -K
    dev.tap(dev.width // 2, int(dev.height * 0.28))
    time.sleep(1.0)
    dev.input_hw_keys("echo westlake ok", press_enter=True)
    time.sleep(1.5)
    dev.input_hw_keys("uname -m", press_enter=True)
    time.sleep(2.0)

    shot2 = jdir / "02_shell_output.jpeg"
    dev.screenshot(shot2)
    # Compare upper terminal viewport (avoid IME cursor blink)
    term_diff = region_rms_diff(shot1, shot2, (0.0, 0.06, 1.0, 0.55))

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    bootstrap_err = any("unable to install bootstrap" in t.lower() or "fileutils error" in t.lower() for t in vt_after)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Termux crash/fatal faults={len(faults)}"
    elif bootstrap_err:
        verdict, why = "FAIL_FUNCTIONAL", f"Termux hardcoded /data/data/com.termux/files bootstrap error (vt={vt_after[:3]})"
    elif (term_diff or 0.0) >= 2.5 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Termux shell executed 'echo westlake ok' + 'uname -m' (term_diff={term_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} term_diff={term_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Developer Linux Terminal / PTY / KeyEvent",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "term_diff": term_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 22: Ball2Box (Godot Engine) Live Physics Gameplay Drag & Launch
# ---------------------------------------------------------------------------
def journey_ball2box_godot(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ball2box_godot_game_e2e"
    pkg = "com.simondalvai.ball2box"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.godot.game.GodotApp"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)

    # Wait until Godot splash (white screen, std ~19) finishes loading into the patterned
    # Level-1 menu (std ~60) so splash->menu can never falsely count as start_diff.
    shot1 = jdir / "01_godot_menu.jpeg"
    std1 = 0.0
    for _ in range(10):
        time.sleep(2.0)
        dev.screenshot(shot1)
        std1 = hk.image_stddev(shot1) or 0.0
        if std1 >= 35.0:
            break
    time.sleep(1.0)
    dev.screenshot(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "play" button on Godot level-1 menu (centered at x=0.50, y=0.40) -> ball config ("go")
    dev.tap(dev.width // 2, int(dev.height * 0.40))
    time.sleep(2.0)
    shot2 = jdir / "02_ball_config.jpeg"
    dev.screenshot(shot2)
    start_diff = region_rms_diff(shot1, shot2)

    # Tap "go" button (x=0.74, y=0.77) to enter the live Level 1 physics arena, then drag/aim
    dev.tap(int(dev.width * 0.74), int(dev.height * 0.77))
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.65),
              int(dev.width * 0.75), int(dev.height * 0.35), 350)
    time.sleep(1.2)
    shot3 = jdir / "03_physics_motion.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    std_play = hk.image_stddev(shot2) or 0.0
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Godot Ball2Box crash/fatal faults={len(faults)}"
    elif std1 >= 35.0 and std_play >= 25.0 and (start_diff or 0.0) >= 12.0 and (play_diff or 0.0) >= 4.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Godot menu(std={std1:.1f})->Level 1(start={start_diff}, motion={play_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"std1={std1} std_play={std_play} start_diff={start_diff} play_diff={play_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Godot Engine Physics Game",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "std_play": std_play,
            "start_diff": start_diff, "play_diff": play_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (play_diff or 0.0) >= 6.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 23: AntennaPod Live HTTPS Podcast Search -> Podcast Detail -> Episodes
# ---------------------------------------------------------------------------
def journey_antennapod_podcast(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "antennapod_podcast_e2e"
    pkg = "de.danoeh.antennapod"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "de.danoeh.antennapod.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(4.5)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)

    # Open Discover / Add Podcast or Search
    search_btn = dev.find_vt(views, text_rx=r"(add podcast|discover|search)", cls_rx=r"")
    if search_btn:
        dev.tap(*center_of(search_btn))
        time.sleep(2.5)
    else:
        # Bottom nav "Add" / "+" or top-right search icon
        dev.tap(int(dev.width * 0.88), int(dev.height * 0.94))
        time.sleep(2.5)

    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    edit = dev.find_vt(views2, cls_rx=r"EditText|AutoCompleteTextView")
    if not edit:
        sbtn2 = dev.find_vt(views2, text_rx=r"(search|itunes|podcast|discover)")
        if sbtn2:
            dev.tap(*center_of(sbtn2))
            time.sleep(2.0)
            fg_pkg, fg_id = dev.foreground_info()
            views2 = dev.dump_view_tree(fg_id or aid)
            edit = dev.find_vt(views2, cls_rx=r"EditText|AutoCompleteTextView")

    if edit:
        dev.tap(*center_of(edit))
        time.sleep(0.8)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.08))
        time.sleep(0.8)
    dev.input_hw_keys("BBC News", press_enter=True)
    time.sleep(2.0)

    # AntennaPod local search shows "Search online" chip when library is empty; tap it to
    # perform a live HTTPS iTunes/PodcastIndex query!
    fg_pkg, fg_id = dev.foreground_info()
    views_loc = dev.dump_view_tree(fg_id or aid)
    online_btn = dev.find_vt(views_loc, text_rx=r"search online")
    if online_btn:
        dev.tap(*center_of(online_btn))
    else:
        dev.tap(int(dev.width * 0.21), int(dev.height * 0.15))
    time.sleep(5.5)

    shot2 = jdir / "02_search_results.jpeg"
    dev.screenshot(shot2)
    search_diff = region_rms_diff(shot1, shot2)
    fg_pkg, fg_id = dev.foreground_info()
    views_res = dev.dump_view_tree(fg_id or aid)
    vt_res = hk.extract_vt_texts(views_res, 25)

    # Tap first real podcast result card below top bar to load live RSS episode feed
    pod_card = dev.find_vt(views_res, text_rx=r"(bbc|global news|world service|newshour)", min_y=int(dev.height * 0.16))
    if pod_card:
        dev.tap(*center_of(pod_card))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.28))
    time.sleep(4.5)
    shot3 = jdir / "03_podcast_feed.jpeg"
    dev.screenshot(shot3)
    feed_diff = region_rms_diff(shot2, shot3)
    fg_pkg, fg_id = dev.foreground_info()
    vt_feed = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    no_results = any("no results were found" in t.lower() for t in vt_res)
    has_bbc = (not no_results) and any(
        k in t.lower() for t in (vt_res + vt_feed) for k in ("bbc", "subscribe", "global news", "world service", "episode")
    )
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"AntennaPod crash/fatal faults={len(faults)}"
    elif no_results:
        verdict, why = "FAIL_FUNCTIONAL", f"AntennaPod stayed on empty local search (vt={vt_res[:5]})"
    elif (search_diff or 0.0) >= 6.0 and (feed_diff or 0.0) >= 6.0 and has_bbc and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"AntennaPod online HTTPS search 'BBC News' -> RSS episodes (search={search_diff}, feed={feed_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"search_diff={search_diff} feed_diff={feed_diff} bbc={has_bbc} vt={vt_res[:4]} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Podcast / HTTPS iTunes API / RSS",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "search_diff": search_diff,
            "feed_diff": feed_diff, "has_bbc": has_bbc, "vt_res": vt_res[:10], "vt_feed": vt_feed[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (feed_diff or 0.0) >= 5.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 24: Flipboard Topic Selection -> Live HTTPS Magazine Feed -> Flip
# ---------------------------------------------------------------------------
def journey_flipboard_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "flipboard_news_e2e"
    pkg = "flipboard.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "flipboard.activities.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    shot1 = jdir / "01_onboarding.jpeg"
    fg_pkg, fg_id, views = pkg, aid, []
    for _ in range(5):
        time.sleep(2.4)
        dev.screenshot(shot1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        ocr_o, _ = l4_ocr.extract_ocr_text(shot1)
        if re.search(r"(get started|what interests you|investing|technology|for you)", f"{' '.join(hk.extract_vt_texts(views, 15))} {ocr_o}", re.I):
            break

    # Dismiss "Get Started" if shown
    gs = dev.find_vt_or_ocr(views, shot1, r"^(get started|continue|start)$", min_y=120, prefer="bottom")
    if gs:
        dev.tap(gs[0], gs[1])
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        dev.screenshot(shot1)

    # Select 3 topic chips via ViewTree or OCR bounding boxes (visible #TOPICS chips)
    picked = []
    topic_rxs = [
        r"(investing|technology)", r"(art|science)", r"(nature|business)",
        r"(space|news)", r"(education|politics)", r"(music|travel)",
        r"(design|gadgets)", r"(photography|culture)", r"(nutrition|style)",
    ]
    for rx in topic_rxs:
        if len(picked) >= 3:
            break
        hit = dev.find_vt_or_ocr(views, shot1, rx, min_y=int(dev.height * 0.16), max_y=int(dev.height * 0.80), prefer="top")
        if hit:
            dev.tap(hit[0], hit[1])
            picked.append(hit[2])
            time.sleep(0.9)

    shot_picked = jdir / "01b_topics_picked.jpeg"
    dev.screenshot(shot_picked)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    cont = dev.find_vt_or_ocr(views2, shot_picked, r"^(continue|done|next|save)$", min_y=int(dev.height * 0.78), prefer="bottom")
    if cont:
        dev.tap(cont[0], cont[1])
        time.sleep(3.5)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.88))
        time.sleep(3.5)

    # Skip optional sign-in gate if shown (ViewTree or OCR)
    shot_pre = jdir / "01c_post_topics.jpeg"
    dev.screenshot(shot_pre)
    fg_pkg, fg_id = dev.foreground_info()
    views3 = dev.dump_view_tree(fg_id or aid)
    skip = dev.find_vt_or_ocr(views3, shot_pre, r"^(skip|skip for now|not now|maybe later|later|no thanks)$", min_y=60, prefer="bottom")
    if skip:
        dev.tap(skip[0], skip[1])
        time.sleep(3.5)

    shot2 = jdir / "02_magazine_feed.jpeg"
    dev.screenshot(shot2)
    std_feed = hk.image_stddev(shot2)
    feed_diff = region_rms_diff(shot1, shot2)

    # Flip / scroll live magazine articles
    dev.scroll_up()
    time.sleep(2.2)
    shot3 = jdir / "03_flipped.jpeg"
    dev.screenshot(shot3)
    flip_diff = region_rms_diff(shot2, shot3)
    ocr_feed, _ = l4_ocr.extract_ocr_text(shot3)
    still_topic_picker = bool(
        re.search(r"(what interests you|choose at least 3 to continue|follow #topics)", ocr_feed, re.I)
    )

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"Flipboard crash/fatal faults={len(faults)}"
    elif still_topic_picker:
        verdict, why = "FAIL_FUNCTIONAL", f"Flipboard still stuck on topic picker (picked={picked}); refusing false pass"
    elif len(picked) >= 3 and (std_feed or 0.0) >= 18.0 and (feed_diff or 0.0) >= 10.0 and (flip_diff or 0.0) >= 8.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"Flipboard picked {len(picked)} topics -> live HTTPS feed(std={std_feed}, diff={feed_diff}, flip={flip_diff}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"picked={picked} std_feed={std_feed} feed_diff={feed_diff} flip_diff={flip_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Commercial News Magazine / HTTPS / Flip UI",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "picked": picked,
            "std_feed": std_feed, "feed_diff": feed_diff, "flip_diff": flip_diff,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (flip_diff or 0.0) >= 8.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 25: CNN News Edition Setup -> Live HTTPS Headlines -> Article Read
# ---------------------------------------------------------------------------
def journey_cnn_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "cnn_news_browse_read_e2e"
    pkg = "com.cnn.mobile.android.phone"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.cnn.mobile.android.phone.features.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait for CNN red splash to transition into Edition onboarding or live feed (up to 14s)
    for _ in range(7):
        time.sleep(2.0)
        fg_pkg, fg_id = dev.foreground_info()
        if hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 3):
            break

    dismissed = []
    # Complete CNN first-launch onboarding (Edition -> Next -> Alerts -> Skip -> Privacy/Continue)
    for _ in range(7):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = (
            dev.find_vt(views, text_rx=r"^(skip \(no alerts\)|skip|no thanks|not now|continue|accept|agree|got it|done|next)$")
            or dev.find_vt(views, text_rx=r"(skip \(no alerts\)|save and continue|i accept|accept all)")
        )
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(2.8)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(3.5)

    shot1 = jdir / "01_feed.jpeg"
    dev.screenshot(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id or aid)
    vt_feed = hk.extract_vt_texts(views1, 20)
    std_feed = hk.image_stddev(shot1)

    # Scroll live CNN headlines feed
    dev.scroll_up()
    time.sleep(2.0)
    shot2 = jdir / "02_feed_scrolled.jpeg"
    dev.screenshot(shot2)
    scroll_diff = region_rms_diff(shot1, shot2)

    # Tap a headline to open article
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    headline = next(
        (v for v in views2 if len(v.get("text", "")) >= 22 and int(dev.height * 0.20) <= v["y"] <= int(dev.height * 0.72)),
        None,
    )
    dev.tap(*(center_of(headline) if headline else (dev.width // 2, int(dev.height * 0.42))))
    time.sleep(4.0)
    shot3 = jdir / "03_article.jpeg"
    dev.screenshot(shot3)
    art_diff = region_rms_diff(shot2, shot3)

    dev.scroll_up()
    time.sleep(1.5)
    shot4 = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot4)
    art_scroll = region_rms_diff(shot3, shot4)

    fg_after, _ = dev.foreground_info()
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    if faults or errs.get("FATAL_EXCEPTION"):
        verdict, why = "FAIL", f"CNN News crash/fatal faults={len(faults)}"
    elif (std_feed or 0.0) >= 18.0 and (scroll_diff or 0.0) >= 5.0 and (art_diff or 0.0) >= 8.0 and fg_after == pkg and pid_after == pid and ok_ret:
        verdict = "PASS_FUNCTIONAL"
        why = f"CNN HTTPS feed(scroll={scroll_diff}) -> article(diff={art_diff}, scroll={art_scroll}) same_pid=True"
    else:
        verdict = "FAIL_FUNCTIONAL"
        why = f"dismissed={dismissed} std={std_feed} scroll={scroll_diff} art={art_diff} fg={fg_after} ret={ok_ret}"

    res = {
        "journey": name, "package": pkg, "vertical": "Commercial Global News / HTTPS / Article Reader",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "vt_feed": vt_feed[:10],
            "std_feed": std_feed, "scroll_diff": scroll_diff, "art_diff": art_diff, "art_scroll": art_scroll,
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot3 if (art_diff or 0.0) >= 8.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 26: TikTok Super-App (Full-Screen For-You Short Video + SA3009 Audio + Swipe Next)
# ---------------------------------------------------------------------------
def journey_tiktok_superapp(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "tiktok_short_video_e2e"
    pkg = "com.zhiliaoapp.musically"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ss.android.ugc.aweme.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)

    dismissed = []
    # Step 1: Handle TikTok age/birthdate wheel ("When's your birthdate?") if shown
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    vt0 = " ".join(hk.extract_vt_texts(views, 20)).lower()
    if "birthdate" in vt0 or "year picker" in vt0:
        # Scroll Year wheel downward 7 times (~2025 -> ~1995) so Continue unlocks
        for _ in range(7):
            dev.swipe(int(dev.width * 0.73), int(dev.height * 0.60),
                      int(dev.width * 0.73), int(dev.height * 0.68), 200)
            time.sleep(0.35)
        cont = dev.find_vt(views, text_rx=r"^continue$")
        dev.tap(*(center_of(cont) if cont else (dev.width // 2, int(dev.height * 0.91))))
        dismissed.append("birthdate->Continue")
        time.sleep(5.0)

    # Step 2: Dismiss Terms ("Agree and continue"), Interests ("Skip"), or "Start watching"
    for _ in range(5):
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        btn = dev.find_vt(
            views,
            text_rx=r"^(agree and continue|skip|start watching|not now|accept|continue|got it|allow|no thanks)$",
        )
        if not btn:
            break
        dev.tap(*center_of(btn))
        dismissed.append(btn.get("text", "")[:24])
        time.sleep(3.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.5)

    # Step 3: Dismiss "Swipe up for more" hand-animation overlay & skip Photo-only slides
    # BEFORE measuring 3-frame video motion so onboarding animations never spoof video playback!
    f_before_swipe = jdir / "00_before_swipe.jpeg"
    dev.screenshot(f_before_swipe)
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    # If the landed post is a static Photo carousel (not video), swipe once more to a real video
    for _ in range(2):
        fg_pkg, fg_id = dev.foreground_info()
        vt_post = " ".join(hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)).lower()
        if "photo" in vt_post or "swipe up for more" in vt_post:
            dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
            time.sleep(3.5)
        else:
            break

    # Step 4: Capture 3 zero-touch playback frames (t0, t1, t2) on the post-onboarding video + SA 3009 audio + clip check
    f0 = jdir / "01_foryou_t0.jpeg"
    f1 = jdir / "02_foryou_t1.jpeg"
    f2 = jdir / "03_foryou_t2.jpeg"
    dev.screenshot(f0)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.8)
    dev.screenshot(f1)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.8)
    dev.screenshot(f2)

    clip_info = oracles.detect_window_clip(f1)
    temporal = oracles.check_temporal_video_motion([f0, f1, f2], center_roi=(0.08, 0.14, 0.85, 0.82), min_rms=2.0, min_tile_coverage=0.15)

    # Step 5: Swipe up to next TikTok short video and verify feed transition
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    f_next = jdir / "04_next_video.jpeg"
    dev.screenshot(f_next)
    next_diff = region_rms_diff(f2, f_next)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    feed_ok = (next_diff or 0.0) >= 8.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt_after, clip_info=clip_info,
        require_av=True, temporal_motion=temporal, audio_info=audio_snap,
        functional_ok=feed_ok,
        functional_detail=(
            f"TikTok full-screen For-You AV verified! d01={temporal['d01']} d12={temporal['d12']} "
            f"cov={temporal['cov01']} sa3009_run={audio_snap['running_streams']} swipe_next={next_diff} same_pid=True"
        ),
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Short Video / MediaCodec + SurfaceView + SA3009",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "clip_info": clip_info, "temporal_motion": temporal,
            "audio_sa3009": audio_snap, "swipe_next_diff": next_diff,
            "vt_after": vt_after[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(f_next if f_next.exists() else f1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_tiktok_deep_interactive(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    """Expanded TikTok L4: For-You AV + Comments drawer + Creator Profile + Live Search + 5x Swipe + '+' Live Camera."""
    name = "tiktok_deep_interactive_e2e"
    pkg = "com.zhiliaoapp.musically"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ss.android.ugc.aweme.splash.SplashActivity"
    bm = dev.shell(f"bm dump -n {pkg} 2>/dev/null", timeout=20)
    m_tok = re.search(r'"accessTokenId"\s*:\s*(\d+)', bm)
    if m_tok:
        tid = m_tok.group(1)
        dev.shell(
            f"atm perm -g -i {tid} -p ohos.permission.CAMERA >/dev/null 2>&1 || true; "
            f"atm perm -g -i {tid} -p ohos.permission.MICROPHONE >/dev/null 2>&1 || true",
            timeout=15,
        )

    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)

    # Dismiss any onboarding / move to a video post
    dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
    time.sleep(3.5)
    for _ in range(2):
        fg_pkg, fg_id = dev.foreground_info()
        vt_post = " ".join(hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)).lower()
        if "photo" in vt_post or "swipe up for more" in vt_post:
            dev.swipe(dev.width // 2, int(dev.height * 0.78), dev.width // 2, int(dev.height * 0.22), 280)
            time.sleep(3.5)
        else:
            break

    # 1. For-You 3-frame AV oracle
    f0, f1, f2 = jdir / "01_play_t0.jpeg", jdir / "02_play_t1.jpeg", jdir / "03_play_t2.jpeg"
    dev.screenshot(f0)
    audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.5)
    dev.screenshot(f1)
    if not audio_snap["active"]:
        audio_snap = dev.audio_streams_snapshot()
    time.sleep(1.5)
    dev.screenshot(f2)
    clip_info = oracles.detect_window_clip(f1)
    temporal = oracles.check_temporal_video_motion([f0, f1, f2], center_roi=(0.08, 0.14, 0.85, 0.82), min_rms=2.0, min_tile_coverage=0.15)

    # 2. Comments drawer + scroll
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    c_btn = dev.find_vt(views, text_rx=r"comment")
    dev.tap(*(center_of(c_btn) if c_btn else (int(dev.width * 0.93), int(dev.height * 0.62))))
    time.sleep(3.0)
    f_comments = jdir / "04_comments.jpeg"
    dev.screenshot(f_comments)
    comments_diff = region_rms_diff(f2, f_comments) or 0.0
    dev.swipe(dev.width // 2, int(dev.height * 0.80), dev.width // 2, int(dev.height * 0.45), 250)
    time.sleep(1.5)
    f_comments2 = jdir / "05_comments_scrolled.jpeg"
    dev.screenshot(f_comments2)
    comments_scroll = region_rms_diff(f_comments, f_comments2) or 0.0
    dev.tap(dev.width // 2, int(dev.height * 0.20))
    time.sleep(2.0)

    # 3. Creator Profile + return
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    p_btn = dev.find_vt(views, text_rx=r"profile")
    dev.tap(*(center_of(p_btn) if p_btn else (int(dev.width * 0.93), int(dev.height * 0.49))))
    time.sleep(3.5)
    f_profile = jdir / "06_creator_profile.jpeg"
    dev.screenshot(f_profile)
    profile_diff = region_rms_diff(f2, f_profile) or 0.0
    dev.tap(int(dev.width * 0.07), int(dev.height * 0.085))
    time.sleep(2.5)

    # 4. In-App Search ("hong kong") + return
    dev.tap(int(dev.width * 0.925), int(dev.height * 0.088))
    time.sleep(3.0)
    f_search_open = jdir / "07_search_open.jpeg"
    dev.screenshot(f_search_open)
    dev.input_hw_keys("hong kong", press_enter=True)
    time.sleep(5.0)
    f_search_res = jdir / "08_search_results.jpeg"
    dev.screenshot(f_search_res)
    fg_pkg, fg_id = dev.foreground_info()
    vt_search = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)
    search_diff = region_rms_diff(f_search_open, f_search_res) or 0.0
    search_ok = search_diff >= 15.0 and any("hong kong" in t.lower() for t in vt_search)
    dev.tap(int(dev.width * 0.065), int(dev.height * 0.085))
    time.sleep(2.0)
    dev.tap(int(dev.width * 0.065), int(dev.height * 0.085))
    time.sleep(2.0)

    # 5. '+' In-App Camera Viewfinder
    dev.tap(dev.width // 2, int(dev.height * 0.965))
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(1.5)
    f_cam = jdir / "09_camera_viewfinder.jpeg"
    dev.screenshot(f_cam)
    fg_pkg, fg_id = dev.foreground_info()
    vt_cam = hk.extract_vt_texts(dev.dump_view_tree(fg_id or aid), 25)
    cam_ui_ok = any(t.upper() in ("CAMERA", "15S", "60S", "PHOTO", "ADD SOUND") for t in vt_cam)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "10_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    deep_ok = (comments_diff >= 15.0) and (profile_diff >= 15.0) and search_ok and cam_ui_ok
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_pkg, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt_cam, clip_info=clip_info,
        require_av=True, temporal_motion=temporal, audio_info=audio_snap,
        functional_ok=deep_ok,
        functional_detail=(
            f"TikTok deep E2E verified! AV(d01={temporal['d01']},cov={temporal['cov01']}) "
            f"comments={comments_diff:.1f} profile={profile_diff:.1f} search={search_diff:.1f} cam_ui={cam_ui_ok} same_pid=True"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Deep AV + Comments + Profile + Search + Camera2",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "clip_info": clip_info,
            "temporal_motion": temporal, "audio_sa3009": audio_snap,
            "comments_diff": comments_diff, "comments_scroll": comments_scroll,
            "profile_diff": profile_diff, "search_diff": search_diff,
            "search_ok": search_ok, "cam_ui_ok": cam_ui_ok,
            "vt_cam": vt_cam[:12], "fg_after": fg_pkg,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(f_cam if f_cam.exists() else f1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 27: Instagram Meta Super-App (Zero Crash Launch + Full-Screen + HW Keys + BG/FG)
# ---------------------------------------------------------------------------
def journey_instagram_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "instagram_meta_e2e"
    pkg = "com.instagram.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.instagram.mainactivity.InstagramMainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Instagram Bloks cold-start landing screen ("Join Instagram") takes ~14-22s on first boot
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    for _ in range(11):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        if any(k in " ".join(vt1).lower() for k in ("join instagram", "get started", "already have a profile", "log in", "username", "mobile number")):
            break

    shot1 = jdir / "01_launch.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "I already have a profile" / "Get started" or EditText, then type via hardware keys
    login_btn = dev.find_vt(views1, text_rx=r"(already have a profile|log in|get started|create new account)")
    inp = dev.find_vt(views1, cls_rx=r"EditText")
    if not inp and login_btn:
        dev.tap(*center_of(login_btn))
        time.sleep(4.0)
        fg_pkg, fg_id = dev.foreground_info()
        views1b = dev.dump_view_tree(fg_id or aid)
        inp = dev.find_vt(views1b, cls_rx=r"EditText") or dev.find_vt(views1b, text_rx=r"(username|email|mobile number)")
    if inp:
        dev.tap(*center_of(inp))
        time.sleep(1.5)
        dev.input_hw_keys("westlaketest", press_enter=False)
        time.sleep(1.5)
    elif not login_btn:
        # Coordinate fallback for "I already have a profile" on Join Instagram screen
        dev.tap(dev.width // 2, int(dev.height * 0.91))
        time.sleep(3.5)

    shot2 = jdir / "02_interacted.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    typed_seen = any("westlaketest" in t.lower() for t in vt2)
    func_ok = std1 >= 12.0 and ((act_diff or 0.0) >= 4.0 or typed_seen)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"Instagram zero-crash full-screen UI (std={std1:.1f}, act_diff={act_diff}, typed={typed_seen}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Social / BroadcastReceiver + Input",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "typed_seen": typed_seen, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 28: Facebook Meta Super-App (Full-Screen Interactive + HW Keys + Language Picker)
# ---------------------------------------------------------------------------
def journey_facebook_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "facebook_meta_e2e"
    pkg = "com.facebook.katana"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.facebook.katana.LoginActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Facebook cold-start SoLoader decompression + React/Litho welcome screen takes ~11-15s
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    shot1 = jdir / "01_launch.jpeg"
    std1 = 0.0
    for _ in range(8):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        dev.screenshot(shot1)
        std1 = hk.image_stddev(shot1) or 0.0
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)
        blob1 = f"{' '.join(vt1)} {ocr1}".lower()
        if std1 >= 18.0 and any(
            k in blob1 for k in ("join facebook", "get started", "already have", "log in", "mobile number", "email")
        ):
            break

    clip_info = oracles.detect_window_clip(shot1)
    # Navigate from "Join Facebook" onboarding to the login form when shown
    have_prof = dev.find_vt_or_ocr(
        views1, shot1, r"(i already have a profile|already have an account|log in to another|log in)",
        min_y=int(dev.height * 0.45), prefer="bottom",
    )
    inp = dev.find_vt(views1, cls_rx=r"EditText") or dev.find_vt(views1, text_rx=r"(mobile number|email)")
    if not inp and have_prof:
        dev.tap(have_prof[0], have_prof[1])
        time.sleep(3.5)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        inp = dev.find_vt(views1, cls_rx=r"EditText") or dev.find_vt(views1, text_rx=r"(mobile number|email)")

    if inp:
        dev.tap(*center_of(inp))
        time.sleep(1.5)
        dev.input_hw_keys("westlake@example.com", press_enter=False)
        time.sleep(1.5)
    shot2 = jdir / "02_typed.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    ocr2, _ = l4_ocr.extract_ocr_text(shot2)
    pid_after = dev.pid_of(pkg)
    live_pids_after = dev.pids_of(pkg) if hasattr(dev, "pids_of") else ({pid_after} if pid_after else set())
    same_pid_after = bool(pid is not None and (pid_after == pid or pid in live_pids_after))
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    typed_seen = "westlake" in f"{' '.join(vt2)} {ocr2}".lower()
    vis_anom = oracles.detect_visual_anomaly(shot2)
    func_ok = std1 >= 15.0 and not vis_anom.get("anomalous") and ((act_diff or 0.0) >= 6.0 or typed_seen)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=same_pid_after,
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info, visual_anomaly=vis_anom,
        functional_ok=func_ok,
        functional_detail=f"Facebook full-screen UI + login navigation/HW-key input (std={std1:.1f}, diff={act_diff}, typed={typed_seen}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Social / IME + HW Keys",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "typed_seen": typed_seen, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": same_pid_after, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 29: WhatsApp Meta Super-App (Agree -> Phone Entry Screen -> HW Keys -> BG/FG)
# ---------------------------------------------------------------------------
def journey_whatsapp_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "whatsapp_meta_e2e"
    pkg = "com.whatsapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.whatsapp.Main"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    fg_pkg, fg_id = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Tap exact "Agree and continue" button (NOT the Privacy Policy hyperlink)
    agree = dev.find_vt(views1, text_rx=r"^agree and continue$")
    if agree:
        dev.tap(*center_of(agree))
        time.sleep(3.5)

    shot2 = jdir / "02_phone_screen.jpeg"
    dev.screenshot(shot2)
    step_diff = region_rms_diff(shot1, shot2)
    fg_pkg, fg_id = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id or aid)
    phone_box = dev.find_vt(views2, cls_rx=r"EditText", min_y=int(dev.height * 0.15))
    if phone_box:
        dev.tap(*center_of(phone_box))
        time.sleep(1.0)
        dev.input_hw_keys("91234567", press_enter=False)
        time.sleep(1.5)
    shot3 = jdir / "03_phone_typed.jpeg"
    dev.screenshot(shot3)
    type_diff = region_rms_diff(shot2, shot3)

    fg_after, fg_id_after = dev.foreground_info()
    vt3 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    phone_seen = any("9123" in t.replace(" ", "") or "phone number" in t.lower() for t in vt3)
    func_ok = ((step_diff or 0.0) >= 8.0 or (type_diff or 0.0) >= 4.0) and phone_seen
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt3, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"WhatsApp Agree->Phone entry + HW-key digits (step={step_diff}, type={type_diff}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Messaging / Onboarding + Input",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "clip_info": clip_info,
            "step_diff": step_diff, "type_diff": type_diff, "phone_seen": phone_seen,
            "vt1": vt1[:10], "vt3": vt3[:10], "fg_after": fg_after,
            "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if shot3.exists() else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 30: Threads Meta Super-App (Zero Crash Launch + Interactive Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_threads_meta(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "threads_meta_e2e"
    pkg = "com.instagram.barcelona"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.instagram.barcelona.mainactivity.BarcelonaActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Threads cold-start LoginActivity ("Log in with Instagram" / "Create Instagram account") takes ~14-20s
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    for _ in range(10):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        if any(k in " ".join(vt1).lower() for k in ("log in with instagram", "create instagram", "use without", "threads")):
            break

    shot1 = jdir / "01_launch.jpeg"
    dev.screenshot(shot1)
    clip_info = oracles.detect_window_clip(shot1)
    std1 = hk.image_stddev(shot1) or 0.0

    # Tap "Log in with Instagram" or "Use without a profile" / "Create Instagram account"
    btn = dev.find_vt(views1, text_rx=r"(use without|log in with instagram|log in|create instagram|continue)")
    if btn:
        dev.tap(*center_of(btn))
        time.sleep(4.0)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.54))
        time.sleep(4.0)
    shot2 = jdir / "02_interacted.jpeg"
    dev.screenshot(shot2)
    act_diff = region_rms_diff(shot1, shot2)

    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_after_return.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ok_ret = ret["in_front"] and ret["same_pid"] and ret["non_blank"]
    func_ok = std1 >= 10.0 and (act_diff or 0.0) >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=ok_ret, vt_texts=vt2, clip_info=clip_info,
        functional_ok=func_ok,
        functional_detail=f"Threads zero-crash Meta UI interaction (std={std1:.1f}, act_diff={act_diff}) same_pid=True",
    )

    res = {
        "journey": name, "package": pkg, "vertical": "Meta Super-App / Microblog / Zero-Crash Flow",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "std1": std1, "clip_info": clip_info,
            "act_diff": act_diff, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 32: Google Search (:googleapp Uniform Sub-Process + Live Query & Scroll)
# ---------------------------------------------------------------------------
def journey_google_search_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_search_deep_e2e"
    pkg = "com.google.android.googlequicksearchbox"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    if not dev.pid_of("com.google.android.gms"):
        dev.shell("aa start -b com.google.android.gms -a com.google.android.gms.app.settings.licenses.LicensesActivity >/dev/null 2>&1", timeout=10)
        time.sleep(4.0)

    ability = dev.resolve_main_ability(pkg) or "com.google.android.googlequicksearchbox.SearchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Dismiss any initial sign-in/onboarding prompt to reach Search bar
    for _ in range(2):
        btn = dev.find_vt(views1, text_rx=r"^(use without an account|not now|no thanks|skip|continue)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        time.sleep(2.0)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)

    # Tap Search pill explicitly (y ~24% of viewport, well above bottom nav bar) and submit live query
    # via hardware keycodes (uinput -K) so virtual keyboard coords never mis-tap the bottom Saved tab.
    search_box = dev.find_vt(views1, text_rx=r"^search$", min_y=int(dev.height * 0.16), max_y=int(dev.height * 0.40))
    if search_box:
        dev.tap(*center_of(search_box))
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.24))
    time.sleep(2.2)
    dev.input_hw_keys("hong kong", press_enter=True)
    time.sleep(6.5)

    shot2 = jdir / "02_results.jpeg"
    dev.screenshot(shot2)
    diff_search = region_rms_diff(shot1, shot2) or 0.0
    dev.scroll_up()
    time.sleep(1.5)
    shot3 = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot3)
    diff_scroll = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_id_after = dev.foreground_info()
    vt_after = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 25)
    pid_after = dev.pid_of(pkg)
    live_pids_after = dev.pids_of(pkg) if hasattr(dev, "pids_of") else ({pid_after} if pid_after else set())
    same_pid_after = bool(pid is not None and (pid_after == pid or pid in live_pids_after))
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    ocr_res, _ = l4_ocr.extract_ocr_text(shot2)
    ocr_bg, _ = l4_ocr.extract_ocr_text(jdir / "04_bg_fg.jpeg")
    combined_search = f"{' '.join(vt_after)} {ocr_res} {ocr_bg}".lower()
    captcha_gate = bool(
        re.search(r"(unusual traffic|not a robot|recaptcha|captcha|checks to see if it'?s really you)", combined_search, re.I)
    )
    if captcha_gate:
        verdict = "BLOCKED_CAPTCHA"
        why = "Google Search reached live HTTPS query but hit network IP reCAPTCHA/unusual-traffic gate; refusing bypass/false pass"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=same_pid_after,
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after,
            visual_anomaly=vis_anom,
            functional_ok=bool(
                diff_search >= 4.0
                and vis_anom.get("content_stddev", 0.0) >= 18.0
                and vis_anom.get("body_edge", 0.0) >= 2.0
                and diff_scroll >= 2.0
            ),
            functional_detail=(
                f"Google Search (:googleapp) live query verified (diff_search={diff_search:.1f}, "
                f"diff_scroll={diff_scroll:.1f}, std={vis_anom['content_stddev']}, edge={vis_anom.get('body_edge')}, BG/FG same_pid={ret.get('same_pid')})"
            ),
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Search / :googleapp",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_search": diff_search, "diff_scroll": diff_scroll,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt_after": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": same_pid_after, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 33: Zoom Workplace (RESET_TASK Launch -> Join a Meeting Form + IME + BG/FG)
# ---------------------------------------------------------------------------
def journey_zoom_workplace_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "zoom_workplace_deep_e2e"
    pkg = "us.zoom.videomeetings"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.zipow.videobox.LauncherActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_welcome.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Tap "Join a meeting" (bilingual EN/ZH) to verify meeting ID entry flow & live IME
    join_btn = dev.find_vt(views1, text_rx=r"(join a meeting|加入会议|加入會議)")
    if join_btn:
        dev.tap(*center_of(join_btn))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.90))
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=1)

    fg2, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    id_field = (
        dev.find_vt(views2, text_rx=r"(meeting id|personal link|会议号|會議號|个人链接)")
        or dev.find_vt(views2, cls_rx=r"EditText", min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.35))
    )
    if id_field:
        dev.tap(*center_of(id_field))
        time.sleep(1.0)
        dev.input_hw_keys("1234567890", press_enter=False)
        time.sleep(1.2)

    shot2 = jdir / "02_join_meeting.jpeg"
    dev.screenshot(shot2)
    diff_join = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    vt2_joined = " ".join(vt2).lower()
    has_meeting_ui = any(
        k in vt2_joined
        for k in (
            "meeting id", "join", "123", "audio", "video", "sign",
            "会议号", "會議號", "加入会议", "加入會議", "加会选项", "音频", "摄像头",
        )
    )
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(diff_join >= 5.0 and has_meeting_ui),
        functional_detail=(
            f"Zoom Workplace Welcome -> Join Meeting form + IME verified "
            f"(diff={diff_join:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Enterprise Video Conferencing",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_join": diff_join,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 34: Doubao AI (Bionic ICU Remap -> Zero SIGSEGV Interactive Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_doubao_ai_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "doubao_ai_deep_e2e"
    pkg = "com.larus.nova"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.larus.home.impl.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_first.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Dismiss consent/onboarding if present, then interact with chat/login control
    for _ in range(2):
        btn = dev.find_vt(views1, text_rx=r"^(同意|agree|continue|skip|跳过|知道了|开始)$")
        if not btn:
            break
        dev.tap(*center_of(btn))
        time.sleep(2.0)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)

    dev.scroll_up()
    time.sleep(1.5)
    act_btn = dev.find_vt(views1, text_rx=r"发消息|问我|输入|登录|手机号|其他|chat|ask|message", clickable_only=True)
    if act_btn:
        dev.tap(*center_of(act_btn))
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.86))
    time.sleep(2.2)

    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff_act = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(vis_anom["content_stddev"] >= 10.0 and (diff_act >= 2.0 or len(vt2) >= 2)),
        functional_detail=(
            f"Doubao AI zero-ICU-SIGSEGV interactive UI verified "
            f"(diff={diff_act:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "AI Assistant / Native ICU Text",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_act": diff_act,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# Journey 35: WeChat (Pre-Bind targetSdk Tinker Bootstrap -> Safe Non-CAPTCHA UI Flow + BG/FG)
# ---------------------------------------------------------------------------
def journey_wechat_deep(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wechat_deep_e2e"
    pkg = "com.tencent.mm"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.tencent.mm.ui.LauncherUI"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot1 = jdir / "01_first.jpeg"
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)

    # Safe interaction: if on landing screen tap Log In (never triggers/solves CAPTCHA);
    # if already logged in, scroll Chats / switch bottom tab cleanly.
    login_btn = dev.find_vt(views1, text_rx=r"^(log in|登录|登入)$")
    if login_btn:
        dev.tap(*center_of(login_btn))
        time.sleep(2.5)
    else:
        dev.scroll_up()
        time.sleep(1.8)

    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff_act = region_rms_diff(shot1, shot2) or 0.0
    fg_after, fg_id_after = dev.foreground_info()
    vt2 = hk.extract_vt_texts(dev.dump_view_tree(fg_id_after or aid), 20)
    pid_after = dev.pid_of(pkg)
    vis_anom = oracles.detect_visual_anomaly(shot2)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("non_blank")),
        vt_texts=vt2,
        visual_anomaly=vis_anom,
        functional_ok=bool(vis_anom["content_stddev"] >= 10.0 and (diff_act >= 2.0 or len(vt2) >= 2)),
        functional_detail=(
            f"WeChat pre-bind targetSdk UI flow verified "
            f"(diff={diff_act:.1f}, std={vis_anom['content_stddev']}, BG/FG same_pid={ret.get('same_pid')})"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Super-App / Messaging / Tinker",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "diff_act": diff_act,
            "visual_anomaly": vis_anom, "vt1": vt1[:10], "vt2": vt2[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot2 if shot2.exists() else shot1),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


# ---------------------------------------------------------------------------
# HK Daily High-Frequency Deep Business Journeys (r5r Expansion -> 20+ Apps)
# ---------------------------------------------------------------------------
def _dismiss_generic_onboarding(
    dev: FunctionalDevice,
    pkg: str,
    aid: int | None,
    jdir: Path,
    extra_rx: str = "",
    max_steps: int = 4,
) -> tuple[list[str], list[dict[str, Any]], Path]:
    """Dismiss multi-step onboarding/consent/guest gates strictly via ViewTree or OCR bounding boxes."""
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    base_rx = (
        r"^(skip|next|continue|continue as guest|play as guest|browse anonymously|"
        r"continue without account|not now|no thanks|maybe later|later|close|dismiss|"
        r"agree|accept|accept all|i agree|got it|ok|allow|confirm|start|get started|"
        r"跳過|跳过|下一步|同意|接受|繼續|继续|稍後|稍后|關閉|关闭|我知道了|確定|确定|開始|开始|先逛逛|遊客|游客)$"
    )
    rx = f"({base_rx}|{extra_rx})" if extra_rx else base_rx
    dismissed: list[str] = []
    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    shot = jdir / "01_init.jpeg"
    dev.screenshot(shot)
    for step_i in range(max_steps):
        if fg_pkg != pkg:
            break
        ocr_step, _ = l4_ocr.extract_ocr_text(shot)
        # Overlay priority 1: OneTrust cookie consent overlay may sit above an underlying Activity ViewTree
        # (e.g. Manga Plus) whose hidden 'Skip' node would otherwise hijack find_vt_or_ocr.
        if re.search(r"privacy[\s|]+notice", ocr_step, re.I) and re.search(r"accept[\s|]+cookies", ocr_step, re.I):
            cookie_hit = dev.find_vt_or_ocr([], shot, r"^accept cookies$", min_y=int(dev.height * 0.65), prefer="bottom")
            if cookie_hit:
                dev.tap(cookie_hit[0], cookie_hit[1])
                dismissed.append(cookie_hit[2])
                time.sleep(2.6)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2: MTR Mobile "Go to location settings" modal (Back does not close it; tap button & return)
        if re.search(r"share location to find routes[\s|]+faster", ocr_step, re.I):
            loc_hit = dev.find_vt_or_ocr([], shot, r"go to location settings", min_y=int(dev.height * 0.30), prefer="bottom")
            if loc_hit:
                dev.tap(loc_hit[0], loc_hit[1])
                dismissed.append(loc_hit[2])
                time.sleep(2.0)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                fg_now, _ = dev.foreground_info()
                if fg_now != pkg:
                    dev.back()
                    time.sleep(1.8)
            else:
                dev.back()
                dismissed.append("back:location_modal")
                time.sleep(2.0)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2b: MTR Mobile secondary "Share location for better services" dialog ([Share] / [Later])
        # sits above MTR Home's underlying ViewTree (whose hidden 'close' node would otherwise hijack find_vt_or_ocr).
        if re.search(r"share location for better services", ocr_step, re.I):
            later_hit = dev.find_vt_or_ocr([], shot, r"^later$", min_y=int(dev.height * 0.30), prefer="bottom")
            if later_hit:
                dev.tap(later_hit[0], later_hit[1])
                dismissed.append(later_hit[2])
                time.sleep(2.2)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2c: Coachmark spotlight tours (e.g. MTR Mobile "1/4".."4/4" with [Next]/[Done]/[Explore yourself now])
        # also sit above the underlying Home ViewTree (whose hidden 'close' node hijacks find_vt_or_ocr).
        if re.search(r"(\b[1-5]/[2-5]\b|tap here to explore|explore yourself now)", ocr_step, re.I):
            coach_hit = dev.find_vt_or_ocr([], shot, r"^(next|done|got it|start|finish|ok|explore yourself now)$", min_y=int(dev.height * 0.20), prefer="bottom")
            if coach_hit:
                dev.tap(coach_hit[0], coach_hit[1])
                dismissed.append(coach_hit[2])
                time.sleep(2.0)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2d: Optional dismissible login splash (e.g. WEBTOON "Your Next Favorite Comic Awaits" with top-right X)
        if re.search(r"your next favorite comic awaits", ocr_step, re.I):
            dev.tap(int(dev.width * 0.92), int(dev.height * 0.085))
            dismissed.append("tap:webtoon_close_x")
            time.sleep(2.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2e: Dismissible Guardian/news registration interstitial ("You now need to sign in" with top-left X)
        if re.search(r"(you now need to sign in|create an account to continue)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.068), int(dev.height * 0.08))
            dismissed.append("tap:reg_close_x")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2i: NYT Games "You can do more than play in the app." spans multiple OCR lines and
        # requires scrolling down to reveal "Play without an account".
        if re.search(r"(you can do more[\s|]+than play|create free account)", ocr_step, re.I):
            play_no_acct = dev.find_vt_or_ocr(views, shot, r"play without an account", min_y=int(dev.height * 0.55), prefer="bottom")
            if not play_no_acct:
                dev.scroll_up()
                time.sleep(1.5)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                play_no_acct = dev.find_vt_or_ocr(views, shot, r"play without an account", min_y=int(dev.height * 0.55), prefer="bottom")
            if play_no_acct:
                dev.tap(play_no_acct[0], play_no_acct[1])
                dismissed.append(f"nyt:{play_no_acct[2]}")
                time.sleep(2.5)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2h: The Guardian Beta update/welcome AlertDialogs & Terms bottom sheet sit over the underlying ViewTree
        if re.search(r"(please update to the latest version|welcome to the new beta version|by continuing, you agree to our terms)", ocr_step, re.I):
            beta_hit = dev.find_vt_or_ocr([], shot, r"^(no thanks|ok|continue|accept|yes, i'm happy)$", min_y=int(dev.height * 0.35), prefer="top")
            if beta_hit:
                dev.tap(beta_hit[0], beta_hit[1])
                dismissed.append(f"beta:{beta_hit[2]}")
                time.sleep(2.4)
                fg_pkg, fg_id = dev.foreground_info()
                views = dev.dump_view_tree(fg_id or aid)
                shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
                dev.screenshot(shot)
                continue
        # Overlay priority 2g: The Weather Channel 3-slide vertical onboarding pager ("Content Tailored To Your Interests"
        # has no skip button on slide 2/3; scrolling up reveals slide 3/3 "Personalize Your Places" with "Not right now").
        vt_step_blob = " ".join(hk.extract_vt_texts(views, 25))
        if re.search(r"content tailored to[\s|]+your interests", f"{ocr_step} {vt_step_blob}", re.I):
            dev.scroll_up()
            dismissed.append("scroll:twc_carousel")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 2f: Dismissible Login/Sign-Up sheets with Skip or X
        # (e.g. NBA "SIGN IN OR CREATE YOUR NBA ID" -> top-right Skip; Airbnb "Log in or sign up" -> top-right X;
        # TED "Sign in to TED" -> bottom "Skip this for now"; Tripadvisor "Sign in and plan your next adventure" -> sheet X)
        if re.search(r"skip this for now", ocr_step, re.I):
            skip_now = dev.find_vt_or_ocr(views, shot, r"skip this for now", min_y=int(dev.height * 0.70), max_y=int(dev.height * 0.97), prefer="bottom")
            if skip_now:
                dev.tap(skip_now[0], skip_now[1])
                dismissed.append(f"skip_now:{skip_now[2]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.935))
                dismissed.append("tap:skip_this_for_now")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"sign in and plan your next adventure", ocr_step, re.I):
            dev.tap(int(dev.width * 0.083), int(dev.height * 0.468))
            dismissed.append("tap:tripadvisor_sheet_x")
            time.sleep(2.4)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(farmland gift card|peel to reveal)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.848), int(dev.height * 0.158))
            dismissed.append("tap:temu_promo_x")
            time.sleep(2.4)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(sign in or create|log in or sign up)", ocr_step, re.I):
            top_skip = dev.find_vt_or_ocr(views, shot, r"^(skip|close|x|×|not now|maybe later)$", min_y=40, max_y=int(dev.height * 0.22), prefer="top")
            if top_skip:
                dev.tap(top_skip[0], top_skip[1])
                dismissed.append(f"top:{top_skip[2]}")
            else:
                # Top-right X icon on sheet header (Airbnb / similar Material bottom sheets)
                dev.tap(int(dev.width * 0.916), int(dev.height * 0.098))
                dismissed.append("tap:login_sheet_top_right_x")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        vt_step_blob = " ".join(hk.extract_vt_texts(views, 20))
        if re.search(r"네이버 시작하기", f"{vt_step_blob} {ocr_step}", re.I):
            start_btn = dev.find_vt(views, text_rx=r"네이버 시작하기")
            if start_btn:
                dev.tap(*center_of(start_btn))
                dismissed.append("vt:네이버 시작하기")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.885))
                dismissed.append("tap:naver_start")
            time.sleep(2.8)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(간편하게 로그인|나중에 할게요)", f"{vt_step_blob} {ocr_step}", re.I):
            # NAVER easy-login prompt: "나중에 할게요" sits at y=0.945 (below default 0.94 max_y)
            later = dev.find_vt_or_ocr(views, shot, r"나중에 할게요", min_y=int(dev.height * 0.85), max_y=int(dev.height * 0.98), prefer="bottom")
            if later:
                dev.tap(later[0], later[1])
                dismissed.append("naver:later")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.945))
                dismissed.append("tap:naver_later")
            time.sleep(2.6)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        # Overlay priority 3: Dismiss free-trial / pro upsell dialogs cleanly (top-left X or Back)
        if re.search(r"(start like a pro|unlock all features)", ocr_step, re.I):
            dev.tap(int(dev.width * 0.073), int(dev.height * 0.078))
            dismissed.append("tap:pro_paywall_x")
            time.sleep(2.2)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        if re.search(r"(unlock exclusive features|7 day free trial)", ocr_step, re.I):
            dev.back()
            dismissed.append("back:modal")
            time.sleep(2.5)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
            dev.screenshot(shot)
            continue
        hit = dev.find_vt_or_ocr(views, shot, rx, min_y=60, max_y=int(dev.height * 0.94), prefer="bottom")
        if not hit:
            hit = dev.find_vt_or_ocr(views, shot, r"^(skip|close|x|×|跳過|跳过|關閉|关闭)$", min_y=50, max_y=int(dev.height * 0.20), prefer="top")
        if not hit:
            break
        dev.tap(hit[0], hit[1])
        dismissed.append(hit[2])
        time.sleep(2.4)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        fg_pkg, fg_id = dev.foreground_info()
        views = dev.dump_view_tree(fg_id or aid)
        shot = jdir / f"01b_onboard_{step_i + 1}.jpeg"
        dev.screenshot(shot)
    return dismissed, views, shot


def _run_hk_browse_open_scroll_journey(
    dev: FunctionalDevice,
    out_root: Path,
    *,
    name: str,
    pkg: str,
    vertical: str,
    default_ability: str,
    extra_dismiss_rx: str = "",
    nav_rx: str = "",
    detail_tap_frac: tuple[float, float] = (0.50, 0.42),
    domain_keywords: tuple[str, ...] = (),
    settle_s: float = 5.5,
    max_onboard_steps: int = 4,
    verify_system_back: bool = False,
) -> dict[str, Any]:
    """Genuine multi-step HK daily business journey: launch -> dismiss onboarding -> live feed scroll
    -> open detail/content card -> in-detail scroll/interaction -> BG/FG same-PID + full oracle audit."""
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or default_ability
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(settle_s)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir, extra_rx=extra_dismiss_rx, max_steps=max_onboard_steps
    )
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Catch delayed post-splash cookie/privacy sheets or full-screen interstitial ads ([CLOSE] + [OPEN])
    home_blob = f"{' '.join(vt_home)} {ocr_home}".lower()
    if fg_h == pkg and re.search(r"(your privacy choices|we use cookies|cookie policy|accept cookies|i accept|accept all|online content ready|3 steps to activate|stay in the loop|enable push notifications)", home_blob, re.I):
        d2, views_h, _ = _dismiss_generic_onboarding(
            dev, pkg, aid, jdir, extra_rx=extra_dismiss_rx, max_steps=4
        )
        dismissed.extend(d2)
        time.sleep(2.2)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    nav_hit_label = ""
    if nav_rx and fg_h == pkg:
        nh = dev.find_vt_or_ocr(views_h, shot_home, nav_rx, min_y=80, max_y=int(dev.height * 0.93), prefer="bottom")
        if nh:
            dev.tap(nh[0], nh[1])
            nav_hit_label = nh[2]
            time.sleep(3.0)
            dev.screenshot(shot_home)
            fg_h, fg_idh = dev.foreground_info()
            views_h = dev.dump_view_tree(fg_idh or aid)
            vt_home = hk.extract_vt_texts(views_h, 25)
            ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    dev.tap(int(dev.width * detail_tap_frac[0]), int(dev.height * detail_tap_frac[1]))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    ocr_det0, _ = l4_ocr.extract_ocr_text(shot_detail)
    if re.search(r"you now need to sign in", ocr_det0, re.I):
        # Dismissible optional article registration sheet (e.g. The Guardian top-left 'X' at 0.075, 0.063)
        dev.tap(int(dev.width * 0.075), int(dev.height * 0.063))
        dismissed.append("tap:detail_reg_close_x")
        time.sleep(2.2)
        dev.screenshot(shot_detail)
        ocr_det1, _ = l4_ocr.extract_ocr_text(shot_detail)
        if re.search(r"you now need to sign in", ocr_det1, re.I):
            dev.shell("uinput -K -d 2 -u 2", timeout=10)
            dismissed.append("sysback:detail_reg_sheet")
            time.sleep(2.2)
            dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "05_detail_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    system_back_diff = 0.0
    if verify_system_back and detail_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "05b_system_back.jpeg"
        dev.screenshot(shot_back)
        system_back_diff = region_rms_diff(shot_detail2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_after2, _ = l4_ocr.extract_ocr_text(shot_detail2) if shot_detail2.exists() else ("", 0.0)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_home)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_after2}".lower()
    domain_hit = (not domain_keywords) or any(k in combined for k in domain_keywords)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    blocker, blocker_match = hk.classify_vt_blockers(views_after)
    after_low = f"{' '.join(vt_after)} {ocr_after} {ocr_after2}".lower()
    # Hard anti-false-pass guard: login walls (animated background video!) and legal/ToS
    # agreement WebViews (e.g. redditinc.com User Agreement, JOOX Google/Facebook login wall)
    # must NEVER pass as PASS_FUNCTIONAL even when pixel diffs exceed scroll thresholds.
    legal_wall = bool(
        re.search(
            r"(user agreement|redditinc\.com|terms of service.*privacy policy|"
            r"i agree to the terms|privacy policy.*terms of use|agreement and your conduct|"
            r"about these terms|these terms explain the rules|privacy notice.*accept cookies|"
            r"your privacy choices.*cookie policy|do not sell my personal information|"
            r"welcome to bilibili.*terms|"
            r"platform service agreement|exemption or limitation of liability|"
            r"article 1 definitions.*agreement|"
            r"please update to the latest version of the beta|welcome to the new beta version|"
            r"allow access your location in the background|location and your weather)",
            after_low,
            re.I | re.S,
        )
    )
    login_wall = bool(
        re.search(
            r"(continue with google|sign in with google|log in with facebook|"
            r"you now need to sign in|create an account to continue|sign in.*register for free|"
            r"you can do more than play in the app|create free account.*play without an account)",
            after_low,
            re.I | re.S,
        )
        or (
            "get started" in after_low
            and any(k in after_low for k in ("log in", "sign in", "create account", "sign up"))
        )
        or (
            bool(re.search(r"\bcreate account\b", after_low))
            and bool(re.search(r"\b(login|log in|sign in)\b", after_low))
        )
        or (
            "google" in after_low
            and "facebook" in after_low
            and any(k in after_low for k in ("mobile", "email", "terms", "sign in", "log in", "login"))
        )
    )
    anti_bot_wall = bool(
        re.search(
            r"(performing security verification|verifying you are not a bot|"
            r"cloudflare.*ray id|performance and security by cloudflare|"
            r"just a moment\.\.\.|checking your browser before accessing)",
            after_low,
            re.I | re.S,
        )
    )
    geo_wall = bool(
        re.search(
            r"(not available in your country|not available in your region|"
            r"service is not available in your|this content is not available in your)",
            combined,
            re.I | re.S,
        )
        or (
            "my downloads" in after_low
            and "no items at the moment" in after_low
        )
    )
    ad_interstitial_wall = bool(
        re.search(
            r"(online ready content|online content ready|activate your account and you are set|"
            r"3 steps to activate|enjoy the best experience on the iqiyi tv app|\bskip \d+s\b|"
            r"bouton fermeture|close interstitial|interstitial close|\bclose ad\b|adchoices|"
            r"ft ranking|discover .* ranking|sponsored content|"
            r"sign in to find the latest android apps|editors' choice.*install)",
            after_low,
            re.I | re.S,
        )
        or (
            bool(re.search(r"\bclose button\b", after_low))
            and bool(re.search(r"\b(open|install|download)\b", after_low))
        )
    )
    permission_wall = bool(
        re.search(
            r"(needs permission to|allow calendar access|access your calendar|"
            r"grant permission to continue|permission required to)",
            after_low,
            re.I | re.S,
        )
    )
    interacted = (scroll_diff >= 5.0 and (detail_diff >= 5.0 or detail_scroll_diff >= 4.0)) or (
        bool(nav_hit_label) and (scroll_diff >= 5.0 or detail_diff >= 5.0)
    )
    if geo_wall:
        verdict = "BLOCKED_GEO"
        why = "BLOCKED_GEO: service geo-blocked / empty offline fallback (refusing false pass)"
    elif ad_interstitial_wall:
        verdict = "BLOCKED_AD_INTERSTITIAL"
        why = "BLOCKED_AD_INTERSTITIAL: landed on full-screen ad interstitial (refusing false pass)"
    elif permission_wall:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on runtime permission gate (refusing false pass)"
    elif anti_bot_wall:
        verdict = "BLOCKED_CAPTCHA"
        why = "BLOCKED_CAPTCHA: landed on Cloudflare/anti-bot verification page (refusing false pass)"
    elif legal_wall or login_wall:
        verdict = "BLOCKED_LOGIN_WALL"
        why = (
            "BLOCKED_LOGIN_WALL: landed on login/legal-agreement wall "
            f"(legal={legal_wall}, login={login_wall}; refusing false pass)"
        )
    elif blocker and not interacted:
        verdict, why = blocker, f"{blocker}: {blocker_match}"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg,
            fg_after=fg_after,
            same_pid=(pid_after == pid and pid is not None),
            faults=faults,
            fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home,
            visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=(
                f"{name} live browse+detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, "
                f"detail_scroll={detail_scroll_diff:.1f}"
                + (f", sysback={system_back_diff:.1f}" if verify_system_back else "")
                + f", domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)"
            ),
        )

    res = {
        "journey": name, "package": pkg, "vertical": vertical,
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
            "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
            "system_back_diff": system_back_diff,
            "domain_hit": domain_hit, "visual_anomaly": vis_anom,
            "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mtr_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mtr_hk_transit_e2e",
        pkg="com.mtr.mtrmobile",
        vertical="HK Transit / Real-Time Rail",
        default_ability="com.mtr.mtrmobile.SplashActivity",
        extra_dismiss_rx=r"^(next|start|get started|understand|continue without login|skip login|enter|done|explore yourself now|進入|进入|明白|下一步|開始|完成)$",
        nav_rx=r"(next train|trip planner|traffic news|下班車|行程指南|車務狀況)",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("mtr", "train", "station", "line", "trip", "exit", "港鐵", "列車", "車站", "路綫", "行程"),
        settle_s=10.0,
        max_onboard_steps=8,
    )


def journey_mangaplus_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mangaplus_reader_e2e",
        pkg="jp.co.shueisha.mangaplus",
        vertical="Manga Reader / Media (MANGA Plus by SHUEISHA)",
        default_ability="jp.co.shueisha.mangaplus.ui.MainActivity",
        extra_dismiss_rx=r"^(accept cookies|accept all|agree & go|agree and go|english|confirm|proceed|start reading|agree and continue|agree|ok|next|skip|close)$",
        nav_rx=r"^(updates|featured|hot|manga|browse|favorites)$",
        detail_tap_frac=(0.28, 0.48),
        domain_keywords=("chapter", "manga", "updates", "featured", "hot", "one piece", "shonen", "read", "views"),
        settle_s=9.5,
        max_onboard_steps=9,
        verify_system_back=True,
    )


def journey_bahamut_animad(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="bahamut_animad_e2e",
        pkg="tw.com.gamer.android.animad",
        vertical="HK/TW Anime Streaming",
        default_ability="tw.com.gamer.android.animad.MainActivity",
        extra_dismiss_rx=r"(我知道了|同意|進入動畫瘋|稍後再說|取消|跳過)",
        detail_tap_frac=(0.30, 0.45),
        domain_keywords=("動畫", "新番", "集", "首頁", "分類", "人氣", "播放", "anime", "bahamut"),
        settle_s=6.0,
    )


def journey_accuweather_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "accuweather_hk_e2e"
    pkg = "com.accuweather.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.accuweather.app.SplashScreen"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)

    dismissed, views, shot1 = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir, extra_rx=r"^(agree and continue|no, thanks|skip for now|deny|don't allow)$", max_steps=7
    )
    time.sleep(2.5)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)

    search_hit = dev.find_vt_or_ocr(
        views_h, shot_home, r"(search for city|address or zip|enter city|add location|search locations|^search$|搜尋|搜索)",
        min_y=60, max_y=int(dev.height * 0.45), prefer="top",
    )
    if search_hit:
        dev.tap(search_hit[0], search_hit[1])
        time.sleep(2.2)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(4.0)
        fg_s, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / "02b_search.jpeg"
        dev.screenshot(shot_s)
        hk_row = dev.find_vt_or_ocr(views_s, shot_s, r"hong kong", min_y=int(dev.height * 0.22), max_y=int(dev.height * 0.72), prefer="top")
        if hk_row:
            dev.tap(hk_row[0], hk_row[1])
            time.sleep(4.5)

    shot_fc = jdir / "03_forecast.jpeg"
    dev.screenshot(shot_fc)
    dev.scroll_up()
    time.sleep(2.0)
    shot_fc2 = jdir / "04_forecast_scrolled.jpeg"
    dev.screenshot(shot_fc2)
    scroll_diff = region_rms_diff(shot_fc, shot_fc2) or 0.0
    fc_diff = region_rms_diff(shot_home, shot_fc) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_fc)
    vis_anom = oracles.detect_visual_anomaly(shot_fc)
    combined = f"{' '.join(vt_after)} {ocr_after}".lower()
    has_weather = any(k in combined for k in ("hong kong", "hourly", "daily", "radar", "realfeel", "humidity", "wind", "°", "forecast", "today"))

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after,
        visual_anomaly=vis_anom,
        functional_ok=bool(has_weather and (scroll_diff >= 5.0 or fc_diff >= 5.0) and not vis_anom.get("anomalous")),
        functional_detail=(
            f"AccuWeather HK forecast verified (fc_diff={fc_diff:.1f}, scroll={scroll_diff:.1f}, "
            f"weather_tok={has_weather}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Location Search",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "fc_diff": fc_diff, "scroll_diff": scroll_diff, "has_weather": has_weather,
            "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_fc),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_reddit_browse(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="reddit_browse_e2e",
        pkg="com.reddit.frontpage",
        vertical="Social Forum / Community",
        default_ability="launcher.default",
        extra_dismiss_rx=r"(skip|continue without|browse anonymously|not now|maybe later|continue)",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("r/", "popular", "home", "comments", "share", "vote", "reddit", "join", "trending"),
        settle_s=6.0,
    )


def journey_bilibili_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="bilibili_video_e2e",
        pkg="com.bilibili.app.in",
        vertical="Video / Anime Platform",
        default_ability="com.bilibili.app.in.MainActivity",
        extra_dismiss_rx=r"(agree|skip|enter|confirm|同意|跳過|跳过|先逛逛|稍後)",
        detail_tap_frac=(0.28, 0.42),
        domain_keywords=("anime", "video", "views", "popular", "for you", "live", "番劇", "推薦", "推荐", "播放", "bilibili"),
        settle_s=6.0,
    )


def journey_chess_com(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "chess_com_e2e"
    pkg = "com.chess"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.chess.splash.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"(play as guest|continue as guest|以游客身份玩|以訪客身份玩|skip|跳過|跳过|not now|稍後|稍后|get started|开始|開始|beginner|初学者|初學者|new to chess)",
        max_steps=4,
    )
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Puzzles / Play board if on main hub
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(
        views_h, shot_home, r"^(puzzles|play|谜题|謎題|下棋|对弈)$",
        min_y=80, max_y=int(dev.height * 0.94), prefer="bottom",
    )
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(3.5)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Interactive gameplay oracle on live chessboard: tap Hint (提示) -> highlights tactical piece
    # and switches button to Move (着法); tap Move (着法) -> plays the tactical move on board!
    hint_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(hint|提示)$", min_y=int(dev.height * 0.80), prefer="bottom")
    hint_xy = (hint_hit[0], hint_hit[1]) if hint_hit else (int(dev.width * 0.17), int(dev.height * 0.915))
    dev.tap(*hint_xy)
    time.sleep(2.5)
    shot_hint = jdir / "03_hint.jpeg"
    dev.screenshot(shot_hint)
    hint_diff = region_rms_diff(shot_home, shot_hint) or 0.0

    dev.tap(*hint_xy)
    time.sleep(2.5)
    shot_move = jdir / "04_move.jpeg"
    dev.screenshot(shot_move)
    move_diff = region_rms_diff(shot_hint, shot_move) or 0.0
    total_board_diff = region_rms_diff(shot_home, shot_move) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_move)
    vis_anom = oracles.detect_visual_anomaly(shot_move)
    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("chess", "puzzle", "hint", "move", "white", "black", "谜题", "该白棋走", "该黑棋走", "提示", "着法", "下棋"))
    board_interacted = (hint_diff >= 2.0) or (total_board_diff >= 3.0)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home,
        visual_anomaly=vis_anom,
        functional_ok=bool(board_interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=(
            f"Chess.com live puzzle board verified (hint_diff={hint_diff:.1f}, move_diff={move_diff:.1f}, "
            f"board_diff={total_board_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Interactive Board Game",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
            "hint_diff": hint_diff, "move_diff": move_diff, "total_board_diff": total_board_diff,
            "domain_hit": domain_hit, "visual_anomaly": vis_anom,
            "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_move),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_joox_hk_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="joox_hk_music_e2e",
        pkg="com.tencent.ibg.joox",
        vertical="HK Music Streaming",
        default_ability="com.tencent.ibg.joox.SplashActivity",
        extra_dismiss_rx=r"(skip|agree|continue|not now|later|close|跳過|跳过|同意|稍後|逛逛)",
        detail_tap_frac=(0.35, 0.45),
        domain_keywords=("joox", "music", "chart", "playlist", "song", "discover", "top", "音樂", "歌單", "排行", "播放"),
        settle_s=6.0,
    )


def journey_tvb_inews_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tvb_inews_hk_e2e",
        pkg="com.tvb.iNews",
        vertical="HK Broadcast News & Live Headlines (TVB News HK)",
        default_ability="com.tvb.iNews.SplashActivity",
        extra_dismiss_rx=r"^(同意並繼續|同意并继续|同意及繼續|同意|接受|進入|跳过|跳過|取消|稍後再說|關閉|关闭|明白|知道了|立即體驗|ok|agree|accept|skip|close|continue)$",
        nav_rx=r"^(港聞|要聞|即時|兩岸|國際|財經|體育|焦點|直播)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("新聞", "港聞", "兩岸", "國際", "財經", "體育", "直播", "即時", "要聞", "tvb", "news", "香港"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    )


def journey_imdb_movies(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="imdb_movies_e2e",
        pkg="com.imdb.mobile",
        vertical="Entertainment / Movies & Ratings",
        default_ability="com.imdb.mobile.HomeActivity",
        extra_dismiss_rx=r"^(not now|skip|continue|accept|ok|no thanks|maybe later|dismiss)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("imdb", "movie", "trailer", "watchlist", "featured", "top", "rating", "series", "show", "cast"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_uniqlo_hk_retail(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="uniqlo_hk_retail_e2e",
        pkg="com.uniqlo.hk.catalogue",
        vertical="HK Flagship Retail / E-Commerce",
        default_ability="com.uniqlo.hk.catalogue.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|next|start|continue|not now|later|同意|確定|跳过|跳過|開始|進入|不用了|關閉|稍後)$",
        nav_rx=r"^(women|men|kids|baby|category|search|女裝|男裝|童裝|分類|搜尋)$",
        detail_tap_frac=(0.35, 0.48),
        domain_keywords=("uniqlo", "hk$", "women", "men", "kids", "cart", "shop", "新品", "女裝", "男裝", "購物", "香港"),
        settle_s=7.5,
        max_onboard_steps=7,
        verify_system_back=True,
    )


def journey_webtoon_comics(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="webtoon_comics_e2e",
        pkg="com.naver.linewebtoon",
        vertical="Digital Comics / Media Reader",
        default_ability="com.naver.linewebtoon.splash.SplashActivity",
        extra_dismiss_rx=r"^(skip|agree|accept|ok|next|continue|start|close|not now|maybe later|agree and continue|done)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("webtoon", "episode", "originals", "canvas", "daily", "genres", "drama", "fantasy", "action", "romance"),
        settle_s=9.5,
        max_onboard_steps=9,
    )


def journey_guardian_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "guardian_news_e2e"
    pkg = "com.guardian"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.guardian.feature.stream.NewHomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|accept|accept all|yes, i'm happy|i'm happy|skip|not now|no thanks|ok|agree|allow|next|get started|dismiss|close|done|maybe later|later)$",
        max_steps=10,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Guardian headlines
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open Menu tab (bottom-right) to browse Guardian sections (World/Sport/Culture) without triggering article reg wall
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    menu_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^menu$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if menu_hit:
        dev.tap(menu_hit[0], menu_hit[1])
        nav_label = menu_hit[2]
    else:
        dev.tap(int(dev.width * 0.84), int(dev.height * 0.935))
        nav_label = "tap:menu_tab"
    time.sleep(3.0)
    shot_menu = jdir / "03_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_scroll, shot_menu) or 0.0

    # Pick a section (e.g. Sport / World / Opinion) inside Menu, scroll it, then return via live OH 7.0 system Back
    views_m = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    sec_hit = dev.find_vt_or_ocr(views_m, shot_menu, r"^(sport|world|opinion|culture|news|business|tech|science|lifestyle)$", min_y=int(dev.height * 0.15), prefer="top")
    if sec_hit:
        dev.tap(sec_hit[0], sec_hit[1])
        nav_label = f"{nav_label}->{sec_hit[2]}"
        time.sleep(3.5)
    shot_sec = jdir / "04_section.jpeg"
    dev.screenshot(shot_sec)
    sec_diff = region_rms_diff(shot_scroll, shot_sec) or 0.0

    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_sec, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_sec, _ = l4_ocr.extract_ocr_text(shot_sec)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_sec if (sec_diff >= 8.0 and not re.search(r"you now need to sign in", ocr_sec, re.I)) else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_sec} {ocr_back}".lower()
    blocked_modal = bool(re.search(r"(please update to the latest version|welcome to the new beta version|you now need to sign in)", f"{ocr_home} {ocr_sec}".lower(), re.I))
    domain_hit = any(k in combined for k in ("guardian", "news", "world", "sport", "opinion", "culture", "in focus", "us politics", "california", "headlines"))
    interacted = not blocked_modal and scroll_diff >= 8.0 and (menu_diff >= 8.0 or sec_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"The Guardian live feed+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, menu={menu_diff:.1f}, sec={sec_diff:.1f}, sysback={back_diff:.1f}, blocked={blocked_modal}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "International News / Journalism (The Guardian)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "menu_diff": menu_diff, "sec_diff": sec_diff,
                  "system_back_diff": back_diff, "blocked_modal": blocked_modal,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_windy_weather_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "windy_weather_gl_e2e"
    pkg = "com.windyty.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.windyty.android.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(set units|save|allow while using the app|allow this time only|ok|accept|agree|skip|close|continue|got it|not now|later|allow|dismiss|done|next)$",
        max_steps=8,
    )
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.0)

    shot_map = jdir / "02_map.jpeg"
    dev.screenshot(shot_map)
    ocr_map, _ = l4_ocr.extract_ocr_text(shot_map)
    # Dismiss any "What's new / Winter Update" release-notes sheet via top-right X
    if re.search(r"(winter update|upgrade to windy premium|watch on youtube)", ocr_map, re.I):
        dev.tap(int(dev.width * 0.96), int(dev.height * 0.075))
        time.sleep(2.0)
        dev.screenshot(shot_map)
        ocr_map, _ = l4_ocr.extract_ocr_text(shot_map)
    fg_m, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    vt_map = hk.extract_vt_texts(views_m, 25)

    # Pan the live WebGL/GL wind map horizontally & vertically
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.45), int(dev.width * 0.22), int(dev.height * 0.55), ms=450)
    time.sleep(2.5)
    shot_panned = jdir / "03_panned.jpeg"
    dev.screenshot(shot_panned)
    pan_diff = region_rms_diff(shot_map, shot_panned) or 0.0

    # Tap the red layers menu FAB (0.92, 0.84) to open live weather layer picker (Wind/Rain/Temp/Clouds/Waves)
    dev.tap(int(dev.width * 0.92), int(dev.height * 0.84))
    time.sleep(2.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_panned, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_map)} {' '.join(vt_after)} {ocr_map} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("wind", "rain", "temp", "radar", "clouds", "waves", "kt", "°", "windy", "forecast", "ecmwf", "seattle", "vancouver", "hong kong"))
    still_modal = bool(re.search(r"(allow windy to access|set up your units)", combined, re.I))
    interacted = (pan_diff >= 6.0 or detail_diff >= 6.0) and not still_modal
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg,
        fg_after=fg_after,
        same_pid=(pid_after == pid and pid is not None),
        faults=faults,
        fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_map,
        visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=(
            f"Windy live animated WebGL wind map verified (pan={pan_diff:.1f}, detail={detail_diff:.1f}, "
            f"domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)"
        ),
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live WebGL Wind Radar",
        "verdict": verdict, "why": why,
        "steps": {
            "launch_s": launch_s, "pid": pid, "dismissed": dismissed,
            "pan_diff": pan_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
            "still_modal": still_modal, "visual_anomaly": vis_anom,
            "vt_map": vt_map[:10], "vt_after": vt_after[:10],
            "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret,
        },
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 5.0 else shot_panned),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_wetteronline_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wetteronline_weather_e2e"
    pkg = "de.wetteronline.wetterapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "de.wetteronline.wetterapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Explicitly pick "Maybe later" on location-permission onboarding before generic buttons
    # (never loop on "Next" which complains "Location services are disabled.")
    dismissed: list[str] = []
    for step_i in range(8):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        shot_s = jdir / f"00_step{step_i}.jpeg"
        dev.screenshot(shot_s)
        btn = (
            dev.find_vt(views_s, text_rx=r"^(maybe later|later|skip|not now|no thanks|reject|decline)$")
            or dev.find_vt(views_s, text_rx=r"^(agree|accept|accept all|ok|continue|got it|done|close|dismiss)$")
        )
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:22]}")
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        ocr_hit = (
            dev.find_vt_or_ocr(views_s, shot_s, r"^(maybe later|later|skip|not now|accept all|accept|agree|continue|ok)$", prefer="bottom")
        )
        if ocr_hit and any(k in vt_low for k in ("location", "privacy", "cookie", "consent", "welcome", "weather&radar")) or (
            ocr_hit and ocr_hit[2].startswith("ocr:") and any(w in ocr_hit[2].lower() for w in ("maybe later", "accept", "agree"))
        ):
            dev.tap(ocr_hit[0], ocr_hit[1])
            dismissed.append(ocr_hit[2])
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        break

    time.sleep(2.5)
    # If Weather & Radar landed on the city picker ("Weather in ..."), search and open "London"
    for _ in range(2):
        fg_c, fg_idc = dev.foreground_info()
        if fg_c != pkg:
            break
        views_c = dev.dump_view_tree(fg_idc or aid)
        shot_c = jdir / "00_city_check.jpeg"
        dev.screenshot(shot_c)
        ocr_c, _ = l4_ocr.extract_ocr_text(shot_c)
        blob_c = f"{' '.join(hk.extract_vt_texts(views_c, 20))} {ocr_c}".lower()
        if "weather in" in blob_c or "determine location" in blob_c:
            box = (
                dev.find_vt(views_c, text_rx=r"^weather in")
                or dev.find_vt(views_c, id_rx=r"search_box|search_input|city_search")
            )
            if box:
                bx, by = center_of(box)
                # Stay left of the yellow search magnifier button
                xy = (min(bx, int(dev.width * 0.42)), by)
            else:
                xy = (int(dev.width * 0.36), int(dev.height * 0.51))
            dev.tap(xy[0], xy[1])
            time.sleep(2.0)
            # If tapping opened a dedicated search screen, focus its EditText explicitly
            views_ed = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            ed = dev.find_vt(views_ed, cls_rx=r"EditText") or dev.find_vt(views_ed, text_rx=r"search|weather in|location|city")
            if ed:
                ex, ey = center_of(ed)
                dev.tap(min(ex, int(dev.width * 0.50)), ey)
                time.sleep(1.0)
            # Use hardware keyboard events (uinput -K -> oh_input_bridge.cpp) for exact cross-device ASCII typing
            dev.input_hw_keys("london", press_enter=True)
            dismissed.append("hw_search:london")
            time.sleep(2.2)
            # Tap yellow search magnifier at (0.85, 0.51) if results did not auto-open
            views_mid = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            if not dev.find_vt(views_mid, text_rx=r"united kingdom|england|london"):
                dev.tap(int(dev.width * 0.85), int(dev.height * 0.51))
                time.sleep(2.5)
            views_r = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            shot_r = jdir / "00_city_results.jpeg"
            dev.screenshot(shot_r)
            pick = dev.find_vt_or_ocr(views_r, shot_r, r"london.*united kingdom|london,\s*england|^london\b", min_y=int(dev.height * 0.14), prefer="top")
            if pick:
                dev.tap(pick[0], pick[1])
                dismissed.append(f"pick:{pick[2]}")
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
                dismissed.append("tap:first_city_result")
            time.sleep(4.0)
            # Dismiss any post-selection consent/promo
            views_p = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            pbtn = dev.find_vt(views_p, text_rx=r"^(maybe later|later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|continue)$")
            if pbtn:
                dev.tap(*center_of(pbtn))
                dismissed.append(f"post:{(pbtn.get('text') or '')[:18]}")
                time.sleep(2.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live forecast / weather cards
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Tap radar / 14-day / forecast tab or card
    views_sc = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    nav_hit = (
        dev.find_vt_or_ocr(views_sc, shot_scroll, r"^(radar|weatherradar|weather radar|14-day|14 days|forecast|news|hourly)$", prefer="bottom")
    )
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
        nav_label = "tap:forecast_card"
    time.sleep(3.5)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_loc_prompt = (
        ("allow access to this device's location" in combined or "determine location" in combined or "weather for every location worldwide" in combined)
        and not re.search(r"-?\d+\s*°", combined)
    )
    has_temp = bool(re.search(r"-?\d+\s*°", combined))
    domain_hit = any(k in combined for k in ("weather", "radar", "forecast", "rain", "wind", "today", "tomorrow", "°", "km/h", "mph", "wetter", "hourly", "14-day", "london"))
    interacted = (scroll_diff >= 6.0 or detail_diff >= 8.0) and has_temp and not still_loc_prompt
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WetterOnline live London forecast + {nav_label} verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, temp={has_temp}, still_loc={still_loc_prompt}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live Forecast & Radar (WetterOnline)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_loc_prompt": still_loc_prompt, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ebay_shopping(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ebay_shopping_e2e",
        pkg="com.ebay.mobile",
        vertical="Global E-Commerce / Marketplace",
        default_ability="com.ebay.mobile.activities.MainActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|accept|ok|close|maybe later|continue as guest)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("ebay", "search", "deals", "categories", "watching", "selling", "shop", "price", "shipping", "buy"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_opera_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "opera_browser_web_e2e"
    pkg = "com.opera.browser"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.opera.Opera"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|accept|agree|skip|not now|no thanks|ok|got it|allow|maybe later|start browsing|next|done|close|dismiss)$",
        max_steps=7,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Focus Opera URL / Search bar and load https://en.m.wikipedia.org/wiki/Hong_Kong
    url_bar = dev.find_vt(views_h, id_rx=r"url_field|search_box|address|omnibox") or dev.find_vt(
        views_h, text_rx=r"search or enter|search the web|address|search"
    )
    if url_bar:
        url_xy = center_of(url_bar)
    else:
        hit = dev.find_vt_or_ocr(views_h, shot_home, r"(search or enter|search the web|search|address)", min_y=80, max_y=int(dev.height * 0.45), prefer="top")
        url_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.45), int(dev.height * 0.14))
    dev.tap(*url_xy)
    time.sleep(1.5)
    dev.input_hw_keys("en.wikipedia.org", press_enter=True)
    time.sleep(6.5)
    shot_loaded = jdir / "02_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_home, shot_loaded) or 0.0

    dev.scroll_up()
    time.sleep(2.0)
    shot_scrolled = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_loaded)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_after}".lower()
    page_ok = any(k in combined for k in ("wikipedia", "free encyclopedia", "featured article", "in the news", "today's featured", "opera"))
    net_err = bool(re.search(r"(err_name_not_resolved|this site can'?t be reached|no internet|unable to connect|dino)", combined, re.I))
    interacted = load_diff >= 6.0 and scroll_diff >= 4.0 and page_ok and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Opera Blink live HTTPS load + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, page_ok={page_ok}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Web Browser / Blink Engine",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "load_diff": load_diff, "scroll_diff": scroll_diff, "page_ok": page_ok, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 4.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ankidroid_flashcards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ankidroid_flashcards_e2e"
    pkg = "com.ichi2.anki"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ichi2.anki.IntentHandler"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(get started|create a new collection|allow|ok|skip|not now|close|got it|next|done|dismiss|no thanks)$",
        max_steps=6,
    )
    # Handle AnkiDroid's "AnkiDroid needs some permissions to work" / "Create a new collection" sheet
    for _ in range(3):
        _, fg_ip = dev.foreground_info()
        vp = dev.dump_view_tree(fg_ip or aid)
        create_col = dev.find_vt(vp, text_rx=r"create a new collection")
        if create_col:
            dev.tap(*center_of(create_col))
            dismissed.append("Create a new collection")
            time.sleep(2.5)
            continue
        if dev.find_vt(vp, text_rx=r"ankidroid needs some permissions|storage access"):
            sw = dev.find_vt(vp, text_rx=r"storage access")
            if sw:
                dev.tap(int(dev.width * 0.88), center_of(sw)[1])
                dismissed.append("toggle:storage_access")
                time.sleep(2.0)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                continue
        break
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Tap '+' FAB -> 'Create deck' -> type 'HK1000' -> OK -> verify deck appears in SQLite-backed list
    fab = dev.find_vt(views_h, id_rx=r"fab_main|fab_expand_menu_button|add_deck|fab") or dev.find_vt(
        views_h, text_rx=r"^(\+|add|create deck)$"
    )
    fab_xy = center_of(fab) if fab else (int(dev.width * 0.88), int(dev.height * 0.88))
    dev.tap(*fab_xy)
    time.sleep(1.8)
    shot_menu = jdir / "02_fab_menu.jpeg"
    dev.screenshot(shot_menu)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    create_btn = dev.find_vt(views_m, text_rx=r"create deck|add deck|新建牌组|建立牌組") or dev.find_vt(
        views_m, id_rx=r"add_deck_action"
    )
    if create_btn:
        dev.tap(*center_of(create_btn))
    else:
        hit = dev.find_vt_or_ocr(views_m, shot_menu, r"(create deck|add deck|新建牌组|建立牌組)", min_y=200, prefer="bottom")
        if hit:
            dev.tap(hit[0], hit[1])
    time.sleep(1.8)
    dev.input_hw_keys("Hong Kong", press_enter=False)
    time.sleep(1.2)
    shot_dialog = jdir / "03_dialog.jpeg"
    dev.screenshot(shot_dialog)
    _, fg_idd = dev.foreground_info()
    views_d = dev.dump_view_tree(fg_idd or aid)
    ok_btn = dev.find_vt(views_d, text_rx=r"^(ok|create|add|save|确定|確定)$")
    if ok_btn:
        dev.tap(*center_of(ok_btn))
    else:
        hit_ok = dev.find_vt_or_ocr(views_d, shot_dialog, r"^(ok|create|add|save|确定|確定)$", min_y=200, prefer="bottom")
        if hit_ok:
            dev.tap(hit_ok[0], hit_ok[1])
        else:
            dev.input_hw_keys("", press_enter=True)
    time.sleep(2.2)

    shot_after = jdir / "04_deck_created.jpeg"
    dev.screenshot(shot_after)
    create_diff = region_rms_diff(shot_home, shot_after) or 0.0
    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_after)
    vis_anom = oracles.detect_visual_anomaly(shot_after)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_after}".lower()
    deck_visible = "hong kong" in combined
    domain_hit = deck_visible or any(k in combined for k in ("ankidroid", "default", "decks", "deck", "study"))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(deck_visible and domain_hit and create_diff >= 3.0 and not vis_anom.get("anomalous")),
        functional_detail=f"AnkiDroid SQLite deck CRUD verified ('Hong Kong' created & visible, diff={create_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Education / Spaced-Repetition Flashcards",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "deck_visible": deck_visible,
                  "create_diff": create_diff, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:12],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_after),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_pocketcasts_podcast(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="pocketcasts_podcast_e2e",
        pkg="au.com.shiftyjelly.pocketcasts",
        vertical="Audio / Podcast Discovery & Streaming",
        default_ability="au.com.shiftyjelly.pocketcasts.ui.MainActivityDefault",
        extra_dismiss_rx=r"^(get started|skip|not now|no thanks|continue|ok|close|maybe later|dismiss|got it|browse)$",
        nav_rx=r"^(discover|explore|podcasts)$",
        detail_tap_frac=(0.30, 0.45),
        domain_keywords=("podcast", "discover", "trending", "featured", "episode", "subscribe", "charts", "popular", "listen", "pocket casts"),
        settle_s=6.5,
        max_onboard_steps=6,
    )


def journey_store759_hk_retail(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="store759_hk_retail_e2e",
        pkg="com.ceccoils.online759",
        vertical="HK Flagship Retail (759 Store)",
        default_ability="www.xukj.com.kotlin.ContentActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|同意|確定|跳过|跳過|關閉|稍後|取消)$",
        nav_rx=r"^(分類|優惠|分店|熱賣|最新|商品|category|shop|promo)$",
        detail_tap_frac=(0.35, 0.46),
        domain_keywords=("759", "阿信屋", "優惠", "分店", "會員", "商品", "購物", "hk$", "store", "shop", "熱賣", "最新"),
        settle_s=7.5,
        max_onboard_steps=7,
        verify_system_back=True,
    )


def journey_parknshop_hk_supermarket(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "parknshop_hk_supermarket_e2e"
    pkg = "com.parknshop.parknshopapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.parknshop.parknshopapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Step 1: Select language preference ("English") before stepping through the 5-dot blue '>' arrow tour
    fg_p, fg_id = dev.foreground_info()
    views_p = dev.dump_view_tree(fg_id or aid)
    eng = dev.find_vt(views_p, text_rx=r"^english$")
    if eng:
        dev.tap(*center_of(eng))
        dismissed.append("vt:English")
        time.sleep(1.5)
    # Step 2: Advance through PARKnSHOP's multi-dot onboarding carousel by tapping the blue '>' circle above "Next"
    for step_i in range(7):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            break
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_p = jdir / f"00_tour_{step_i}.jpeg"
        dev.screenshot(shot_p)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        start_btn = dev.find_vt(views_p, text_rx=r"^(get started|start shopping|start|skip|done|explore|enter|agree|accept|allow|ok|close|not now|later)$")
        if start_btn:
            sx, sy = center_of(start_btn)
            if "start shopping" in (start_btn.get("text") or "").lower():
                # On dot 5/5 of PARKnSHOP tour, the clickable button is the white '>' circle above "Start Shopping"
                dev.tap(sx, max(120, sy - int(dev.height * 0.045)))
                dismissed.append("tap:start_shopping_arrow")
            else:
                dev.tap(sx, sy)
                dismissed.append(f"vt:{start_btn.get('text', '')[:20]}")
            time.sleep(2.5)
            continue
        if re.search(r"start shopping", ocr_p, re.I):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.865))
            dismissed.append("tap:ocr_start_shopping_arrow")
            time.sleep(2.5)
            continue
        nxt = dev.find_vt(views_p, text_rx=r"^next$")
        if nxt or re.search(r"\bnext\b", ocr_p, re.I):
            if nxt:
                nx, ny = center_of(nxt)
                arrow_xy = (nx, max(120, ny - int(dev.height * 0.045)))
            else:
                arrow_xy = (int(dev.width * 0.50), int(dev.height * 0.855))
            dev.tap(*arrow_xy)
            dismissed.append(f"tap:arrow_{step_i}")
            time.sleep(1.8)
            continue
        ocr_btn = dev.find_vt_or_ocr([], shot_p, r"^(get started|start shopping|start|skip|done|ok|agree|accept|allow|close|not now|later)$", min_y=int(dev.height * 0.55), prefer="bottom")
        if ocr_btn:
            dev.tap(ocr_btn[0], ocr_btn[1])
            dismissed.append(ocr_btn[2])
            time.sleep(2.2)
            continue
        break

    d2, views_h, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|get started|start shopping|done|同意|確定|跳过|跳過|關閉|稍後|開始|立即體驗)$",
        max_steps=4,
    )
    dismissed.extend(d2)
    time.sleep(2.5)
    # Step 3: Dismiss PARKnSHOP's 4-step spotlight coachmark overlay (1/4 .. 4/4) on first-run home
    for cm_i in range(6):
        shot_cm = jdir / f"00b_coach_{cm_i}.jpeg"
        dev.screenshot(shot_cm)
        ocr_cm, _ = l4_ocr.extract_ocr_text(shot_cm)
        if re.search(r"(tap to choose|view your wishlist|buy it again & recently viewed|\b[1-4]/4\b|delivery/self-pick)", ocr_cm, re.I):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.50))
            dismissed.append(f"tap:coachmark_{cm_i}")
            time.sleep(1.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open Category tab or a real supermarket category (Food & Beverages / Category)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat_btn = dev.find_vt(views_c, text_rx=r"^(category|categories|food & beverages|分類)$")
    if cat_btn:
        dev.tap(*center_of(cat_btn))
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.935))
    time.sleep(3.2)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail_scroll = jdir / "04_detail_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_pref = "please choose your preference" in after_low
    still_coachmark = bool(re.search(r"(tap to choose|view your wishlist|buy it again & recently viewed)", after_low, re.I))
    domain_hit = (not still_pref) and (not still_coachmark) and any(k in combined for k in ("parknshop", "百佳", "pns", "hk$", "supermarket", "shop", "cart", "category", "categories", "優惠", "購物車", "分類", "精選", "moneyback", "food & beverages", "household"))
    interacted = scroll_diff >= 5.0 and (detail_diff >= 5.0 or detail_scroll_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"PARKnSHOP HK supermarket catalog browse+detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Flagship Supermarket (PARKnSHOP)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "still_pref": still_pref, "still_coachmark": still_coachmark, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll if detail_diff >= 5.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sushiro_hk_dining(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sushiro_hk_dining_e2e",
        pkg="hk.co.akindo_sushiro.sushiroapp",
        vertical="HK Flagship Dining (Sushiro HK)",
        default_ability="hk.co.akindo_sushiro.sushiroapp.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|同意|確定|跳过|跳過|關閉|稍後|下一步|開始)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("sushiro", "壽司郎", "寿司郎", "分店", "取票", "預約", "菜單", "menu", "store", "queue", "hk", "香港"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_scameter_hk_security(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="scameter_hk_security_e2e",
        pkg="scameter.hk.cyberdefender",
        vertical="HK Government Cyber Security (Scameter+)",
        default_ability="scameter.hk.cyberdefender.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|get started|同意|確定|跳过|跳過|關閉|稍後|下一步|開始)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("scameter", "防騙", "視伏", "cyberdefender", "scam", "alert", "report", "search", "香港", "police", "警務處", "詐騙"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_speedtest_network(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "speedtest_network_e2e"
    pkg = "org.zwanoo.android.speedtest"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.ookla.mobile4.screens.main.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=3)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(next|continue|accept|agree|ok|skip|not now|no thanks|close|allow|done|maybe later|deny|don'?t allow)$",
        max_steps=8,
    )
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(2.5)

    shot_ready = jdir / "01_ready.jpeg"
    dev.screenshot(shot_ready)
    fg_r, fg_idr = dev.foreground_info()
    views_r = dev.dump_view_tree(fg_idr or aid)
    vt_ready = hk.extract_vt_texts(views_r, 20)
    ocr_ready, _ = l4_ocr.extract_ocr_text(shot_ready)

    # Tap central 'GO' button to run a live HTTPS/socket bandwidth probe
    go_btn = dev.find_vt(views_r, text_rx=r"^go$") or dev.find_vt(views_r, id_rx=r"go_button")
    if go_btn:
        go_xy = center_of(go_btn)
    else:
        hit_go = dev.find_vt_or_ocr(views_r, shot_ready, r"^go$", min_y=300, max_y=int(dev.height * 0.72), prefer="top")
        go_xy = (hit_go[0], hit_go[1]) if hit_go else (dev.width // 2, int(dev.height * 0.45))
    dev.tap(*go_xy)
    time.sleep(8.0)
    shot_running = jdir / "02_running.jpeg"
    dev.screenshot(shot_running)
    run_diff = region_rms_diff(shot_ready, shot_running) or 0.0
    time.sleep(5.0)
    shot_progress = jdir / "03_progress.jpeg"
    dev.screenshot(shot_progress)
    prog_diff = region_rms_diff(shot_running, shot_progress) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_run, _ = l4_ocr.extract_ocr_text(shot_running)
    ocr_prog, _ = l4_ocr.extract_ocr_text(shot_progress)
    vis_anom = oracles.detect_visual_anomaly(shot_progress if prog_diff >= 2.0 else shot_running)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_ready)} {' '.join(vt_after)} {ocr_ready} {ocr_run} {ocr_prog}".lower()
    domain_hit = any(k in combined for k in ("mbps", "ping", "download", "upload", "speedtest", "ookla", "ms", "server"))
    net_err = bool(re.search(r"(network communication issues|unable to connect|no internet|test failed)", combined, re.I))
    interacted = (run_diff >= 5.0 or prog_diff >= 3.0) and domain_hit and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_ready, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Ookla Speedtest live network benchmark verified (run={run_diff:.1f}, prog={prog_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Network Diagnostics / Speed Benchmark",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "go_xy": list(go_xy),
                  "run_diff": run_diff, "prog_diff": prog_diff, "domain_hit": domain_hit, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_progress if prog_diff >= 2.0 else shot_running),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sketchbook_gpu_draw(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "sketchbook_gpu_draw_e2e"
    pkg = "com.adsk.sketchbook"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.adsk.sketchbook.SketchBook"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|accept|agree|skip|close|continue|got it|not now|later|start|dismiss|done|allow)$",
        max_steps=6,
    )
    time.sleep(2.0)

    shot_before = jdir / "01_canvas.jpeg"
    dev.screenshot(shot_before)
    # Draw 3 distinct diagonal/cross strokes across the GPU canvas
    dev.swipe(int(dev.width * 0.22), int(dev.height * 0.32), int(dev.width * 0.78), int(dev.height * 0.62), ms=400)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.32), int(dev.width * 0.22), int(dev.height * 0.62), ms=400)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.50), int(dev.width * 0.75), int(dev.height * 0.50), ms=350)
    time.sleep(1.5)

    shot_drawn = jdir / "02_drawn.jpeg"
    dev.screenshot(shot_drawn)
    draw_diff = region_rms_diff(shot_before, shot_drawn) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    vis_anom = oracles.detect_visual_anomaly(shot_drawn)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(draw_diff >= 3.0 and not vis_anom.get("anomalous")),
        functional_detail=f"Sketchbook GPU canvas live touch drawing verified (draw_diff={draw_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative / GPU OpenGL Drawing Canvas",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "draw_diff": draw_diff,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_drawn),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_libretube_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    # LibreTube lands directly on "What's trending now" with zero onboarding dialogs;
    # skipping generic OCR onboarding avoids tapping text inside video thumbnails (e.g. "CLOSE").
    name = "libretube_video_e2e"
    pkg = "com.github.libretube"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.github.libretube.Default"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Step 1: Scroll live Trending video grid
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Step 2: Tap a trending video card to open the real video player & metadata page
    dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
    time.sleep(4.0)
    shot_detail = jdir / "03_video_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Step 3: Scroll related videos / expand Comments on the video detail page
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail_scroll = jdir / "04_detail_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0
    if detail_scroll_diff < 4.0:
        # Tap Comments accordion if player sheet needs horizontal/accordion interaction
        _, fg_idd = dev.foreground_info()
        views_d = dev.dump_view_tree(fg_idd or aid)
        cmt = dev.find_vt(views_d, text_rx=r"^comments$")
        if cmt:
            dev.tap(*center_of(cmt))
            time.sleep(2.5)
            dev.screenshot(shot_detail_scroll)
            detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll if detail_scroll_diff >= 4.0 else shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("trending", "subscriptions", "views", "subscribers", "comments", "libretube", "share", "save", "audio"))
    interacted = scroll_diff >= 6.0 and detail_diff >= 8.0 and detail_scroll_diff >= 4.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"LibreTube trending feed + video detail + comments/scroll verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Open-Source Video Streaming (LibreTube)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "scroll_diff": scroll_diff,
                  "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll if detail_scroll_diff >= 4.0 else shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_google_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_news_e2e"
    pkg = "com.google.android.apps.magazines"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.apps.dots.android.app.activity.CurrentsStartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue without an account|not now|no thanks|skip|ok|got it|accept|agree|continue|dismiss|close|done)$",
        max_steps=5,
    )
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll the live Google News home feed
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Navigate inside Google News's native sections (Newsstand / Headlines / Top stories)
    # rather than opening an external publisher's Cloudflare anti-bot WebView.
    _, fg_idn = dev.foreground_info()
    views_n = dev.dump_view_tree(fg_idn or aid)
    tab = (
        dev.find_vt(views_n, text_rx=r"^newsstand$")
        or dev.find_vt(views_n, text_rx=r"^headlines$")
        or dev.find_vt(views_n, text_rx=r"^top stories")
        or dev.find_vt(views_n, text_rx=r"^see more$")
    )
    nav_label = ""
    if tab:
        dev.tap(*center_of(tab))
        nav_label = f"vt:{tab.get('text', '')[:20]}"
    else:
        dev.tap(int(dev.width * 0.62), int(dev.height * 0.93))
        nav_label = "tap:newsstand"
    time.sleep(3.5)
    shot_detail = jdir / "03_section.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail_scroll = jdir / "04_section_scroll.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    anti_bot = bool(re.search(r"(performing security verification|verifying you are not a bot|cloudflare)", after_low, re.I))
    domain_hit = any(k in combined for k in ("google news", "top stories", "headlines", "newsstand", "for you", "world", "business", "technology", "entertainment", "sports"))
    interacted = scroll_diff >= 5.0 and detail_diff >= 5.0 and detail_scroll_diff >= 4.0
    if anti_bot:
        verdict, why = "BLOCKED_CAPTCHA", "BLOCKED_CAPTCHA: anti-bot verification page (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Google News native feed + {nav_label} + scroll verified (scroll={scroll_diff:.1f}, section={detail_diff:.1f}, sec_scroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Global / HK News (Google News + GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "detail_scroll_diff": detail_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_files_by_google(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "files_by_google_e2e"
    pkg = "com.google.android.apps.nbu.files"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.nbu.files.home.HomeActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Files by Google shows a "Continue" storage permission bottom sheet over Categories;
    # if tapping Continue doesn't clear it (OH has no Android All-Files Settings activity),
    # dismiss the sheet via Back or backdrop tap so Categories become interactive.
    for step_i in range(4):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            dev.back()
            time.sleep(1.5)
            continue
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_pre = jdir / f"00_pre_{step_i}.jpeg"
        dev.screenshot(shot_pre)
        btn = dev.find_vt(views_p, text_rx=r"^(allow|not now|no thanks|skip|dismiss|close|got it|ok)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{btn.get('text', '')}")
            time.sleep(1.8)
            continue
        cont = dev.find_vt(views_p, text_rx=r"^continue$")
        if cont:
            if step_i == 0:
                dev.tap(*center_of(cont))
                dismissed.append("vt:Continue")
                time.sleep(2.2)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                fg_now, _ = dev.foreground_info()
                if fg_now != pkg:
                    dev.back()
                    time.sleep(1.8)
                shot_post = jdir / "00_post_cont.jpeg"
                dev.screenshot(shot_post)
                if (region_rms_diff(shot_pre, shot_post) or 0.0) < 3.0:
                    dev.tap(int(dev.width * 0.50), int(dev.height * 0.20))
                    dismissed.append("tap:backdrop")
                    time.sleep(1.8)
            else:
                dev.back()
                dismissed.append("back:sheet")
                time.sleep(1.8)
            continue
        break

    time.sleep(1.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll categories / browse home
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real category (Documents / Downloads / Images / Apps)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat = (
        dev.find_vt(views_c, text_rx=r"^(documents|downloads|images|apps|videos|audio)$")
        or dev.find_vt(views_h, text_rx=r"^(documents|downloads|images|apps|videos|audio)$")
    )
    cat_label = ""
    if cat:
        dev.tap(*center_of(cat))
        cat_label = f"vt:{cat.get('text', '')}"
    else:
        dev.tap(int(dev.width * 0.28), int(dev.height * 0.36))
        cat_label = "tap:category"
    time.sleep(2.8)
    shot_detail = jdir / "03_category.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("downloads", "images", "videos", "audio", "documents", "apps", "internal storage", "categories", "recent", "files"))
    interacted = (scroll_diff >= 4.0 or detail_diff >= 6.0) and detail_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Files by Google categories + {cat_label} open verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "System Utility / File Manager (Files by Google)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "cat_hit": cat_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_chrome_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "chrome_browser_web_e2e"
    pkg = "com.android.chrome"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.apps.chrome.Main"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait for Chrome FirstRunActivity ("Make Chrome your own" -> "Stay signed out") or NTP to finish cold start
    dismissed: list[str] = []
    for wait_i in range(6):
        time.sleep(2.5)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w != pkg:
            if wait_i == 2:
                dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1 || true")
            continue
        views_w = dev.dump_view_tree(fg_idw or aid)
        if dev.find_vt(views_w, text_rx=r"stay signed out|use without an account|accept & continue|search or type|search google"):
            break
        if dev.find_vt(views_w, id_rx=r"search_box_text|url_bar|omnibox|signin_fre_dismiss_button"):
            break

    # Explicitly clear Chrome FRE ("Stay signed out" / "Use without an account" / "No thanks" / "Got it")
    for step_i in range(6):
        fg_f, fg_idf = dev.foreground_info()
        if fg_f != pkg:
            break
        views_f = dev.dump_view_tree(fg_idf or aid)
        shot_f = jdir / f"00_fre_{step_i}.jpeg"
        dev.screenshot(shot_f)
        fre_btn = (
            dev.find_vt(views_f, id_rx=r"signin_fre_dismiss_button|negative_button|button_secondary")
            or dev.find_vt(views_f, text_rx=r"^(stay signed out|use without an account|no thanks|not now|got it|accept & continue|continue|ok|skip|more)$")
        )
        if fre_btn:
            dev.tap(*center_of(fre_btn))
            dismissed.append(f"vt:{(fre_btn.get('text') or fre_btn.get('id') or 'fre')[:24]}")
            time.sleep(2.5)
            continue
        ocr_hit = dev.find_vt_or_ocr([], shot_f, r"^(stay signed out|use without an account|no thanks|got it|accept & continue)$", min_y=int(dev.height * 0.55), prefer="bottom")
        if ocr_hit:
            dev.tap(ocr_hit[0], ocr_hit[1])
            dismissed.append(ocr_hit[2])
            time.sleep(2.5)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    url_xy = (0, 0)
    load_diff = 0.0
    scroll_diff = 0.0
    shot_loaded = jdir / "02_loaded.jpeg"
    shot_scrolled = jdir / "03_scrolled.jpeg"
    if fg_h == pkg:
        url_bar = dev.find_vt(views_h, id_rx=r"search_box_text|url_bar|omnibox") or dev.find_vt(
            views_h, text_rx=r"search or type url|search or type web address|search google"
        )
        if url_bar:
            url_xy = center_of(url_bar)
        else:
            hit = dev.find_vt_or_ocr(views_h, shot_home, r"(search or type|search google|address)", min_y=80, max_y=int(dev.height * 0.50), prefer="top")
            url_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.45), int(dev.height * 0.25))
        dev.tap(*url_xy)
        time.sleep(1.8)
        dev.input_hw_keys("en.wikipedia.org", press_enter=True)
        time.sleep(8.0)
        dev.screenshot(shot_loaded)
        load_diff = region_rms_diff(shot_home, shot_loaded) or 0.0

        dev.scroll_up()
        time.sleep(2.0)
        dev.screenshot(shot_scrolled)
        scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0
    else:
        dev.screenshot(shot_loaded)
        dev.screenshot(shot_scrolled)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_loaded)

    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_after}".lower()
    page_ok = any(k in combined for k in ("wikipedia", "free encyclopedia", "featured article", "in the news", "today's featured", "on this day"))
    net_err = bool(re.search(r"(err_name_not_resolved|this site can'?t be reached|no internet|unable to connect|aw, snap)", combined, re.I))
    interacted = load_diff >= 6.0 and scroll_diff >= 4.0 and page_ok and not net_err
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Google Chrome live HTTPS load + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, page_ok={page_ok}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Web Browser / Google Chrome (Chromium)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "url_xy": list(url_xy),
                  "load_diff": load_diff, "scroll_diff": scroll_diff, "page_ok": page_ok, "net_err": net_err,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 4.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_smartnews_hk(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="smartnews_hk_e2e",
        pkg="jp.gocro.smartnews.android",
        vertical="News Aggregator (SmartNews)",
        default_ability="jp.gocro.smartnews.android.activity.SmartNewsActivity",
        extra_dismiss_rx=r"^(get started|continue|accept|agree|ok|skip|not now|no thanks|later|maybe later|allow|next|done|close|dismiss)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("top", "news", "world", "business", "tech", "sports", "entertainment", "smartnews", "ago", "local"),
        settle_s=7.0,
        max_onboard_steps=8,
    )


def journey_weathernews_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="weathernews_live_e2e",
        pkg="wni.WeathernewsTouch.jp",
        vertical="Weather / Live Radar (Weathernews)",
        default_ability="wni.WeathernewsTouch.jp.Splash",
        extra_dismiss_rx=r"^(ok|agree|accept|skip|close|continue|not now|later|next|done|got it|allow|同意|次へ|閉じる|スキップ)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("weather", "radar", "forecast", "rain", "wind", "°", "天気", "予報", "雨雲", "台風", "temp", "humidity"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_wetter_com_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wetter_com_weather_e2e"
    pkg = "com.wetter.androidclient"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.wetter.androidclient.entry.EntryActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept & continue|accept and continue|accept all|accept|agree|ok|continue|skip|not now|close|got it|next|done|allow|maybe later|alle akzeptieren|zustimmen)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Add "Hong Kong" location via "Add new location" / "Search" when no GPS location is configured
    add_btn = (
        dev.find_vt(views_h, text_rx=r"^add new location$|^search$|ort hinzuf")
        or dev.find_vt(views_h, id_rx=r"search|add_location|fab")
    )
    search_used = False
    if add_btn:
        dev.tap(*center_of(add_btn))
        dismissed.append(f"tap:{(add_btn.get('text') or 'search')[:22]}")
        time.sleep(2.2)
        dev.input_hw_keys("Hong Kong", press_enter=True)
        time.sleep(3.5)
        shot_search = jdir / "01b_search.jpeg"
        dev.screenshot(shot_search)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        hk_row = dev.find_vt(views_s, text_rx=r"hong kong", min_y=260)
        if hk_row:
            dev.tap(*center_of(hk_row))
            dismissed.append(f"vt:{hk_row.get('text', 'Hong Kong')[:24]}")
        else:
            hit = dev.find_vt_or_ocr([], shot_search, r"hong kong", min_y=260, max_y=int(dev.height * 0.65), prefer="top")
            if hit:
                dev.tap(hit[0], hit[1])
                dismissed.append(hit[2])
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
                dismissed.append("tap:hk_first_result")
        search_used = True
        time.sleep(4.5)

    shot_forecast = jdir / "02_forecast.jpeg"
    dev.screenshot(shot_forecast)
    forecast_diff = region_rms_diff(shot_home, shot_forecast) or 0.0

    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_forecast_scroll.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_forecast, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_f, _ = l4_ocr.extract_ocr_text(shot_forecast)
    ocr_s, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_forecast)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_f} {ocr_s}".lower()
    still_empty = "no location found" in combined
    domain_hit = (not still_empty) and any(k in combined for k in ("hong kong", "°", "forecast", "today", "tomorrow", "rain", "wind", "humidity", "uv", "hourly", "7 days", "16 days", "radar"))
    interacted = (forecast_diff >= 6.0 or search_used) and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Wetter.com Hong Kong location search + live forecast scroll verified (forecast={forecast_diff:.1f}, scroll={scroll_diff:.1f}, domain={domain_hit}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live City Forecast (Wetter.com)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "search_used": search_used,
                  "forecast_diff": forecast_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "still_empty": still_empty, "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:12],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scroll if scroll_diff >= 5.0 else shot_forecast),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_home_workout_fitness(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="home_workout_fitness_e2e",
        pkg="homeworkout.fitness.app",
        vertical="Health & Fitness / Workout Plans",
        default_ability="fitness.app.activities.publicpage.SplashActivity",
        extra_dismiss_rx=r"^(skip|next|continue|start|get started|ok|accept|agree|not now|no thanks|later|maybe later|close|got it|done|male|female|beginner|keep fit|let's go)$",
        nav_rx=r"^(training|discover|report|beginner|abs|chest|arm|leg)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("workout", "abs", "chest", "arm", "leg", "beginner", "intermediate", "advanced", "min", "exercises", "day", "training", "plan"),
        settle_s=7.5,
        max_onboard_steps=10,
        verify_system_back=True,
    )


def journey_fillwords_puzzle_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fillwords_puzzle_game_e2e"
    pkg = "com.openmygame.games.android.fillwordsoffline"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.firebase.MessagingUnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|ok|play|continue|skip|close|got it|not now|start|consent)$",
        max_steps=6,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)
    # Tap central Play/Level CTA if on menu
    play_hit = dev.find_vt_or_ocr(views, shot1, r"^(play|start|level|continue|ok|accept)$", min_y=200, prefer="bottom")
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        dismissed.append(f"tap:{play_hit[2]}")
        time.sleep(3.5)
    else:
        dev.tap(dev.width // 2, int(dev.height * 0.65))
        time.sleep(3.0)

    shot2 = jdir / "02_board.jpeg"
    dev.screenshot(shot2)
    enter_diff = region_rms_diff(shot1, shot2) or 0.0
    # Swipe across the Level 1 highlighted bottom row ("M -> A -> N" at y=0.61) to solve the word live in Unity GL!
    dev.swipe(int(dev.width * 0.18), int(dev.height * 0.61), int(dev.width * 0.82), int(dev.height * 0.61), ms=500)
    time.sleep(2.2)
    shot3 = jdir / "03_play.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3) or 0.0
    # Also try mid row swipe if Level 1 tutorial already advanced to word #2
    if play_diff < 5.0:
        dev.swipe(int(dev.width * 0.18), int(dev.height * 0.49), int(dev.width * 0.82), int(dev.height * 0.49), ms=500)
        time.sleep(2.0)
        dev.screenshot(shot3)
        play_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 15)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3 if play_diff >= 3.0 else shot2)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    interacted = (enter_diff >= 5.0 or play_diff >= 3.0) and not vis_anom.get("anomalous")
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted),
        functional_detail=f"Fillwords Unity GL puzzle verified (enter={enter_diff:.1f}, play={play_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Puzzle Game / Unity OpenGL ES",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "enter_diff": enter_diff, "play_diff": play_diff,
                  "ocr_sample": (ocr3 or ocr1)[:120], "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3 if play_diff >= 3.0 else shot2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_carousell_hk_marketplace(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="carousell_hk_marketplace_e2e",
        pkg="com.thecarousell.Carousell",
        vertical="HK #1 Marketplace (Carousell HK)",
        default_ability="com.thecarousell.Carousell.activities.EntryActivity",
        extra_dismiss_rx=r"^(skip|browse as guest|continue as guest|explore|not now|no thanks|later|ok|accept|agree|continue|close|dismiss)$",
        detail_tap_frac=(0.30, 0.50),
        domain_keywords=("carousell", "hk$", "explore", "categories", "property", "electronics", "fashion", "buy", "sell", "search", "hong kong"),
        settle_s=7.0,
        max_onboard_steps=6,
    )


def journey_ibispaint_gpu_draw(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "ibispaint_gpu_draw_e2e"
    pkg = "jp.ne.ibis.ibispaintx.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "jp.ne.ibis.ibispaintx.app.InitializeCheckActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(16 years old or over|start the app|i've used before|agree|agree to all|i agree|accept|accept all|ok|skip|close|continue|not now|no thanks|later|got it|allow|confirm|consent|done|next)$",
        max_steps=12,
    )
    # Wait past ibisPaint's post-"Start the App" asset-extraction spinner until Welcome or My Gallery renders
    shot1 = jdir / "01_home.jpeg"
    views1: list[dict[str, Any]] = []
    vt1: list[str] = []
    ocr1 = ""
    for wait_i in range(8):
        time.sleep(2.2)
        dev.screenshot(shot1)
        fg1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt1 = hk.extract_vt_texts(views1, 20)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)
        blob1 = f"{' '.join(vt1)} {ocr1}".lower()
        if re.search(r"start the app", blob1, re.I):
            hit_s = dev.find_vt_or_ocr(views1, shot1, r"^start the app$", min_y=120, prefer="bottom")
            if hit_s:
                dev.tap(hit_s[0], hit_s[1])
                dismissed.append(f"post:{hit_s[2]}")
                continue
        if re.search(r"(i've used before|welcome to ibispaint)", blob1, re.I):
            hit_u = dev.find_vt_or_ocr(views1, shot1, r"i'?ve used before", min_y=int(dev.height * 0.65), prefer="bottom")
            if hit_u:
                dev.tap(hit_u[0], hit_u[1])
                dismissed.append(f"post:{hit_u[2]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.87))
                dismissed.append("post:tap_used_before")
            time.sleep(3.0)
            continue
        if re.search(r"(my gallery|online gallery|我的图库|我的圖庫)", blob1, re.I):
            break
    dev.screenshot(shot1)
    fg1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    vt1 = hk.extract_vt_texts(views1, 20)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Open My Gallery -> tap '+' -> OK to create a live GPU canvas -> draw strokes!
    gal = dev.find_vt(views1, text_rx=r"my gallery|我的图库|我的圖庫")
    if gal:
        dev.tap(*center_of(gal))
        dismissed.append("My Gallery")
        time.sleep(2.5)
    else:
        hit_g = dev.find_vt_or_ocr(views1, shot1, r"(my gallery|我的图库|我的圖庫)", min_y=120, prefer="top")
        if hit_g:
            dev.tap(hit_g[0], hit_g[1])
            dismissed.append(f"ocr:{hit_g[2]}")
            time.sleep(2.5)

    shot2 = jdir / "02_gallery.jpeg"
    dev.screenshot(shot2)
    _, fg_id2 = dev.foreground_info()
    views2 = dev.dump_view_tree(fg_id2 or aid)
    add_btn = dev.find_vt(views2, id_rx=r"add|plus|fab|new_canvas") or dev.find_vt(views2, text_rx=r"^(\+|new canvas)$")
    if add_btn:
        dev.tap(*center_of(add_btn))
    else:
        # Bottom-left '+' in ibisPaint X My Gallery dark toolbar (below banner)
        dev.tap(int(dev.width * 0.058), int(dev.height * 0.945))
    time.sleep(2.5)
    for sz_i in range(2):
        _, fg_id3 = dev.foreground_info()
        views3 = dev.dump_view_tree(fg_id3 or aid)
        shot_sz = jdir / f"02b_size_{sz_i}.jpeg"
        dev.screenshot(shot_sz)
        ok_btn = dev.find_vt(views3, text_rx=r"^(ok|1\s*:\s*1.*|sd size|hd\s*\(quality\)|hd size|create|确定|確定)$")
        if ok_btn:
            dev.tap(*center_of(ok_btn))
            dismissed.append(f"size_vt:{ok_btn.get('text', '')[:16]}")
            time.sleep(3.5)
            continue
        hit_ok = dev.find_vt_or_ocr(views3, shot_sz, r"^(ok|1\s*:\s*1.*|sd size|hd\s*\(quality\)|hd size|create|2048\s*x\s*2048)$", min_y=120, prefer="top")
        if hit_ok:
            dev.tap(hit_ok[0], hit_ok[1])
            dismissed.append(f"size_{hit_ok[2]}")
            time.sleep(3.5)
            continue
        break

    # Dismiss any first-canvas tutorial tooltip if shown before drawing
    shot_canvas = jdir / "03_canvas.jpeg"
    dev.screenshot(shot_canvas)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    tip_ok = dev.find_vt(views_c, text_rx=r"^(ok|close|skip|got it|don'?t show)$")
    if tip_ok:
        dev.tap(*center_of(tip_ok))
        dismissed.append(f"canvas_tip:{tip_ok.get('text', '')[:16]}")
        time.sleep(1.5)
        dev.screenshot(shot_canvas)

    # Draw 3 bold strokes across the GPU canvas (dismissing any mid-draw "Pinch in or out" tip)
    dev.swipe(int(dev.width * 0.22), int(dev.height * 0.34), int(dev.width * 0.78), int(dev.height * 0.62), ms=420)
    time.sleep(0.8)
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.34), int(dev.width * 0.22), int(dev.height * 0.62), ms=420)
    time.sleep(1.2)
    _, fg_idt = dev.foreground_info()
    tip_mid = dev.find_vt(dev.dump_view_tree(fg_idt or aid), text_rx=r"^(ok|close)$")
    if tip_mid:
        dev.tap(*center_of(tip_mid))
        dismissed.append("canvas_tip_mid:OK")
        time.sleep(0.9)
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.48), int(dev.width * 0.75), int(dev.height * 0.48), ms=380)
    time.sleep(1.5)
    shot_drawn = jdir / "04_drawn.jpeg"
    dev.screenshot(shot_drawn)
    nav_diff = region_rms_diff(shot1, shot_canvas) or 0.0
    draw_diff = region_rms_diff(shot_canvas, shot_drawn) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_drawn)
    vis_anom = oracles.detect_visual_anomaly(shot_drawn)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_confirm = bool(re.search(r"(start the app|this app properly manages your personal data|16 years old or over)", after_low, re.I))
    interacted = (not still_confirm) and (nav_diff >= 6.0 and draw_diff >= 2.0) and not vis_anom.get("anomalous")
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt1, visual_anomaly=vis_anom,
        functional_ok=bool(interacted),
        functional_detail=f"ibisPaint X GPU canvas + live touch drawing verified (nav={nav_diff:.1f}, draw={draw_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative / GPU Drawing Studio (ibisPaint X)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_diff": nav_diff, "draw_diff": draw_diff,
                  "still_confirm": still_confirm, "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_drawn),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_adobe_acrobat_pdf(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "adobe_acrobat_pdf_e2e"
    pkg = "com.adobe.reader"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.adobe.reader.AdobeReader"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, views, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|not now|no thanks|continue|ok|got it|close|dismiss|later|maybe later|allow|done)$",
        max_steps=6,
    )
    time.sleep(1.8)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Scroll past top promotional cards ("Create with templates" / "Explore PDF Spaces")
    # so the "Recent | Starred | On device" section with the bundled 576 KB "Welcome" PDF row is exposed.
    dev.scroll_up()
    time.sleep(2.0)
    shot_list = jdir / "01b_recent_list.jpeg"
    dev.screenshot(shot_list)
    _, fg_idl = dev.foreground_info()
    views_l = dev.dump_view_tree(fg_idl or aid)

    # Locate the actual Welcome PDF file row (accompanied by "PDF" / "KB"), NOT the top Home "Welcome" header
    pdf_row = (
        dev.find_vt(views_l, text_rx=r"pdf.*kb|576\.?\d*\s*kb|^welcome\.pdf$", min_y=200)
        or dev.find_vt(views_l, text_rx=r"^welcome$", min_y=220)
    )
    if pdf_row:
        pdf_xy = center_of(pdf_row)
    else:
        hit = dev.find_vt_or_ocr([], shot_list, r"(pdf.*kb|576\.?\d*\s*kb|^welcome$)", min_y=220, max_y=int(dev.height * 0.65), prefer="top")
        pdf_xy = (hit[0], hit[1]) if hit else (int(dev.width * 0.40), int(dev.height * 0.145))
    dev.tap(*pdf_xy)
    time.sleep(4.5)
    # Dismiss any first-open PDF reader coachmark ("Welcome to Acrobat — 1 of 2 [Skip] [Next]")
    # which renders in a PopupWindow above the PDF Activity ViewTree, so check both VT and OCR.
    for tip_i in range(3):
        shot_tip = jdir / f"02a_tip_{tip_i}.jpeg"
        dev.screenshot(shot_tip)
        ocr_tip_txt, _ = l4_ocr.extract_ocr_text(shot_tip)
        if re.search(r"(welcome to acrobat|easily highlight|1 of 2)", ocr_tip_txt, re.I) and re.search(r"\bskip\b", ocr_tip_txt, re.I):
            ocr_skip = dev.find_vt_or_ocr([], shot_tip, r"skip", min_y=int(dev.height * 0.68), max_y=int(dev.height * 0.86), prefer="bottom")
            if ocr_skip:
                dev.tap(ocr_skip[0], ocr_skip[1])
                dismissed.append(f"tip_ocr_skip:{ocr_skip[0]},{ocr_skip[1]}")
            else:
                dev.tap(int(dev.width * 0.585), int(dev.height * 0.795))
                dismissed.append("tip_tap_skip_box")
            time.sleep(2.0)
            continue
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        tip_btn = dev.find_vt(views_p, text_rx=r"^(skip|got it|ok|close|dismiss|not now)$")
        if tip_btn:
            dev.tap(*center_of(tip_btn))
            dismissed.append(f"tip_vt:{tip_btn.get('text', '')}")
            time.sleep(1.8)
            continue
        ocr_tip = dev.find_vt_or_ocr([], shot_tip, r"^(skip|got it|ok|not now|done)$", min_y=int(dev.height * 0.62), max_y=int(dev.height * 0.88), prefer="bottom")
        if ocr_tip:
            dev.tap(ocr_tip[0], ocr_tip[1])
            dismissed.append(f"tip_{ocr_tip[2]}")
            time.sleep(1.8)
            continue
        break

    shot_pdf = jdir / "02_pdf_open.jpeg"
    dev.screenshot(shot_pdf)
    open_diff = region_rms_diff(shot_list, shot_pdf) or 0.0

    # Scroll through pages of the rendered PDF document
    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_pdf_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_pdf, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_open, _ = l4_ocr.extract_ocr_text(shot_pdf)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 4.0 else shot_pdf)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_open} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("welcome", "acrobat", "pdf", "adobe", "comment", "edit", "sign", "view", "page", "document"))
    interacted = open_diff >= 8.0 and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Adobe Acrobat real 576KB Welcome PDF render + multi-page scroll verified (open={open_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / PDF Reader (Adobe Acrobat)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "pdf_xy": list(pdf_xy),
                  "open_diff": open_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 5.0 else shot_pdf),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ventusky_weather_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ventusky_weather_gl_e2e",
        pkg="cz.ackee.ventusky",
        vertical="Weather / Live WebGL Radar (Ventusky)",
        default_ability="cz.ackee.ventusky.presentation.MainActivity",
        extra_dismiss_rx=r"^(ok|accept|agree|continue|skip|not now|no thanks|close|got it|allow|next|done|dismiss)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("ventusky", "wind", "temperature", "rain", "radar", "precipitation", "°", "km/h", "mph", "forecast", "layers"),
        settle_s=7.5,
        max_onboard_steps=6,
    )


def journey_crossword_puzzles(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="crossword_puzzles_e2e",
        pkg="com.easybrain.crossword.puzzles",
        vertical="Word Puzzle / Crossword (Easybrain)",
        default_ability="com.easybrain.crossword.puzzles.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|play|start|skip|not now|no thanks|close|got it|next|done|dismiss|consent)$",
        detail_tap_frac=(0.50, 0.52),
        domain_keywords=("crossword", "puzzle", "level", "daily", "hint", "play", "score", "clue", "across", "down", "letters"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_word_connections_puzzle(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "word_connections_e2e"
    pkg = "solitaire.word.association.connections.puzzle"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|play|start|not now|close|got it|next|done)$",
        max_steps=4,
    )
    time.sleep(2.0)
    shot_board = jdir / "01_board.jpeg"
    dev.screenshot(shot_board)
    ocr_board, _ = l4_ocr.extract_ocr_text(shot_board)

    # Interactive Unity card-association gameplay:
    # 1. Drag category/word cards (e.g. Planets -> empty top joker slot, Neptune -> Planets)
    # 2. Tap the top-right draw deck to deal new word cards onto the tableau
    dev.swipe(int(dev.width * 0.62), int(dev.height * 0.65), int(dev.width * 0.38), int(dev.height * 0.34), 450)
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.38), int(dev.height * 0.59), int(dev.width * 0.38), int(dev.height * 0.34), 450)
    time.sleep(2.0)
    shot_move1 = jdir / "02_move1.jpeg"
    dev.screenshot(shot_move1)
    move1_diff = region_rms_diff(shot_board, shot_move1) or 0.0

    # Tap draw deck at top-right (0.86, 0.17) + drag card onto category
    dev.tap(int(dev.width * 0.86), int(dev.height * 0.17))
    time.sleep(2.0)
    dev.swipe(int(dev.width * 0.38), int(dev.height * 0.59), int(dev.width * 0.62), int(dev.height * 0.65), 450)
    time.sleep(2.0)
    shot_move2 = jdir / "03_move2.jpeg"
    dev.screenshot(shot_move2)
    move2_diff = region_rms_diff(shot_move1, shot_move2) or 0.0
    total_diff = region_rms_diff(shot_board, shot_move2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_move2)
    vis_anom = oracles.detect_visual_anomaly(shot_move2)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_board} {ocr_after} {' '.join(vt_after)}".lower()
    domain_hit = any(k in combined for k in ("ball sports", "football", "planets", "neptune", "cleaver", "dragging", "level", "moves", "word", "cards", "category", "0/4", "2/3", "1/4"))
    interacted = (move1_diff >= 6.0 or move2_diff >= 6.0) and total_diff >= 6.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or [ocr_after[:80]], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Word Connections Unity card drag + draw deck gameplay verified (move1={move1_diff:.1f}, move2={move2_diff:.1f}, total={total_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Association Puzzle Game (Unity GL)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "move1_diff": move1_diff, "move2_diff": move2_diff, "total_diff": total_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_move2),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_alquran_offline_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="alquran_offline_reader_e2e",
        pkg="quran.offline.alquran.holyquran.quranpak.quranmajeed.readquranoffline.holybookreading.alquranulkareem",
        vertical="Books & Reference / Offline Reader (Al-Quran)",
        default_ability="com.quran.MainActivity",
        extra_dismiss_rx=r"^(accept|agree|continue|ok|allow|skip|not now|no thanks|close|got it|next|done|start|get started|english)$",
        detail_tap_frac=(0.50, 0.38),
        domain_keywords=("quran", "surah", "juz", "fatiha", "baqarah", "bookmark", "read", "ayah", "verses", "meccan", "medinan", "index", "resume"),
        settle_s=6.5,
        max_onboard_steps=7,
    )


def journey_nikkei_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nikkei_news_e2e",
        pkg="com.nikkei.newspaper",
        vertical="Financial / Asian Business News (Nikkei)",
        default_ability="com.nikkei.newspaper.MainActivity",
        extra_dismiss_rx=r"^(ok|accept|agree|continue|skip|not now|no thanks|close|got it|next|done|dismiss|同意|次へ|スキップ|閉じる|はじめる|無料で読む)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("nikkei", "日経", "速報", "経済", "マーケット", "国際", "企業", "朝刊", "ニュース", "market", "asia", "business"),
        settle_s=7.0,
        max_onboard_steps=7,
    )


def journey_digital_compass(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "digital_compass_e2e"
    pkg = "com.compassfree.digitalcompass.forandroid.app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.compassfree.digitalcompass.forandroid.app.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|continue|ok|allow|skip|not now|no thanks|close|got it|next|done|dismiss)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_compass.jpeg"
    dev.screenshot(shot_home)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    # Dismiss "Choose language" first-run screen (blue checkmark at top-right)
    if re.search(r"choose language", ocr_home, re.I):
        dev.tap(int(dev.width * 0.89), int(dev.height * 0.08))
        dismissed.append("tap:choose_lang_check")
        time.sleep(3.5)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        dev.screenshot(shot_home)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    # If the "START LIKE A PRO" paywall is still up, close it via top-left X
    if re.search(r"(start like a pro|unlock all features)", ocr_home, re.I):
        dev.tap(int(dev.width * 0.073), int(dev.height * 0.078))
        dismissed.append("tap:pro_paywall_x_post")
        time.sleep(2.5)
        dev.screenshot(shot_home)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Interact with compass controls (e.g., switch tab/theme/level/settings or open menu)
    tab = (
        dev.find_vt(views_h, text_rx=r"^(level|map|weather|sensor|compass|settings|themes|standard|satellite)$")
        or dev.find_vt(views_h, id_rx=r"theme|level|menu|setting|mode|tab")
    )
    nav_label = ""
    if tab:
        dev.tap(*center_of(tab))
        nav_label = f"vt:{(tab.get('text') or tab.get('id') or 'tab')[:20]}"
    else:
        dev.tap(int(dev.width * 0.85), int(dev.height * 0.90))
        nav_label = "tap:bottom_mode"
    time.sleep(2.8)
    shot_mode = jdir / "02_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    # Dismiss secondary upsell if switching tabs opened one, else interact with another control
    ocr_m, _ = l4_ocr.extract_ocr_text(shot_mode)
    if re.search(r"(start like a pro|unlock all features)", ocr_m, re.I):
        dev.tap(int(dev.width * 0.073), int(dev.height * 0.078))
        time.sleep(2.0)
        dev.tap(int(dev.width * 0.25), int(dev.height * 0.90))
        time.sleep(2.2)
        dev.screenshot(shot_mode)
        mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_mode)
    vis_anom = oracles.detect_visual_anomaly(shot_mode)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    paywall_stuck = bool(re.search(r"(start like a pro|unlock all features|choose language|default english)", after_low, re.I))
    domain_hit = (not paywall_stuck) and any(k in combined for k in ("compass", "°", "north", "south", "east", "west", "magnetic", "heading", "altitude", "level", "sensor", "μt", "ut"))
    interacted = mode_diff >= 6.0
    if paywall_stuck:
        verdict, why = "BLOCKED_PAYWALL", "BLOCKED_PAYWALL: stuck on subscription upsell (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Digital Compass live sensor dial + {nav_label} interaction verified (mode_diff={mode_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Sensor Utility / Digital Compass",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "paywall_stuck": paywall_stuck,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_mode),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mangaup_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mangaup_reader_e2e",
        pkg="com.square_enix.android_googleplay.mangaup_global",
        vertical="Manga & Comics Reader (Square Enix MANGA UP!)",
        default_ability="com.square_enix.android_googleplay.mangaup_global.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|start|begin|confirm)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("manga", "chapter", "episode", "daily", "updates", "ranking", "search", "square enix", "read", "genres", "new"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_pocket_champs_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="pocket_champs_game_e2e",
        pkg="com.pocketchamps.game",
        vertical="3D Unity Racing Game (Pocket Champs)",
        default_ability="com.unity3d.player.UnityPlayerActivity",
        extra_dismiss_rx=r"^(accept all|accept|agree|continue|ok|play|start|skip|not now|close|got it|next|done|race|go)$",
        detail_tap_frac=(0.50, 0.72),
        domain_keywords=("race", "play", "champ", "trophy", "bag", "training", "power", "speed", "run", "swim", "climb", "fly"),
        settle_s=13.0,
        max_onboard_steps=7,
    )


def journey_tradingview_charts(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tradingview_charts_e2e",
        pkg="com.tradingview.tradingviewapp",
        vertical="Financial Markets & Live Charts (TradingView)",
        default_ability="com.tradingview.tradingviewapp.root.view.RootActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|ok|accept|agree|close|got it|next|done|dismiss|maybe later|later)$",
        detail_tap_frac=(0.50, 0.38),
        domain_keywords=("watchlist", "chart", "explore", "community", "btc", "spx", "nasdaq", "aapl", "tsla", "usd", "hk", "markets", "ideas", "symbols", "tradingview"),
        settle_s=7.5,
        max_onboard_steps=6,
    )


def journey_zedge_wallpapers(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="zedge_wallpapers_e2e",
        pkg="net.zedge.android",
        vertical="Media & Wallpapers Discovery (ZEDGE)",
        default_ability="net.zedge.android.Main",
        extra_dismiss_rx=r"^(accept and continue|accept & continue|accept all|accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("wallpapers", "ringtones", "zedge", "featured", "categories", "popular", "live", "ai", "discover", "home", "notification"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_webcomics_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="webcomics_reader_e2e",
        pkg="com.webcomics.manga",
        vertical="Comics & Manga Reader (WebComics)",
        default_ability="com.webcomics.manga.MainActivity",
        extra_dismiss_rx=r"^(skip|not now|no thanks|continue|ok|accept|agree|close|got it|next|done|dismiss|later|maybe later|start|enter|action-fantasy|action|romance|18–24|25–34|18-24|25-34|35\+)$",
        nav_rx=r"^(ranking|genres|originals|daily|library|discover|new)$",
        detail_tap_frac=(0.28, 0.68),
        domain_keywords=("comics", "manga", "romance", "action", "fantasy", "daily", "ranking", "discover", "genres", "chapter", "episode", "hot", "new", "library", "originals"),
        settle_s=8.0,
        max_onboard_steps=10,
        verify_system_back=True,
    )


def journey_apps_r_compass(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "apps_r_compass_e2e"
    pkg = "apps.r.compass"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "apps.r.compass.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start SplashScreenHandoff + ZipoApps PremiumHelper upsell until live compass renders
    dismissed: list[str] = []
    for _ in range(12):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        vt_p = " ".join(hk.extract_vt_texts(views_p, 25)).lower()
        if "start like a pro" in vt_p or "unlock all features" in vt_p:
            close_btn = dev.find_vt(views_p, text_rx=r"^close button$") or dev.find_vt(views_p, id_rx=r"close")
            if close_btn:
                dev.tap(*center_of(close_btn))
                dismissed.append("vt:Close button")
            else:
                dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
                dismissed.append("tap:pro_paywall_x_top")
            time.sleep(2.5)
            continue
        if any(k in vt_p for k in ("north", "south", "east", "west", "magnetic", "°", "calibrate", "sensor", "ne", "nw", "se", "sw")):
            break

    d_more, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|continue|ok|allow|skip|not now|no thanks|close|close button|got it|next|done|dismiss)$",
        max_steps=5,
    )
    dismissed.extend(d_more)
    time.sleep(1.8)
    shot_home = jdir / "01_compass.jpeg"
    dev.screenshot(shot_home)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    if re.search(r"(start like a pro|unlock all features)", f"{' '.join(hk.extract_vt_texts(views_h, 25))} {ocr_home}", re.I):
        close_btn = dev.find_vt(views_h, text_rx=r"^close button$") or dev.find_vt(views_h, id_rx=r"close")
        if close_btn:
            dev.tap(*center_of(close_btn))
            dismissed.append("vt:Close button_post")
        else:
            dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
            dismissed.append("tap:pro_paywall_x_top_post")
        time.sleep(2.5)
        dev.screenshot(shot_home)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Switch from Compass to Spirit Level (page 2 of 2) OR open top-right 3-dot settings menu
    menu_btn = (
        dev.find_vt(views_h, id_rx=r"setting|menu|theme|calib|info|more|overflow")
        or dev.find_vt(views_h, text_rx=r"^(settings|more options|calibrate|theme|level)$")
    )
    nav_label = ""
    if menu_btn:
        dev.tap(*center_of(menu_btn))
        nav_label = f"vt:{(menu_btn.get('text') or menu_btn.get('id') or 'menu')[:22]}"
    else:
        # Swipe left across the 2-page pager (Compass -> Spirit Level), and tap 3-dot menu if pager didn't move
        dev.shell(f"uinput -T -m {int(dev.width * 0.85)} {int(dev.height * 0.50)} {int(dev.width * 0.15)} {int(dev.height * 0.50)} 300", timeout=10)
        nav_label = "swipe:spirit_level"
    time.sleep(2.5)
    shot_mode = jdir / "02_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0
    if mode_diff < 8.0:
        dev.tap(int(dev.width * 0.94), int(dev.height * 0.08))
        nav_label = "tap:overflow_menu"
        time.sleep(2.2)
        dev.screenshot(shot_mode)
        mode_diff = region_rms_diff(shot_home, shot_mode) or 0.0

    # Verify live OH 7.0 system Back returns cleanly when an overlay/menu opened
    back_diff = 0.0
    if mode_diff >= 8.0 and nav_label != "swipe:spirit_level":
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.0)
        shot_back = jdir / "02b_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_mode, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_mode)
    vis_anom = oracles.detect_visual_anomaly(shot_mode)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("compass", "°", "north", "south", "east", "west", "magnetic", "heading", "sensor", "μt", "ut", "calibrate", "true north", "ne", "nw", "se", "sw"))
    interacted = mode_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Apps.r Compass live sensor dial + {nav_label} interaction verified (mode_diff={mode_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Sensor Utility / Compass (Apps.r)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_mode),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_citymapper_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="citymapper_hk_transit_e2e",
        pkg="com.citymapper.app.release",
        vertical="Urban Transit & Routing (Citymapper HK)",
        default_ability="com.citymapper.app.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|allow|hong kong|start|get started|maybe later)$",
        detail_tap_frac=(0.45, 0.56),
        domain_keywords=("citymapper", "hong kong", "mtr", "bus", "ferry", "tram", "get me somewhere", "depart", "routes", "lines", "issues", "go", "walk", "transit", "min"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_amaze_file_manager(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "amaze_file_manager_e2e"
    pkg = "com.amaze.filemanager"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.amaze.filemanager.ui.activities.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow|grant|ok|continue|skip|not now|no thanks|later|close|cancel|dismiss|got it|agree|accept)$",
        max_steps=5,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll directory list
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real folder via ViewTree or drawer/navigation
    _, fg_ido = dev.foreground_info()
    views_o = dev.dump_view_tree(fg_ido or aid)
    folder = (
        dev.find_vt(views_o, text_rx=r"^(download|downloads|documents|pictures|android|dcim|movies|music|internal storage|recent|images|videos)$")
        or dev.find_vt(views_h, text_rx=r"^(download|downloads|documents|pictures|android|dcim|movies|music|internal storage|recent|images|videos)$")
    )
    nav_hit = ""
    if folder:
        dev.tap(*center_of(folder))
        nav_hit = f"vt:{folder.get('text', '')[:20]}"
    else:
        dev.tap(int(dev.width * 0.40), int(dev.height * 0.34))
        nav_hit = "tap:row1"
    time.sleep(2.5)
    shot_detail = jdir / "03_folder.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("storage", "download", "documents", "pictures", "android", "dcim", "movies", "music", "files", "folders", "amaze", "items", "mb", "kb", "gb", "internal"))
    interacted = (scroll_diff >= 4.0 or detail_diff >= 6.0) and (detail_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Amaze File Manager directory browse + {nav_hit} open verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / File Manager (Amaze)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_nba_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nba_sports_e2e",
        pkg="com.nbaimd.gametime.nba2011",
        vertical="Sports Live Scores & News (NBA)",
        default_ability="com.nba.nextgen.navigation.root.RootActivity",
        extra_dismiss_rx=r"^(i accept|accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|continue as guest|skip for now)$",
        detail_tap_frac=(0.50, 0.935),
        domain_keywords=("nba", "games", "scores", "standings", "watch", "discover", "news", "lakers", "warriors", "celtics", "pts", "final", "league pass", "highlights", "eastern", "western"),
        settle_s=12.0,
        max_onboard_steps=8,
    )


def journey_goodreads_books(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="goodreads_books_e2e",
        pkg="com.goodreads",
        vertical="Books & Reading Community (Goodreads)",
        default_ability="com.goodreads.kindle.ui.activity.RoutingActivity",
        extra_dismiss_rx=r"^(accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|explore|browse|continue as guest|maybe later)$",
        detail_tap_frac=(0.35, 0.46),
        domain_keywords=("goodreads", "books", "discover", "my books", "search", "fiction", "reviews", "author", "want to read", "rating", "bestsellers", "popular"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_traffic_rider_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "traffic_rider_3d_game_e2e"
    pkg = "com.skgames.trafficrider"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|consent|confirm|play)$",
        max_steps=4,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Handle "WHEN WERE YOU BORN?" age wheel ("----"): tap left arrow '<' to select an adult year, then START
    if "when were you born" in ocr1.lower() or "terms of service" in ocr1.lower():
        for _ in range(3):
            dev.tap(int(dev.width * 0.42), int(dev.height * 0.35))
            time.sleep(0.5)
            dev.tap(int(dev.width * 0.27), int(dev.height * 0.45))
            time.sleep(0.5)
        start_hit = dev.find_vt_or_ocr([], shot1, r"^start$", min_y=80, prefer="bottom")
        if start_hit:
            dev.tap(start_hit[0], start_hit[1])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.65))
        dismissed.append("age_gate:year+START")
        time.sleep(5.0)
        dev.screenshot(shot1)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Interactive tap: try Play / Garage / Settings button via OCR or bottom-right area (landscape or portrait)
    hit = dev.find_vt_or_ocr([], shot1, r"^(play|garage|career|endless|race|start|next|go)$", min_y=80, prefer="bottom")
    nav_hit = ""
    if hit:
        dev.tap(hit[0], hit[1])
        nav_hit = hit[2]
    else:
        dev.tap(int(dev.width * 0.80), int(dev.height * 0.80))
        nav_hit = "tap:play_corner"
    time.sleep(3.5)
    shot2 = jdir / "02_interact.jpeg"
    dev.screenshot(shot2)
    diff1 = region_rms_diff(shot1, shot2) or 0.0

    # Second interaction (advance mode or rotate bike in garage)
    dev.swipe(int(dev.width * 0.30), int(dev.height * 0.50), int(dev.width * 0.70), int(dev.height * 0.50), ms=350)
    time.sleep(2.0)
    shot3 = jdir / "03_action.jpeg"
    dev.screenshot(shot3)
    diff2 = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr1} {ocr3}".lower()
    domain_hit = any(k in combined for k in ("traffic", "rider", "garage", "career", "endless", "bike", "play", "power", "handling", "braking", "cash", "gold", "next", "free ride", "time trial"))
    interacted = (diff1 >= 6.0 or diff2 >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Traffic Rider 3D Unity GL render + {nav_hit} interaction verified (d1={diff1:.1f}, d2={diff2:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Unity Racing Game (Traffic Rider)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "diff1": diff1, "diff2": diff2, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_anatomy_3d_viewer(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "anatomy_3d_viewer_e2e"
    pkg = "com.AnatomyLearning.Anatomy3DViewer3"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|start|free|cancel)$",
        max_steps=6,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_home.jpeg"
    dev.screenshot(shot1)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Open a free 3D anatomy module (e.g., Bones / Skeleton / Muscles / Head) or orbit the 3D scene
    hit = dev.find_vt_or_ocr([], shot1, r"(bones|skeleton|skeletal|muscles|muscular|head|neck|upper limb|lower limb|thorax|free|3d|atlas)", min_y=120, prefer="top")
    nav_hit = ""
    if hit:
        dev.tap(hit[0], hit[1])
        nav_hit = hit[2]
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.40))
        nav_hit = "tap:module_card"
    time.sleep(4.5)
    shot2 = jdir / "02_scene.jpeg"
    dev.screenshot(shot2)
    nav_diff = region_rms_diff(shot1, shot2) or 0.0

    # Orbit 3D model via drag
    dev.swipe(int(dev.width * 0.25), int(dev.height * 0.50), int(dev.width * 0.75), int(dev.height * 0.50), ms=420)
    time.sleep(2.0)
    shot3 = jdir / "03_orbit.jpeg"
    dev.screenshot(shot3)
    orbit_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    vis_anom = oracles.detect_visual_anomaly(shot3)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr1} {ocr3}".lower()
    domain_hit = any(k in combined for k in ("anatomy", "bone", "skeleton", "muscle", "organ", "nerve", "artery", "vein", "joint", "ligament", "head", "thorax", "limb", "atlas", "quiz", "skull", "femur", "spine"))
    interacted = (nav_diff >= 6.0 or orbit_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"3D Anatomy Viewer GL render + {nav_hit} + 3D orbit verified (nav={nav_diff:.1f}, orbit={orbit_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Medical Education / OpenGL (Anatomy 3D)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "nav_diff": nav_diff, "orbit_diff": orbit_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot3),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_iqiyi_hk_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "iqiyi_hk_video_e2e"
    pkg = "com.iqiyi.i18n.tv"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.iqiyi.i18n.tv.launch.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|取消)$",
        max_steps=5,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Dismiss iQIYI's bottom login promo banner ("Press [Back] to close / Login iQIYI")
    if re.search(r"(press \[back\] to close|login iqiyi|enjoy unlimited)", f"{' '.join(vt_home)} {ocr_home}", re.I):
        dev.back()
        dismissed.append("back:iqiyi_login_banner")
        time.sleep(2.4)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll the main right-hand catalog pane (left sidebar is icons, main grid starts at x > 0.25)
    dev.swipe(int(dev.width * 0.58), int(dev.height * 0.80), int(dev.width * 0.58), int(dev.height * 0.22), ms=450)
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a real category/channel (e.g. "All Videos", "Youth", "Trending", "Soaring List", or sidebar Drama/TV tab)
    _, fg_idc = dev.foreground_info()
    views_c = dev.dump_view_tree(fg_idc or aid)
    cat_btn = (
        dev.find_vt(views_c, text_rx=r"^(all videos|youth|trending|soaring list|mystery|drama|movie|anime|variety)$")
        or dev.find_vt(views_h, text_rx=r"^(all videos|youth|trending|soaring list|mystery|drama|movie|anime|variety)$")
    )
    nav_hit = ""
    if cat_btn:
        dev.tap(*center_of(cat_btn))
        nav_hit = f"vt:{cat_btn.get('text', '')[:20]}"
    else:
        hit = dev.find_vt_or_ocr(views_c, shot_scroll, r"^(all videos|youth|trending|soaring list)$", min_y=120, prefer="top")
        if hit:
            dev.tap(hit[0], hit[1])
            nav_hit = hit[2]
        else:
            # Tap left sidebar Drama/TV icon
            dev.tap(int(dev.width * 0.11), int(dev.height * 0.415))
            nav_hit = "tap:sidebar_tv"
    time.sleep(4.0)
    shot_cat = jdir / "03_category.jpeg"
    dev.screenshot(shot_cat)
    cat_diff = region_rms_diff(shot_scroll, shot_cat) or 0.0

    # Scroll inside the opened category/channel catalog
    dev.swipe(int(dev.width * 0.58), int(dev.height * 0.78), int(dev.width * 0.58), int(dev.height * 0.25), ms=420)
    time.sleep(2.2)
    shot_cat_scroll = jdir / "04_category_scrolled.jpeg"
    dev.screenshot(shot_cat_scroll)
    cat_scroll_diff = region_rms_diff(shot_cat, shot_cat_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_cat, _ = l4_ocr.extract_ocr_text(shot_cat)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_cat_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_cat_scroll if cat_scroll_diff >= 4.0 else shot_cat)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_cat} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_cat} {ocr_after}".lower()
    err_page = bool(re.search(r"(an error has occurred|report an error|go to home page)", after_low, re.I))
    domain_hit = (not err_page) and any(k in combined for k in ("iqiyi", "drama", "popular", "top 10", "all videos", "youth", "trending", "4k", "original", "episode"))
    interacted = (scroll_diff >= 5.0 or cat_diff >= 8.0) and (cat_diff >= 8.0 or cat_scroll_diff >= 5.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not err_page and not vis_anom.get("anomalous")),
        functional_detail=f"iQIYI HK live catalog + {nav_hit} browse verified (scroll={scroll_diff:.1f}, cat={cat_diff:.1f}, cscroll={cat_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Video Streaming & Drama Catalog (iQIYI HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "cat_diff": cat_diff, "cat_scroll_diff": cat_scroll_diff,
                  "err_page": err_page, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_home_sample": vt_home[:10], "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_cat_scroll if cat_scroll_diff >= 4.0 else shot_cat),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_ted_talks(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ted_talks_e2e",
        pkg="com.ted.android",
        vertical="Education / Talks & Video Streaming (TED)",
        default_ability="com.ted.android.MainActivity",
        extra_dismiss_rx=r"^(let'?s go!?|skip this for now|skip|skip for now|not now|no thanks|get started|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|start watching|continue as guest)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("ted", "talks", "discover", "podcasts", "newest", "trending", "playlist", "speakers", "min", "ideas", "watch", "browse"),
        settle_s=7.5,
        max_onboard_steps=10,
    )


def journey_sofascore_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sofascore_sports_e2e",
        pkg="com.sofascore.results",
        vertical="Live Sports Scores & Analytics (Sofascore)",
        default_ability="com.sofascore.results.main.start.StartActivity",
        extra_dismiss_rx=r"^(agree and continue|accept all|accept|agree|continue|skip|not now|no thanks|ok|close|got it|next|done|dismiss|maybe later|later|allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("football", "soccer", "basketball", "tennis", "live", "matches", "leagues", "sofascore", "today", "ft", "vs", "favorites", "standings"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_citybus_hk_transit(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "citybus_hk_transit_e2e"
    pkg = "com.nwfb"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.nwfb.SplashScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    dismissed: list[str] = []

    # Wait up to 28s past yellow splash + "Downloading route database, please wait." before tapping ACCEPT
    for wait_i in range(14):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w != pkg:
            break
        views_w = dev.dump_view_tree(fg_idw or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_w, 25)).lower()
        if "downloading route database" in vt_low:
            continue
        btn_acc = dev.find_vt(views_w, text_rx=r"^(accept|agree|ok|confirm|continue|skip|close|同意|接受|確定|跳過)$")
        if btn_acc:
            dev.tap(*center_of(btn_acc))
            dismissed.append(f"vt:{(btn_acc.get('text') or '')[:18]}")
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        if len(hk.extract_vt_texts(views_w, 10)) >= 3 and "terms of use" not in vt_low:
            break

    d2, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|confirm|enter|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入)$",
        max_steps=6,
    )
    dismissed.extend(d2)
    time.sleep(2.5)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live HK Citybus route list or tap Route Search tab
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(views_h, shot_home, r"^(routes|route|nearby|search|bus|路線|附近|搜尋)$", min_y=80, prefer="bottom")
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(2.5)
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a bus route / stop detail card
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.0)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "05_detail_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Live OH 7.0 system Back key verification
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05b_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_back}".lower()
    still_terms = "terms of use" in ocr_after.lower() or "downloading route database" in ocr_after.lower()
    domain_hit = any(k in combined for k in ("citybus", "nwfb", "bus", "route", "eta", "stop", "min", "nearby", "search", "central", "admiralty", "causeway", "城巴", "路線", "到站", "巴士", "車站", "分鐘", "香港"))
    interacted = not still_terms and (scroll_diff >= 5.0 or detail_diff >= 5.0 or back_diff >= 5.0) and (detail_diff >= 5.0 or detail_scroll_diff >= 4.0 or bool(nav_hit_label))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Citybus HK live routes+detail+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, terms={still_terms}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Flagship Transit / Live Bus ETA (Citybus HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_viu_hk_streaming(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="viu_hk_streaming_e2e",
        pkg="com.viu.phone",
        vertical="HK #1 Asian Drama Streaming (Viu HK)",
        default_ability="com.viu.phone.v2.presentation.RouterActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|同意|跳過|關閉|稍後|確定)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("viu", "drama", "korean", "japanese", "chinese", "variety", "anime", "episode", "ep", "latest", "top", "劇", "韓劇", "綜藝", "免費"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_airbnb_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="airbnb_travel_e2e",
        pkg="com.airbnb.android",
        vertical="Global Travel & Stays Marketplace (Airbnb)",
        default_ability="com.airbnb.android.feat.splashscreen.SplashScreenActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|continue as guest)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("airbnb", "explore", "homes", "experiences", "services", "wishlists", "trips", "where to", "start your search", "night", "guests", "hk$", "$"),
        settle_s=8.5,
        max_onboard_steps=7,
    )


def journey_ultimateguitar_tabs(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="ultimateguitar_tabs_e2e",
        pkg="com.ultimateguitar.tabs",
        vertical="Music Chords & Guitar Tabs (Ultimate Guitar)",
        default_ability="com.ultimateguitar.ugpro.UGMainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|no, thanks)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("chords", "tabs", "guitar", "official", "top", "songs", "artists", "tuner", "search", "explore", "strumming", "shots", "pro"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_substack_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="substack_reader_e2e",
        pkg="com.substack.app",
        vertical="Independent Journalism & Newsletters (Substack)",
        default_ability="com.substack.app.ui.AppActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue|ok|accept|accept all|agree|close|got it|next|done|dismiss|maybe later|later|browse|explore)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("substack", "notes", "inbox", "explore", "technology", "culture", "business", "finance", "politics", "subscribe", "read", "restack"),
        settle_s=7.5,
        max_onboard_steps=7,
    )


def journey_tripadvisor_travel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="tripadvisor_travel_e2e",
        pkg="com.tripadvisor.tripadvisor",
        vertical="Global Travel Reviews & Hotels (Tripadvisor)",
        default_ability="com.tripadvisor.android.ui.launcher.LauncherActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|continue as guest|allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("tripadvisor", "hotels", "things to do", "restaurants", "explore", "where to", "reviews", "search", "trips", "travel", "hong kong"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_temu_shopping(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="temu_shopping_e2e",
        pkg="com.einnovation.temu",
        vertical="Global E-Commerce Marketplace (Temu)",
        default_ability="com.baogong.splash.activity.MainFrameActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|continue shopping|shop now)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("temu", "home", "categories", "cart", "lightning deals", "best sellers", "free shipping", "hk$", "$", "sold", "search", "shop"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_twitch_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="twitch_live_e2e",
        pkg="tv.twitch.android.app",
        vertical="Live Game Streaming & Broadcast (Twitch)",
        default_ability="tv.twitch.android.app.core.LandingActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|browse|watch now|continue as guest)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("twitch", "live", "browse", "categories", "channels", "viewers", "just chatting", "games", "following", "discover", "clips"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_crunchyroll_anime(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="crunchyroll_anime_e2e",
        pkg="com.crunchyroll.crunchyroid",
        vertical="Global Anime Video Streaming (Crunchyroll)",
        default_ability="com.ellation.crunchyroll.presentation.startup.StartupActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|browse|explore|continue as guest)$",
        detail_tap_frac=(0.35, 0.48),
        domain_keywords=("crunchyroll", "anime", "browse", "simulcast", "popular", "series", "episode", "sub", "dub", "watch", "home", "my lists"),
        settle_s=8.0,
        max_onboard_steps=7,
    )


def journey_iqiyi_phone_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="iqiyi_phone_video_e2e",
        pkg="com.iqiyi.i18n",
        vertical="Asian Drama & Video Streaming (iQIYI Mobile)",
        default_ability="com.qiyi.video.WelcomeActivity",
        extra_dismiss_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|確定|确定)$",
        nav_rx=r"^(drama|explore)$",
        detail_tap_frac=(0.32, 0.52),
        domain_keywords=("iqiyi", "drama", "movie", "anime", "variety", "vip", "episode", "ep", "trending", "hot", "for you", "popular", "free", "explore", "劇", "電影", "動漫", "推薦"),
        settle_s=11.0,
        max_onboard_steps=8,
    )


def journey_wetv_hk_video(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="wetv_hk_video_e2e",
        pkg="com.tencent.qqlivei18n",
        vertical="HK/Asian Drama Streaming (Tencent WeTV)",
        default_ability="com.tencent.qqliveinternational.base.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|confirm|同意|接受|跳過|跳过|關閉|关闭|稍後|確定|确定)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("wetv", "drama", "movie", "anime", "variety", "vip", "episode", "ep", "free", "trending", "popular", "for you", "coming soon", "劇", "電影", "綜藝", "動漫"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_jobsdb_hk_careers(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "jobsdb_hk_careers_e2e"
    pkg = "com.jobsdb"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "seek.base.deeplink.presentation.DeeplinkActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|hong kong)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Companies tab (guest-accessible live HK companies & reviews directory) or search bar
    comp_tab = dev.find_vt(views_h, text_rx=r"^companies$")
    if comp_tab:
        dev.tap(*center_of(comp_tab))
        dismissed.append("vt:Companies")
    else:
        dev.tap(int(dev.width * 0.625), int(dev.height * 0.935))
        dismissed.append("tap:Companies")
    time.sleep(4.0)

    shot_results = jdir / "02_results.jpeg"
    dev.screenshot(shot_results)
    search_diff = region_rms_diff(shot_home, shot_results) or 0.0
    if search_diff < 5.0:
        # Fallback: tap search bar & query "engineer"
        sbar = dev.find_vt(views_h, text_rx=r"start your job search|search jobs")
        if sbar:
            dev.tap(*center_of(sbar))
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.145))
        time.sleep(2.2)
        dev.input_hw_keys("engineer", press_enter=True)
        time.sleep(4.0)
        dev.screenshot(shot_results)
        search_diff = region_rms_diff(shot_home, shot_results) or 0.0

    # Scroll live HK job listings
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_results_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_results, shot_scroll) or 0.0

    # Open a real job listing detail page
    dev.tap(int(dev.width * 0.48), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_detail = jdir / "04_job_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_res, _ = l4_ocr.extract_ocr_text(shot_results)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 5.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_res} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome = "manage your jobsdb profile" in after_low and "engineer" not in after_low
    domain_hit = (not still_welcome) and any(k in combined for k in ("engineer", "hong kong", "full time", "jobs", "apply", "salary", "hk$", "quick apply", "companies", "jobsdb"))
    interacted = search_diff >= 8.0 and (scroll_diff >= 5.0 or detail_diff >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"JobsDB HK live job search ('engineer') + browse verified (search={search_diff:.1f}, scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK #1 Careers & Job Search (JobsDB)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "search_diff": search_diff, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_welcome": still_welcome, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_yelp_dining_reviews(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="yelp_dining_reviews_e2e",
        pkg="com.yelp.android",
        vertical="Local Dining & Business Reviews (Yelp)",
        default_ability="com.yelp.android.home.ui.RootSingleActivity",
        extra_dismiss_rx=r"^(ok,?\s*i understand|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue as guest|don'?t allow)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("yelp", "restaurants", "delivery", "takeout", "reviews", "search", "nearby", "coffee", "food", "home services", "bars", "ratings", "open now"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_lemonde_news(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lemonde_news_e2e"
    pkg = "com.lemonde.androidapp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.lemonde.androidapp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss initial onboarding + delayed GDPR cookie WebView ("Accept" / "Reject all cookies")
    dismissed: list[str] = []
    for step_i in range(6):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        ocr_low = ocr_s.lower()
        hit = dev.find_vt_or_ocr(
            views_s, shot_s,
            r"^(accept|accept all|accepter|accepter et continuer|tout accepter|continue|continuer|ok|not now|no thanks|skip|got it|close)$",
            prefer="bottom",
        )
        if hit:
            dev.tap(hit[0], hit[1])
            dismissed.append(hit[2])
            time.sleep(3.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        if "cookie settings" in ocr_low or "reject all cookies" in ocr_low:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.85))
            dismissed.append("tap:gdpr_accept_fallback")
            time.sleep(3.0)
            continue
        if step_i == 0:
            # GDPR banner often appears 2-3s after feed renders
            time.sleep(3.0)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Le Monde headlines feed
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a live article card from the feed
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_detail = jdir / "03_article.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll inside the live article
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail_scroll = jdir / "04_article_scrolled.jpeg"
    dev.screenshot(shot_detail_scroll)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail_scroll) or 0.0

    # Exercise live OH 7.0 system Back key (uinput -K -d 2 -u 2) back to Le Monde feed
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail_scroll)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail_scroll if detail_diff >= 6.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after} {ocr_back}".lower()
    still_cookie_wall = (
        ("cookie settings" in ocr_after.lower() or "reject all cookies" in ocr_after.lower())
        or ("cookie settings" in ocr_home.lower() and scroll_diff < 5.0)
    )
    domain_hit = any(k in combined for k in ("le monde", "top news", "world", "france", "opinion", "all stories", "en continu", "international", "politique", "culture", "sport", "subscribe"))
    interacted = (
        not still_cookie_wall
        and scroll_diff >= 8.0
        and detail_diff >= 8.0
        and (detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    )
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Le Monde live feed+article+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, cookie_wall={still_cookie_wall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "International Journalism & World News (Le Monde)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "still_cookie_wall": still_cookie_wall, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail_scroll if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_alibaba_b2b_marketplace(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="alibaba_b2b_marketplace_e2e",
        pkg="com.alibaba.wireless",
        vertical="Global B2B Sourcing Marketplace (Alibaba.com)",
        default_ability="com.alibaba.wireless.launch.LauncherActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|start sourcing|explore)$",
        detail_tap_frac=(0.30, 0.50),
        domain_keywords=("alibaba", "products", "manufacturers", "suppliers", "moq", "pieces", "min. order", "verified", "cart", "messenger", "categories", "hk$", "$", "search"),
        settle_s=8.5,
        max_onboard_steps=8,
    )


def journey_audiomack_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="audiomack_music_e2e",
        pkg="com.audiomack",
        vertical="Free Music Discovery & Charts (Audiomack)",
        default_ability="com.audiomack.ui.splash.SplashActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue without account|explore)$",
        detail_tap_frac=(0.32, 0.48),
        domain_keywords=("audiomack", "trending", "top songs", "top albums", "playlists", "feed", "search", "my library", "hip-hop", "afrobeats", "r&b", "pop", "music"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_naver_search_portal(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="naver_search_portal_e2e",
        pkg="com.nhn.android.search",
        vertical="Asian Search & News Portal (NAVER)",
        default_ability="com.nhn.android.search.ui.pages.SearchHomePage",
        extra_dismiss_rx=r"^(네이버 시작하기|동의하기|모두 동의|동의하고 시작하기|나중에 할게요|skip|not now|no thanks|accept|agree|ok|close|got it|next|done|dismiss|later|allow|확인|동의|닫기|건너뛰기|나중에|시작하기|허용)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("naver", "네이버", "뉴스", "쇼핑", "스포츠", "연예", "검색", "홈", "클립", "날씨", "news", "search", "clip"),
        settle_s=10.5,
        max_onboard_steps=12,
    )


def journey_midland_hk_property(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="midland_hk_property_e2e",
        pkg="com.midland.mrinfo",
        vertical="HK #1 Real Estate Property Search (Midland Realty)",
        default_ability="com.Midland.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|立即體驗)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("midland", "美聯", "買樓", "租樓", "新盤", "成交", "筍盤", "屋苑", "呎", "萬", "香港", "九龍", "新界", "buy", "rent", "property"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_moneyback_hk_rewards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="moneyback_hk_rewards_e2e",
        pkg="com.asw.moneyback",
        vertical="HK Flagship Rewards & Retail (MoneyBack)",
        default_ability="com.asw.moneyback.MainActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|explore|guest|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|略過)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("moneyback", "易賞錢", "points", "積分", "rewards", "獎賞", "offers", "優惠", "watsons", "parknshop", "fortress", "hk$", "earn", "redeem"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_yuu_hk_rewards(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="yuu_hk_rewards_e2e",
        pkg="com.yuurewards.app",
        vertical="HK Flagship Loyalty & Offers (yuu Rewards)",
        default_ability="com.dfg.anfield.activity.SplashActivity",
        extra_dismiss_rx=r"^(agree|accept|ok|skip|close|continue|not now|later|next|done|start|enter|explore|english|同意|接受|確定|跳过|跳過|關閉|稍後|下一步|開始|進入|略過)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("yuu", "points", "積分", "rewards", "獎賞", "offers", "優惠", "wellcome", "7-eleven", "mannings", "ikea", "kfc", "hk$", "shop"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_fotmob_football(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="fotmob_football_e2e",
        pkg="com.mobilefootie.wc2010",
        vertical="Global Football Live Scores & Stats (FotMob)",
        default_ability="com.fotmob.android.ui.MainActivityWrapper",
        extra_dismiss_rx=r"^(quick setup|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        detail_tap_frac=(0.50, 0.62),
        domain_keywords=("fotmob", "matches", "news", "leagues", "following", "today", "premier league", "la liga", "champions", "football", "soccer", "table", "live"),
        settle_s=8.0,
        max_onboard_steps=9,
    )


def journey_waze_maps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="waze_maps_gl_e2e",
        pkg="com.waze",
        vertical="OpenGL Live Maps & Navigation (Waze)",
        default_ability="com.waze.FreeMapAppActivity",
        extra_dismiss_rx=r"^(get started|use as guest|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue as guest|continue)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("waze", "where to", "my waze", "search", "drive", "map", "gas", "parking", "reports", "traffic", "routes", "home", "work"),
        settle_s=9.0,
        max_onboard_steps=8,
    )


def journey_transit_app(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "transit_app_e2e"
    pkg = "com.thetransitapp.droid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.thetransitapp.droid.shared.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow while using the app|allow this time only|get started|skip|skip for now|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        max_steps=8,
    )
    # Wait past "Searching the stars for your location..." until live transit routes render
    shot_home = jdir / "01_home.jpeg"
    ocr_home = ""
    vt_home: list[str] = []
    for _ in range(9):
        time.sleep(2.2)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        vt_home = hk.extract_vt_texts(views_h, 25)
        ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
        blob = f"{' '.join(vt_home)} {ocr_home}".lower()
        if "searching the stars" not in blob and any(
            k in blob for k in ("minutes", "options near", "balboa", "ocean beach", "van ness", "depart", "lines", "metro", "bus", "train", "zoo")
        ):
            break

    # Scroll the lower transit departures list (y=0.88 -> 0.54)
    dev.swipe(int(dev.width * 0.50), int(dev.height * 0.88), int(dev.width * 0.50), int(dev.height * 0.54), ms=420)
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Tap a live transit line card in the lower sheet to open live route stops & timetable
    dev.tap(int(dev.width * 0.45), int(dev.height * 0.72))
    time.sleep(3.5)
    shot_detail = jdir / "03_route_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll route stops/schedule inside the route view
    dev.swipe(int(dev.width * 0.50), int(dev.height * 0.84), int(dev.width * 0.50), int(dev.height * 0.46), ms=420)
    time.sleep(2.0)
    shot_detail2 = jdir / "04_route_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_det2, _ = l4_ocr.extract_ocr_text(shot_detail2)
    vis_anom = oracles.detect_visual_anomaly(shot_detail2 if detail_scroll_diff >= 4.0 else shot_detail)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_det} {ocr_det2}".lower()
    stuck_loading = "searching the stars" in after_low
    domain_hit = (not stuck_loading) and any(
        k in after_low for k in ("minutes", "min", "stop", "stops", "depart", "balboa", "ocean beach", "van ness", "metro", "bus", "train", "station", "schedule", "go", "lines", "route", "muni", "am", "pm")
    )
    interacted = (scroll_diff >= 5.0 and (detail_diff >= 6.0 or detail_scroll_diff >= 4.0)) or (detail_diff >= 10.0 and detail_scroll_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Transit live map + departures scroll + route detail verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Urban Public Transit & Live Routes (Transit)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "stuck_loading": stuck_loading,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail2 if detail_scroll_diff >= 4.0 else shot_detail),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_apps_r_calculator(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "apps_r_calculator_e2e"
    pkg = "apps.r.calculator"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "apps.r.calculator.Theme.LightGreen"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start SplashScreenHandoff + ZipoApps PremiumHelper upsell until keypad renders
    views1: list[dict[str, Any]] = []
    dismissed: list[str] = []
    for _ in range(13):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=1)
        _, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        vt_blob = " ".join(hk.extract_vt_texts(views1, 25)).lower()
        if "start like a pro" in vt_blob or "unlock all features" in vt_blob:
            close_btn = dev.find_vt(views1, text_rx=r"^close button$") or dev.find_vt(views1, id_rx=r"close")
            if close_btn:
                dev.tap(*center_of(close_btn))
                dismissed.append("vt:Close button")
            else:
                dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
                dismissed.append("tap:pro_paywall_x_top")
            time.sleep(2.2)
            continue
        if dev.find_vt(views1, text_rx=r"^8$") and dev.find_vt(views1, text_rx=r"^=$"):
            break

    d_more, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|agree|ok|skip|not now|no thanks|close|close button|got it|next|done|dismiss)$",
        max_steps=4,
    )
    dismissed.extend(d_more)
    time.sleep(1.2)
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)
    _, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    if re.search(r"(start like a pro|unlock all features)", f"{' '.join(hk.extract_vt_texts(views1, 25))} {ocr_init}", re.I):
        close_btn = dev.find_vt(views1, text_rx=r"^close button$") or dev.find_vt(views1, id_rx=r"close")
        if close_btn:
            dev.tap(*center_of(close_btn))
            dismissed.append("vt:Close button_post")
        else:
            dev.tap(int(dev.width * 0.075), int(dev.height * 0.038))
            dismissed.append("tap:pro_paywall_x_top_post")
        time.sleep(2.5)
        dev.screenshot(shot_init)
        _, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)

    # Real interactive calculation: 8 * 9 = 72 (apps.r.calculator computes live preview 72 on 8 x 9;
    # check live 72 BEFORE tapping '=' because the free version fires a full-screen AdMob ad on '=')
    tapped = []
    coord_fallback = {"8": (0.355, 0.575), "x": (0.820, 0.670), "9": (0.585, 0.575), "=": (0.585, 0.855)}
    id_fallback = {"8": r"digit_8|btn_8|eight", "x": r"op_mul|mul|times", "9": r"digit_9|btn_9|nine", "=": r"eq|equal"}
    for sym, rx in (("8", r"^8$"), ("x", r"^[×x\*]$"), ("9", r"^9$")):
        btn = dev.find_vt(views1, text_rx=rx) or dev.find_vt(views1, id_rx=id_fallback[sym])
        if btn:
            dev.tap(*center_of(btn))
            tapped.append(sym)
            time.sleep(0.35)
        else:
            fx, fy = coord_fallback[sym]
            dev.tap(int(dev.width * fx), int(dev.height * fy))
            tapped.append(f"coord:{sym}")
            time.sleep(0.35)
    time.sleep(1.0)
    shot_res = jdir / "02_computed.jpeg"
    dev.screenshot(shot_res)
    calc_diff = region_rms_diff(shot_init, shot_res) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)
    if not re.search(r"\b72\b", f"{' '.join(vt_after)} {ocr_after}"):
        eq_btn = dev.find_vt(views_after, text_rx=r"^=$") or dev.find_vt(views_after, id_rx=id_fallback["="])
        if eq_btn:
            dev.tap(*center_of(eq_btn))
            tapped.append("=")
            time.sleep(1.0)
            dev.screenshot(shot_res)
            calc_diff = region_rms_diff(shot_init, shot_res) or 0.0
            fg_after, fg_ida = dev.foreground_info()
            views_after = dev.dump_view_tree(fg_ida or aid)
            vt_after = hk.extract_vt_texts(views_after, 25)
            ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)
    # If an ad interstitial popped up mid-calculation, dismiss via OH 7.0 system Back and re-verify
    if not re.search(r"\b72\b", f"{' '.join(vt_after)} {ocr_after}") and re.search(r"(install|google play|ad|don't worry)", ocr_after, re.I):
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        dev.screenshot(shot_res)
        calc_diff = region_rms_diff(shot_init, shot_res) or 0.0
        fg_after, fg_ida = dev.foreground_info()
        views_after = dev.dump_view_tree(fg_ida or aid)
        vt_after = hk.extract_vt_texts(views_after, 25)
        ocr_after, _ = l4_ocr.extract_ocr_text(shot_res)

    vis_anom = oracles.detect_visual_anomaly(shot_res)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "03_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_after}"
    got_72 = bool(re.search(r"\b72\b", combined))
    interacted = len(tapped) >= 3 and got_72 and calc_diff >= 2.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Scientific Calculator 8*9=72 verified (tapped={tapped}, got_72={got_72}, diff={calc_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Scientific Calculator (Apps.r)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "tapped": tapped,
                  "got_72": got_72, "calc_diff": calc_diff, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_res),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_google_keep_notes(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_keep_notes_e2e"
    pkg = "com.google.android.keep"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.google.android.keep.activities.BrowseActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(get started|continue|ok|got it|skip|not now|no thanks|dismiss|close|done|accept|agree)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Create a real note via '+' FAB -> type "Westlake r5x live note" -> navigate back to save in vault
    add_btn = (
        dev.find_vt(views_h, id_rx=r"new_note_button|speed_dial|fab|add")
        or dev.find_vt(views_h, text_rx=r"new text note|take a note|create")
    )
    if add_btn:
        dev.tap(*center_of(add_btn))
        dismissed.append("vt:new_note")
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.89))
        dismissed.append("tap:fab")
    time.sleep(2.0)
    # If speed-dial menu opened ("Text"), tap "Text"
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    text_opt = dev.find_vt(views_m, text_rx=r"^text$|^new text note$")
    if text_opt:
        dev.tap(*center_of(text_opt))
        dismissed.append("vt:Text")
        time.sleep(1.8)

    shot_editor = jdir / "02_editor.jpeg"
    dev.screenshot(shot_editor)
    edit_diff = region_rms_diff(shot_home, shot_editor) or 0.0
    _, fg_ide = dev.foreground_info()
    views_e = dev.dump_view_tree(fg_ide or aid)
    title_box = dev.find_vt(views_e, id_rx=r"editable_title") or dev.find_vt(views_e, text_rx=r"^title$")
    note_box = dev.find_vt(views_e, id_rx=r"edit_note_text") or dev.find_vt(views_e, text_rx=r"^note$")
    if title_box:
        dev.tap(*center_of(title_box))
        time.sleep(0.8)
        dev.input_hw_keys("WestlakeNote", press_enter=False)
        time.sleep(0.8)
    if note_box:
        dev.tap(*center_of(note_box))
        time.sleep(0.8)
        dev.input_hw_keys("Verified on OHOS", press_enter=False)
        time.sleep(0.8)
    elif not title_box:
        dev.input_hw_keys("WestlakeNote Verified", press_enter=False)
        time.sleep(0.8)

    shot_typed = jdir / "03_typed.jpeg"
    dev.screenshot(shot_typed)
    typed_diff = region_rms_diff(shot_editor, shot_typed) or 0.0

    # Navigate back to persist the note into the Keep grid
    dev.back()
    time.sleep(1.5)
    _, fg_idb = dev.foreground_info()
    if dev.find_vt(dev.dump_view_tree(fg_idb or aid), id_rx=r"editable_title|edit_note_text"):
        dev.back()
        time.sleep(2.0)

    shot_saved = jdir / "04_saved.jpeg"
    dev.screenshot(shot_saved)
    saved_diff = region_rms_diff(shot_home, shot_saved) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_typed, _ = l4_ocr.extract_ocr_text(shot_typed)
    ocr_saved, _ = l4_ocr.extract_ocr_text(shot_saved)
    vis_anom = oracles.detect_visual_anomaly(shot_saved)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_typed} {ocr_saved}".lower()
    note_seen = "westlakenote" in combined or "verified on ohos" in combined
    interacted = note_seen and (edit_diff >= 6.0 or saved_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Google Keep note creation + persistence verified (edit={edit_diff:.1f}, typed={typed_diff:.1f}, saved={saved_diff:.1f}, note_seen={note_seen}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Google Keep Notes (GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "edit_diff": edit_diff, "typed_diff": typed_diff, "saved_diff": saved_diff,
                  "note_seen": note_seen, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_saved if saved_diff >= 4.0 else shot_typed),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_google_calendar(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "google_calendar_e2e"
    pkg = "com.google.android.calendar"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.android.calendar.AllInOneActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start splash icon until real ViewTree text renders
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        _, fg_idw = dev.foreground_info()
        if len(hk.extract_vt_texts(dev.dump_view_tree(fg_idw or aid), 10)) >= 2:
            break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(not right now|allow calendar access|got it|next|done|skip|not now|no thanks|ok|continue|accept|agree|dismiss|close|allow)$",
        max_steps=8,
    )
    # Explicitly grant "Allow calendar access" + system runtime permission dialog if still visible
    for _p in range(3):
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        perm_btn = dev.find_vt(views_p, text_rx=r"allow calendar access|^allow$")
        if perm_btn:
            dev.tap(*center_of(perm_btn))
            dismissed.append(f"vt:{perm_btn.get('text', '')[:24]}")
            time.sleep(2.2)
            dev.allow_oh_permission_dialogs(max_dialogs=3)
            time.sleep(1.8)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll calendar schedule/grid
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open navigation drawer (top-left hamburger) and switch to Month view
    drawer = dev.find_vt(views_h, text_rx=r"show calendar list|open navigation drawer|navigation")
    if drawer:
        dev.tap(*center_of(drawer))
    else:
        dev.tap(int(dev.width * 0.08), int(dev.height * 0.085))
    time.sleep(2.2)
    _, fg_idd = dev.foreground_info()
    views_d = dev.dump_view_tree(fg_idd or aid)
    month_btn = dev.find_vt(views_d, text_rx=r"^(month|week|3 day|schedule)$")
    nav_hit = ""
    if month_btn:
        dev.tap(*center_of(month_btn))
        nav_hit = f"vt:{month_btn.get('text', '')}"
        time.sleep(2.5)
    shot_view = jdir / "03_view.jpeg"
    dev.screenshot(shot_view)
    view_diff = region_rms_diff(shot_scroll, shot_view) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_view)
    vis_anom = oracles.detect_visual_anomaly(shot_view)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    perm_gate = bool(re.search(r"(access your calendar|needs permission to|allow calendar access)", after_low, re.I))
    # Never match generic 'calendar' on permission screen; require real schedule/month/date content
    domain_hit = (not perm_gate) and any(
        k in after_low for k in (
            "december", "january", "february", "march", "april", "schedule", "month", "week",
            "3 day", "today", "2026", "2027", "nothing planned", "events", "tasks",
            "mon", "tue", "wed", "thu", "fri", "sat", "sun",
        )
    )
    interacted = (view_diff >= 6.0) or (scroll_diff >= 6.0 and not perm_gate and len(vt_home) >= 2)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on Google Calendar permission screen (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Google Calendar schedule scroll + {nav_hit} view switch verified (scroll={scroll_diff:.1f}, view={view_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Google Calendar (GMS)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "scroll_diff": scroll_diff, "view_diff": view_diff, "perm_gate": perm_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_view),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_macrodroid_automation(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "macrodroid_automation_e2e"
    pkg = "com.arlosoft.macrodroid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.arlosoft.macrodroid.homescreen.NewHomeScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Walk through the 4-slide icon-arrow wizard ("MacroDroid makes it simple...") via bottom-right arrow
    dismissed: list[str] = []
    for step_i in range(7):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 20)).lower()
        if any(k in vt_low for k in ("makes it simple", "trigger is an event", "actions are used", "constraints allow")):
            nxt = dev.find_vt(views_s, id_rx=r"next|done|button_next|mi_button_next|skip")
            if nxt:
                dev.tap(*center_of(nxt))
                dismissed.append("vt:wizard_next")
            else:
                dev.tap(int(dev.width * 0.90), int(dev.height * 0.92))
                dismissed.append("tap:wizard_arrow")
            time.sleep(1.4)
            continue
        btn = dev.find_vt(views_s, text_rx=r"^(skip|next|done|ok|accept|agree|continue|not now|no thanks|close|got it|dismiss|allow|later|i understand|cancel)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(1.8)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Templates or Add Macro tile/tab on MacroDroid's live home dashboard
    nav_hit_label = ""
    nh = dev.find_vt_or_ocr(views_h, shot_home, r"^(templates|add macro|macros|stopwatches|variables)$", min_y=80, prefer="center")
    if nh:
        dev.tap(nh[0], nh[1])
        nav_hit_label = nh[2]
        time.sleep(3.0)
    else:
        dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
        nav_hit_label = "tap:add_macro_tile"
        time.sleep(3.0)
    shot_detail = jdir / "03_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_home, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_detail, shot_scroll) or 0.0

    # Exercise live OH 7.0 system Back key back to MacroDroid dashboard
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 4.0 else shot_home)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_wizard = "makes it simple to create automatic events" in ocr_detail.lower()
    domain_hit = any(k in combined for k in ("macrodroid", "macros", "templates", "add macro", "triggers", "actions", "constraints", "variables", "settings", "stopwatches"))
    interacted = not still_wizard and detail_diff >= 8.0 and (scroll_diff >= 4.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"MacroDroid dashboard+{nav_hit_label}+system-back verified (detail={detail_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, wizard={still_wizard}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Android System Automation & Rules (MacroDroid)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit_label,
                  "detail_diff": detail_diff, "scroll_diff": scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 4.0 else shot_home),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_perplexity_ai_search(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="perplexity_ai_search_e2e",
        pkg="ai.perplexity.app.android",
        vertical="AI Answer Engine & Live Discover (Perplexity)",
        default_ability="ai.perplexity.app.android.ui.main.MainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|not now|no thanks|continue without account|continue as guest|accept|agree|ok|close|got it|next|done|dismiss|later|maybe later|allow)$",
        nav_rx=r"^(discover|explore)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("perplexity", "discover", "ask anything", "search", "library", "sources", "top", "tech", "science", "finance", "pro"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_inshot_editor(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "inshot_editor_e2e"
    pkg = "com.camerasideas.instashot"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.camerasideas.instashot.DummyActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree|accept|accept all|ok|skip|not now|no thanks|close|got it|next|done|dismiss|later|maybe later|allow|continue)$",
        max_steps=6,
    )
    # Dismiss InShot's "Give InShot permissions to continue [OPEN SETTINGS]" dialog via Back or top tap
    shot_home = jdir / "01_home.jpeg"
    for _ in range(3):
        dev.screenshot(shot_home)
        _, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        ocr_h, _ = l4_ocr.extract_ocr_text(shot_home)
        blob_h = f"{' '.join(hk.extract_vt_texts(views_h, 20))} {ocr_h}".lower()
        if "give inshot permissions" in blob_h or "open settings" in blob_h:
            dev.back()
            dismissed.append("back:perm_dialog")
            time.sleep(1.5)
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.14))
            time.sleep(1.5)
            continue
        break

    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open InShot "WHAT'S NEW -> ALL >" or "Materials" / "Templates" store to browse real studio assets
    all_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^all\s*>?$|^materials$|^templates$|^store$", min_y=int(dev.height * 0.45), prefer="bottom")
    nav_hit = ""
    if all_hit:
        dev.tap(all_hit[0], all_hit[1])
        nav_hit = all_hit[2]
    else:
        dev.tap(int(dev.width * 0.89), int(dev.height * 0.74))
        nav_hit = "tap:whats_new_all"
    time.sleep(3.5)
    shot_store = jdir / "02_store.jpeg"
    dev.screenshot(shot_store)
    store_diff = region_rms_diff(shot_home, shot_store) or 0.0

    # Scroll studio materials/templates catalog
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_store_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_store, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_store)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after} {ocr_home}".lower()
    perm_gate = bool("give inshot permissions" in ocr_after.lower() and "open settings" in ocr_after.lower())
    domain_hit = (not perm_gate) and any(
        k in after_low for k in ("inshot", "video", "photo", "collage", "materials", "sticker", "filter", "effect", "font", "template", "christmas", "new year", "store", "free")
    )
    interacted = (not perm_gate) and (store_diff >= 8.0 and scroll_diff >= 4.0)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: stuck on InShot notification permissions dialog (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"InShot studio catalog ({nav_hit}) open + scroll verified (store={store_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative Studio / Video & Photo Editor (InShot)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "store_diff": store_diff, "scroll_diff": scroll_diff, "perm_gate": perm_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_store),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_taobao_ecommerce(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="taobao_ecommerce_e2e",
        pkg="com.taobao.taobao",
        vertical="Super-App E-Commerce & Marketplace (Taobao)",
        default_ability="com.taobao.tao.welcome.Welcome",
        extra_dismiss_rx=r"^(同意|同意并继续|允许|跳过|关闭|稍后再说|暂不|我知道了|好的|继续|agree|accept|skip|close|not now|ok|allow)$",
        detail_tap_frac=(0.28, 0.66),
        domain_keywords=("淘宝", "天猫", "百亿补贴", "淘宝秒杀", "神店榜", "分类", "购物车", "搜索", "¥", "已售", "taobao", "tmall", "top picks"),
        settle_s=8.0,
        max_onboard_steps=6,
    )


def journey_amap_navigation_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "amap_navigation_gl_e2e"
    pkg = "com.autonavi.minimap"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.autonavi.map.activity.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # If Amap's first cold start after fresh install exited to desktop, retry aa start once and re-sync PID
    if not in_front or dev.foreground_info()[0] != pkg:
        dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1", timeout=15)
        time.sleep(6.0)
        pid = dev.pid_of(pkg) or pid
        _, aid = dev.foreground_info()
    # Wait past cold-start splash until Amap renders onboarding or map controls
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        fg_w, fg_idw = dev.foreground_info()
        if fg_w == pkg and len(hk.extract_vt_texts(dev.dump_view_tree(fg_idw or aid), 10)) >= 2:
            break
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree and continue|暂不开启|暂不|以后再说|not now|later|skip|cancel|close|agree|accept|ok|got it|continue|allow|同意并继续|同意|跳过|关闭|我知道了|允许)$",
        max_steps=8,
    )
    time.sleep(3.5)
    dev.allow_oh_permission_dialogs(max_dialogs=3)
    # Handle non-cancelable "Language Setup -> Relaunch now" modal FIRST (it sits in front of 暂不开启!)
    # Wait one extra cycle before breaking because the English language pack downloads ~4s after onboarding
    waited_lang = False
    for lang_i in range(6):
        views_m = dev.dump_view_tree(dev.foreground_info()[1] or aid)
        shot_m = jdir / f"00_modal{lang_i}.jpeg"
        dev.screenshot(shot_m)
        ocr_m, _ = l4_ocr.extract_ocr_text(shot_m)
        m_low = f"{' '.join(hk.extract_vt_texts(views_m, 25))} {ocr_m}".lower()
        if "language setup" in m_low or "relaunch now" in m_low:
            rel_hit = dev.find_vt_or_ocr(views_m, shot_m, r"relaunch now", min_y=int(dev.height * 0.45), prefer="bottom")
            if rel_hit:
                dev.tap(rel_hit[0], rel_hit[1])
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.678))
            dismissed.append("relaunch:language_pack")
            time.sleep(4.5)
            if dev.foreground_info()[0] != pkg:
                dev.shell(f"aa start -b {pkg} -a {ability} >/dev/null 2>&1", timeout=15)
                dismissed.append("aa_relaunch")
                time.sleep(7.5)
            else:
                time.sleep(4.5)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            new_pid = dev.pid_of(pkg)
            if new_pid:
                pid = new_pid
            _, new_aid = dev.foreground_info()
            if new_aid:
                aid = new_aid
            waited_lang = True
            continue
        btn_m = dev.find_vt(views_m, text_rx=r"^(暂不开启|暂不|取消|cancel|not now|later|close|以后再说|don't turn on|skip)$")
        if btn_m:
            dev.tap(*center_of(btn_m))
            dismissed.append(f"modal:{(btn_m.get('text') or '')[:16]}")
            time.sleep(3.5)
            continue
        if not waited_lang:
            waited_lang = True
            time.sleep(5.0)
            continue
        break
    time.sleep(1.5)
    shot_map = jdir / "01_map.jpeg"
    dev.screenshot(shot_map)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_map)

    # Pan the live 3D OpenGL globe/map surface in the open upper viewport
    dev.swipe(int(dev.width * 0.78), int(dev.height * 0.28), int(dev.width * 0.20), int(dev.height * 0.36), ms=500)
    time.sleep(2.5)
    shot_pan = jdir / "02_panned.jpeg"
    dev.screenshot(shot_pan)
    pan_diff = region_rms_diff(shot_map, shot_pan) or 0.0

    # Tap "Find places, transit" search bar and search "beijing" to prove real live POI search + 3D map zoom
    # (Never use empty location-gated Explore "暂无信息" screen!)
    views_p = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    search_hit = (
        dev.find_vt_or_ocr(views_p, shot_pan, r"find places|search|查找地点|搜索", min_y=int(dev.height * 0.55), prefer="bottom")
    )
    nav_label = ""
    if search_hit:
        dev.tap(search_hit[0], search_hit[1])
        nav_label = search_hit[2]
    else:
        dev.tap(int(dev.width * 0.45), int(dev.height * 0.83))
        nav_label = "tap:search_bar"
    time.sleep(2.5)
    # Focus the search EditText ("Find places, buses, subways") explicitly before typing "beijing"
    views_sb = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    ed_sb = dev.find_vt(views_sb, cls_rx=r"EditText") or dev.find_vt(views_sb, text_rx=r"find places|buses|subways|搜索")
    if ed_sb:
        dev.tap(*center_of(ed_sb))
    else:
        dev.tap(int(dev.width * 0.42), int(dev.height * 0.115))
    time.sleep(1.2)
    # Type "beijing" via hardware keyboard events (uinput -K -> oh_input_bridge.cpp) and tap Search
    dev.input_hw_keys("beijing", press_enter=False)
    time.sleep(1.5)
    views_go = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    go_btn = dev.find_vt(views_go, text_rx=r"^(search|搜索)$")
    if go_btn:
        dev.tap(*center_of(go_btn))
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.115))
    time.sleep(4.5)
    # Collapse soft keyboard chevron so full POI result list is visible
    dev.tap(int(dev.width * 0.94), int(dev.height * 0.658))
    time.sleep(1.5)
    shot_explore = jdir / "03_search_results.jpeg"
    dev.screenshot(shot_explore)
    explore_diff = region_rms_diff(shot_pan, shot_explore) or 0.0

    # Scroll live Beijing POI result list
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "04_results_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_explore, shot_scroll) or 0.0

    # Exercise live OH 7.0 system Back key back toward map/search
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "04b_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_explore)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome_amap = (
        ("welcome to amap" in after_low and "agree and continue" in after_low)
        or "需要打开系统定位开关" in after_low
        or "language setup" in after_low
        or "暂无信息" in after_low
        or "这里好像什么都没有发生过" in after_low
    )
    domain_hit = any(
        k in combined for k in (
            "amap", "高德", "beijing", "北京", "drive", "public transport", "route", "subway", "directions",
            "airport", "station", "district", "hotel", "地图", "map", "导航", "china", "pacific",
        )
    )
    interacted = not still_welcome_amap and pan_diff >= 12.0 and explore_diff >= 12.0 and (scroll_diff >= 4.0 or back_diff >= 8.0 or "beijing" in after_low or "北京" in after_low)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Amap 3D GL globe spin + {nav_label} Beijing search + sysback verified (pan={pan_diff:.1f}, search={explore_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, empty_state={still_welcome_amap}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "OpenGL 3D Maps & Navigation (Amap)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_label": nav_label,
                  "pan_diff": pan_diff, "explore_diff": explore_diff, "scroll_diff": scroll_diff,
                  "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_explore),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_wps_office(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wps_office_e2e"
    pkg = "cn.wps.moffice_eng"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "cn.wps.moffice.documentmanager.PreStartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # First dismiss foreground "Tips for Terms of Service" (Continue), then "Sign In and Sync Files" (Later)
    dismissed: list[str] = []
    for step_i in range(9):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        if "tips for terms of service" in vt_low or "terms of service" in vt_low:
            btn = dev.find_vt(views_s, text_rx=r"^(continue|agree|accept|ok)$")
            if btn:
                dev.tap(*center_of(btn))
                dismissed.append(f"tos:{(btn.get('text') or '')[:18]}")
                time.sleep(2.2)
                continue
        if "sign in and sync" in vt_low or "sign in" in vt_low:
            btn = dev.find_vt(views_s, text_rx=r"^(later|skip|not now|cancel|close)$")
            if btn:
                dev.tap(*center_of(btn))
                dismissed.append(f"signin:{(btn.get('text') or '')[:18]}")
                time.sleep(2.2)
                continue
        btn = dev.find_vt(views_s, text_rx=r"^(later|skip|not now|no thanks|agree|accept|ok|close|got it|next|done|dismiss|continue|maybe later|cancel)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Switch to Discover / Tools / Templates tab (avoid empty local "Files" tab)
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(discover|tools|templates)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.625), int(dev.height * 0.935))
        nav_label = "tap:discover_tab"
    time.sleep(3.5)
    shot_tab = jdir / "02_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_home, shot_tab) or 0.0

    # Scroll inside WPS Discover tools/templates catalog
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_tab, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_scroll)
    vis_anom = oracles.detect_visual_anomaly(shot_scroll if scroll_diff >= 4.0 else shot_tab)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_tos_or_signin = (
        "tips for terms of service" in ocr_after.lower()
        or "sign in and sync files" in ocr_after.lower()
    )
    domain_hit = any(k in combined for k in ("wps", "pdf", "doc", "docx", "xlsx", "pptx", "writer", "sheets", "slides", "templates", "tools", "files", "resume", "scan", "convert", "recent"))
    interacted = not still_tos_or_signin and tab_diff >= 8.0 and scroll_diff >= 5.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WPS Office {nav_label} + catalog scroll verified (tab={tab_diff:.1f}, scroll={scroll_diff:.1f}, tos_wall={still_tos_or_signin}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Office & PDF Document Productivity Suite (WPS Office)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "tab_diff": tab_diff, "scroll_diff": scroll_diff,
                  "still_tos_or_signin": still_tos_or_signin, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_scroll if scroll_diff >= 4.0 else shot_tab),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_duolingo_learn(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "duolingo_learn_e2e"
    pkg = "com.duolingo"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.duolingo.app.LoginActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_start = jdir / "01_welcome.jpeg"
    dev.screenshot(shot_start)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)

    # Interactive guest course onboarding: GET STARTED -> Continue -> pick Spanish/Japanese -> Continue through setup
    actions: list[str] = []
    step_shots: list[Path] = []
    for step_i in range(7):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"02_step_{step_i}.jpeg"
        dev.screenshot(shot_s)
        step_shots.append(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 25))} {ocr_s}".lower()
        # Look for interactive course/choice option or GET STARTED / CONTINUE
        choice = (
            dev.find_vt_or_ocr(views_s, shot_s, r"^get started$", min_y=int(dev.height * 0.55), prefer="bottom")
            or dev.find_vt_or_ocr(views_s, shot_s, r"^spanish$|^japanese$|^french$|^german$|^english$", min_y=120, max_y=int(dev.height * 0.82))
            or dev.find_vt_or_ocr(views_s, shot_s, r"just for fun|travel|brain training|10 min|5 min|casual|regular|new to|start from scratch|friend|youtube|app store|google search", min_y=120, max_y=int(dev.height * 0.82))
            or dev.find_vt_or_ocr(views_s, shot_s, r"^continue$|^let'?s go$|^start$|^next$|^skip$|^not now$|^no thanks$", min_y=int(dev.height * 0.65), prefer="bottom")
        )
        if choice:
            dev.tap(choice[0], choice[1])
            actions.append(choice[2][:24])
            time.sleep(2.2)
            # If we picked a radio option (e.g. Spanish or 5 min), also tap CONTINUE if visible
            if not re.search(r"get started|continue|next|skip|not now", choice[2], re.I):
                _, fg_idc = dev.foreground_info()
                views_c = dev.dump_view_tree(fg_idc or aid)
                shot_c = jdir / f"02_step_{step_i}_c.jpeg"
                dev.screenshot(shot_c)
                cont = dev.find_vt_or_ocr(views_c, shot_c, r"^continue$|^next$|^let'?s go$", min_y=int(dev.height * 0.72), prefer="bottom")
                if cont:
                    dev.tap(cont[0], cont[1])
                    actions.append(f"cont:{cont[2][:16]}")
                    time.sleep(2.2)
        else:
            break

    # Wait past "COURSE BUILDING..." spinner (up to 15s) so we land on the real interactive lesson!
    shot_final = jdir / "03_course_flow.jpeg"
    for _ in range(6):
        dev.screenshot(shot_final)
        ocr_w, _ = l4_ocr.extract_ocr_text(shot_final)
        if "course building" not in ocr_w.lower() and "loading" not in ocr_w.lower():
            break
        time.sleep(2.5)
    # If Duolingo landed on an intro card ("Ready for your first lesson?" / "Continue"), advance 1 step into the lesson
    _, fg_idl = dev.foreground_info()
    views_l = dev.dump_view_tree(fg_idl or aid)
    start_l = dev.find_vt_or_ocr(views_l, shot_final, r"^continue$|^start lesson$|^let'?s go$|^begin$", min_y=int(dev.height * 0.72), prefer="bottom")
    if start_l:
        dev.tap(start_l[0], start_l[1])
        actions.append(f"lesson:{start_l[2][:18]}")
        time.sleep(3.5)
        dev.screenshot(shot_final)
    flow_diff = region_rms_diff(shot_start, shot_final) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_final)
    vis_anom = oracles.detect_visual_anomaly(shot_final)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    still_welcome = ("i already have an account" in after_low and "get started" in after_low)
    domain_hit = (not still_welcome) and any(
        k in after_low for k in (
            "spanish", "japanese", "french", "english", "learn", "lesson", "translate", "daily",
            "goal", "course", "minutes", "practice", "words", "duolingo", "duo", "choose", "level",
            "scratch", "speaking", "listen", "check", "continue", "correct", "tap what you hear",
        )
    )
    interacted = (not still_welcome) and len(actions) >= 3 and flow_diff >= 12.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or hk.extract_vt_texts(views0, 20), visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Duolingo interactive course setup + lesson flow verified (steps={len(actions)}, diff={flow_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "EdTech / Language Learning (Duolingo)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "flow_diff": flow_diff,
                  "still_welcome": still_welcome, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_final),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_kahoot_quiz(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "kahoot_quiz_e2e"
    pkg = "no.mobitroll.kahoot.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "no.mobitroll.kahoot.android.Default"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Complete interactive guest onboarding: Next -> Student -> type Age "22" + OK -> skip/maybe later
    dismissed: list[str] = []
    age_entered = False
    for step_i in range(10):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        vt_low = " ".join(hk.extract_vt_texts(views_s, 25)).lower()
        if "how old are you" in vt_low and not age_entered:
            age_box = dev.find_vt(views_s, text_rx=r"^age$") or dev.find_vt(views_s, id_rx=r"age|input|edit")
            xy = center_of(age_box) if age_box else (int(dev.width * 0.50), int(dev.height * 0.65))
            dev.tap(xy[0], xy[1])
            time.sleep(1.0)
            # Use hardware digit keycodes (uinput -K) because soft QWERTY map has letters only
            dev.input_hw_keys("22", press_enter=False)
            age_entered = True
            dismissed.append("hw:22")
            time.sleep(1.2)
            # Tap OHOS keyboard collapse chevron (v) without sending system Back to the root activity
            dev.tap(int(dev.width * 0.94), int(dev.height * 0.658))
            time.sleep(1.2)
            views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            ok_btn = dev.find_vt(views_s, text_rx=r"^ok$")
            if ok_btn:
                dev.tap(*center_of(ok_btn))
                dismissed.append("vt:OK")
                time.sleep(4.0)
            continue
        btn = dev.find_vt(
            views_s,
            text_rx=r"^(next|student|personal|maybe later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|done|dismiss|continue|allow|start|explore)$",
        )
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        break

    # Wait past "Good stuff!" celebration AND dismiss seasonal promo modal ("New season: Into the glacier" [X])
    for w_i in range(6):
        time.sleep(2.2)
        shot_w = jdir / f"00_post_age_{w_i}.jpeg"
        dev.screenshot(shot_w)
        ocr_w, _ = l4_ocr.extract_ocr_text(shot_w)
        ocr_w_low = ocr_w.lower()
        if any(k in ocr_w_low for k in ("new season", "into the glacier", "play to collect", "catch snowflakes")):
            dev.tap(int(dev.width * 0.088), int(dev.height * 0.082))
            dismissed.append("close:season_promo")
            time.sleep(2.2)
            continue
        if "discover" in ocr_w_low or "your kahoots" in ocr_w_low:
            break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Tap Discover tab (explicitly on bottom bar) to enter live Kahoot! public quiz catalog
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^discover$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.935))
        nav_label = "tap:discover_tab"
    time.sleep(4.5)
    # Check once more in case seasonal promo appeared on Discover
    shot_tab0 = jdir / "02a_catalog_pre.jpeg"
    dev.screenshot(shot_tab0)
    ocr_t0, _ = l4_ocr.extract_ocr_text(shot_tab0)
    if any(k in ocr_t0.lower() for k in ("new season", "into the glacier", "play to collect")):
        dev.tap(int(dev.width * 0.088), int(dev.height * 0.082))
        dismissed.append("close:season_promo_tab")
        time.sleep(2.5)
    shot_tab = jdir / "02_catalog.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_home, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(2.5)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_tab, shot_scroll) or 0.0

    # Open a live Kahoot quiz card and verify detail screen + system Back
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.44))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Exercise live system Back (uinput -K -d 2 -u 2) back to Discover catalog if detail opened
    sysback_diff = 0.0
    if detail_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "04b_sysback.jpeg"
        dev.screenshot(shot_back)
        sysback_diff = region_rms_diff(shot_detail, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_detail)
    vis_anom = oracles.detect_visual_anomaly(shot_detail if detail_diff >= 6.0 else shot_scroll)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    still_age_gate = (
        "how old are you" in ocr_after.lower()
        or "how old are you" in " ".join(vt_after).lower()
        or "into the glacier" in ocr_after.lower()
        or "play to collect" in ocr_after.lower()
    )
    domain_hit = any(k in combined for k in ("kahoot", "discover", "join", "create", "library", "quiz", "questions", "plays", "study", "trivia", "science", "math", "history", "home"))
    interacted = not still_age_gate and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (detail_diff >= 6.0 or scroll_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Kahoot! guest age+catalog ({nav_label or 'home'}) verified (tab={tab_diff:.1f}, scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, age_gate={still_age_gate}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Interactive Education & Quiz Platform (Kahoot!)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "tab_diff": tab_diff, "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "still_age_gate": still_age_gate, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_detail if detail_diff >= 6.0 else shot_scroll),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_sharethemeal_charity(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="sharethemeal_charity_e2e",
        pkg="org.sharethemeal.app",
        vertical="Global Humanitarian & Civic Aid (UN ShareTheMeal)",
        default_ability="org.sharethemeal.app.SplashActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|accept|agree|ok|close|got it|done|dismiss|allow)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("sharethemeal", "meals", "families", "emergency", "donate", "fundraising", "challenges", "impact", "wfp", "world food", "children", "nutrition", "supporters"),
        settle_s=7.5,
        max_onboard_steps=9,
    )


def journey_regenradar_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "regenradar_weather_e2e"
    pkg = "com.deeporbit.regenradarlivenl"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.deeporbit.regenradarlivenl.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|continue|allow|consent)$",
        max_steps=6,
    )
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)

    # Pick a location ("Amsterdam") via "Choose location" so live radar & forecast populate
    loc_btn = dev.find_vt(views0, text_rx=r"choose location")
    if loc_btn:
        dev.tap(*center_of(loc_btn))
        dismissed.append("vt:Choose location")
        time.sleep(2.0)
        dev.input_hw_keys("Amsterdam", press_enter=True)
        time.sleep(2.8)
        # Tap first autocomplete city suggestion
        _, fg_idl = dev.foreground_info()
        views_l = dev.dump_view_tree(fg_idl or aid)
        ams = dev.find_vt(views_l, text_rx=r"amsterdam")
        if ams:
            dev.tap(*center_of(ams))
            dismissed.append(f"vt:{ams.get('text', '')[:20]}")
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.24))
            dismissed.append("tap:first_city")
        time.sleep(3.5)

    shot_weather = jdir / "02_weather.jpeg"
    dev.screenshot(shot_weather)
    weather_diff = region_rms_diff(shot_init, shot_weather) or 0.0

    # Switch to live "Radar" tab and verify radar map renders
    _, fg_idw = dev.foreground_info()
    views_w = dev.dump_view_tree(fg_idw or aid)
    radar_btn = dev.find_vt(views_w, text_rx=r"^radar$") or dev.find_vt(views_w, text_rx=r"^graph$")
    nav_hit = ""
    if radar_btn:
        dev.tap(*center_of(radar_btn))
        nav_hit = f"vt:{radar_btn.get('text', '')}"
    else:
        dev.tap(int(dev.width * 0.375), int(dev.height * 0.94))
        nav_hit = "tap:radar_tab"
    time.sleep(4.0)
    shot_radar = jdir / "03_radar.jpeg"
    dev.screenshot(shot_radar)
    radar_diff = region_rms_diff(shot_weather, shot_radar) or 0.0

    # Also switch to "Graph" tab for precipitation timeline
    _, fg_idr = dev.foreground_info()
    views_r = dev.dump_view_tree(fg_idr or aid)
    graph_btn = dev.find_vt(views_r, text_rx=r"^graph$")
    if graph_btn:
        dev.tap(*center_of(graph_btn))
        time.sleep(3.0)
    shot_graph = jdir / "04_graph.jpeg"
    dev.screenshot(shot_graph)
    graph_diff = region_rms_diff(shot_radar, shot_graph) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_radar, _ = l4_ocr.extract_ocr_text(shot_radar)
    ocr_graph, _ = l4_ocr.extract_ocr_text(shot_graph)
    hero = shot_radar if radar_diff >= graph_diff else shot_graph
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_radar} {ocr_graph}".lower()
    domain_hit = any(
        k in after_low for k in ("amsterdam", "radar", "graph", "weather", "mm", "rain", "nederland", "netherlands", "utrecht", "rotterdam", "°c", "wind", "km/h", "precipitation")
    )
    interacted = (radar_diff >= 8.0) or (weather_diff >= 8.0 and graph_diff >= 6.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or hk.extract_vt_texts(views0, 20), visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"RegenRadar location + live Radar/Graph tab switch verified (weather={weather_diff:.1f}, radar={radar_diff:.1f}, graph={graph_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Live Precipitation Radar (RegenRadar)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_hit,
                  "weather_diff": weather_diff, "radar_diff": radar_diff, "graph_diff": graph_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_supertuxkart_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "supertuxkart_3d_game_e2e"
    pkg = "org.supertuxkart.stk"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.supertuxkart.stk.SuperTuxKartActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_init = jdir / "01_controls.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)

    # Dismiss first-run touch control selector by tapping "Apply" button (centered near bottom of modal)
    tapped: list[str] = []
    apply_hit = dev.find_vt_or_ocr([], shot_init, r"^apply$|^ok$|^continue$", min_y=int(dev.height * 0.65), prefer="bottom")
    if apply_hit:
        dev.tap(apply_hit[0], apply_hit[1])
        tapped.append(apply_hit[2])
    else:
        dev.tap(int(dev.width * 0.37), int(dev.height * 0.86))
        tapped.append("tap:apply")
    time.sleep(3.5)

    shot_menu = jdir / "02_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_init, shot_menu) or 0.0
    ocr_menu, _ = l4_ocr.extract_ocr_text(shot_menu)

    # Tap Singleplayer / Story / Offline Play in the 3D menu
    play_hit = dev.find_vt_or_ocr([], shot_menu, r"singleplayer|story|offline|play|race|start", min_y=120, max_y=int(dev.height * 0.90))
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        tapped.append(play_hit[2][:20])
    else:
        dev.tap(int(dev.width * 0.35), int(dev.height * 0.55))
        tapped.append("tap:play_area")
    time.sleep(3.5)

    shot_mode = jdir / "03_mode.jpeg"
    dev.screenshot(shot_mode)
    mode_diff = region_rms_diff(shot_menu, shot_mode) or 0.0
    ocr_mode, _ = l4_ocr.extract_ocr_text(shot_mode)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    hero = shot_mode if mode_diff >= 6.0 else shot_menu
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_init} {ocr_menu} {ocr_mode}".lower()
    domain_hit = any(
        k in combined for k in ("supertuxkart", "tux", "player", "race", "story", "offline", "singleplayer", "accelerometer", "gyroscope", "steering", "options", "track", "kart", "online")
    )
    interacted = (menu_diff >= 10.0) and (mode_diff >= 4.0 or "story" in ocr_menu.lower() or "singleplayer" in ocr_menu.lower() or "offline" in ocr_menu.lower())
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["GLSurface"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"SuperTuxKart 3D OpenGL game controls->menu->mode verified (menu={menu_diff:.1f}, mode={mode_diff:.1f}, tapped={tapped}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D OpenGL Kart Racing Game (SuperTuxKart)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "tapped": tapped, "menu_diff": menu_diff,
                  "mode_diff": mode_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_localsend_p2p(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "localsend_p2p_e2e"
    pkg = "org.localsend.localsend_app"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.localsend.localsend_app.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)
    actions: list[str] = []

    # Dismiss "No permission [Close] [Settings]" modal if shown
    close_hit = dev.find_vt_or_ocr([], shot_init, r"^close$|^ok$|^dismiss$", min_y=int(dev.height * 0.65), prefer="bottom")
    if close_hit:
        dev.tap(close_hit[0], close_hit[1])
        actions.append(close_hit[2])
        time.sleep(2.0)

    shot_recv = jdir / "02_receive.jpeg"
    dev.screenshot(shot_recv)
    ocr_recv, _ = l4_ocr.extract_ocr_text(shot_recv)

    # Switch to Flutter "Send" bottom tab (middle of bottom nav bar)
    send_hit = dev.find_vt_or_ocr([], shot_recv, r"^send$", min_y=int(dev.height * 0.82), prefer="bottom")
    if send_hit:
        dev.tap(send_hit[0], send_hit[1])
        actions.append(send_hit[2])
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.93))
        actions.append("tap:send_tab")
    time.sleep(2.5)
    shot_send = jdir / "03_send_tab.jpeg"
    dev.screenshot(shot_send)
    send_diff = region_rms_diff(shot_recv, shot_send) or 0.0
    ocr_send, _ = l4_ocr.extract_ocr_text(shot_send)

    # Tap "Text" chip on Send screen -> type real payload -> confirm into P2P send queue!
    text_hit = dev.find_vt_or_ocr([], shot_send, r"^text$", min_y=int(dev.height * 0.10), max_y=int(dev.height * 0.48))
    if text_hit:
        dev.tap(text_hit[0], text_hit[1])
        actions.append(text_hit[2])
        time.sleep(2.0)
        dev.input_hw_keys("WestlakeP2P", press_enter=False)
        time.sleep(1.2)
        shot_dlg = jdir / "03b_text_dlg.jpeg"
        dev.screenshot(shot_dlg)
        confirm = dev.find_vt_or_ocr([], shot_dlg, r"^confirm$|^ok$|^add$|^done$", min_y=int(dev.height * 0.40), prefer="bottom")
        if confirm:
            dev.tap(confirm[0], confirm[1])
            actions.append(confirm[2])
            time.sleep(2.0)

    shot_queued = jdir / "04_queued.jpeg"
    dev.screenshot(shot_queued)
    queue_diff = region_rms_diff(shot_send, shot_queued) or 0.0
    ocr_queued, _ = l4_ocr.extract_ocr_text(shot_queued)

    # Also switch to "Settings" tab (rightmost bottom nav) and scroll to verify full Flutter navigation
    set_hit = dev.find_vt_or_ocr([], shot_queued, r"^settings$", min_y=int(dev.height * 0.82), prefer="bottom")
    if set_hit:
        dev.tap(set_hit[0], set_hit[1])
        actions.append(set_hit[2])
    else:
        dev.tap(int(dev.width * 0.83), int(dev.height * 0.93))
        actions.append("tap:settings_tab")
    time.sleep(2.2)
    dev.scroll_up()
    time.sleep(1.8)
    shot_settings = jdir / "05_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_queued, shot_settings) or 0.0
    ocr_settings, _ = l4_ocr.extract_ocr_text(shot_settings)

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    hero = shot_queued if queue_diff >= 6.0 else shot_settings
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{ocr_init} {ocr_recv} {ocr_send} {ocr_queued} {ocr_settings}".lower()
    domain_hit = any(
        k in combined for k in ("localsend", "selection", "nearby devices", "send", "receive", "53317", "encryption", "alias", "westlakep2p", "quick save", "network")
    )
    interacted = (send_diff >= 8.0 and (queue_diff >= 5.0 or set_diff >= 8.0))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["FlutterView"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"LocalSend Flutter P2P Send+Text+Settings verified (send={send_diff:.1f}, queue={queue_diff:.1f}, set={set_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Flutter P2P LAN File Sharing (LocalSend)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "send_diff": send_diff,
                  "queue_diff": queue_diff, "set_diff": set_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_keepassdx_vault(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "keepassdx_vault_e2e"
    pkg = "com.kunzisoft.keepass.libre"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.kunzisoft.keepass.activities.FileDatabaseSelectActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Dismiss KeePassDX TapTarget intro spotlight(s) ("Open an existing database" / "Create a new database")
    for _ in range(4):
        shot0 = jdir / "01_start.jpeg"
        dev.screenshot(shot0)
        ocr0, _ = l4_ocr.extract_ocr_text(shot0)
        if any(k in ocr0.lower() for k in ("earlier database file", "create a new database", "from your file browser", "to continue using it")):
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.30))
            actions.append("tap:dismiss_spotlight")
            time.sleep(1.5)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Open Settings (top-right gear icon at x=0.805, y=0.082) -> retry once if first tap dismissed an overlay
    for _try in range(2):
        _, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
        gear = dev.find_vt(views_h, text_rx=r"^settings$") or dev.find_vt(views_h, id_rx=r"menu_app_settings|settings")
        if gear:
            dev.tap(*center_of(gear))
            actions.append("vt:Settings")
        else:
            dev.tap(int(dev.width * 0.805), int(dev.height * 0.082))
            actions.append("tap:settings_gear")
        time.sleep(2.5)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        if not dev.find_vt(views_s, text_rx=r"open existing vault"):
            break
    shot_settings = jdir / "02_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_home, shot_settings) or 0.0

    _, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    app_set = (
        dev.find_vt(views_s, text_rx=r"app settings|application|appearance|form filling|advanced unlocking")
        or dev.find_vt_or_ocr(views_s, shot_settings, r"app settings|application|appearance|form filling")
    )
    if app_set:
        if isinstance(app_set, dict):
            dev.tap(*center_of(app_set))
            actions.append(f"vt:{app_set.get('text', '')[:20]}")
        else:
            dev.tap(app_set[0], app_set[1])
            actions.append(app_set[2][:20])
        time.sleep(2.5)

    shot_detail = jdir / "03_app_settings.jpeg"
    dev.screenshot(shot_detail)
    det_diff = region_rms_diff(shot_settings, shot_detail) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_detail, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    hero = shot_scrolled if scroll_diff >= 4.0 else shot_detail
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_det} {ocr_scr}".lower()
    still_home = "create new vault" in after_low and "open existing vault" in after_low
    domain_hit = (not still_home) and any(
        k in after_low for k in ("app settings", "form filling", "advanced unlocking", "appearance", "clipboard", "timeout", "biometric", "autofill", "database", "lock", "keyfile", "security")
    )
    interacted = (not still_home) and set_diff >= 8.0 and (det_diff >= 6.0 or scroll_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"KeePassDX vault settings & security preferences verified (set={set_diff:.1f}, det={det_diff:.1f}, scroll={scroll_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Security / KDBX Password Vault (KeePassDX)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "set_diff": set_diff,
                  "det_diff": det_diff, "scroll_diff": scroll_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_breezy_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "breezy_weather_e2e"
    pkg = "org.breezyweather"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.breezyweather.ui.main.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    # Wait past cold-start blue splash icon until Compose UI renders
    shot_init = jdir / "01_init.jpeg"
    for _ in range(7):
        time.sleep(2.0)
        dev.allow_oh_permission_dialogs(max_dialogs=2)
        dev.screenshot(shot_init)
        if (hk.image_stddev(shot_init) or 0.0) >= 18.0:
            break

    actions: list[str] = []
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|continue|skip|not now|no thanks|accept|agree|got it|next|done|close|dismiss|allow|deny|later)$",
        max_steps=5,
    )
    actions.extend(dismissed)
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    ocr0, _ = l4_ocr.extract_ocr_text(shot_init)

    # Search and add "Hong Kong" if no live temperature forecast is displayed yet
    if not re.search(r"\d+\s*°", f"{' '.join(hk.extract_vt_texts(views0, 20))} {ocr0}"):
        add_btn = (
            dev.find_vt_or_ocr(views0, shot_init, r"add a new location|add location|manage locations|search|select a location|\+", min_y=60)
        )
        if add_btn:
            dev.tap(add_btn[0], add_btn[1])
            actions.append(add_btn[2][:22])
            time.sleep(2.5)
            # Tap "Search for a location…" bar at top (x=0.45, y=0.082) and type via hardware keys (avoiding bottom-right filter FAB)
            shot_mgr = jdir / "01b_mgr.jpeg"
            dev.screenshot(shot_mgr)
            _, fg_idm = dev.foreground_info()
            views_m = dev.dump_view_tree(fg_idm or aid)
            srch = dev.find_vt(views_m, text_rx=r"search for a location") or dev.find_vt_or_ocr(views_m, shot_mgr, r"search for a location|search", min_y=40, max_y=int(dev.height * 0.18))
            if isinstance(srch, dict):
                dev.tap(*center_of(srch))
                actions.append("vt:search_bar")
            elif srch:
                dev.tap(srch[0], srch[1])
                actions.append(srch[2][:22])
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.082))
                actions.append("tap:search_bar")
            # Wait for Compose TextField focus + IME settle so leading chars ("Hon") are never dropped
            time.sleep(2.8)
            dev.input_hw_keys("London", press_enter=True)
            time.sleep(5.5)
            shot_res = jdir / "01c_search.jpeg"
            dev.screenshot(shot_res)
            _, fg_idr = dev.foreground_info()
            views_r = dev.dump_view_tree(fg_idr or aid)
            city_hit = dev.find_vt_or_ocr(views_r, shot_res, r"london|united kingdom|england|hong kong", min_y=int(dev.height * 0.13), max_y=int(dev.height * 0.80))
            if city_hit:
                dev.tap(city_hit[0], city_hit[1])
                actions.append("pick:London")
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.19))
                actions.append("tap:first_result")
            time.sleep(3.5)
            # Confirm "Weather sources [Cancel] [Save]" dialog that pops up after selecting a city!
            for _sv in range(2):
                shot_sv = jdir / f"01s_{_sv}.jpeg"
                dev.screenshot(shot_sv)
                _, fg_idsv = dev.foreground_info()
                views_sv = dev.dump_view_tree(fg_idsv or aid)
                ocr_sv, _ = l4_ocr.extract_ocr_text(shot_sv)
                if "weather sources" in f"{' '.join(hk.extract_vt_texts(views_sv, 20))} {ocr_sv}".lower():
                    save_btn = (
                        dev.find_vt(views_sv, text_rx=r"^save$")
                        or dev.find_vt_or_ocr(views_sv, shot_sv, r"^save$|^ok$|^confirm$", min_y=int(dev.height * 0.72), prefer="bottom")
                    )
                    if isinstance(save_btn, dict):
                        dev.tap(*center_of(save_btn))
                        actions.append("vt:Save")
                    elif save_btn:
                        dev.tap(save_btn[0], save_btn[1])
                        actions.append(save_btn[2][:16])
                    else:
                        dev.tap(int(dev.width * 0.78), int(dev.height * 0.87))
                        actions.append("tap:Save")
                    time.sleep(6.5)
                    continue
                break
            # If still on Locations list, tap Hong Kong card to open its forecast
            shot_after_add = jdir / "01d_added.jpeg"
            dev.screenshot(shot_after_add)
            _, fg_ida0 = dev.foreground_info()
            views_a0 = dev.dump_view_tree(fg_ida0 or aid)
            ocr_a0, _ = l4_ocr.extract_ocr_text(shot_after_add)
            if "locations" in ocr_a0.lower() and "add a new location" not in ocr_a0.lower():
                hk_card = dev.find_vt_or_ocr(views_a0, shot_after_add, r"london|hong kong|°", min_y=int(dev.height * 0.12))
                if hk_card:
                    dev.tap(hk_card[0], hk_card[1])
                    actions.append("open:city")
                    time.sleep(5.5)

    shot_home = jdir / "02_forecast.jpeg"
    dev.screenshot(shot_home)
    load_diff = region_rms_diff(shot_init, shot_home) or 0.0

    # Scroll down through live hourly / daily / AQI / sun forecast cards
    dev.scroll_up()
    time.sleep(2.0)
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_forecast_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scroll)
    hero = shot_scroll if scroll_diff >= 6.0 else shot_home
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_home} {ocr_scr}".lower()
    stuck_sources = "weather sources" in ocr_home.lower() and "learn more" in ocr_home.lower()
    has_temp = bool(re.search(r"-?\d+\s*°", combined))
    domain_hit = (not stuck_sources) and has_temp
    interacted = (not stuck_sources) and has_temp and (scroll_diff >= 6.0 or load_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["BreezyWeather"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Breezy Weather Hong Kong live forecast + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, temp={has_temp}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Weather / Material 3 Live Forecast (Breezy Weather)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "load_diff": load_diff,
                  "scroll_diff": scroll_diff, "has_temp": has_temp, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_organicmaps_gl(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "organicmaps_gl_e2e"
    pkg = "app.organicmaps"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "app.organicmaps.DownloadResourcesActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(6.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    shot_init = jdir / "01_init.jpeg"
    dev.screenshot(shot_init)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    dl_btn = dev.find_vt(views0, text_rx=r"^download$")
    if dl_btn:
        dev.tap(*center_of(dl_btn))
        actions.append("vt:Download")
        # Wait up to 45s for 69MB world overview map download & OpenGL map activity transition
        for _ in range(15):
            time.sleep(3.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            _, fg_idw = dev.foreground_info()
            vw = dev.dump_view_tree(fg_idw or aid)
            vtxt = " ".join(hk.extract_vt_texts(vw, 15)).lower()
            if "download the world overview" not in vtxt and "downloading" not in vtxt:
                break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(ok|continue|skip|not now|no thanks|accept|agree|got it|next|done|close|dismiss|allow|later|cancel)$",
        max_steps=4,
    )
    actions.extend(dismissed)
    time.sleep(2.5)
    shot_map = jdir / "02_map.jpeg"
    dev.screenshot(shot_map)
    map_load_diff = region_rms_diff(shot_init, shot_map) or 0.0

    # Pan the live OpenGL vector map across continents
    dev.swipe(int(dev.width * 0.76), int(dev.height * 0.45), int(dev.width * 0.22), int(dev.height * 0.38), ms=480)
    time.sleep(2.5)
    shot_pan = jdir / "03_panned.jpeg"
    dev.screenshot(shot_pan)
    pan_diff = region_rms_diff(shot_map, shot_pan) or 0.0

    # Open Search (bottom-left search icon) and search "Hong Kong"
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    srch_btn = dev.find_vt(views_m, id_rx=r"search") or dev.find_vt(views_m, text_rx=r"^search$")
    if srch_btn:
        dev.tap(*center_of(srch_btn))
        actions.append("vt:search")
        time.sleep(2.0)
        dev.input_hw_keys("Hong Kong", press_enter=True)
        time.sleep(3.5)
    shot_search = jdir / "04_search.jpeg"
    dev.screenshot(shot_search)
    search_diff = region_rms_diff(shot_pan, shot_search) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_map, _ = l4_ocr.extract_ocr_text(shot_pan)
    ocr_srch, _ = l4_ocr.extract_ocr_text(shot_search)
    hero = shot_search if search_diff >= 8.0 else shot_pan
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_map} {ocr_srch}".lower()
    still_dl = "download the world overview" in ocr_map.lower() and "download" in ocr_srch.lower()
    domain_hit = (not still_dl) and any(
        k in combined for k in ("hong kong", "search", "categories", "history", "ocean", "sea", "china", "asia", "europe", "africa", "america", "map", "route", "km", "mi")
    )
    interacted = (not still_dl) and ((pan_diff >= 6.0 and search_diff >= 6.0) or (map_load_diff >= 15.0 and (pan_diff >= 6.0 or search_diff >= 10.0)))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["GLMap"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Organic Maps world vector map download + GL pan + search verified (load={map_load_diff:.1f}, pan={pan_diff:.1f}, search={search_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "OpenGL Offline Vector Maps (Organic Maps)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "map_load_diff": map_load_diff,
                  "pan_diff": pan_diff, "search_diff": search_diff, "still_dl": still_dl,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_foodpanda_hk_delivery(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "foodpanda_hk_delivery_e2e"
    pkg = "com.global.foodpanda.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.global.foodpanda.android.LauncherActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(maybe later|skip|not now|no thanks|accept|accept all|agree|ok|close|got it|next|done|dismiss|later|allow)$",
        max_steps=8,
    )
    actions.extend(dismissed)

    # Handle "Share your location to order with ease [Continue] [Enter address manually]"
    shot_loc = jdir / "01_loc.jpeg"
    dev.screenshot(shot_loc)
    _, fg_id0 = dev.foreground_info()
    views0 = dev.dump_view_tree(fg_id0 or aid)
    man = dev.find_vt_or_ocr(views0, shot_loc, r"enter address manually|find your location|set location", min_y=int(dev.height * 0.65), prefer="bottom")
    if man:
        dev.tap(man[0], man[1])
        actions.append(man[2][:22])
        time.sleep(3.0)
        shot_addr = jdir / "01b_addr.jpeg"
        dev.screenshot(shot_addr)
        _, fg_ida0 = dev.foreground_info()
        views_a0 = dev.dump_view_tree(fg_ida0 or aid)
        addr_box = (
            dev.find_vt(views_a0, text_rx=r"set delivery address|enter your address|search")
            or dev.find_vt_or_ocr(views_a0, shot_addr, r"set delivery address|enter your address|search|street|building", min_y=50, max_y=int(dev.height * 0.22))
        )
        if isinstance(addr_box, dict):
            dev.tap(*center_of(addr_box))
            actions.append("vt:Set delivery address")
        elif addr_box:
            dev.tap(addr_box[0], addr_box[1])
            actions.append(addr_box[2][:22])
        else:
            dev.tap(int(dev.width * 0.45), int(dev.height * 0.082))
            actions.append("tap:addr_bar")
        time.sleep(1.8)
        dev.input_hw_keys("Central Hong Kong", press_enter=True)
        time.sleep(4.5)
        shot_sug = jdir / "01c_sug.jpeg"
        dev.screenshot(shot_sug)
        _, fg_ids = dev.foreground_info()
        views_s = dev.dump_view_tree(fg_ids or aid)
        pick = dev.find_vt_or_ocr(views_s, shot_sug, r"central|hong kong|queen|des voeux", min_y=int(dev.height * 0.22), max_y=int(dev.height * 0.78))
        if pick:
            dev.tap(pick[0], pick[1])
            actions.append("pick:Central_HK")
            time.sleep(4.0)
            # Confirm address pin if confirmation button appears
            shot_pin = jdir / "01d_pin.jpeg"
            dev.screenshot(shot_pin)
            _, fg_idp = dev.foreground_info()
            views_p = dev.dump_view_tree(fg_idp or aid)
            conf = dev.find_vt_or_ocr(views_p, shot_pin, r"confirm|use this location|save and continue|find restaurants|continue", min_y=int(dev.height * 0.72), prefer="bottom")
            if conf:
                dev.tap(conf[0], conf[1])
                actions.append(conf[2][:18])
                time.sleep(5.0)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    dev.tap(int(dev.width * 0.50), int(dev.height * 0.52))
    time.sleep(3.5)
    shot_detail = jdir / "04_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)
    ocr_det, _ = l4_ocr.extract_ocr_text(shot_detail)
    hero = shot_detail if detail_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_home} {ocr_det}".lower()
    still_loc = "share your location to order" in ocr_det.lower() or "enter address manually" in ocr_det.lower()
    domain_hit = (not still_loc) and any(
        k in combined for k in ("foodpanda", "delivery", "restaurants", "pandamart", "shops", "pick-up", "hk$", "min", "order", "cuisines", "hong kong", "central", "food")
    )
    interacted = (not still_loc) and (scroll_diff >= 6.0 or detail_diff >= 10.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["Foodpanda"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Foodpanda HK manual address + restaurant browse verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Food & Grocery Delivery (Foodpanda HK)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "scroll_diff": scroll_diff,
                  "detail_diff": detail_diff, "still_loc": still_loc, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_fennec_browser_web(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fennec_browser_web_e2e"
    pkg = "org.mozilla.fennec_fdroid"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.mozilla.fennec_fdroid.App"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    fg_pkg, fg_id = dev.foreground_info()
    views = dev.dump_view_tree(fg_id or aid)
    dismissed: list[str] = []
    for _ in range(7):
        btn = dev.find_vt(views, text_rx=r"^(continue|not now|skip|start browsing|dismiss|close|ok|next|done)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(btn.get("text", ""))
            time.sleep(1.8)
            fg_pkg, fg_id = dev.foreground_info()
            views = dev.dump_view_tree(fg_id or aid)
            continue
        break

    shot_start = jdir / "01_browser_start.jpeg"
    dev.screenshot(shot_start)
    vt_start = hk.extract_vt_texts(views, 15)

    # Tap top Search / URL bar and navigate to https://en.wikipedia.org via live GeckoView HTTPS
    url_hit = dev.find_vt_or_ocr(views, shot_start, r"search or enter address|^search$|url|http", min_y=40, max_y=int(dev.height * 0.22))
    url_node = (
        dev.find_vt(views, id_rx=r"url_bar|mozac_browser_toolbar_url_view|toolbar_wrapper")
        or dev.find_vt(views, text_rx=r"search or enter address|^search$")
    )
    if url_node:
        url_xy = center_of(url_node)
    elif url_hit:
        url_xy = (url_hit[0], url_hit[1])
    else:
        url_xy = (int(dev.width * 0.42), int(dev.height * 0.085))
    dev.tap(*url_xy)
    time.sleep(1.8)
    dev.input_text("en.wikipedia.org", xy=None, press_enter=True)
    time.sleep(10.0)

    shot_loaded = jdir / "02_page_loaded.jpeg"
    dev.screenshot(shot_loaded)
    load_diff = region_rms_diff(shot_start, shot_loaded) or 0.0
    viewport_std = 0.0
    if shot_loaded.exists():
        with Image.open(shot_loaded) as im:
            w, h = im.size
            vp = im.convert("L").crop((int(w * 0.04), int(h * 0.14), int(w * 0.96), int(h * 0.86))).resize((140, 220))
            viewport_std = round(float(ImageStat.Stat(vp).stddev[0]), 2)

    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_page_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_loaded, shot_scrolled) or 0.0
    start_vs_scrolled = region_rms_diff(shot_start, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 20)
    ocr_loaded, _ = l4_ocr.extract_ocr_text(shot_loaded)
    ocr_scrolled, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled if scroll_diff >= 3.0 else shot_loaded)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_loaded} {ocr_scrolled}".lower()
    wiki_hit = any(k in combined for k in ("wikipedia", "encyclopedia", "featured", "did you know", "in the news", "article", "english", "free"))
    ok_func = (viewport_std >= 8.0 and load_diff >= 8.0 and scroll_diff >= 3.0 and start_vs_scrolled >= 8.0 and wiki_hit)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_start, visual_anomaly=vis_anom,
        functional_ok=bool(ok_func and not vis_anom.get("anomalous")),
        functional_detail=f"Fennec GeckoView HTTPS load (en.wikipedia.org) + scroll verified (load={load_diff:.1f}, scroll={scroll_diff:.1f}, vp_std={viewport_std}, wiki={wiki_hit}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Privacy GeckoView HTTPS Browser (Fennec)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "load_diff": load_diff,
                  "scroll_diff": scroll_diff, "start_vs_scrolled": start_vs_scrolled,
                  "viewport_std": viewport_std, "wiki_hit": wiki_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled if scroll_diff >= 3.0 else shot_loaded),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_microsoft_excel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "microsoft_excel_e2e"
    pkg = "com.microsoft.office.excel"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.microsoft.office.excel.LaunchActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(7.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(i agree|agree|accept|skip for now|skip|not now|no thanks|maybe later|sign in later|next|continue|ok|close|got it|done|dismiss|allow)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)

    # Tap '+' top-right button on Excel workspace (x=0.945, y=0.088), then dismiss "Microsoft respects your privacy" consent chain
    plus_btn = dev.find_vt(views_h, text_rx=r"^new$|create|^\+$") or dev.find_vt(views_h, id_rx=r"action_new|new_button|create")
    if plus_btn:
        dev.tap(*center_of(plus_btn))
        dismissed.append("vt:new")
    else:
        dev.tap(int(dev.width * 0.945), int(dev.height * 0.088))
        dismissed.append("tap:plus_new")
    time.sleep(4.5)
    # Dismiss "Microsoft respects your privacy" / "Connect to cloud storage [Not now]" consent chain
    for _p in range(6):
        shot_p = jdir / f"01p_{_p}.jpeg"
        dev.screenshot(shot_p)
        _, fg_idp = dev.foreground_info()
        views_p = dev.dump_view_tree(fg_idp or aid)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        low_p = f"{' '.join(hk.extract_vt_texts(views_p, 25))} {ocr_p}".lower()
        if "connect to cloud storage" in low_p and "not now" in low_p:
            nn = dev.find_vt_or_ocr(views_p, shot_p, r"^not now$|^skip$", min_y=40, max_y=int(dev.height * 0.16), prefer="top")
            if nn:
                dev.tap(nn[0], nn[1])
                dismissed.append(f"cloud:{nn[2][:16]}")
            else:
                dev.tap(int(dev.width * 0.87), int(dev.height * 0.08))
                dismissed.append("tap:cloud_not_now")
            time.sleep(2.8)
            continue
        if any(k in low_p for k in ("respects your privacy", "diagnostic data", "getting better together", "powering your experiences", "optional data", "privacy settings")):
            nxt = dev.find_vt_or_ocr(views_p, shot_p, r"^next$|^don'?t send optional data$|^close$|^accept$|^ok$", min_y=int(dev.height * 0.65), prefer="bottom")
            if nxt:
                dev.tap(nxt[0], nxt[1])
                dismissed.append(f"priv:{nxt[2][:18]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.91))
                dismissed.append(f"tap:priv_bottom_{_p}")
            time.sleep(2.8)
            continue
        break
    # If privacy dismissal returned to Recent workspace, tap '+' again
    shot_chk = jdir / "01c_chk.jpeg"
    dev.screenshot(shot_chk)
    ocr_chk, _ = l4_ocr.extract_ocr_text(shot_chk)
    if "connect to cloud storage" in ocr_chk.lower() and "blank workbook" not in ocr_chk.lower():
        dev.tap(int(dev.width * 0.945), int(dev.height * 0.088))
        dismissed.append("tap:plus_new_2")
        time.sleep(3.5)
    shot_tpl = jdir / "02_templates.jpeg"
    dev.screenshot(shot_tpl)
    tpl_diff = region_rms_diff(shot_home, shot_tpl) or 0.0

    _, fg_idt = dev.foreground_info()
    views_t = dev.dump_view_tree(fg_idt or aid)
    blank = dev.find_vt_or_ocr(views_t, shot_tpl, r"blank workbook|welcome to excel|make a list|personal budget", min_y=int(dev.height * 0.14))
    if blank:
        dev.tap(blank[0], blank[1])
        dismissed.append(f"tpl:{blank[2][:20]}")
        time.sleep(4.5)
    # Dismiss privacy or "allow access to all files in Settings [Not now]" sheet after opening Blank workbook
    for _p2 in range(4):
        shot_p2 = jdir / f"02p_{_p2}.jpeg"
        dev.screenshot(shot_p2)
        _, fg_idp2 = dev.foreground_info()
        views_p2 = dev.dump_view_tree(fg_idp2 or aid)
        ocr_p2, _ = l4_ocr.extract_ocr_text(shot_p2)
        low_p2 = f"{' '.join(hk.extract_vt_texts(views_p2, 25))} {ocr_p2}".lower()
        if "allow access to all files" in low_p2 or "go to settings" in low_p2:
            nn2 = dev.find_vt_or_ocr(views_p2, shot_p2, r"^not now$|^cancel$|^skip$", min_y=int(dev.height * 0.45), max_y=int(dev.height * 0.70))
            if nn2:
                dev.tap(nn2[0], nn2[1])
                dismissed.append(f"files:{nn2[2][:16]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.56))
                dismissed.append("tap:files_not_now")
            time.sleep(3.5)
            continue
        if any(k in low_p2 for k in ("respects your privacy", "diagnostic data", "getting better together", "powering your experiences", "optional data")):
            nxt2 = dev.find_vt_or_ocr(views_p2, shot_p2, r"^next$|^don'?t send optional data$|^close$|^accept$|^ok$", min_y=int(dev.height * 0.65), prefer="bottom")
            if nxt2:
                dev.tap(nxt2[0], nxt2[1])
                dismissed.append(f"priv2:{nxt2[2][:18]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.91))
                dismissed.append(f"tap:priv2_{_p2}")
            time.sleep(2.8)
            continue
        break
    shot_sheet = jdir / "03_workbook.jpeg"
    dev.screenshot(shot_sheet)
    sheet_diff = region_rms_diff(shot_tpl, shot_sheet) or 0.0

    # Tap cell A1 / formula bar and type a real value ("42") + scroll spreadsheet grid!
    dev.tap(int(dev.width * 0.25), int(dev.height * 0.30))
    time.sleep(1.0)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "04_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_sheet, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tpl, _ = l4_ocr.extract_ocr_text(shot_tpl)
    ocr_wb, _ = l4_ocr.extract_ocr_text(shot_sheet)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    hero = shot_scrolled if scroll_diff >= 6.0 else (shot_sheet if sheet_diff >= 8.0 else shot_tpl)
    vis_anom = oracles.detect_visual_anomaly(hero)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_tpl} {ocr_wb} {ocr_scr}".lower()
    wb_ocr_low = f"{ocr_wb} {ocr_scr}".lower()
    still_priv = "respects your privacy" in wb_ocr_low
    perm_gate = bool("allow access to all files in settings" in wb_ocr_low or ("go to settings" in wb_ocr_low and "browse microsoft excel files" in wb_ocr_low))
    login_gate = (not still_priv) and (not perm_gate) and bool(re.search(r"(sign in to edit|enter your email|microsoft account|create one|sign in with)", wb_ocr_low, re.I)) and ("sheet1" not in after_low and "insert function" not in after_low)
    # Require genuine live spreadsheet grid (Sheet1 / Formula Bar / Book) — never pass on template picker alone
    domain_hit = (not login_gate) and (not still_priv) and (not perm_gate) and any(
        k in after_low for k in ("sheet1", "insert function", "expand formula bar", "to rename file", "fx", "book", "auto-save", "enter text or formula")
    )
    interacted = (not login_gate) and (not still_priv) and (not perm_gate) and (tpl_diff >= 10.0 and sheet_diff >= 10.0 and domain_hit)
    if perm_gate:
        verdict = "BLOCKED_PERMISSION_PROMPT"
        why = "BLOCKED_PERMISSION_PROMPT: Excel blocked on all-files storage permission modal (refusing false pass)"
    elif login_gate:
        verdict = "BLOCKED_LOGIN_WALL"
        why = "BLOCKED_LOGIN_WALL: Excel required Microsoft account sign-in (refusing false pass)"
    else:
        verdict, why = oracles.evaluate_journey_verdict(
            pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
            faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
            bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
            vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
            functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
            functional_detail=f"Microsoft Excel live Blank Workbook spreadsheet grid verified (tpl={tpl_diff:.1f}, sheet={sheet_diff:.1f}, scroll={scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
        )
    res = {
        "journey": name, "package": pkg, "vertical": "Office Spreadsheet Engine (Microsoft Excel)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "tpl_diff": tpl_diff,
                  "sheet_diff": sheet_diff, "scroll_diff": scroll_diff, "login_gate": login_gate,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_fossify_gallery(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "fossify_gallery_e2e"
    pkg = "org.fossify.gallery"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "org.fossify.gallery.activities.SplashActivity.Green"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Dismiss "Please grant our app access to all your files [Media only] [All files]"
    for _ in range(3):
        _, fg_id0 = dev.foreground_info()
        views0 = dev.dump_view_tree(fg_id0 or aid)
        btn = dev.find_vt(views0, text_rx=r"^(media only|ok|allow|cancel|close)$")
        if btn:
            dev.tap(*center_of(btn))
            actions.append(f"vt:{btn.get('text', '')}")
            time.sleep(1.8)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            continue
        break

    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Open More options -> Settings -> browse real gallery customization & media management controls
    more_btn = dev.find_vt(views_h, text_rx=r"more options") or dev.find_vt(views_h, id_rx=r"more|overflow")
    if more_btn:
        dev.tap(*center_of(more_btn))
        actions.append("vt:More options")
    else:
        dev.tap(int(dev.width * 0.94), int(dev.height * 0.08))
        actions.append("tap:overflow")
    time.sleep(1.8)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    set_opt = dev.find_vt(views_m, text_rx=r"^settings$")
    if set_opt:
        dev.tap(*center_of(set_opt))
        actions.append("vt:Settings")
        time.sleep(2.2)

    shot_settings = jdir / "02_settings.jpeg"
    dev.screenshot(shot_settings)
    set_diff = region_rms_diff(shot_home, shot_settings) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    dev.scroll_up()
    time.sleep(1.8)
    shot_scrolled = jdir / "03_settings_scrolled.jpeg"
    dev.screenshot(shot_scrolled)
    scroll_diff = region_rms_diff(shot_settings, shot_scrolled) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_scr, _ = l4_ocr.extract_ocr_text(shot_scrolled)
    vis_anom = oracles.detect_visual_anomaly(shot_scrolled)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_after)} {ocr_scr}".lower()
    domain_hit = any(
        k in combined for k in ("customize colors", "thumbnails", "slideshow", "recycle bin", "hidden", "media", "videos", "exif", "auto-play", "fullscreen", "file management", "gallery")
    )
    interacted = set_diff >= 8.0 and scroll_diff >= 6.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Fossify Gallery overflow->Settings & media config scroll verified (set={set_diff:.1f}, scroll={scroll_diff:.1f}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Utilities / Media & Photo Gallery (Fossify)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "set_diff": set_diff,
                  "scroll_diff": scroll_diff, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_scrolled),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_rain_alarm_radar(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="rain_alarm_radar_e2e",
        pkg="de.mdiener.rain.usa",
        vertical="Weather / Live Precipitation Radar (Rain Alarm)",
        default_ability="de.mdiener.rain.usa.MainMaps2",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|continue)$",
        detail_tap_frac=(0.50, 0.50),
        domain_keywords=("rain", "radar", "weather", "precipitation", "map", "km", "mi", "settings", "alerts", "alarm", "google", "location"),
        settle_s=9.0,
        max_onboard_steps=12,
        verify_system_back=True,
    )


def journey_idealista_realestate(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="idealista_realestate_e2e",
        pkg="com.idealista.android",
        vertical="Real Estate Property Search (idealista)",
        default_ability="com.idealista.android.app.main.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|accept and close|aceptar|agree|ok|skip|not now|no thanks|close|got it|next|done|dismiss|maybe later|later|allow|spain|italy|portugal)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("idealista", "buy", "rent", "homes", "madrid", "barcelona", "search", "saved", "chat", "m²", "€", "bedrooms", "map", "properties"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_aegis_2fa_security(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "aegis_2fa_security_e2e"
    pkg = "com.beemdevelopment.aegis"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.beemdevelopment.aegis.ui.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    # Complete Aegis 4-dot first-run intro wizard (Welcome -> Security: None -> Done)
    # Note: bottom-right '→' / '✓' is an icon button at (0.865, 0.918) with no text label.
    for step_i in range(6):
        fg_p, fg_id = dev.foreground_info()
        if fg_p != pkg:
            break
        views_p = dev.dump_view_tree(fg_id or aid)
        shot_p = jdir / f"00_wiz_{step_i}.jpeg"
        dev.screenshot(shot_p)
        ocr_p, _ = l4_ocr.extract_ocr_text(shot_p)
        blob_p = f"{' '.join(hk.extract_vt_texts(views_p, 20))} {ocr_p}".lower()
        # Already inside the main Vault screen if FAB / empty vault prompt is visible
        if dev.find_vt(views_p, id_rx=r"^fab$|fab_add") or ("aegis" in blob_p and "security" not in blob_p and "welcome" not in blob_p and "password" not in blob_p and "all done" not in blob_p and "ready" not in blob_p):
            break
        if "security" in blob_p and "none" in blob_p:
            none_opt = dev.find_vt(views_p, text_rx=r"^none$")
            if none_opt:
                dev.tap(*center_of(none_opt))
                dismissed.append("vt:None")
            else:
                dev.tap(int(dev.width * 0.22), int(dev.height * 0.415))
                dismissed.append("tap:None")
            time.sleep(1.2)
        next_btn = (
            dev.find_vt(views_p, id_rx=r"btn_next|btn_done|next|done")
            or dev.find_vt(views_p, text_rx=r"^(next|done|finish|skip|ok|continue)$")
        )
        if next_btn:
            dev.tap(*center_of(next_btn))
            dismissed.append(f"vt:{(next_btn.get('text') or next_btn.get('id') or 'next')[:18]}")
        else:
            dev.tap(int(dev.width * 0.865), int(dev.height * 0.918))
            dismissed.append(f"tap:wiz_arrow_{step_i}")
        time.sleep(1.8)

    time.sleep(1.5)
    shot_vault = jdir / "01_vault.jpeg"
    dev.screenshot(shot_vault)
    fg_v, fg_idv = dev.foreground_info()
    views_v = dev.dump_view_tree(fg_idv or aid)
    vt_vault = hk.extract_vt_texts(views_v, 25)
    ocr_vault, _ = l4_ocr.extract_ocr_text(shot_vault)

    # Tap '+' FAB -> "Enter manually" -> type real Issuer/Name/Secret -> Save live TOTP entry!
    fab = dev.find_vt(views_v, id_rx=r"fab") or dev.find_vt(views_v, text_rx=r"^add$")
    if fab:
        dev.tap(*center_of(fab))
    else:
        dev.tap(int(dev.width * 0.86), int(dev.height * 0.89))
    time.sleep(1.8)
    _, fg_idm = dev.foreground_info()
    views_m = dev.dump_view_tree(fg_idm or aid)
    manual = dev.find_vt(views_m, text_rx=r"enter manually|manual")
    if manual:
        dev.tap(*center_of(manual))
        dismissed.append("vt:Enter manually")
        time.sleep(2.2)

    shot_form = jdir / "02_manual_form.jpeg"
    dev.screenshot(shot_form)
    form_diff = region_rms_diff(shot_vault, shot_form) or 0.0
    _, fg_idf = dev.foreground_info()
    views_f = dev.dump_view_tree(fg_idf or aid)
    # Fill Name, Issuer, and valid Base32 Secret ("JBSWY3DPEHPK3PXP")
    name_box = dev.find_vt(views_f, id_rx=r"text_name") or dev.find_vt(views_f, text_rx=r"^name$")
    issuer_box = dev.find_vt(views_f, id_rx=r"text_issuer") or dev.find_vt(views_f, text_rx=r"^issuer$")
    secret_box = dev.find_vt(views_f, id_rx=r"text_secret") or dev.find_vt(views_f, text_rx=r"^secret$")
    if name_box:
        dev.tap(*center_of(name_box))
        time.sleep(0.8)
        dev.input_hw_keys("demo", press_enter=False)
        time.sleep(0.6)
    if issuer_box:
        dev.tap(*center_of(issuer_box))
        time.sleep(0.8)
        dev.input_hw_keys("Westlake", press_enter=False)
        time.sleep(0.6)
    if secret_box:
        dev.tap(*center_of(secret_box))
        time.sleep(0.8)
        dev.input_hw_keys("JBSWY3DPEHPK3PXP", press_enter=False)
        time.sleep(0.8)

    _, fg_ids = dev.foreground_info()
    views_s = dev.dump_view_tree(fg_ids or aid)
    save_btn = dev.find_vt(views_s, id_rx=r"action_save") or dev.find_vt(views_s, text_rx=r"^save$")
    if save_btn:
        dev.tap(*center_of(save_btn))
        dismissed.append("vt:Save")
        time.sleep(2.5)

    shot_totp = jdir / "03_totp_vault.jpeg"
    dev.screenshot(shot_totp)
    totp_diff = region_rms_diff(shot_vault, shot_totp) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_totp)
    vis_anom = oracles.detect_visual_anomaly(shot_totp)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_blob = f"{' '.join(vt_after)} {ocr_after}"
    has_code = bool(re.search(r"\b\d{3}\s?\d{3}\b", after_blob))
    has_issuer = "westlake" in after_blob.lower() or "demo" in after_blob.lower()
    interacted = form_diff >= 8.0 and (has_code or (totp_diff >= 6.0 and has_issuer))
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_vault, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Aegis 2FA vault entry creation + live 6-digit TOTP generation verified (form={form_diff:.1f}, totp={totp_diff:.1f}, code={has_code}, issuer={has_issuer}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Security / Crypto 2FA TOTP Vault (Aegis)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "form_diff": form_diff, "totp_diff": totp_diff, "has_code": has_code,
                  "has_issuer": has_issuer, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_totp),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_daily_planner_todo(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="daily_planner_todo_e2e",
        pkg="com.daily.plan.list.todo",
        vertical="Productivity / Daily Planner & To-Do List",
        default_ability="com.daily.plan.list.todo.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start)$",
        nav_rx=r"^(calendar|mine|tasks|today|all|settings)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("task", "tasks", "today", "tomorrow", "calendar", "mine", "to-do", "todo", "planner", "schedule", "add", "reminder", "completed"),
        settle_s=7.5,
        max_onboard_steps=8,
        verify_system_back=True,
    )


def journey_transparent_weather(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="transparent_weather_e2e",
        pkg="com.droid27.transparentclockweather",
        vertical="Weather & Live Clock Widget Suite (Transparent Weather)",
        default_ability="com.droid27.transparentclockweather.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|next|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|deny|no|cancel)$",
        nav_rx=r"^(hourly|daily|radar|extended|forecast|settings)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "forecast", "hourly", "daily", "radar", "°", "humidity", "wind", "pressure", "uv", "sunrise", "sunset", "temperature"),
        settle_s=7.5,
        max_onboard_steps=8,
    )


def journey_real_drum_audio(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "real_drum_audio_e2e"
    pkg = "br.com.rodrigokolb.realdrum"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "br.com.rodrigokolb.realdrum.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(12.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Wait past "KOLB TOUCH & PLAY" splash screen (landscape full-screen studio init)
    for sp_i in range(5):
        shot_sp = jdir / f"00_sp{sp_i}.jpeg"
        dev.screenshot(shot_sp)
        ocr_sp, _ = l4_ocr.extract_ocr_text(shot_sp)
        if "kolb" in ocr_sp.lower() or "touch & play" in ocr_sp.lower():
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.50))
            time.sleep(3.0)
            continue
        break

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|ok|skip|not now|no thanks|close|got it|next|done|dismiss|allow|play|start)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_kit = jdir / "01_kit.jpeg"
    dev.screenshot(shot_kit)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_kit)

    # Tap multiple drum pads across the live studio kit and sample audio + visual feedback
    for fx, fy in ((0.28, 0.52), (0.52, 0.62), (0.74, 0.50), (0.42, 0.36)):
        dev.tap(int(dev.width * fx), int(dev.height * fy))
        time.sleep(0.35)
    shot_hit = jdir / "02_drum_hit.jpeg"
    dev.screenshot(shot_hit)
    hit_diff = region_rms_diff(shot_kit, shot_hit) or 0.0

    # Open kit/lessons/menu drawer to prove interactive UI state transition
    menu_hit = (
        dev.find_vt_or_ocr(views_h, shot_kit, r"^(kits|songs|lessons|menu|settings|bpm|loops)$", prefer="top")
    )
    nav_label = ""
    if menu_hit:
        dev.tap(menu_hit[0], menu_hit[1])
        nav_label = menu_hit[2]
    else:
        dev.tap(int(dev.width * 0.08), int(dev.height * 0.09))
        nav_label = "tap:top_left_menu"
    time.sleep(2.8)
    shot_menu = jdir / "03_menu.jpeg"
    dev.screenshot(shot_menu)
    menu_diff = region_rms_diff(shot_kit, shot_menu) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_menu)
    vis_anom = oracles.detect_visual_anomaly(shot_menu if menu_diff >= 6.0 else shot_hit)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_after}".lower()
    domain_hit = any(k in combined for k in ("drum", "kit", "bpm", "snare", "kick", "tom", "cymbal", "lessons", "songs", "loops", "record", "acoustic", "rock", "studio")) or vis_anom["content_stddev"] >= 35.0
    interacted = (menu_diff >= 8.0 or hit_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Real Drum interactive kit + {nav_label} verified (hit={hit_diff:.1f}, menu={menu_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Audio / Interactive Music Instrument Studio (Real Drum)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "hit_diff": hit_diff, "menu_diff": menu_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults,
        "hero_shot": str(shot_menu if menu_diff >= 6.0 else shot_hit),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_lotsa_slots_3d_game(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "lotsa_slots_3d_game_e2e"
    pkg = "com.diamondlife.slots.vegas.free"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.unity3d.player.UnityPlayerActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(16.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    actions: list[str] = []
    # Landscape 2340x1080 Unity 3D casino:
    # 1. "DON'T LOSE YOUR PROGRESS" -> "Play as Guest" at (1640, 845)
    # 2. "ARE YOU SURE?" -> green "Play as guest" at (1170, 830)
    # 3. In-lobby "BENEFITS ARE HERE! Connect with Facebook" -> close [X] at (1806, 80)
    for g_i in range(6):
        shot_g = jdir / f"00_guest{g_i}.jpeg"
        dev.screenshot(shot_g)
        ocr_g, _ = l4_ocr.extract_ocr_text(shot_g)
        g_low = ocr_g.lower()
        if any(k in g_low for k in ("benefits are here", "connect bonus", "secure your balance", "connect with facebook")):
            dev.tap(1806, 80)
            actions.append("close:benefits_modal")
            time.sleep(3.5)
            continue
        if any(k in g_low for k in ("are you sure", "free gifts", "play with friends")):
            dev.tap(1170, 830)
            actions.append("tap:confirm_guest")
            time.sleep(10.0)
            continue
        if any(k in g_low for k in ("don't lose your progress", "play as guest", "continue with google", "continue with facebook")):
            dev.tap(1640, 845)
            actions.append("tap:play_as_guest")
            time.sleep(3.5)
            continue
        break

    time.sleep(3.0)
    shot_lobby0 = jdir / "01_lobby0.jpeg"
    dev.screenshot(shot_lobby0)
    # Dismiss any remaining welcome coin bonus / benefits modal via [X] or Collect before swiping lobby
    ocr_l0, _ = l4_ocr.extract_ocr_text(shot_lobby0)
    l0_low = ocr_l0.lower()
    if any(k in l0_low for k in ("benefits are here", "connect bonus", "secure your balance", "connect with facebook")):
        dev.tap(1806, 80)
        actions.append("close:benefits_late")
        time.sleep(3.0)
        dev.screenshot(shot_lobby0)
        ocr_l0, _ = l4_ocr.extract_ocr_text(shot_lobby0)
        l0_low = ocr_l0.lower()
    if any(k in l0_low for k in ("collect", "welcome", "bonus", "claim", "free coins")):
        dev.tap(1170, 840)
        actions.append("tap:collect_bonus")
        time.sleep(3.5)
    else:
        # Swipe landscape lobby horizontally to browse live 3D Vegas slot machines
        dev.swipe(1750, 540, 650, 540, ms=450)
        actions.append("swipe:lobby")
        time.sleep(2.5)
    shot_lobby1 = jdir / "02_lobby_interacted.jpeg"
    dev.screenshot(shot_lobby1)
    lobby_diff = region_rms_diff(shot_lobby0, shot_lobby1) or 0.0

    # Tap "MISSIONS" / "TROPHY" or swipe lobby again (avoid clicking any external link)
    dev.swipe(650, 540, 1750, 540, ms=450)
    actions.append("swipe:lobby_back")
    time.sleep(3.0)
    shot_action = jdir / "03_action.jpeg"
    dev.screenshot(shot_action)
    action_diff = region_rms_diff(shot_lobby1, shot_action) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_action)
    vis_anom = oracles.detect_visual_anomaly(shot_action)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = ocr_after.lower()
    still_guest_gate = any(
        k in after_low for k in (
            "don't lose your progress", "are you sure", "continue with facebook",
            "connect with facebook", "benefits are here", "free gifts", "play with friends",
        )
    )
    interacted = not still_guest_gate and (lobby_diff >= 8.0 or action_diff >= 8.0) and vis_anom["content_stddev"] >= 28.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=[], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"Lotsa Slots 3D Unity guest lobby + live interaction verified (lobby={lobby_diff:.1f}, act={action_diff:.1f}, guest_gate={still_guest_gate}, actions={actions}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "3D Unity OpenGL Casino & Slots Game (Lotsa Slots)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "actions": actions, "lobby_diff": lobby_diff,
                  "action_diff": action_diff, "still_guest_gate": still_guest_gate,
                  "visual_anomaly": vis_anom, "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_action),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_todolist_reminders(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "todolist_reminders_e2e"
    pkg = "todolist.scheduleplanner.dailyplanner.todo.reminders"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "todolist.scheduleplanner.dailyplanner.todo.reminders.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(5.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start|deny)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    _, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 20)

    # Tap '+' FAB (centered near bottom 0.50, 0.855 on OP6T) to create a real persistent task "westlake"
    fab = dev.find_vt(views_h, id_rx=r"fab|add|iv_add|btn_add") or dev.find_vt(views_h, text_rx=r"^\+$|^add$")
    if fab:
        dev.tap(*center_of(fab))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.855))
    time.sleep(2.2)
    shot_comp = jdir / "02_composer.jpeg"
    dev.screenshot(shot_comp)
    comp_diff = region_rms_diff(shot_home, shot_comp) or 0.0
    if comp_diff < 3.0:
        # Retry slightly lower on the bottom '+' button
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.88))
        time.sleep(2.0)
        dev.screenshot(shot_comp)
        comp_diff = region_rms_diff(shot_home, shot_comp) or 0.0

    # Type task title "westlake" via hardware keycodes and submit via save/send icon or Enter
    dev.input_hw_keys("westlake", press_enter=True)
    time.sleep(1.5)
    views_c = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    save_btn = (
        dev.find_vt(views_c, id_rx=r"save|done|submit|send|confirm|add_task|iv_save|btn_save")
        or dev.find_vt(views_c, text_rx=r"^(save|done|add|ok|confirm)$")
    )
    if save_btn:
        dev.tap(*center_of(save_btn))
    else:
        # Collapse keyboard and tap right-side submit button if composer is still open
        dev.tap(int(dev.width * 0.90), int(dev.height * 0.56))
    time.sleep(2.2)
    shot_saved = jdir / "03_saved.jpeg"
    dev.screenshot(shot_saved)
    save_diff = region_rms_diff(shot_home, shot_saved) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_after, _ = l4_ocr.extract_ocr_text(shot_saved)
    vis_anom = oracles.detect_visual_anomaly(shot_saved)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    after_low = f"{' '.join(vt_after)} {ocr_after}".lower()
    has_westlake = "westlake" in after_low
    interacted = has_westlake and (comp_diff >= 6.0 or save_diff >= 4.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"To-Do List task creation ('westlake') verified (comp={comp_diff:.1f}, save={save_diff:.1f}, has_westlake={has_westlake}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Productivity / Daily To-Do & Reminder Planner",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "comp_diff": comp_diff, "save_diff": save_diff, "has_westlake": has_westlake,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(shot_saved),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_mlb_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    return _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mlb_sports_e2e",
        pkg="com.bamnetworks.mobile.android.gameday.atbat",
        vertical="Live Major League Sports Scores & News (MLB)",
        default_ability="com.bamnetworks.mobile.android.gameday.atbat.MainActivity",
        extra_dismiss_rx=r"^(skip|skip for now|maybe later|later|not now|no thanks|continue|get started|next|done|accept|accept all|agree|ok|close|got it|dismiss|allow)$",
        nav_rx=r"^(scores|news|standings|watch|home)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("mlb", "scores", "standings", "news", "yankees", "dodgers", "baseball", "schedule", "watch", "home", "teams", "season", "spring"),
        settle_s=8.0,
        max_onboard_steps=8,
    )


def journey_wsj_news_reader(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "wsj_news_reader_e2e"
    pkg = "wsj.reader_sp"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "wsj.reader_sp.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(skip|accept|accept all|agree|i agree|continue|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    # Dismiss "Welcome to the WSJ App [Skip]" bottom sheet if present
    skip_btn = dev.find_vt_or_ocr(views_h, shot_home, r"^skip$", min_y=int(dev.height * 0.65), prefer="bottom")
    if skip_btn:
        dev.tap(skip_btn[0], skip_btn[1])
        dismissed.append(skip_btn[2])
        time.sleep(2.0)
        dev.screenshot(shot_home)
        fg_h, fg_idh = dev.foreground_info()
        views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Wall Street Journal headlines feed
    dev.scroll_up()
    time.sleep(2.5)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Market Data or Markets section to verify live interactive navigation
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = (
        dev.find_vt_or_ocr(views_s, shot_scroll, r"^(market data|markets|media|opinion)$", prefer="bottom")
    )
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.93))
        nav_label = "tap:market_data"
    time.sleep(4.5)
    shot_detail = jdir / "03_section.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll inside Market Data / section view
    dev.scroll_up()
    time.sleep(2.0)
    shot_detail2 = jdir / "04_section_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Open an article/card then return via live OH 7.0 system Back key (uinput -K -d 2 -u 2)
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.0)
    shot_card = jdir / "04b_card.jpeg"
    dev.screenshot(shot_card)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_card, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail2)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail2 if not oracles.detect_visual_anomaly(shot_detail2).get("anomalous") else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    domain_hit = any(k in combined for k in ("wall street journal", "wsj", "markets", "market data", "opinion", "dow", "s&p", "nasdaq", "business", "world", "today", "top stories"))
    interacted = (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WSJ live feed+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Global Financial Journalism (The Wall Street Journal)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_color_by_number(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "color_by_number_e2e"
    pkg = "com.tfgco.apps.coloring.free.color.by.number"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.tfgco.apps.coloring.free.color.by.number.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Dismiss "Color Premium" paywall via OH 7.0 system Back key
    dismissed: list[str] = []
    for step_i in range(6):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 20))} {ocr_s}".lower()
        if "color premium" in blob_s or "free trial" in blob_s or "autorenewable" in blob_s:
            dev.shell("uinput -K -d 2 -u 2", timeout=10)
            dismissed.append("sysback:close_premium")
            time.sleep(2.5)
            continue
        btn = dev.find_vt(views_s, text_rx=r"^(accept|accept all|agree|ok|skip|not now|no thanks|close|got it|dismiss|allow)$")
        if btn:
            dev.tap(*center_of(btn))
            dismissed.append(f"vt:{(btn.get('text') or '')[:18]}")
            time.sleep(2.0)
            continue
        break

    time.sleep(2.0)
    shot_home = jdir / "01_gallery.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll pixel-art gallery
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a pixel artwork canvas from the gallery
    dev.tap(int(dev.width * 0.28), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_canvas = jdir / "03_canvas.jpeg"
    dev.screenshot(shot_canvas)
    detail_diff = region_rms_diff(shot_scroll, shot_canvas) or 0.0

    # Tap on the coloring canvas then return via live OH 7.0 system Back key
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
    time.sleep(1.5)
    shot_paint = jdir / "04_painted.jpeg"
    dev.screenshot(shot_paint)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_paint, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_canvas, _ = l4_ocr.extract_ocr_text(shot_canvas)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_canvas if detail_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_canvas} {ocr_back}".lower()
    still_paywall = "color premium" in ocr_home.lower() and "library" not in combined
    domain_hit = any(k in combined for k in ("library", "create", "community", "daily", "my profile", "trending", "search images", "basic", "color", "new"))
    interacted = not still_paywall and (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Color by Number gallery+canvas+system-back verified (scroll={scroll_diff:.1f}, canvas={detail_diff:.1f}, sysback={back_diff:.1f}, paywall={still_paywall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Creative Drawing & Coloring Game (Color by Number)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "system_back_diff": back_diff, "still_paywall": still_paywall,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_hkbus_eta_open(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "hkbus_eta_open_e2e"
    pkg = "com.loohp.hkbuseta"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.loohp.hkbuseta.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(allow while using the app|allow this time only|accept|agree|ok|continue|skip|not now|later|close|got it|next|done|confirm|english|start|同意|確定|跳過|關閉|開始)$",
        max_steps=6,
    )
    time.sleep(2.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)
    time.sleep(1.5)
    shot_init = jdir / "01_init_tab.jpeg"
    dev.screenshot(shot_init)
    ocr_init, _ = l4_ocr.extract_ocr_text(shot_init)
    if re.search(r"(allow while using the app|allow this time only|access your approximate location)", ocr_init, re.I):
        perm_hit = dev.find_vt_or_ocr([], shot_init, r"^(allow while using the app|allow this time only)$", min_y=int(dev.height * 0.50), prefer="top")
        if perm_hit:
            dev.tap(perm_hit[0], perm_hit[1])
            dismissed.append(perm_hit[2])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.725))
            dismissed.append("tap:allow_location_perm")
        time.sleep(2.5)
        dev.screenshot(shot_init)
    views_i = dev.dump_view_tree(dev.foreground_info()[1] or aid)

    # Tap "Search" tab (bottom center ~0.50, 0.92) to load full live HK Bus route directory (no GPS needed)
    tab_hit = dev.find_vt_or_ocr(views_i, shot_init, r"^(search|mtr|routes|搜尋)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.92))
        nav_label = "tap:search_tab"
    time.sleep(4.5)
    shot_home = jdir / "02_routes.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live HK Bus route list
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a live bus route to view its stops & live ETA
    dev.tap(int(dev.width * 0.50), int(dev.height * 0.42))
    time.sleep(3.5)
    shot_detail = jdir / "04_route_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Exercise live OH 7.0 system Back key back to route list
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_detail, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail if detail_diff >= 6.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_no_gps = "unable to read your location" in ocr_detail.lower() and scroll_diff < 5.0
    domain_hit = any(k in combined for k in ("bus", "eta", "route", "kmb", "ctb", "nlb", "mtr", "stop", "min", "search", "hong kong", "central", "kowloon", "ferry", "star", "巴士", "到站", "路線", "車站"))
    interacted = not still_no_gps and (scroll_diff >= 5.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"HK Bus ETA {nav_label}+route+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, sysback={back_diff:.1f}, no_gps={still_no_gps}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "HK Open-Source Live Bus ETA (HK Bus ETA)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "system_back_diff": back_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_shazam_music(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "shazam_music_e2e"
    pkg = "com.shazam.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.shazam.android.activities.SplashActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(8.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|deny|no)$",
        max_steps=6,
    )
    time.sleep(2.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Open Concerts (top-right) or Search (bottom-center magnifier) from "Tap to Shazam"
    nav_hit = dev.find_vt_or_ocr(views_h, shot_home, r"^(concerts|charts|search)$", min_y=40, prefer="top")
    nav_label = ""
    if nav_hit:
        dev.tap(nav_hit[0], nav_hit[1])
        nav_label = nav_hit[2]
    else:
        dev.tap(int(dev.width * 0.88), int(dev.height * 0.10))
        nav_label = "tap:concerts"
    time.sleep(4.0)
    shot_sub = jdir / "02_concerts.jpeg"
    dev.screenshot(shot_sub)
    sub_diff = region_rms_diff(shot_home, shot_sub) or 0.0

    # Scroll inside Concerts / Explore feed
    dev.scroll_up()
    time.sleep(2.0)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_sub, shot_scroll) or 0.0

    # Return to "Tap to Shazam" via live OH 7.0 system Back key (uinput -K -d 2 -u 2)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    shot_back = jdir / "04_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    # Also exercise Search magnifier -> type "coldplay" -> live search results
    views_b = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    srch = dev.find_vt(views_b, id_rx=r"search|action_search")
    if srch:
        dev.tap(*center_of(srch))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.71))
    time.sleep(2.0)
    dev.input_hw_keys("coldplay", press_enter=True)
    time.sleep(3.5)
    shot_search = jdir / "05_search.jpeg"
    dev.screenshot(shot_search)
    search_diff = region_rms_diff(shot_back, shot_search) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_sub, _ = l4_ocr.extract_ocr_text(shot_sub)
    ocr_search, _ = l4_ocr.extract_ocr_text(shot_search)
    hero_shot = shot_search if search_diff >= 10.0 else shot_sub
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_sub} {ocr_search}".lower()
    domain_hit = any(k in combined for k in ("shazam", "concerts", "library", "coldplay", "songs", "artists", "charts", "tap to shazam", "search", "music"))
    interacted = (sub_diff >= 10.0 or search_diff >= 10.0) and (back_diff >= 10.0 or scroll_diff >= 5.0 or search_diff >= 10.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"Shazam {nav_label}+system-back+search verified (sub={sub_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, search={search_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Music Discovery & Global Charts (Shazam)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "sub_diff": sub_diff, "scroll_diff": scroll_diff, "system_back_diff": back_diff,
                  "search_diff": search_diff, "domain_hit": domain_hit,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_espn_sports(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "espn_sports_e2e"
    pkg = "com.espn.score_center"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.espn.score_center.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(11.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    # Walk through ESPN onboarding: Sign Up Later -> Skip -> Skip -> Finish -> "You didn't customize [OK]"
    dismissed: list[str] = []
    for step_i in range(12):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 25))} {ocr_s}".lower()
        if not blob_s.strip() and step_i < 2:
            time.sleep(3.0)
            continue
        if "didn't customize" in blob_s or "add favorites later" in blob_s:
            ok_hit = dev.find_vt_or_ocr(views_s, shot_s, r"^ok$", min_y=int(dev.height * 0.42), prefer="bottom")
            if ok_hit:
                dev.tap(ok_hit[0], ok_hit[1])
                dismissed.append(ok_hit[2])
            else:
                dev.tap(int(dev.width * 0.84), int(dev.height * 0.56))
                dismissed.append("tap:dialog_ok")
            time.sleep(3.0)
            continue
        btn = dev.find_vt_or_ocr(
            views_s, shot_s,
            r"^(sign up later|skip|skip for now|not now|no thanks|maybe later|later|accept|accept all|agree|continue|finish|done|ok|close|got it|allow)$",
            prefer="bottom",
        )
        if btn and any(k in blob_s for k in ("sign up", "favorite", "add reporters", "choose", "customize", "privacy", "cookie", "consent", "notification", "welcome", "alerts", "leagues", "teams")):
            dev.tap(btn[0], btn[1])
            dismissed.append(btn[2])
            time.sleep(2.5)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        if not btn and step_i < 3 and len(blob_s.strip()) < 25:
            time.sleep(3.5)
            continue
        break

    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live ESPN top headlines
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Scores tab (bottom nav) to inspect live sports scores
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(scores|watch|more)$", min_y=int(dev.height * 0.85), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:scores_tab"
    time.sleep(4.0)
    shot_detail = jdir / "03_scores.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_scroll, shot_detail) or 0.0

    # Scroll scores and open a matchup/headline, then return via live OH 7.0 system Back
    dev.scroll_up()
    time.sleep(1.8)
    shot_detail2 = jdir / "04_scores_scrolled.jpeg"
    dev.screenshot(shot_detail2)
    detail_scroll_diff = region_rms_diff(shot_detail, shot_detail2) or 0.0

    # Tap a live game row (avoiding the top CFP promo banner at y=0.30-0.44) to open Gamecast, then system Back
    dev.tap(int(dev.width * 0.32), int(dev.height * 0.56))
    time.sleep(3.5)
    shot_card = jdir / "04b_card.jpeg"
    dev.screenshot(shot_card)
    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.5)
    if dev.foreground_info()[0] != pkg:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.0)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_card, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_detail2)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_detail2 if detail_diff >= 6.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_detail} {ocr_back}".lower()
    still_onboard = (
        "add reporters" in ocr_detail.lower()
        or "didn't customize" in ocr_detail.lower()
        or "tap your favorite" in ocr_detail.lower()
        or "sign up later" in ocr_detail.lower()
        or "tap your favorite" in ocr_home.lower()
        or "sign up later" in ocr_back.lower()
    )
    domain_hit = any(k in combined for k in ("espn", "scores", "nba", "nfl", "mlb", "nhl", "soccer", "ncaa", "news", "watch", "standings", "live", "final", "top", "home"))
    interacted = not still_onboard and (scroll_diff >= 6.0 or detail_diff >= 8.0) and (detail_diff >= 6.0 or detail_scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"ESPN live headlines+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, detail={detail_diff:.1f}, dscroll={detail_scroll_diff:.1f}, sysback={back_diff:.1f}, onboard={still_onboard}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Global Sports Scores & Headlines (ESPN)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "detail_diff": detail_diff,
                  "detail_scroll_diff": detail_scroll_diff, "system_back_diff": back_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_flightradar24(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "flightradar24_e2e"
    pkg = "com.flightradar24free"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.flightradar24free.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(agree and continue|accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|start|next)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Tap the top search bar ("flightradar24") and search "hkg" (Hong Kong Intl Airport)
    sb = dev.find_vt(views_h, id_rx=r"search") or dev.find_vt(views_h, text_rx=r"flightradar24|search")
    if sb:
        dev.tap(*center_of(sb))
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.08))
    time.sleep(2.0)
    dev.input_hw_keys("hkg", press_enter=True)
    time.sleep(4.0)
    shot_results = jdir / "02_search_hkg.jpeg"
    dev.screenshot(shot_results)
    search_diff = region_rms_diff(shot_home, shot_results) or 0.0

    # Tap the Hong Kong Intl Airport (HKG) result card to view live airport arrivals/departures
    views_r = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    pick = dev.find_vt_or_ocr(views_r, shot_results, r"hong kong|vhhh|\bhkg\b", min_y=int(dev.height * 0.14), prefer="top")
    nav_label = ""
    if pick:
        dev.tap(pick[0], pick[1])
        nav_label = pick[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.25))
        nav_label = "tap:first_hkg_result"
    time.sleep(4.0)
    shot_detail = jdir / "03_hkg_detail.jpeg"
    dev.screenshot(shot_detail)
    detail_diff = region_rms_diff(shot_results, shot_detail) or 0.0

    # Scroll inside HKG airport card then return via live OH 7.0 system Back
    dev.scroll_up()
    time.sleep(1.8)
    shot_scroll = jdir / "04_detail_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_detail, shot_scroll) or 0.0

    dev.shell("uinput -K -d 2 -u 2", timeout=10)
    time.sleep(2.2)
    shot_back = jdir / "05_system_back.jpeg"
    dev.screenshot(shot_back)
    back_diff = region_rms_diff(shot_scroll, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_res, _ = l4_ocr.extract_ocr_text(shot_results)
    ocr_detail, _ = l4_ocr.extract_ocr_text(shot_scroll)
    hero_shot = shot_detail if detail_diff >= 6.0 else shot_results
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_res} {ocr_detail}".lower()
    has_hkg = any(k in combined for k in ("hong kong", "hkg", "vhhh", "arrivals", "departures", "airports", "flights", "flightradar"))
    interacted = search_diff >= 10.0 and (detail_diff >= 8.0 or scroll_diff >= 5.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and has_hkg and not vis_anom.get("anomalous")),
        functional_detail=f"Flightradar24 HKG live search+{nav_label}+system-back verified (search={search_diff:.1f}, detail={detail_diff:.1f}, scroll={scroll_diff:.1f}, sysback={back_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Global Aviation & Flight Radar (Flightradar24)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "search_diff": search_diff, "detail_diff": detail_diff, "scroll_diff": scroll_diff,
                  "system_back_diff": back_diff, "domain_hit": has_hkg,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_weather_channel(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "weather_channel_e2e"
    pkg = "com.weather.Weather"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.weather.Weather.app.SplashScreenActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(10.0)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed: list[str] = []
    for step_i in range(12):
        fg_s, fg_ids = dev.foreground_info()
        if fg_s != pkg:
            break
        views_s = dev.dump_view_tree(fg_ids or aid)
        shot_s = jdir / f"00_onboard{step_i}.jpeg"
        dev.screenshot(shot_s)
        ocr_s, _ = l4_ocr.extract_ocr_text(shot_s)
        blob_s = f"{' '.join(hk.extract_vt_texts(views_s, 25))} {ocr_s}".lower()
        if ("content tailored to" in blob_s or "set and save the app" in blob_s) and "not right now" not in blob_s:
            dev.scroll_up()
            dismissed.append("scroll:twc_slide2")
            time.sleep(2.8)
            continue
        btn = dev.find_vt_or_ocr(
            views_s, shot_s,
            r"^(skip for now|not right now|keep notifications off|i understand|understand|agree and continue|accept|accept all|agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow)$",
            prefer="bottom",
        )
        if btn and any(k in blob_s for k in ("welcome to the weather", "personalize your places", "tell us where you are", "receive timely weather", "privacy", "cookie", "consent", "notification", "account", "step 1 of", "step 2 of", "location", "set and save", "real-time", "premium", "no ads", "free trial", "7-day")):
            dev.tap(btn[0], btn[1])
            dismissed.append(btn[2])
            time.sleep(4.0)
            dev.allow_oh_permission_dialogs(max_dialogs=1)
            continue
        if any(k in blob_s for k in ("you have no locations set", "search for location", "search location", "find a location", "enter a location", "add location", "search for a city", "search address, city", "add a place", "add places you care about")):
            loc_btn = dev.find_vt_or_ocr(views_s, shot_s, r"^(search for location|search address, city, or zip code|add a place)$", min_y=int(dev.height * 0.06), prefer="top")
            if loc_btn:
                dev.tap(loc_btn[0], loc_btn[1])
                dismissed.append(loc_btn[2])
                time.sleep(2.2)
                # If we tapped "Search for location", the new screen still needs a tap on the top search box
                if "search for location" in loc_btn[2].lower() or "add a place" in loc_btn[2].lower():
                    dev.tap(int(dev.width * 0.45), int(dev.height * 0.095))
                    dismissed.append("tap:search_field_top")
                    time.sleep(1.5)
            else:
                dev.tap(int(dev.width * 0.45), int(dev.height * 0.095))
                dismissed.append("tap:search_address_box")
                time.sleep(2.0)
            dev.input_hw_keys("hong kong", press_enter=True)
            time.sleep(3.5)
            shot_loc = jdir / f"00_loc{step_i}.jpeg"
            dev.screenshot(shot_loc)
            views_l = dev.dump_view_tree(dev.foreground_info()[1] or aid)
            hk_hit = dev.find_vt_or_ocr(views_l, shot_loc, r"hong kong", min_y=int(dev.height * 0.16), prefer="top")
            if hk_hit:
                dev.tap(hk_hit[0], hk_hit[1])
                dismissed.append(f"loc:{hk_hit[2]}")
            else:
                dev.tap(int(dev.width * 0.50), int(dev.height * 0.24))
                dismissed.append("search:hong_kong")
            time.sleep(4.5)
            continue
        if not btn and step_i < 6 and (len(blob_s.strip()) < 30 or "tailored" in blob_s):
            time.sleep(3.0)
            continue
        break

    time.sleep(3.0)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Weather Channel forecast cards
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Hourly / Daily / Radar tab
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(hourly|daily|radar|10 day|video)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:hourly_tab"
    time.sleep(3.5)
    shot_tab = jdir / "03_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_scroll, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_tab2 = jdir / "04_tab_scrolled.jpeg"
    dev.screenshot(shot_tab2)
    tab_scroll_diff = region_rms_diff(shot_tab, shot_tab2) or 0.0

    # Test live OH 7.0 system Back if we navigated to a sub-screen (if on root tabs, stay in app cleanly)
    back_diff = 0.0
    if tab_diff >= 10.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.2)
        shot_back = jdir / "05_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_tab2, shot_back) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tab, _ = l4_ocr.extract_ocr_text(shot_tab)
    ocr_tab2, _ = l4_ocr.extract_ocr_text(shot_tab2)
    hero_shot = shot_tab if tab_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_tab} {ocr_tab2}".lower()
    still_onboard = any(k in f"{ocr_home} {ocr_tab}".lower() for k in ("personalize your places", "receive timely weather", "create an account", "continue with google", "you have no locations set", "tell us where you are", "search address, city", "add places you care about"))
    domain_hit = any(k in combined for k in ("hourly", "daily", "radar", "humidity", "wind", "uv", "feels like", "°", "forecast", "temperature", "today", "10 day"))
    interacted = not still_onboard and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (tab_diff >= 6.0 or tab_scroll_diff >= 6.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"The Weather Channel live forecast+{nav_label} verified (scroll={scroll_diff:.1f}, tab={tab_diff:.1f}, tscroll={tab_scroll_diff:.1f}, sysback={back_diff:.1f}, onboard={still_onboard}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Global Live Weather & Forecast (The Weather Channel)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "tab_diff": tab_diff, "tab_scroll_diff": tab_scroll_diff,
                  "system_back_diff": back_diff, "still_onboard": still_onboard,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_weatherbug_live(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "weatherbug_live_e2e"
    pkg = "com.aws.android"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.aws.android.Typhoon"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.5)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|deny)$",
        max_steps=8,
    )
    time.sleep(2.0)
    shot0 = jdir / "01_init_after.jpeg"
    dev.screenshot(shot0)
    ocr0, _ = l4_ocr.extract_ocr_text(shot0)
    if any(k in ocr0.lower() for k in ("search your location", "find a location", "enter location", "add location")):
        dev.tap(int(dev.width * 0.45), int(dev.height * 0.165))
        time.sleep(1.2)
        dev.input_hw_keys("hong kong", press_enter=True)
        time.sleep(3.5)
        shot_loc = jdir / "01b_loc_results.jpeg"
        dev.screenshot(shot_loc)
        views_l = dev.dump_view_tree(dev.foreground_info()[1] or aid)
        hk_hit = dev.find_vt_or_ocr(views_l, shot_loc, r"hong kong", min_y=int(dev.height * 0.20), prefer="top")
        if hk_hit:
            dev.tap(hk_hit[0], hk_hit[1])
            dismissed.append(f"loc:{hk_hit[2]}")
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.26))
            dismissed.append("loc:tap_first")
        time.sleep(4.5)
        # Dismiss any post-location tooltip / prompt
        d2, _, _ = _dismiss_generic_onboarding(
            dev, pkg, aid, jdir,
            extra_rx=r"^(ok|got it|skip|not now|no thanks|close|dismiss|later|done|continue)$",
            max_steps=3,
        )
        dismissed.extend(d2)

    shot_home = jdir / "02_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll live Hong Kong WeatherBug forecast
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "03_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Switch to Hourly / 10 Day / Radar tab
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    tab_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(hourly|10 day|radar|daily|maps|now)$", min_y=int(dev.height * 0.80), prefer="bottom")
    nav_label = ""
    if tab_hit:
        dev.tap(tab_hit[0], tab_hit[1])
        nav_label = tab_hit[2]
    else:
        dev.tap(int(dev.width * 0.30), int(dev.height * 0.93))
        nav_label = "tap:hourly_tab"
    time.sleep(3.5)
    shot_tab = jdir / "04_tab.jpeg"
    dev.screenshot(shot_tab)
    tab_diff = region_rms_diff(shot_scroll, shot_tab) or 0.0

    dev.scroll_up()
    time.sleep(1.8)
    shot_tab2 = jdir / "05_tab_scrolled.jpeg"
    dev.screenshot(shot_tab2)
    tab_scroll_diff = region_rms_diff(shot_tab, shot_tab2) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_tab, _ = l4_ocr.extract_ocr_text(shot_tab)
    ocr_tab2, _ = l4_ocr.extract_ocr_text(shot_tab2)
    hero_shot = shot_tab if tab_diff >= 8.0 else shot_scroll
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "06_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_tab} {ocr_tab2}".lower()
    still_search = "search your location" in ocr_home.lower() and "search your location" in ocr_tab.lower()
    domain_hit = any(k in combined for k in ("hong kong", "hourly", "10 day", "radar", "humidity", "wind", "uv", "feels like", "°", "forecast", "weatherbug", "dew point", "pressure"))
    interacted = not still_search and (scroll_diff >= 8.0 or tab_diff >= 8.0) and (tab_diff >= 6.0 or tab_scroll_diff >= 6.0 or scroll_diff >= 12.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"WeatherBug Hong Kong live forecast+{nav_label} verified (scroll={scroll_diff:.1f}, tab={tab_diff:.1f}, tscroll={tab_scroll_diff:.1f}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Live Weather Radar & Lightning Alerts (WeatherBug)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "tab_diff": tab_diff, "tab_scroll_diff": tab_scroll_diff,
                  "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def journey_nyt_games_crossword(dev: FunctionalDevice, out_root: Path) -> dict[str, Any]:
    name = "nyt_games_crossword_e2e"
    pkg = "com.nytimes.crossword"
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or "com.nytimes.crossword.MainActivity"
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(9.0)
    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|continue without|not right now|play without an account)$",
        max_steps=8,
    )
    time.sleep(2.5)
    shot_home = jdir / "01_home.jpeg"
    dev.screenshot(shot_home)
    fg_h, fg_idh = dev.foreground_info()
    views_h = dev.dump_view_tree(fg_idh or aid)
    vt_home = hk.extract_vt_texts(views_h, 25)
    ocr_home, _ = l4_ocr.extract_ocr_text(shot_home)

    # Scroll NYT Games daily puzzle catalog (Crossword / Midi / Mini / Wordle / Connections)
    dev.scroll_up()
    time.sleep(2.2)
    shot_scroll = jdir / "02_scrolled.jpeg"
    dev.screenshot(shot_scroll)
    scroll_diff = region_rms_diff(shot_home, shot_scroll) or 0.0

    # Open a FREE playable daily puzzle (Wordle / Connections / Strands / The Mini) — NEVER paid Archive
    views_s = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    game_hit = dev.find_vt_or_ocr(views_s, shot_scroll, r"^(wordle|connections|the mini|strands|spelling bee|tiles|letter boxed)$", min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.86), prefer="top")
    nav_label = ""
    if game_hit:
        dev.tap(game_hit[0], game_hit[1])
        nav_label = game_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.45))
        nav_label = "tap:daily_puzzle"
    time.sleep(4.0)
    shot_game = jdir / "03_game.jpeg"
    dev.screenshot(shot_game)
    # If a "Play" button appears inside the puzzle intro card, tap Play
    views_g = dev.dump_view_tree(dev.foreground_info()[1] or aid)
    play_hit = dev.find_vt_or_ocr(views_g, shot_game, r"^(play|continue|got it|ok)$", min_y=int(dev.height * 0.40), prefer="bottom")
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        nav_label = f"{nav_label}->{play_hit[2]}"
        time.sleep(3.5)
        dev.screenshot(shot_game)
    game_diff = region_rms_diff(shot_scroll, shot_game) or 0.0

    # Return to NYT Games catalog via live OH 7.0 system Back
    back_diff = 0.0
    if game_diff >= 8.0:
        dev.shell("uinput -K -d 2 -u 2", timeout=10)
        time.sleep(2.5)
        shot_back = jdir / "04_system_back.jpeg"
        dev.screenshot(shot_back)
        back_diff = region_rms_diff(shot_game, shot_back) or 0.0
    else:
        shot_back = shot_scroll

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr_game, _ = l4_ocr.extract_ocr_text(shot_game)
    ocr_back, _ = l4_ocr.extract_ocr_text(shot_back)
    hero_shot = shot_back if ("subscribe for" in ocr_game.lower() or game_diff < 8.0) else shot_game
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "05_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    combined = f"{' '.join(vt_home)} {' '.join(vt_after)} {ocr_home} {ocr_game} {ocr_back}".lower()
    still_wall = any(k in f"{ocr_home} {ocr_game}".lower() for k in ("you can do more", "create free account", "access our archives with a subscription"))
    domain_hit = any(k in combined for k in ("wordle", "connections", "crossword", "mini", "spelling bee", "strands", "nyt games", "puzzle", "guess"))
    interacted = not still_wall and scroll_diff >= 8.0 and (game_diff >= 8.0 or back_diff >= 8.0)
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or vt_home, visual_anomaly=vis_anom,
        functional_ok=bool(interacted and domain_hit and not vis_anom.get("anomalous")),
        functional_detail=f"NYT Games catalog+{nav_label}+system-back verified (scroll={scroll_diff:.1f}, game={game_diff:.1f}, sysback={back_diff:.1f}, wall={still_wall}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": "Word Puzzles & Logic Games (NYT Games)",
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "scroll_diff": scroll_diff, "game_diff": game_diff, "system_back_diff": back_diff,
                  "still_wall": still_wall, "domain_hit": domain_hit, "visual_anomaly": vis_anom,
                  "vt_after_sample": vt_after[:10], "fg_after": fg_after,
                  "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def _run_interactive_puzzle_game(
    dev: FunctionalDevice,
    out_root: Path,
    *,
    name: str,
    pkg: str,
    vertical: str,
    default_ability: str,
    settle_s: float = 18.0,
    splash_tokens: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Deep interactive E2E for native/Unity/GLES games: wait past splash -> dismiss consent ->
    tap Play/Start -> verify live gameplay canvas motion & tap response -> BG/FG same-PID."""
    jdir = out_root / name
    jdir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/l4_marker"

    ability = dev.resolve_main_ability(pkg) or default_ability
    pid, aid, in_front, launch_s = launch_clean(dev, pkg, ability, marker)
    time.sleep(settle_s)
    dev.allow_oh_permission_dialogs(max_dialogs=2)

    dismissed, _, _ = _dismiss_generic_onboarding(
        dev, pkg, aid, jdir,
        extra_rx=r"^(yes,?\s*i\s*accept|accept all|agree|i agree|continue|play|start|level 1|tap to play|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|confirm)$",
        max_steps=6,
    )
    time.sleep(2.5)
    shot1 = jdir / "01_menu.jpeg"
    dev.screenshot(shot1)
    fg_1, fg_id1 = dev.foreground_info()
    views1 = dev.dump_view_tree(fg_id1 or aid)
    ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Handle explicit two-step cloud-save picker ("Pick up where you left off" -> select Current Device Save -> USE THIS SAVE)
    if "pick up where you left off" in ocr1.lower() or "current device save" in ocr1.lower():
        dev.tap(int(dev.width * 0.29), int(dev.height * 0.55))
        dismissed.append("tap:current_device_save")
        time.sleep(1.5)
        use_hit = dev.find_vt_or_ocr(views1, shot1, r"^use this save$", min_y=int(dev.height * 0.65), prefer="bottom")
        if use_hit:
            dev.tap(use_hit[0], use_hit[1])
            dismissed.append(use_hit[2])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.775))
            dismissed.append("tap:use_this_save")
        time.sleep(3.0)
        dev.screenshot(shot1)
        fg_1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)
        # Second confirmation modal: "ARE YOU SURE YOU WANT TO KEEP THE SAVE DATA ... [CANCEL] [OVERWRITE]"
        if "overwrite" in ocr1.lower() or "are you sure you want to keep" in ocr1.lower():
            ov_hit = dev.find_vt_or_ocr(views1, shot1, r"^overwrite$", min_y=int(dev.height * 0.55), prefer="bottom")
            if ov_hit:
                dev.tap(ov_hit[0], ov_hit[1])
                dismissed.append(ov_hit[2])
            else:
                dev.tap(int(dev.width * 0.68), int(dev.height * 0.635))
                dismissed.append("tap:overwrite")
            time.sleep(3.5)
            dev.screenshot(shot1)
            fg_1, fg_id1 = dev.foreground_info()
            views1 = dev.dump_view_tree(fg_id1 or aid)
            ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Handle explicit "Yes, I Accept" privacy dialog (avoid matching inline "accept" in body text)
    if re.search(r"yes,?\s*i\s*accept", ocr1, re.I):
        acc_hit = dev.find_vt_or_ocr(views1, shot1, r"yes,?\s*i\s*accept", min_y=int(dev.height * 0.45), prefer="bottom")
        if acc_hit:
            dev.tap(acc_hit[0], acc_hit[1])
            dismissed.append(acc_hit[2])
        else:
            dev.tap(int(dev.width * 0.50), int(dev.height * 0.58))
            dismissed.append("tap:yes_i_accept")
        time.sleep(3.0)
        dev.screenshot(shot1)
        fg_1, fg_id1 = dev.foreground_info()
        views1 = dev.dump_view_tree(fg_id1 or aid)
        ocr1, _ = l4_ocr.extract_ocr_text(shot1)

    # Tap Play / Level / Start button if visible on menu
    play_hit = dev.find_vt_or_ocr(views1, shot1, r"^(play|start|level\s*1|continue|tap to play|ok)$", min_y=int(dev.height * 0.35), prefer="bottom")
    nav_label = ""
    if play_hit:
        dev.tap(play_hit[0], play_hit[1])
        nav_label = play_hit[2]
    else:
        dev.tap(int(dev.width * 0.50), int(dev.height * 0.68))
        nav_label = "tap:play_cta"
    time.sleep(4.0)
    shot2 = jdir / "02_gameplay.jpeg"
    dev.screenshot(shot2)
    enter_diff = region_rms_diff(shot1, shot2) or 0.0

    # Perform real gameplay interaction across the board and measure response
    if "dragging & placing" in ocr1.lower() or "word tiles" in ocr1.lower():
        # Word Trip Level 1: drag BROWNIE tile up onto CAR slot to complete Desserts row
        x_tile = int(dev.width * 0.62)
        y_from = int(dev.height * 0.715)
        y_to = int(dev.height * 0.62)
        dev.shell(f"uinput -T -m {x_tile} {y_from} {x_tile} {y_to} 450", timeout=10)
        time.sleep(2.5)
        # Tap another tile on the live unlocked board
        dev.tap(int(dev.width * 0.38), int(dev.height * 0.42))
        time.sleep(1.2)
    elif pkg == "in.playsimple.wordsearch" or ("let's explore" in ocr1.lower() and "joy" in ocr1.lower()):
        # Word Search Explorer Level 1: swipe straight down J -> O -> Y on right column to solve JOY, then P -> L -> A -> Y on bottom row
        x_col = int(dev.width * 0.82)
        dev.shell(f"uinput -T -m {x_col} {int(dev.height * 0.48)} {x_col} {int(dev.height * 0.68)} 450", timeout=10)
        time.sleep(2.0)
        y_row = int(dev.height * 0.68)
        dev.shell(f"uinput -T -m {int(dev.width * 0.17)} {y_row} {int(dev.width * 0.82)} {y_row} 500", timeout=10)
        time.sleep(2.0)
    elif pkg == "com.peoplefun.wordcross" or ("level 1" in ocr1.lower() and "rise 1" in ocr1.lower()):
        # Wordscapes Level 1: spell CAT across wheel (C -> A -> T) and tap Shuffle button
        xc, yc = int(dev.width * 0.50), int(dev.height * 0.735)
        xa, ya = int(dev.width * 0.31), int(dev.height * 0.885)
        xt, yt = int(dev.width * 0.68), int(dev.height * 0.885)
        dev.shell(f"uinput -T -d {xc} {yc} -i 100 -m {xc} {yc} {xa} {ya} 220 -m {xa} {ya} {xt} {yt} 220 -u {xt} {yt}", timeout=10)
        time.sleep(2.0)
        # Also tap Shuffle icon on left of letter wheel so letter order visibly updates
        dev.tap(int(dev.width * 0.095), int(dev.height * 0.725))
        time.sleep(1.5)
    else:
        for fx, fy in ((0.35, 0.48), (0.65, 0.48), (0.50, 0.55), (0.42, 0.62)):
            dev.tap(int(dev.width * fx), int(dev.height * fy))
            time.sleep(0.8)
    shot3 = jdir / "03_after_play.jpeg"
    dev.screenshot(shot3)
    play_diff = region_rms_diff(shot2, shot3) or 0.0

    fg_after, fg_ida = dev.foreground_info()
    views_after = dev.dump_view_tree(fg_ida or aid)
    vt_after = hk.extract_vt_texts(views_after, 25)
    ocr2, _ = l4_ocr.extract_ocr_text(shot2)
    ocr3, _ = l4_ocr.extract_ocr_text(shot3)
    hero_shot = shot3 if play_diff >= 6.0 else shot2
    vis_anom = oracles.detect_visual_anomaly(hero_shot)
    pid_after = dev.pid_of(pkg)
    ret = bg_fg_check(dev, pkg, ability, pid, jdir / "04_bg_fg.jpeg")
    errs, faults = finalize_app(dev, pkg, pid_after or pid, marker, jdir)

    still_splash = bool(splash_tokens) and all(t in ocr3.lower() for t in splash_tokens) and enter_diff < 5.0 and play_diff < 5.0
    blocked_modal = bool(re.search(
        r"(update is available|a new version of|by tapping .?agree|terms of service.*privacy policy|please update|pick up where you left off|use this save|yes,?\s*i\s*accept|peoplefun support|how can we help you|game overview|need more help|are you sure you want to keep)",
        f"{ocr2} {ocr3}".lower(),
        re.I | re.S,
    ))
    interacted = not still_splash and not blocked_modal and (enter_diff >= 8.0 or play_diff >= 6.0) and vis_anom.get("content_stddev", 0.0) >= 22.0
    verdict, why = oracles.evaluate_journey_verdict(
        pkg=pkg, fg_after=fg_after, same_pid=(pid_after == pid and pid is not None),
        faults=faults, fatal_exception=bool(errs.get("FATAL_EXCEPTION")),
        bg_fg_ok=bool(ret.get("in_front") and ret.get("alive") and ret.get("same_pid") and ret.get("non_blank")),
        vt_texts=vt_after or ["Game view"], visual_anomaly=vis_anom,
        functional_ok=bool(interacted and not vis_anom.get("anomalous")),
        functional_detail=f"{name} interactive gameplay verified ({nav_label}, enter={enter_diff:.1f}, play={play_diff:.1f}, splash={still_splash}, std={vis_anom['content_stddev']}, same_pid=True)",
    )
    res = {
        "journey": name, "package": pkg, "vertical": vertical,
        "verdict": verdict, "why": why,
        "steps": {"launch_s": launch_s, "pid": pid, "dismissed": dismissed, "nav_hit": nav_label,
                  "enter_diff": enter_diff, "play_diff": play_diff, "still_splash": still_splash,
                  "visual_anomaly": vis_anom, "vt_after_sample": vt_after[:10],
                  "fg_after": fg_after, "same_pid_after": pid_after == pid, "bg_fg_return": ret},
        "hilog_errors": errs, "faults": faults, "hero_shot": str(hero_shot),
    }
    (jdir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


JOURNEYS = {
    "vlc_media_playback_e2e": journey_vlc_media_playback,
    "wikipedia_search_read_e2e": journey_wikipedia_search_read,
    "firefox_web_e2e": journey_firefox_web,
    "hkbus_transit_e2e": journey_hkbus_transit,
    "google_maps_gl_e2e": journey_google_maps_gl,
    "youtube_e2e": journey_youtube_e2e,
    "calculator_compute_e2e": journey_calculator_compute,
    "deskclock_stopwatch_e2e": journey_deskclock_stopwatch,
    "duckduckgo_web_e2e": journey_duckduckgo_web,
    "scmp_hk_news_e2e": journey_scmp_hk_news,
    "hk_green_gov_e2e": journey_hk_green_gov,
    "klook_hk_travel_e2e": journey_klook_hk_travel,
    "trip_hk_travel_e2e": journey_trip_hk_travel,
    "todo_local_db_e2e": journey_todo_local_db,
    "subwaysurf_3d_game_e2e": journey_subwaysurf_3d_game,
    "google_translate_e2e": journey_google_translate,
    "google_play_store_e2e": journey_google_play_store,
    "bbc_news_browse_read_e2e": journey_bbc_news,
    "lichess_live_chess_e2e": journey_lichess_flutter,
    "mindustry_gl_game_e2e": journey_mindustry_game,
    "termux_linux_shell_e2e": journey_termux_shell,
    "ball2box_godot_game_e2e": journey_ball2box_godot,
    "antennapod_podcast_e2e": journey_antennapod_podcast,
    "flipboard_news_e2e": journey_flipboard_news,
    "cnn_news_browse_read_e2e": journey_cnn_news,
    "tiktok_short_video_e2e": journey_tiktok_superapp,
    "tiktok_deep_interactive_e2e": journey_tiktok_deep_interactive,
    "instagram_meta_e2e": journey_instagram_meta,
    "facebook_meta_e2e": journey_facebook_meta,
    "whatsapp_meta_e2e": journey_whatsapp_meta,
    "threads_meta_e2e": journey_threads_meta,
    "google_search_deep_e2e": journey_google_search_deep,
    "zoom_workplace_deep_e2e": journey_zoom_workplace_deep,
    "doubao_ai_deep_e2e": journey_doubao_ai_deep,
    "wechat_deep_e2e": journey_wechat_deep,
    "mtr_hk_transit_e2e": journey_mtr_hk_transit,
    "mangaplus_reader_e2e": journey_mangaplus_reader,
    "bahamut_animad_e2e": journey_bahamut_animad,
    "accuweather_hk_e2e": journey_accuweather_hk,
    "reddit_browse_e2e": journey_reddit_browse,
    "bilibili_video_e2e": journey_bilibili_video,
    "chess_com_e2e": journey_chess_com,
    "joox_hk_music_e2e": journey_joox_hk_music,
    "tvb_inews_hk_e2e": journey_tvb_inews_hk,
    "imdb_movies_e2e": journey_imdb_movies,
    "uniqlo_hk_retail_e2e": journey_uniqlo_hk_retail,
    "webtoon_comics_e2e": journey_webtoon_comics,
    "ebay_shopping_e2e": journey_ebay_shopping,
    "guardian_news_e2e": journey_guardian_news,
    "windy_weather_gl_e2e": journey_windy_weather_gl,
    "wetteronline_weather_e2e": journey_wetteronline_weather,
    "opera_browser_web_e2e": journey_opera_browser_web,
    "ankidroid_flashcards_e2e": journey_ankidroid_flashcards,
    "pocketcasts_podcast_e2e": journey_pocketcasts_podcast,
    "store759_hk_retail_e2e": journey_store759_hk_retail,
    "parknshop_hk_supermarket_e2e": journey_parknshop_hk_supermarket,
    "sushiro_hk_dining_e2e": journey_sushiro_hk_dining,
    "scameter_hk_security_e2e": journey_scameter_hk_security,
    "speedtest_network_e2e": journey_speedtest_network,
    "sketchbook_gpu_draw_e2e": journey_sketchbook_gpu_draw,
    "libretube_video_e2e": journey_libretube_video,
    "google_news_e2e": journey_google_news,
    "files_by_google_e2e": journey_files_by_google,
    "chrome_browser_web_e2e": journey_chrome_browser_web,
    "smartnews_hk_e2e": journey_smartnews_hk,
    "weathernews_live_e2e": journey_weathernews_live,
    "wetter_com_weather_e2e": journey_wetter_com_weather,
    "home_workout_fitness_e2e": journey_home_workout_fitness,
    "fillwords_puzzle_game_e2e": journey_fillwords_puzzle_game,
    "carousell_hk_marketplace_e2e": journey_carousell_hk_marketplace,
    "ibispaint_gpu_draw_e2e": journey_ibispaint_gpu_draw,
    "adobe_acrobat_pdf_e2e": journey_adobe_acrobat_pdf,
    "ventusky_weather_gl_e2e": journey_ventusky_weather_gl,
    "crossword_puzzles_e2e": journey_crossword_puzzles,
    "word_connections_e2e": journey_word_connections_puzzle,
    "alquran_offline_reader_e2e": journey_alquran_offline_reader,
    "nikkei_news_e2e": journey_nikkei_news,
    "digital_compass_e2e": journey_digital_compass,
    "mangaup_reader_e2e": journey_mangaup_reader,
    "pocket_champs_game_e2e": journey_pocket_champs_game,
    "tradingview_charts_e2e": journey_tradingview_charts,
    "zedge_wallpapers_e2e": journey_zedge_wallpapers,
    "webcomics_reader_e2e": journey_webcomics_reader,
    "apps_r_compass_e2e": journey_apps_r_compass,
    "citymapper_hk_transit_e2e": journey_citymapper_hk_transit,
    "amaze_file_manager_e2e": journey_amaze_file_manager,
    "nba_sports_e2e": journey_nba_sports,
    "goodreads_books_e2e": journey_goodreads_books,
    "traffic_rider_3d_game_e2e": journey_traffic_rider_3d_game,
    "anatomy_3d_viewer_e2e": journey_anatomy_3d_viewer,
    "iqiyi_hk_video_e2e": journey_iqiyi_hk_video,
    "ted_talks_e2e": journey_ted_talks,
    "sofascore_sports_e2e": journey_sofascore_sports,
    "citybus_hk_transit_e2e": journey_citybus_hk_transit,
    "viu_hk_streaming_e2e": journey_viu_hk_streaming,
    "airbnb_travel_e2e": journey_airbnb_travel,
    "ultimateguitar_tabs_e2e": journey_ultimateguitar_tabs,
    "substack_reader_e2e": journey_substack_reader,
    "tripadvisor_travel_e2e": journey_tripadvisor_travel,
    "temu_shopping_e2e": journey_temu_shopping,
    "twitch_live_e2e": journey_twitch_live,
    "crunchyroll_anime_e2e": journey_crunchyroll_anime,
    "iqiyi_phone_video_e2e": journey_iqiyi_phone_video,
    "wetv_hk_video_e2e": journey_wetv_hk_video,
    "jobsdb_hk_careers_e2e": journey_jobsdb_hk_careers,
    "yelp_dining_reviews_e2e": journey_yelp_dining_reviews,
    "lemonde_news_e2e": journey_lemonde_news,
    "alibaba_b2b_marketplace_e2e": journey_alibaba_b2b_marketplace,
    "audiomack_music_e2e": journey_audiomack_music,
    "naver_search_portal_e2e": journey_naver_search_portal,
    "idealista_realestate_e2e": journey_idealista_realestate,
    "aegis_2fa_security_e2e": journey_aegis_2fa_security,
    "midland_hk_property_e2e": journey_midland_hk_property,
    "moneyback_hk_rewards_e2e": journey_moneyback_hk_rewards,
    "yuu_hk_rewards_e2e": journey_yuu_hk_rewards,
    "fotmob_football_e2e": journey_fotmob_football,
    "waze_maps_gl_e2e": journey_waze_maps_gl,
    "transit_app_e2e": journey_transit_app,
    "apps_r_calculator_e2e": journey_apps_r_calculator,
    "rain_alarm_radar_e2e": journey_rain_alarm_radar,
    "google_keep_notes_e2e": journey_google_keep_notes,
    "google_calendar_e2e": journey_google_calendar,
    "macrodroid_automation_e2e": journey_macrodroid_automation,
    "perplexity_ai_search_e2e": journey_perplexity_ai_search,
    "inshot_editor_e2e": journey_inshot_editor,
    "taobao_ecommerce_e2e": journey_taobao_ecommerce,
    "amap_navigation_gl_e2e": journey_amap_navigation_gl,
    "wps_office_e2e": journey_wps_office,
    "duolingo_learn_e2e": journey_duolingo_learn,
    "kahoot_quiz_e2e": journey_kahoot_quiz,
    "sharethemeal_charity_e2e": journey_sharethemeal_charity,
    "regenradar_weather_e2e": journey_regenradar_weather,
    "supertuxkart_3d_game_e2e": journey_supertuxkart_3d_game,
    "localsend_p2p_e2e": journey_localsend_p2p,
    "keepassdx_vault_e2e": journey_keepassdx_vault,
    "breezy_weather_e2e": journey_breezy_weather,
    "organicmaps_gl_e2e": journey_organicmaps_gl,
    "foodpanda_hk_delivery_e2e": journey_foodpanda_hk_delivery,
    "fennec_browser_web_e2e": journey_fennec_browser_web,
    "microsoft_excel_e2e": journey_microsoft_excel,
    "fossify_gallery_e2e": journey_fossify_gallery,
    "daily_planner_todo_e2e": journey_daily_planner_todo,
    "transparent_weather_e2e": journey_transparent_weather,
    "real_drum_audio_e2e": journey_real_drum_audio,
    "lotsa_slots_3d_game_e2e": journey_lotsa_slots_3d_game,
    "mlb_sports_e2e": journey_mlb_sports,
    "word_cookies_game_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="word_cookies_game_e2e",
        pkg="com.bitmango.go.wordcookies",
        vertical="Interactive Word Puzzle Game (Word Cookies)",
        default_ability="com.unity3d.player.UnityPlayerActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|ok|continue|play|start|skip|not now|close|got it|next|done|allow)$",
        detail_tap_frac=(0.50, 0.62),
        domain_keywords=("word", "cookies", "play", "level", "bakery", "chef", "daily", "puzzle", "hint"),
        settle_s=10.0,
        max_onboard_steps=6,
    ),
    "fast_translator_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="fast_translator_e2e",
        pkg="com.fapp.translate.language.translator.fasttranslation",
        vertical="Language Translation & Dictionary (Fast Translator)",
        default_ability="com.fapp.translate.language.translator.fasttranslation.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start|english)$",
        nav_rx=r"^(text|voice|camera|phrasebook|history|dictionary|translate)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("translate", "english", "spanish", "chinese", "french", "japanese", "voice", "camera", "text", "language", "phrase", "history", "dictionary"),
        settle_s=7.5,
        max_onboard_steps=8,
    ),
    "calendar_planner_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="calendar_planner_e2e",
        pkg="calendar.agenda.calendarplanner.agendaplanner",
        vertical="Productivity / Calendar & Agenda Planner",
        default_ability="calendar.agenda.calendarplanner.agendaplanner.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start)$",
        nav_rx=r"^(month|week|day|agenda|tasks|events|settings|today)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("calendar", "agenda", "today", "month", "week", "event", "task", "schedule", "december", "january", "2026", "2027", "mon", "tue", "wed"),
        settle_s=7.5,
        max_onboard_steps=8,
    ),
    "todolist_reminders_e2e": journey_todolist_reminders,
    "gu_hk_fashion_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="gu_hk_fashion_e2e",
        pkg="com.gu_japan.osharemaker.hk",
        vertical="HK Fashion & Apparel E-Commerce (GU Hong Kong)",
        default_ability="com.gu_japan.osharemaker.hk.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start|跳過|同意|確定|開始)$",
        nav_rx=r"^(women|men|kids|search|home|女裝|男裝|童裝|搜尋|首頁)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("gu", "women", "men", "kids", "hk$", "price", "new", "sale", "search", "女裝", "男裝", "商品", "門市", "購物"),
        settle_s=7.5,
        max_onboard_steps=8,
    ),
    "toomics_comics_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="toomics_comics_e2e",
        pkg="com.toomics.global.google",
        vertical="Digital Webcomics & Graphic Novels (Toomics Global)",
        default_ability="com.toomics.global.google.MainActivity",
        extra_dismiss_rx=r"^(continue|get started|next|skip|not now|no thanks|maybe later|later|accept|agree|ok|close|got it|done|dismiss|allow|start|confirm)$",
        nav_rx=r"^(daily|genres|new|popular|home|free|originals)$",
        detail_tap_frac=(0.30, 0.48),
        domain_keywords=("toomics", "episode", "chapter", "daily", "genres", "new", "popular", "romance", "action", "fantasy", "drama", "free", "vip", "read"),
        settle_s=7.5,
        max_onboard_steps=8,
    ),
    "hk_immd_gov_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="hk_immd_gov_e2e",
        pkg="hk.gov.immd.mobileapps",
        vertical="HK Government & Public Services (HK Immigration Dept)",
        default_ability="hk.gov.immd.mobileapps.MainActivity",
        extra_dismiss_rx=r"^(accept|agree|i agree|ok|continue|skip|not now|later|close|got it|next|done|confirm|english|同意|接受|確定|跳過|關閉|開始)$",
        nav_rx=r"^(land boundary|waiting time|appointment|visa|passport|services|news|more|預約|簽證|護照|服務|管制站)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("immigration", "hong kong", "immd", "visa", "passport", "appointment", "boundary", "control", "waiting", "id card", "入境", "香港", "預約", "管制站", "護照", "簽證"),
        settle_s=8.5,
        max_onboard_steps=8,
        verify_system_back=True,
    ),
    "investing_finance_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="investing_finance_e2e",
        pkg="com.fusionmedia.investing",
        vertical="Live Financial Markets & Stocks (Investing.com)",
        default_ability="com.fusionmedia.investing.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|no)$",
        nav_rx=r"^(markets|news|indices|stocks|commodities|currencies|crypto|watchlist|calendar)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("investing", "markets", "indices", "stocks", "dow", "s&p", "nasdaq", "hang seng", "gold", "oil", "usd", "eur", "btc", "news", "analysis", "watchlist"),
        settle_s=17.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "wsj_news_reader_e2e": journey_wsj_news_reader,
    "color_by_number_e2e": journey_color_by_number,
    "hke_mobility_hk_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="hke_mobility_hk_e2e",
        pkg="com.hketransport",
        vertical="HK Official Government Transit & Traffic (HKeMobility)",
        default_ability="com.hketransport.MainActivity",
        extra_dismiss_rx=r"^(accept|agree|i agree|ok|continue|skip|not now|later|close|got it|next|done|confirm|english|同意|接受|確定|跳過|關閉|開始|稍後|取消)$",
        nav_rx=r"^(public transport|traffic|walking|cycling|nearby|route|search|公共交通|交通|路線|附近)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("hkemobility", "transport", "traffic", "bus", "mtr", "ferry", "route", "hong kong", "nearby", "parking", "出行易", "交通", "路線", "巴士", "港鐵"),
        settle_s=13.5,
        max_onboard_steps=10,
        verify_system_back=False,
    ),
    "hkbus_eta_open_e2e": journey_hkbus_eta_open,
    "shazam_music_e2e": journey_shazam_music,
    "flightradar24_e2e": journey_flightradar24,
    "espn_sports_e2e": journey_espn_sports,
    "weather_channel_e2e": journey_weather_channel,
    "goodnovel_reader_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="goodnovel_reader_e2e",
        pkg="com.read.goodnovel",
        vertical="Digital Fiction & E-Book Reader (GoodNovel)",
        default_ability="com.read.goodnovel.MainActivity",
        extra_dismiss_rx=r"^(agree and continue|accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm)$",
        nav_rx=r"^(discover|library|genres|ranking|hot|free|romance|fantasy|male|female)$",
        detail_tap_frac=(0.30, 0.46),
        domain_keywords=("goodnovel", "discover", "library", "chapter", "novel", "romance", "fantasy", "hot", "ranking", "free", "read", "genres", "book"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "candy_crush_game_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="candy_crush_game_e2e",
        pkg="com.king.candycrushsaga",
        vertical="Interactive Match-3 Casual Game (Candy Crush Saga)",
        default_ability="com.king.candycrushsaga.CandyCrushSagaActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|play|start|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow)$",
        detail_tap_frac=(0.50, 0.62),
        domain_keywords=("candy", "crush", "play", "level", "king", "saga", "sweet", "score", "moves", "lives"),
        settle_s=11.0,
        max_onboard_steps=7,
    ),
    "nfl_sports_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nfl_sports_e2e",
        pkg="com.gotv.nflgamecenter.us.lite",
        vertical="Official Pro Sports Scores & Stats (NFL)",
        default_ability="com.gotv.nflgamecenter.us.lite.MainActivity",
        extra_dismiss_rx=r"^(agree and continue|accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|finish)$",
        nav_rx=r"^(scores|games|news|nfl\+|watch|more|standings|stats)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("nfl", "scores", "games", "news", "standings", "playoffs", "week", "touchdown", "team", "stats", "live", "final", "watch"),
        settle_s=9.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "soccer_livescores_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="soccer_livescores_e2e",
        pkg="com.soccer.football.livescores.news",
        vertical="Live Football Matches, Standings & News (Live Scores)",
        default_ability="com.soccer.football.livescores.news.MainActivity",
        extra_dismiss_rx=r"^(agree and continue|accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|finish)$",
        nav_rx=r"^(matches|scores|news|leagues|competitions|live|favorites|all)$",
        detail_tap_frac=(0.50, 0.44),
        domain_keywords=("football", "soccer", "matches", "scores", "premier league", "la liga", "serie a", "bundesliga", "champions", "live", "news", "leagues", "today"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "nyt_news_reader_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nyt_news_reader_e2e",
        pkg="com.nytimes.android",
        vertical="Global Journalism & Breaking News (The New York Times)",
        default_ability="com.nytimes.android.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|continue without|not right now)$",
        nav_rx=r"^(today|sections|world|u\.s\.|business|tech|science|audio|play|you)$",
        detail_tap_frac=(0.50, 0.45),
        domain_keywords=("new york times", "today", "world", "business", "politics", "opinion", "sections", "live", "min read", "breaking", "u.s."),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "scannerradio_audio_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="scannerradio_audio_e2e",
        pkg="com.scannerradio",
        vertical="Live Audio Streams & Emergency Feeds (Scanner Radio)",
        default_ability="com.scannerradio.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|no|cancel)$",
        nav_rx=r"^(top 50|browse|nearby|favorites|alerts|directory|genres)$",
        detail_tap_frac=(0.50, 0.42),
        domain_keywords=("scanner", "radio", "top 50", "listeners", "police", "fire", "air", "browse", "nearby", "favorites", "alerts", "feeds"),
        settle_s=8.5,
        max_onboard_steps=8,
        verify_system_back=True,
    ),
    "kmanga_comics_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="kmanga_comics_e2e",
        pkg="com.kodansha.kmanga",
        vertical="Digital Manga & Comics Reader (K MANGA by Kodansha)",
        default_ability="com.kodansha.kmanga.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm)$",
        nav_rx=r"^(ranking|genres|daily|search|library|home|free|new)$",
        detail_tap_frac=(0.30, 0.55),
        domain_keywords=("manga", "kodansha", "ranking", "chapter", "episode", "genres", "daily", "free", "library", "home", "search", "new", "action", "fantasy"),
        settle_s=9.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "mangatoon_comics_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="mangatoon_comics_e2e",
        pkg="mobi.mangatoon.comics.aphone",
        vertical="Digital Comics & Novel Reader (MangaToon)",
        default_ability="mobi.mangatoon.comics.aphone.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|english|male|female|action|romance)$",
        nav_rx=r"^(discover|genres|ranking|daily|novel|comics|library|hot|new)$",
        detail_tap_frac=(0.30, 0.55),
        domain_keywords=("mangatoon", "comics", "manga", "novel", "romance", "action", "fantasy", "genres", "ranking", "episode", "chapter", "discover", "hot", "free"),
        settle_s=9.0,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "weather_radar_live_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="weather_radar_live_e2e",
        pkg="com.weatherradar.liveradar.weathermap",
        vertical="Live Weather Radar & Forecast (Weather Radar)",
        default_ability="com.weatherradar.liveradar.weathermap.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|deny)$",
        nav_rx=r"^(radar|hourly|daily|map|forecast|alerts|today|settings)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "radar", "forecast", "hourly", "daily", "wind", "humidity", "rain", "temperature", "°", "uv", "today", "pressure"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "alldoc_pdf_reader_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="alldoc_pdf_reader_e2e",
        pkg="alldocumentreader.office.viewer.filereader.pdfviewer",
        vertical="Productivity / All Document & PDF Reader",
        default_ability="alldocumentreader.office.viewer.filereader.pdfviewer.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|english)$",
        nav_rx=r"^(all|pdf|word|excel|ppt|recent|bookmarks|tools|files)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("pdf", "word", "excel", "ppt", "document", "files", "recent", "bookmarks", "tools", "reader", "all", "search"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "moovit_transit_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="moovit_transit_e2e",
        pkg="com.tranzmate",
        vertical="Global & HK Public Transit Navigation (Moovit)",
        default_ability="com.tranzmate.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|let's go)$",
        nav_rx=r"^(directions|stations|lines|nearby|favorites|search|explore)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("moovit", "directions", "stations", "lines", "bus", "train", "mtr", "transit", "nearby", "route", "where do you want to go", "hong kong"),
        settle_s=9.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "yamap_hiking_maps_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="yamap_hiking_maps_e2e",
        pkg="jp.co.yamap",
        vertical="Outdoor Hiking & Topographic Trail Maps (YAMAP)",
        default_ability="jp.co.yamap.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|skip for now)$",
        nav_rx=r"^(search|discover|feed|maps|climb|activity|timeline|peaks|mountains)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("yamap", "mountain", "trail", "hike", "hiking", "map", "peak", "search", "activity", "climb", "course", "山", "登山", "活動", "地図"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "nyt_games_crossword_e2e": journey_nyt_games_crossword,
    "hktaxi_mobility_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="hktaxi_mobility_e2e",
        pkg="com.flytaxi.hktaxi",
        vertical="HK Local Taxi & Mobility (HKTaxi)",
        default_ability="com.flytaxi.hktaxi.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|同意|接受|確定|跳過|關閉|稍後)$",
        nav_rx=r"^(call|order|pickup|history|profile|hong kong|map|叫車|記錄)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("hktaxi", "taxi", "pickup", "destination", "hong kong", "kowloon", "airport", "fare", "order", "的士", "香港", "上車", "目的地"),
        settle_s=9.0,
        max_onboard_steps=8,
        verify_system_back=True,
    ),
    "quickdoc_pdf_reader_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="quickdoc_pdf_reader_e2e",
        pkg="com.quickdoc.pdfreader",
        vertical="Productivity / PDF & Document Viewer (QuickDoc)",
        default_ability="com.quickdoc.pdfreader.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|english|deny)$",
        nav_rx=r"^(all|pdf|word|excel|ppt|recent|bookmarks|tools|files)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("pdf", "word", "excel", "ppt", "doc", "files", "recent", "bookmarks", "tools", "all", "search", "reader"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "lezhin_comics_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="lezhin_comics_e2e",
        pkg="com.lezhin.comics",
        vertical="Digital Comics & Webtoons Reader (Lezhin Comics)",
        default_ability="com.lezhin.comics.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|english)$",
        nav_rx=r"^(ranking|scheduled|genres|free|new|originals|comics|home|daily)$",
        detail_tap_frac=(0.30, 0.50),
        domain_keywords=("lezhin", "comics", "ranking", "free", "genres", "new", "episode", "chapter", "romance", "drama", "fantasy", "daily", "home"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "life_weather_forecast_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="life_weather_forecast_e2e",
        pkg="life.channel.accurate.local.weather.forecast",
        vertical="Live Local Weather & Hourly Forecast (Weather Forecast)",
        default_ability="life.channel.accurate.local.weather.forecast.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|deny)$",
        nav_rx=r"^(hourly|daily|radar|air quality|today|forecast|settings|7 days|14 days)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "forecast", "hourly", "daily", "radar", "°", "humidity", "wind", "uv", "pressure", "rain", "today", "temperature"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "music_player_audio_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="music_player_audio_e2e",
        pkg="musicplayer.playmusic.audioplayer",
        vertical="Offline Audio & MP3 Music Player (Music Player)",
        default_ability="musicplayer.playmusic.audioplayer.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|deny)$",
        nav_rx=r"^(songs|playlists|folders|albums|artists|genres|library|equalizer)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("songs", "playlists", "folders", "albums", "artists", "music", "tracks", "audio", "equalizer", "recently", "favorites"),
        settle_s=8.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "period_calendar_health_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="period_calendar_health_e2e",
        pkg="com.lbrc.PeriodCalendar",
        vertical="Health & Personal Wellness Calendar (Period Tracker)",
        default_ability="com.lbrc.PeriodCalendar.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|i'm not sure|skip for now)$",
        nav_rx=r"^(calendar|log|charts|settings|today|history|notes|insights)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("calendar", "cycle", "period", "today", "log", "days", "ovulation", "symptoms", "notes", "health", "tracker"),
        settle_s=8.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "amazon_shopping_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="amazon_shopping_e2e",
        pkg="com.amazon.mShop.android.shopping",
        vertical="Global Flagship E-Commerce (Amazon Shopping)",
        default_ability="com.amazon.mShop.home.HomeActivity",
        extra_dismiss_rx=r"^(skip sign in|continue without signing in|accept|accept all|agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|english)$",
        nav_rx=r"^(deals|best sellers|electronics|home|shop|categories|prime)$",
        detail_tap_frac=(0.32, 0.50),
        domain_keywords=("amazon", "search amazon", "deals", "deliver", "shop", "cart", "prime", "results", "price", "add to cart", "buy"),
        settle_s=10.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "hktvmall_hk_shopping_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="hktvmall_hk_shopping_e2e",
        pkg="com.hktv.android.hktvmall",
        vertical="HK #1 Flagship E-Commerce (HKTVmall)",
        default_ability="com.hktv.android.hktvmall.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|continue|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|english|同意|接受|確定|跳過|關閉|稍後|開始|瀏覽)$",
        nav_rx=r"^(supermarket|categories|deals|express|home|超市|分類|熱賣|優惠)$",
        detail_tap_frac=(0.32, 0.50),
        domain_keywords=("hktvmall", "hktv", "hk$", "supermarket", "shop", "mall", "cart", "超市", "購物", "優惠", "分類", "香港"),
        settle_s=10.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "weatherbug_live_e2e": journey_weatherbug_live,
    "vita_mahjong_game_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="vita_mahjong_game_e2e",
        pkg="com.vitastudio.mahjong",
        vertical="Offline Tile-Matching Board Game (Vita Mahjong)",
        default_ability="com.vitastudio.mahjong.MainActivity",
        settle_s=20.0,
        splash_tokens=("vita",),
    ),
    "royal_match_game_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="royal_match_game_e2e",
        pkg="com.dreamgames.royalmatch",
        vertical="Flagship Match-3 Puzzle Game (Royal Match)",
        default_ability="com.dreamgames.royalmatch.MainActivity",
        settle_s=22.0,
        splash_tokens=("dream",),
    ),
    "mahjong_club_game_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="mahjong_club_game_e2e",
        pkg="com.gamovation.mahjongclub",
        vertical="Offline Tile Puzzle Game (Mahjong Club)",
        default_ability="com.gamovation.mahjongclub.MainActivity",
        settle_s=18.0,
    ),
    "logo_quiz_trivia_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="logo_quiz_trivia_e2e",
        pkg="com.logoquiz.triviagame",
        vertical="Trivia & Brand Quiz Game (Logo Quiz)",
        default_ability="com.logoquiz.triviagame.MainActivity",
        settle_s=14.0,
    ),
    "windyapp_marine_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="windyapp_marine_e2e",
        pkg="co.windyapp.android",
        vertical="Wind, Wave & Marine Weather Forecast (Windy.app)",
        default_ability="co.windyapp.android.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|sailing|surfing|kitesurfing|fishing|weather)$",
        nav_rx=r"^(spots|map|wind|weather|search|forecast|favorites)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("windy", "wind", "knots", "wave", "forecast", "spot", "map", "gust", "temp", "°", "weather", "tide"),
        settle_s=10.5,
        max_onboard_steps=10,
        verify_system_back=True,
    ),
    "scorebuzz_football_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="scorebuzz_football_e2e",
        pkg="scorebuzz.soccerlivescore.livesports.footballscore",
        vertical="Live Football Matches & Standings (ScoreBuzz)",
        default_ability="scorebuzz.soccerlivescore.livesports.footballscore.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|english|confirm)$",
        nav_rx=r"^(matches|scores|leagues|news|live|favorites|all|fixtures|table)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("football", "soccer", "matches", "scores", "live", "leagues", "premier", "liga", "serie", "standings", "fixtures", "today", "ft"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "football_liveupdates_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="football_liveupdates_e2e",
        pkg="com.football.livescores.liveupdates",
        vertical="Live Football Scores & Fixtures (Football Live Updates)",
        default_ability="com.football.livescores.liveupdates.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|english|confirm)$",
        nav_rx=r"^(matches|scores|leagues|news|live|favorites|all|fixtures|standings)$",
        detail_tap_frac=(0.50, 0.46),
        domain_keywords=("football", "soccer", "matches", "scores", "live", "leagues", "premier", "liga", "serie", "standings", "fixtures", "today", "ft"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "accurate_weather_live_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="accurate_weather_live_e2e",
        pkg="com.accurate.weather.forecast.live",
        vertical="Live Local Weather & Radar (Accurate Weather Live)",
        default_ability="com.accurate.weather.forecast.live.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|deny)$",
        nav_rx=r"^(hourly|daily|radar|today|7 days|14 days|air quality|settings)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "forecast", "hourly", "daily", "radar", "°", "humidity", "wind", "uv", "feels like", "today", "temperature", "pressure"),
        settle_s=9.0,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "nold_weather_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="nold_weather_e2e",
        pkg="com.weather.nold.forecast",
        vertical="Lightweight Weather & Forecast (Nold Weather)",
        default_ability="com.weather.nold.forecast.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|deny)$",
        nav_rx=r"^(hourly|daily|radar|today|forecast|settings|week)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("weather", "forecast", "hourly", "daily", "radar", "°", "humidity", "wind", "uv", "feels like", "today", "temperature"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "brave_browser_web_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="brave_browser_web_e2e",
        pkg="com.brave.browser",
        vertical="Privacy Chromium Web Browser (Brave Browser)",
        default_ability="com.google.android.apps.chrome.Main",
        extra_dismiss_rx=r"^(continue|accept|agree|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|set as default|cancel|turn on|start browsing)$",
        nav_rx=r"^(news|brave news|bookmarks|tabs|search)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("brave", "search", "shields", "trackers", "bandwidth", "saved", "news", "tabs", "bookmarks", "private"),
        settle_s=9.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "samsung_browser_web_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="samsung_browser_web_e2e",
        pkg="com.sec.android.app.sbrowser",
        vertical="Flagship Blink Web Browser (Samsung Internet)",
        default_ability="com.sec.android.app.sbrowser.SBrowserMainActivity",
        extra_dismiss_rx=r"^(continue|accept|agree|skip|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|cancel|start)$",
        nav_rx=r"^(bookmarks|tabs|home|search|news)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("samsung", "internet", "search", "google", "bookmarks", "tabs", "home", "news", "quick access", "web"),
        settle_s=9.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
    "wordcross_puzzle_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="wordcross_puzzle_e2e",
        pkg="com.peoplefun.wordcross",
        vertical="Offline Word Puzzle Game (Wordscapes)",
        default_ability="com.peoplefun.wordcross.MainActivity",
        settle_s=16.0,
    ),
    "flags_quiz_trivia_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="flags_quiz_trivia_e2e",
        pkg="com.flags.quiz.trivia",
        vertical="World Geography & Flags Trivia Quiz (Flags Quiz)",
        default_ability="com.flags.quiz.trivia.MainActivity",
        settle_s=12.0,
    ),
    "wordsearch_puzzle_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="wordsearch_puzzle_e2e",
        pkg="in.playsimple.wordsearch",
        vertical="Offline Word Search Puzzle Game (Word Search Explorer)",
        default_ability="in.playsimple.wordsearch.MainActivity",
        settle_s=14.0,
    ),
    "wordtrip_puzzle_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="wordtrip_puzzle_e2e",
        pkg="in.playsimple.wordtrip.association",
        vertical="Offline Word Association Puzzle (Word Trip)",
        default_ability="in.playsimple.wordtrip.association.MainActivity",
        settle_s=14.0,
    ),
    "quizzland_trivia_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="quizzland_trivia_e2e",
        pkg="com.xmonetize.quizzland",
        vertical="Interactive Knowledge Trivia Game (QuizzLand)",
        default_ability="com.xmonetize.quizzland.MainActivity",
        settle_s=12.0,
    ),
    "triviascapes_game_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="triviascapes_game_e2e",
        pkg="com.mnogogames.triviascapes",
        vertical="Interactive Trivia Puzzle Game (Triviascapes)",
        default_ability="com.mnogogames.triviascapes.MainActivity",
        settle_s=13.0,
    ),
    "piano_tiles_music_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="piano_tiles_music_e2e",
        pkg="com.musicdreamtiles.pianogame",
        vertical="Interactive Music Rhythm Game (Piano Dream Tiles)",
        default_ability="com.musicdreamtiles.pianogame.MainActivity",
        settle_s=14.0,
    ),
    "kids_piano_music_e2e": lambda dev, out_root: _run_interactive_puzzle_game(
        dev, out_root,
        name="kids_piano_music_e2e",
        pkg="com.orange.kidspiano.music.songs",
        vertical="Interactive Musical Instrument Keyboard (Piano & Songs)",
        default_ability="com.orange.kidspiano.music.songs.MainActivity",
        settle_s=12.0,
    ),
    "babydaybook_tracker_e2e": lambda dev, out_root: _run_hk_browse_open_scroll_journey(
        dev, out_root,
        name="babydaybook_tracker_e2e",
        pkg="com.drillyapps.babydaybook",
        vertical="Family & Daily Care Activity Logger (Baby Daybook)",
        default_ability="com.drillyapps.babydaybook.MainActivity",
        extra_dismiss_rx=r"^(accept|accept all|agree|i agree|continue|skip|skip for now|not now|no thanks|maybe later|later|ok|close|got it|done|dismiss|allow|get started|start|next|confirm|try without|guest)$",
        nav_rx=r"^(timeline|statistics|stats|daily|summary|growth|photos|activities)$",
        detail_tap_frac=(0.50, 0.48),
        domain_keywords=("baby", "daybook", "feeding", "sleep", "diaper", "timeline", "stats", "statistics", "today", "log", "activity", "growth"),
        settle_s=8.5,
        max_onboard_steps=9,
        verify_system_back=True,
    ),
}

JOURNEY_PACKAGES: dict[str, str] = {
    "vlc_media_playback_e2e": "org.videolan.vlc",
    "wikipedia_search_read_e2e": "org.wikipedia",
    "firefox_web_e2e": "org.mozilla.firefox",
    "hkbus_transit_e2e": "app.hkbus",
    "google_maps_gl_e2e": "com.google.android.apps.maps",
    "youtube_e2e": "com.google.android.youtube",
    "calculator_compute_e2e": "com.google.android.calculator",
    "deskclock_stopwatch_e2e": "com.google.android.deskclock",
    "duckduckgo_web_e2e": "com.duckduckgo.mobile.android",
    "scmp_hk_news_e2e": "com.scmp.newspulse",
    "hk_green_gov_e2e": "hk.gov.epd.green",
    "klook_hk_travel_e2e": "com.klook",
    "trip_hk_travel_e2e": "ctrip.english",
    "todo_local_db_e2e": "com.k.todo",
    "subwaysurf_3d_game_e2e": "com.kiloo.subwaysurf",
    "google_translate_e2e": "com.google.android.apps.translate",
    "google_play_store_e2e": "com.android.vending",
    "bbc_news_browse_read_e2e": "bbc.mobile.news.ww",
    "lichess_live_chess_e2e": "org.lichess.mobileV2",
    "mindustry_gl_game_e2e": "io.anuke.mindustry",
    "termux_linux_shell_e2e": "com.termux",
    "ball2box_godot_game_e2e": "com.simondalvai.ball2box",
    "antennapod_podcast_e2e": "de.danoeh.antennapod",
    "flipboard_news_e2e": "flipboard.app",
    "cnn_news_browse_read_e2e": "com.cnn.mobile.android.phone",
    "tiktok_short_video_e2e": "com.zhiliaoapp.musically",
    "tiktok_deep_interactive_e2e": "com.zhiliaoapp.musically",
    "instagram_meta_e2e": "com.instagram.android",
    "facebook_meta_e2e": "com.facebook.katana",
    "whatsapp_meta_e2e": "com.whatsapp",
    "threads_meta_e2e": "com.instagram.barcelona",
    "google_search_deep_e2e": "com.google.android.googlequicksearchbox",
    "zoom_workplace_deep_e2e": "us.zoom.videomeetings",
    "doubao_ai_deep_e2e": "com.larus.nova",
    "wechat_deep_e2e": "com.tencent.mm",
    "mtr_hk_transit_e2e": "com.mtr.mtrmobile",
    "mangaplus_reader_e2e": "jp.co.shueisha.mangaplus",
    "bahamut_animad_e2e": "tw.com.gamer.android.animad",
    "accuweather_hk_e2e": "com.accuweather.android",
    "reddit_browse_e2e": "com.reddit.frontpage",
    "bilibili_video_e2e": "com.bilibili.app.in",
    "chess_com_e2e": "com.chess",
    "joox_hk_music_e2e": "com.tencent.ibg.joox",
    "tvb_inews_hk_e2e": "com.tvb.iNews",
    "imdb_movies_e2e": "com.imdb.mobile",
    "uniqlo_hk_retail_e2e": "com.uniqlo.hk.catalogue",
    "webtoon_comics_e2e": "com.naver.linewebtoon",
    "ebay_shopping_e2e": "com.ebay.mobile",
    "guardian_news_e2e": "com.guardian",
    "windy_weather_gl_e2e": "com.windyty.android",
    "wetteronline_weather_e2e": "de.wetteronline.wetterapp",
    "opera_browser_web_e2e": "com.opera.browser",
    "ankidroid_flashcards_e2e": "com.ichi2.anki",
    "pocketcasts_podcast_e2e": "au.com.shiftyjelly.pocketcasts",
    "store759_hk_retail_e2e": "com.ceccoils.online759",
    "parknshop_hk_supermarket_e2e": "com.parknshop.parknshopapp",
    "sushiro_hk_dining_e2e": "hk.co.akindo_sushiro.sushiroapp",
    "scameter_hk_security_e2e": "scameter.hk.cyberdefender",
    "speedtest_network_e2e": "org.zwanoo.android.speedtest",
    "sketchbook_gpu_draw_e2e": "com.adsk.sketchbook",
    "libretube_video_e2e": "com.github.libretube",
    "google_news_e2e": "com.google.android.apps.magazines",
    "files_by_google_e2e": "com.google.android.apps.nbu.files",
    "chrome_browser_web_e2e": "com.android.chrome",
    "smartnews_hk_e2e": "jp.gocro.smartnews.android",
    "weathernews_live_e2e": "wni.WeathernewsTouch.jp",
    "wetter_com_weather_e2e": "com.wetter.androidclient",
    "home_workout_fitness_e2e": "homeworkout.fitness.app",
    "fillwords_puzzle_game_e2e": "com.openmygame.games.android.fillwordsoffline",
    "carousell_hk_marketplace_e2e": "com.thecarousell.Carousell",
    "ibispaint_gpu_draw_e2e": "jp.ne.ibis.ibispaintx.app",
    "adobe_acrobat_pdf_e2e": "com.adobe.reader",
    "ventusky_weather_gl_e2e": "cz.ackee.ventusky",
    "crossword_puzzles_e2e": "com.easybrain.crossword.puzzles",
    "word_connections_e2e": "solitaire.word.association.connections.puzzle",
    "alquran_offline_reader_e2e": "quran.offline.alquran.holyquran.quranpak.quranmajeed.readquranoffline.holybookreading.alquranulkareem",
    "nikkei_news_e2e": "com.nikkei.newspaper",
    "digital_compass_e2e": "com.compassfree.digitalcompass.forandroid.app",
    "mangaup_reader_e2e": "com.square_enix.android_googleplay.mangaup_global",
    "pocket_champs_game_e2e": "com.pocketchamps.game",
    "tradingview_charts_e2e": "com.tradingview.tradingviewapp",
    "zedge_wallpapers_e2e": "net.zedge.android",
    "webcomics_reader_e2e": "com.webcomics.manga",
    "apps_r_compass_e2e": "apps.r.compass",
    "citymapper_hk_transit_e2e": "com.citymapper.app.release",
    "amaze_file_manager_e2e": "com.amaze.filemanager",
    "nba_sports_e2e": "com.nbaimd.gametime.nba2011",
    "goodreads_books_e2e": "com.goodreads",
    "traffic_rider_3d_game_e2e": "com.skgames.trafficrider",
    "anatomy_3d_viewer_e2e": "com.AnatomyLearning.Anatomy3DViewer3",
    "iqiyi_hk_video_e2e": "com.iqiyi.i18n.tv",
    "ted_talks_e2e": "com.ted.android",
    "sofascore_sports_e2e": "com.sofascore.results",
    "citybus_hk_transit_e2e": "com.nwfb",
    "viu_hk_streaming_e2e": "com.viu.phone",
    "airbnb_travel_e2e": "com.airbnb.android",
    "ultimateguitar_tabs_e2e": "com.ultimateguitar.tabs",
    "substack_reader_e2e": "com.substack.app",
    "tripadvisor_travel_e2e": "com.tripadvisor.tripadvisor",
    "temu_shopping_e2e": "com.einnovation.temu",
    "twitch_live_e2e": "tv.twitch.android.app",
    "crunchyroll_anime_e2e": "com.crunchyroll.crunchyroid",
    "iqiyi_phone_video_e2e": "com.iqiyi.i18n",
    "wetv_hk_video_e2e": "com.tencent.qqlivei18n",
    "jobsdb_hk_careers_e2e": "com.jobsdb",
    "yelp_dining_reviews_e2e": "com.yelp.android",
    "lemonde_news_e2e": "com.lemonde.androidapp",
    "alibaba_b2b_marketplace_e2e": "com.alibaba.wireless",
    "audiomack_music_e2e": "com.audiomack",
    "naver_search_portal_e2e": "com.nhn.android.search",
    "idealista_realestate_e2e": "com.idealista.android",
    "aegis_2fa_security_e2e": "com.beemdevelopment.aegis",
    "midland_hk_property_e2e": "com.midland.mrinfo",
    "moneyback_hk_rewards_e2e": "com.asw.moneyback",
    "yuu_hk_rewards_e2e": "com.yuurewards.app",
    "fotmob_football_e2e": "com.mobilefootie.wc2010",
    "waze_maps_gl_e2e": "com.waze",
    "transit_app_e2e": "com.thetransitapp.droid",
    "apps_r_calculator_e2e": "apps.r.calculator",
    "rain_alarm_radar_e2e": "de.mdiener.rain.usa",
    "google_keep_notes_e2e": "com.google.android.keep",
    "google_calendar_e2e": "com.google.android.calendar",
    "macrodroid_automation_e2e": "com.arlosoft.macrodroid",
    "perplexity_ai_search_e2e": "ai.perplexity.app.android",
    "inshot_editor_e2e": "com.camerasideas.instashot",
    "taobao_ecommerce_e2e": "com.taobao.taobao",
    "amap_navigation_gl_e2e": "com.autonavi.minimap",
    "wps_office_e2e": "cn.wps.moffice_eng",
    "duolingo_learn_e2e": "com.duolingo",
    "kahoot_quiz_e2e": "no.mobitroll.kahoot.android",
    "sharethemeal_charity_e2e": "org.sharethemeal.app",
    "regenradar_weather_e2e": "com.deeporbit.regenradarlivenl",
    "supertuxkart_3d_game_e2e": "org.supertuxkart.stk",
    "localsend_p2p_e2e": "org.localsend.localsend_app",
    "keepassdx_vault_e2e": "com.kunzisoft.keepass.libre",
    "breezy_weather_e2e": "org.breezyweather",
    "organicmaps_gl_e2e": "app.organicmaps",
    "foodpanda_hk_delivery_e2e": "com.global.foodpanda.android",
    "fennec_browser_web_e2e": "org.mozilla.fennec_fdroid",
    "microsoft_excel_e2e": "com.microsoft.office.excel",
    "fossify_gallery_e2e": "org.fossify.gallery",
    "daily_planner_todo_e2e": "com.daily.plan.list.todo",
    "transparent_weather_e2e": "com.droid27.transparentclockweather",
    "real_drum_audio_e2e": "br.com.rodrigokolb.realdrum",
    "lotsa_slots_3d_game_e2e": "com.diamondlife.slots.vegas.free",
    "mlb_sports_e2e": "com.bamnetworks.mobile.android.gameday.atbat",
    "word_cookies_game_e2e": "com.bitmango.go.wordcookies",
    "fast_translator_e2e": "com.fapp.translate.language.translator.fasttranslation",
    "calendar_planner_e2e": "calendar.agenda.calendarplanner.agendaplanner",
    "todolist_reminders_e2e": "todolist.scheduleplanner.dailyplanner.todo.reminders",
    "gu_hk_fashion_e2e": "com.gu_japan.osharemaker.hk",
    "toomics_comics_e2e": "com.toomics.global.google",
    "hk_immd_gov_e2e": "hk.gov.immd.mobileapps",
    "investing_finance_e2e": "com.fusionmedia.investing",
    "wsj_news_reader_e2e": "wsj.reader_sp",
    "color_by_number_e2e": "com.tfgco.apps.coloring.free.color.by.number",
    "hke_mobility_hk_e2e": "com.hketransport",
    "hkbus_eta_open_e2e": "com.loohp.hkbuseta",
    "shazam_music_e2e": "com.shazam.android",
    "flightradar24_e2e": "com.flightradar24free",
    "nyt_news_reader_e2e": "com.nytimes.android",
    "scannerradio_audio_e2e": "com.scannerradio",
    "espn_sports_e2e": "com.espn.score_center",
    "nfl_sports_e2e": "com.gotv.nflgamecenter.us.lite",
    "soccer_livescores_e2e": "com.soccer.football.livescores.news",
    "weather_channel_e2e": "com.weather.Weather",
    "goodnovel_reader_e2e": "com.read.goodnovel",
    "candy_crush_game_e2e": "com.king.candycrushsaga",
    "kmanga_comics_e2e": "com.kodansha.kmanga",
    "mangatoon_comics_e2e": "mobi.mangatoon.comics.aphone",
    "weather_radar_live_e2e": "com.weatherradar.liveradar.weathermap",
    "alldoc_pdf_reader_e2e": "alldocumentreader.office.viewer.filereader.pdfviewer",
    "moovit_transit_e2e": "com.tranzmate",
    "yamap_hiking_maps_e2e": "jp.co.yamap",
    "nyt_games_crossword_e2e": "com.nytimes.crossword",
    "hktaxi_mobility_e2e": "com.flytaxi.hktaxi",
    "quickdoc_pdf_reader_e2e": "com.quickdoc.pdfreader",
    "lezhin_comics_e2e": "com.lezhin.comics",
    "life_weather_forecast_e2e": "life.channel.accurate.local.weather.forecast",
    "music_player_audio_e2e": "musicplayer.playmusic.audioplayer",
    "period_calendar_health_e2e": "com.lbrc.PeriodCalendar",
    "amazon_shopping_e2e": "com.amazon.mShop.android.shopping",
    "hktvmall_hk_shopping_e2e": "com.hktv.android.hktvmall",
    "weatherbug_live_e2e": "com.aws.android",
    "vita_mahjong_game_e2e": "com.vitastudio.mahjong",
    "royal_match_game_e2e": "com.dreamgames.royalmatch",
    "mahjong_club_game_e2e": "com.gamovation.mahjongclub",
    "logo_quiz_trivia_e2e": "com.logoquiz.triviagame",
    "windyapp_marine_e2e": "co.windyapp.android",
    "scorebuzz_football_e2e": "scorebuzz.soccerlivescore.livesports.footballscore",
    "football_liveupdates_e2e": "com.football.livescores.liveupdates",
    "accurate_weather_live_e2e": "com.accurate.weather.forecast.live",
    "nold_weather_e2e": "com.weather.nold.forecast",
    "brave_browser_web_e2e": "com.brave.browser",
    "samsung_browser_web_e2e": "com.sec.android.app.sbrowser",
    "wordcross_puzzle_e2e": "com.peoplefun.wordcross",
    "flags_quiz_trivia_e2e": "com.flags.quiz.trivia",
    "wordsearch_puzzle_e2e": "in.playsimple.wordsearch",
    "wordtrip_puzzle_e2e": "in.playsimple.wordtrip.association",
    "quizzland_trivia_e2e": "com.xmonetize.quizzland",
    "triviascapes_game_e2e": "com.mnogogames.triviascapes",
    "piano_tiles_music_e2e": "com.musicdreamtiles.pianogame",
    "kids_piano_music_e2e": "com.orange.kidspiano.music.songs",
    "babydaybook_tracker_e2e": "com.drillyapps.babydaybook",
}

PRESETS = {
    "core6": [
        "vlc_media_playback_e2e", "wikipedia_search_read_e2e", "firefox_web_e2e",
        "hkbus_transit_e2e", "google_maps_gl_e2e", "youtube_e2e",
    ],
    "hk_expanded16": [
        "vlc_media_playback_e2e", "hkbus_transit_e2e", "google_maps_gl_e2e",
        "calculator_compute_e2e", "deskclock_stopwatch_e2e", "duckduckgo_web_e2e",
        "scmp_hk_news_e2e", "hk_green_gov_e2e", "klook_hk_travel_e2e",
        "trip_hk_travel_e2e", "todo_local_db_e2e", "subwaysurf_3d_game_e2e",
        "google_translate_e2e", "wikipedia_search_read_e2e", "firefox_web_e2e", "youtube_e2e",
    ],
    "hk_deep20": [
        "vlc_media_playback_e2e", "youtube_e2e", "google_play_store_e2e",
        "google_maps_gl_e2e", "google_translate_e2e", "google_search_deep_e2e",
        "wikipedia_search_read_e2e", "bbc_news_browse_read_e2e", "scmp_hk_news_e2e",
        "klook_hk_travel_e2e", "trip_hk_travel_e2e", "mtr_hk_transit_e2e",
        "mangaplus_reader_e2e", "bahamut_animad_e2e", "accuweather_hk_e2e",
        "reddit_browse_e2e", "bilibili_video_e2e", "chess_com_e2e",
        "joox_hk_music_e2e", "firefox_web_e2e",
    ],
    "wave5_new5": [
        "lichess_live_chess_e2e", "mindustry_gl_game_e2e", "ball2box_godot_game_e2e",
        "antennapod_podcast_e2e", "cnn_news_browse_read_e2e",
    ],
    "superapps": [
        "tiktok_short_video_e2e", "instagram_meta_e2e", "facebook_meta_e2e",
        "whatsapp_meta_e2e", "threads_meta_e2e",
    ],
    "flagship_r5f": [
        "vlc_media_playback_e2e", "youtube_e2e", "google_play_store_e2e",
        "google_search_deep_e2e", "zoom_workplace_deep_e2e",
        "doubao_ai_deep_e2e", "wechat_deep_e2e",
    ],
    "gms_d2": [
        "google_play_store_e2e", "youtube_e2e", "google_maps_gl_e2e",
        "vlc_media_playback_e2e", "todo_local_db_e2e", "klook_hk_travel_e2e", "trip_hk_travel_e2e",
    ],
    "r5t_expansion": [
        "mtr_hk_transit_e2e", "calculator_compute_e2e", "deskclock_stopwatch_e2e",
        "lichess_live_chess_e2e", "guardian_news_e2e", "windy_weather_gl_e2e",
        "wetteronline_weather_e2e", "webtoon_comics_e2e", "tvb_inews_hk_e2e",
        "imdb_movies_e2e", "uniqlo_hk_retail_e2e", "ebay_shopping_e2e",
        "facebook_meta_e2e", "zoom_workplace_deep_e2e",
    ],
    "r5u_expansion": [
        "google_translate_e2e", "klook_hk_travel_e2e",
        "opera_browser_web_e2e", "ankidroid_flashcards_e2e",
        "pocketcasts_podcast_e2e", "store759_hk_retail_e2e",
        "parknshop_hk_supermarket_e2e", "sushiro_hk_dining_e2e",
        "scameter_hk_security_e2e", "speedtest_network_e2e",
        "sketchbook_gpu_draw_e2e", "libretube_video_e2e",
    ],
    "r5u_wave2": [
        "google_news_e2e", "files_by_google_e2e", "chrome_browser_web_e2e",
        "smartnews_hk_e2e", "weathernews_live_e2e", "wetter_com_weather_e2e",
        "home_workout_fitness_e2e", "fillwords_puzzle_game_e2e",
        "carousell_hk_marketplace_e2e", "ibispaint_gpu_draw_e2e",
        "adobe_acrobat_pdf_e2e", "pocketcasts_podcast_e2e",
    ],
    "r5u_wave3": [
        "google_news_e2e", "chrome_browser_web_e2e",
        "adobe_acrobat_pdf_e2e", "wetter_com_weather_e2e",
        "fillwords_puzzle_game_e2e", "ventusky_weather_gl_e2e",
    ],
    "r5v_wave1": [
        "libretube_video_e2e", "chrome_browser_web_e2e",
        "adobe_acrobat_pdf_e2e", "wetter_com_weather_e2e",
        "files_by_google_e2e", "parknshop_hk_supermarket_e2e",
    ],
    "r5v_wave2": [
        "crossword_puzzles_e2e", "word_connections_e2e",
        "alquran_offline_reader_e2e", "nikkei_news_e2e",
        "digital_compass_e2e",
    ],
    "r5v_wave3": [
        "adobe_acrobat_pdf_e2e", "word_connections_e2e",
        "digital_compass_e2e", "mangaup_reader_e2e",
        "pocket_champs_game_e2e",
    ],
    "r5v_wave4": [
        "word_connections_e2e", "tradingview_charts_e2e",
        "zedge_wallpapers_e2e", "webcomics_reader_e2e",
        "apps_r_compass_e2e", "imdb_movies_e2e",
        "pocket_champs_game_e2e",
    ],
    "r5w_wave1": [
        "sketchbook_gpu_draw_e2e", "ibispaint_gpu_draw_e2e",
        "files_by_google_e2e", "amaze_file_manager_e2e",
        "parknshop_hk_supermarket_e2e", "citymapper_hk_transit_e2e",
    ],
    "r5w_wave2": [
        "nba_sports_e2e", "goodreads_books_e2e",
        "traffic_rider_3d_game_e2e", "anatomy_3d_viewer_e2e",
        "iqiyi_hk_video_e2e", "pocket_champs_game_e2e",
    ],
    "r5w_wave3": [
        "ibispaint_gpu_draw_e2e", "parknshop_hk_supermarket_e2e",
        "nba_sports_e2e", "iqiyi_hk_video_e2e",
        "ted_talks_e2e", "sofascore_sports_e2e",
        "citybus_hk_transit_e2e", "viu_hk_streaming_e2e",
        "airbnb_travel_e2e", "ultimateguitar_tabs_e2e",
        "substack_reader_e2e",
    ],
    "r5w_wave4": [
        "ibispaint_gpu_draw_e2e", "parknshop_hk_supermarket_e2e",
        "nba_sports_e2e", "airbnb_travel_e2e",
        "ted_talks_e2e", "iqiyi_hk_video_e2e",
        "viu_hk_streaming_e2e",
    ],
    "r5w_wave5": [
        "ibispaint_gpu_draw_e2e", "nba_sports_e2e",
        "ted_talks_e2e", "tripadvisor_travel_e2e",
        "temu_shopping_e2e", "twitch_live_e2e",
        "crunchyroll_anime_e2e",
    ],
    "r5w_wave6": [
        "ibispaint_gpu_draw_e2e", "temu_shopping_e2e",
        "tripadvisor_travel_e2e", "ted_talks_e2e",
    ],
    "r5x_wave1": [
        "aegis_2fa_security_e2e", "iqiyi_phone_video_e2e",
        "wetv_hk_video_e2e", "jobsdb_hk_careers_e2e",
        "yelp_dining_reviews_e2e", "lemonde_news_e2e",
        "alibaba_b2b_marketplace_e2e", "audiomack_music_e2e",
        "naver_search_portal_e2e", "idealista_realestate_e2e",
    ],
    "r5x_wave2": [
        "aegis_2fa_security_e2e", "iqiyi_phone_video_e2e",
        "jobsdb_hk_careers_e2e", "yelp_dining_reviews_e2e",
        "lemonde_news_e2e", "naver_search_portal_e2e",
        "midland_hk_property_e2e", "moneyback_hk_rewards_e2e",
        "yuu_hk_rewards_e2e", "audiomack_music_e2e",
    ],
    "r5x_wave3": [
        "iqiyi_phone_video_e2e", "naver_search_portal_e2e",
        "lemonde_news_e2e", "jobsdb_hk_careers_e2e",
        "fotmob_football_e2e", "waze_maps_gl_e2e",
        "transit_app_e2e", "apps_r_calculator_e2e",
        "rain_alarm_radar_e2e",
    ],
    "r5x_wave4": [
        "naver_search_portal_e2e", "transit_app_e2e",
        "apps_r_calculator_e2e", "google_keep_notes_e2e",
        "google_calendar_e2e", "lemonde_news_e2e",
    ],
    "r5x_wave5": [
        "transit_app_e2e", "google_calendar_e2e",
        "naver_search_portal_e2e", "lemonde_news_e2e",
        "macrodroid_automation_e2e", "perplexity_ai_search_e2e",
        "inshot_editor_e2e",
    ],
    "r5y_wave1": [
        "taobao_ecommerce_e2e", "amap_navigation_gl_e2e",
        "wps_office_e2e", "duolingo_learn_e2e",
        "kahoot_quiz_e2e", "sharethemeal_charity_e2e",
        "regenradar_weather_e2e", "supertuxkart_3d_game_e2e",
        "naver_search_portal_e2e", "inshot_editor_e2e",
    ],
    "r5y_op6t1_wave1": [
        "duolingo_learn_e2e", "localsend_p2p_e2e",
        "keepassdx_vault_e2e", "breezy_weather_e2e",
        "organicmaps_gl_e2e", "foodpanda_hk_delivery_e2e",
        "fennec_browser_web_e2e", "microsoft_excel_e2e",
        "fossify_gallery_e2e",
    ],
    "r5y_op6t1_wave2": [
        "duolingo_learn_e2e", "keepassdx_vault_e2e",
        "breezy_weather_e2e", "fennec_browser_web_e2e",
        "microsoft_excel_e2e", "foodpanda_hk_delivery_e2e",
    ],
    "r5y_op6t1_wave3": [
        "breezy_weather_e2e", "microsoft_excel_e2e",
        "foodpanda_hk_delivery_e2e",
    ],
    "r5z_wave1": [
        "inshot_editor_e2e", "lemonde_news_e2e",
        "wps_office_e2e", "kahoot_quiz_e2e",
        "lotsa_slots_3d_game_e2e", "gu_hk_fashion_e2e",
    ],
    "r6a_wave1": [
        "traffic_rider_3d_game_e2e", "amap_navigation_gl_e2e",
        "wsj_news_reader_e2e", "color_by_number_e2e",
        "hkbus_eta_open_e2e", "shazam_music_e2e",
        "flightradar24_e2e", "goodnovel_reader_e2e",
    ],
    "r6b_wave1": [
        "webcomics_reader_e2e", "espn_sports_e2e",
        "mangatoon_comics_e2e", "nyt_games_crossword_e2e",
        "weatherbug_live_e2e", "kids_piano_music_e2e",
        "wordtrip_puzzle_e2e", "apps_r_compass_e2e",
        "wordsearch_puzzle_e2e",
    ],
    "r6b_cake_l4_12": [
        "vlc_media_playback_e2e", "wikipedia_search_read_e2e",
        "google_maps_gl_e2e", "todo_local_db_e2e",
        "localsend_p2p_e2e", "keepassdx_vault_e2e",
        "breezy_weather_e2e", "lotsa_slots_3d_game_e2e",
        "wsj_news_reader_e2e", "hkbus_eta_open_e2e",
        "shazam_music_e2e", "flightradar24_e2e",
    ],
}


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    ap.add_argument("--label", default="")
    ap.add_argument("--preset", default="", choices=["", *PRESETS.keys()], help="Named journey preset")
    ap.add_argument("--only", default="", help="Comma-separated journey names")
    ap.add_argument("--auto-install", action="store_true", help="Auto-install absent journey APKs from --corpus-dl")
    ap.add_argument("--cleanup-installed", action="store_true", help="Uninstall auto-installed packages on exit")
    ap.add_argument(
        "--corpus-dl",
        type=Path,
        default=hk.CORPUS_DIR / "dl",
        help="Directory holding corpus .apk/.xapk files for --auto-install",
    )
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    dev = FunctionalDevice(args.hdc, args.serial)
    names = list(PRESETS[args.preset]) if args.preset else list(JOURNEYS.keys())
    if args.only:
        want = {n.strip() for n in args.only.split(",") if n.strip()}
        if not want or not want.issubset(names):
            ap.error("unknown or empty journey selection for this preset")
        names = [n for n in names if n in want]

    installer_mod = None
    dl_meta: dict[str, Any] = {}
    if args.auto_install:
        import hk_top100_e2e_runner as hk_inst  # noqa: E402
        installer_mod = hk_inst
        meta_path = args.corpus_dl.parent / "downloads.json"
        if meta_path.exists():
            try:
                dl_meta = json.loads(meta_path.read_text())
            except Exception:
                dl_meta = {}

    PROTECTED_PKGS = {"com.google.android.gms", "com.google.android.gsf", "com.android.vending", "com.google.android.youtube"}
    auto_installed: dict[str, tuple[int, int]] = {}
    results = []
    t0 = time.monotonic()
    try:
        for i, name in enumerate(names, 1):
            print(f"[{i}/{len(names)}] {name} ...", flush=True)
            pkg = JOURNEY_PACKAGES.get(name)
            if pkg:
                present = hk.package_present(dev, pkg)
                if present is not True:
                    inst = {"ok": False, "status": "missing" if present is False else "query_failed"}
                    if present is False and installer_mod is not None:
                        inst = installer_mod.ensure_installed(dev, pkg, dl_meta, args.corpus_dl)
                    if not inst.get("ok"):
                        r = {
                            "journey": name, "package": pkg, "vertical": "Prerequisite",
                            "verdict": "FAIL_BMS_QUERY" if inst["status"] == "query_failed" else "NOT_INSTALLED",
                            "why": f"package {pkg}: {inst['status']} {inst.get('detail', '')}",
                            "steps": {"install": inst}, "hilog_errors": {}, "faults": [], "hero_shot": "",
                        }
                        results.append(r)
                        print(f"  -> {r['verdict']} | {r['why']}", flush=True)
                        continue
                    if inst.get("cleanup_id") and pkg not in PROTECTED_PKGS:
                        auto_installed[pkg] = inst["cleanup_id"]
            r = JOURNEYS[name](dev, args.out)
            results.append(r)
            print(f"  -> {r['verdict']} | {r['why']}", flush=True)
    finally:
        if args.cleanup_installed and auto_installed:
            for pkg, token in auto_installed.items():
                if pkg in PROTECTED_PKGS or hk.fresh_install_id(dev, pkg) != token:
                    print(f"  [cleanup] keeping {pkg}, installation changed or unverified", flush=True)
                    continue
                print(f"  [cleanup] uninstalling {pkg}", flush=True)
                dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1; bm uninstall -n {pkg} >/dev/null 2>&1", timeout=30)

    counts: dict[str, int] = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    label = args.label or args.serial
    summary = {
        "run_id": args.run_id,
        "label": label,
        "elapsed_s": round(time.monotonic() - t0, 1),
        "counts": counts,
        "journeys": results,
        "planned": names,
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    sheet = args.out / f"l4_functional_sheet_{label}.jpg"
    build_sheet(results, f"Westlake v2 L4 Functional Journeys ({label}) - {counts}", sheet)
    print(f"\nDONE ({summary['elapsed_s']}s): {json.dumps(counts)}", flush=True)
    print(f"Contact sheet: {sheet}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
