#!/usr/bin/env python3
"""hk1000_journey.py -- OH 7.0 ADR-0012-compliant full-feature journey runner for HK1000 apps.

Exercises each app across 4 real user checkpoints on Westlake v2 (OH 7.0 + AOSP 17):
  1. Clean cold launch via resolved main ability (bm dump -> aa start), verifying process
     start, OH FOREGROUND state, and first non-blank visual draw.
  2. Multi-step interaction: optional ADR-0012 ViewTree dump (`aa dump -c -i <id>`),
     deterministic scroll gesture + safe tap (ViewTree-guided when available, else
     resolution-scaled safe content zone), verifying live UI response delta and survival.
  3. Background -> Foreground lifecycle return: OH Home gesture, 3s background pause,
     re-launch, verifying process survival (same PID preferred), FOREGROUND state, and
     non-blank redraw.
  4. Deep diagnostic capture: non-blocking `hilog -z 2000 -P <pid>` (never blocking
     `hilog -x`), faultlog scan (cppcrash/jscrash/appfreeze/sysfreeze), API error
     attribution, and contact sheet generation for visual inspection.

Usage:
    python3 device/hk1000_journey.py --hdc hdc.exe --serial <device-serial> \
        --matrix device/hk1000_25_matrix.json --set dual_device_25 --out /tmp/hk25-op8t
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageStat

VT_RE = re.compile(
    r'VT\s+(\S+) id=(\S+) rect=\[(-?\d+),(-?\d+) (\d+)x(\d+)\] c=(\d) en=(\d) .*?itm=\d+ (?:"(.*?)"(?= |$))?'
)
DENY_RE = re.compile(
    r"\b(buy|pay|purchase|subscribe|checkout|delete|remove account|sign ?out|log ?out|"
    r"uninstall|disagree|do not agree|decline|exit|quit)\b|購買|购买|付款|支付|刪除|删除|登出|不同意|拒絕|拒绝|退出",
    re.I,
)
ACCEPT_RE = re.compile(
    r"\b(agree|accept|allow|continue|got it|ok|okay|start|next|skip|get started|not now|later)\b|"
    r"同意|接受|允許|允许|繼續|继续|確定|确定|好的|知道了|跳過|跳过|開始|开始",
    re.I,
)
ERROR_LOG_PATTERNS = [
    ("FATAL_EXCEPTION", re.compile(r"FATAL EXCEPTION|AndroidRuntime:.*Exception")),
    ("UNSATISFIED_LINK", re.compile(r"UnsatisfiedLinkError")),
    ("MISSING_CLASS_OR_METHOD", re.compile(r"NoClassDefFoundError|NoSuchMethodError|ClassNotFoundException")),
    ("SECURITY_EXCEPTION", re.compile(r"SecurityException|Permission Denial")),
    ("EGL_OR_SURFACE_ERR", re.compile(r"EGL_BAD_|RequestBuffer ret:|eglCreateWindowSurface.*failed|Surface.*abandoned")),
    ("MEDIACODEC_ERR", re.compile(r"MediaCodec.*failed|CodecException|OH_MediaCodec.*err")),
    (
        "GMS_OR_PLAY_ERR",
        re.compile(
            r"Google ?Play ?[Ss]ervices.*(is missing|Missing|Repairable|NotAvailable|not supported|updating|disabled)|"
            r"getPackageInfo: not found: com\.google\.android\.(gms|gsf)|"
            r"PlayIntegrity|SERVICE_INVALID|SERVICE_MISSING",
            re.I,
        ),
    ),
    ("DRM_ERR", re.compile(r"MediaDrm|Widevine|NotProvisionedException|UnsupportedSchemeException|DRM_ERROR", re.I)),
    ("CROSS_PROCESS_SERVICE_ERR", re.compile(r"bindServiceInstance:.*not supported|ServiceAllocator\$BindException|Failed to launch tab subprocess")),
    ("CAMERA_OR_AUDIO_ERR", re.compile(r"CameraAccessException|AudioRecord.*error|createRecord.*unsupported")),
]

# ViewTree blocker-screen classifiers (ADR-0012 `aa dump -c -i <id>` text inspection).
BLOCKER_VT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "BLOCKED_GMS",
        re.compile(
            r"device not compatible|"
            r"doesn['’]?t support google play services|"
            r"won['’]?t run without google play services|"
            r"(get|update|enable) google play services|"
            r"google play services (is missing|are updating|not available)",
            re.I,
        ),
    ),
    (
        "BLOCKED_DRM",
        re.compile(
            r"play integrity|device is not certified|widevine|rooted device|"
            r"security check failed|incompatible with this device",
            re.I,
        ),
    ),
    (
        "BLOCKED_FORCE_UPDATE",
        re.compile(
            r"update required|this version is no longer supported|please update .* to continue|"
            r"需要更新|版本過舊|版本过旧",
            re.I,
        ),
    ),
    (
        "BLOCKED_NETWORK",
        re.compile(
            r"something['’]?s up with the connection|check your device['’]?s network|"
            r"no internet connection|unable to connect|not available in your region|"
            r"沒有網絡連線|没有网络连接|網絡連接失敗|网络连接失败",
            re.I,
        ),
    ),
]

LAUNCHER_BUNDLES = frozenset({
    "",
    "com.ohos.sceneboard",
    "com.ohos.launcher",
    "com.ohos.systemui",
})


CORPUS_DIR = Path(os.environ.get("WORKSPACES") or Path(__file__).resolve().parents[2]) / "source-closure/inputs/corpus-hk"


def package_present(dev, pkg: str) -> bool | None:
    """Only an explicit BMS negative can authorize installation."""
    out = dev.shell(f"bm dump -n {pkg} 2>&1 | head -n 5", timeout=12).strip()
    if f'"{pkg}"' in out or out.startswith(f"{pkg}:"):
        return True
    if re.fullmatch(r"(?:error:\s*)?(?:bundle(?: name)? )?(?:not found|does not exist)\.?", out, re.I):
        return False
    # OH's bm dump -n also emits this generic error for absent packages.
    # A transport error or a partial list cannot establish absence.
    if out == "error: failed to get information and the parameters may be wrong.":
        listing = dev.shell("bm dump -a 2>&1 && echo __BM_LIST_COMPLETE__", timeout=15)
        rows = [line.strip() for line in listing.splitlines() if line.strip()]
        if rows and rows[-1] == "__BM_LIST_COMPLETE__" and "ID: 100:" in rows:
            names = [row for row in rows[:-1] if not re.fullmatch(r"ID: \d+:", row)]
            if names and all(re.fullmatch(r"[\w.-]+", name) for name in names):
                return pkg in names
    return None


def fresh_install_id(dev, pkg: str) -> tuple[int, int] | None:
    """Confirm a first install, returning a token to recheck before optional cleanup."""
    out = dev.shell(f"bm dump -n {pkg}", timeout=15)
    header, _, data = out.partition("\n")
    if header.strip() != f"{pkg}:":
        return None
    try:
        info = json.loads(data)
    except ValueError:
        return None
    if not isinstance(info, dict):
        return None
    installed = info.get("installTime")
    version = info.get("versionCode")
    if (type(installed) is int and installed > 0 and installed == info.get("updateTime")
            and type(version) is int):
        return installed, version
    return None


class OhDevice:
    def __init__(self, hdc: str, serial: str):
        self.hdc = hdc
        self.serial = serial
        self.base = [hdc, "-t", serial]
        self.width = 1080
        self.height = 2400

    def shell(self, cmd: str, timeout: int = 20) -> str:
        try:
            r = subprocess.run(
                self.base + ["shell", cmd],
                capture_output=True,
                text=True,
                timeout=timeout,
                errors="replace",
            )
            return r.stdout.replace("\r", "")
        except subprocess.TimeoutExpired:
            return ""

    def recv(self, remote: str, local: Path, timeout: int = 25) -> bool:
        local.parent.mkdir(parents=True, exist_ok=True)
        local.unlink(missing_ok=True)
        try:
            r = subprocess.run(
                self.base + ["file", "recv", remote, local.name],
                cwd=str(local.parent),
                capture_output=True,
                text=True,
                timeout=timeout,
                errors="replace",
            )
            return r.returncode == 0 and local.exists() and local.stat().st_size > 100
        except subprocess.TimeoutExpired:
            return False

    def screenshot(self, local: Path) -> tuple[bool, tuple[int, int]]:
        remote = "/data/local/tmp/hk_jshot.jpeg"
        self.shell(f"power-shell wakeup >/dev/null 2>&1; rm -f {remote}; snapshot_display -f {remote} >/dev/null 2>&1", timeout=20)
        ok = self.recv(remote, local, timeout=25)
        if ok:
            try:
                with Image.open(local) as im:
                    self.width, self.height = im.size
                    return True, im.size
            except Exception:
                return False, (self.width, self.height)
        return False, (self.width, self.height)

    @staticmethod
    def _pick_ability_from_bm_dump(pkg: str, data: dict[str, Any]) -> str:
        """Select the launcher ability from OH 7.0 bm dump JSON.

        Prefers explicit mainElementName/mainAbility, then launcher-skill abilities,
        then app-owned entry activities (skipping third-party SDK helper activities
        such as androidx.credentials.playservices.HiddenActivity when mainElementName
        is empty, e.g. activity-alias launchers like com.pinterest).
        """
        for hm in data.get("hapModuleInfos", []) or []:
            me = hm.get("mainElementName") or hm.get("mainAbility")
            if me:
                return me
        all_abs: list[dict[str, Any]] = []
        for hm in data.get("hapModuleInfos", []) or []:
            all_abs.extend(hm.get("abilityInfos", []) or [])
        all_abs.extend(data.get("abilityInfos", []) or [])
        if not all_abs:
            return ""
        # 1. Explicit launcher flag or HOME skill
        for ab in all_abs:
            name = ab.get("name") or ""
            if not name:
                continue
            if ab.get("isLauncherAbility"):
                return name
            for sk in ab.get("skills", []) or []:
                acts = sk.get("actions", []) or []
                ents = sk.get("entities", []) or []
                if "action.system.home" in acts or "entity.system.home" in ents:
                    return name
        # 2. App-owned activity (skip third-party SDK helper activities)
        sdk_prefixes = (
            "androidx.",
            "com.google.android.gms.",
            "com.facebook.ads.",
            "com.android.billingclient.",
            "com.linecorp.",
        )
        pkg_prefix = f"{pkg}." if pkg else ""
        app_owned = [
            ab["name"]
            for ab in all_abs
            if ab.get("name") and (not pkg_prefix or ab["name"].startswith(pkg_prefix))
            and not ab["name"].startswith(sdk_prefixes)
        ]
        if not app_owned:
            app_owned = [
                ab["name"]
                for ab in all_abs
                if ab.get("name") and not ab["name"].startswith(sdk_prefixes)
            ]
        if app_owned:
            # Prefer common launcher/splash/main entry names over webhook/widget/share activities
            def _score(n: str) -> tuple[int, int]:
                low = n.rsplit(".", 1)[-1].lower()
                if any(bad in low for bad in ("webhook", "widget", "pinit", "callback", "share", "auth")):
                    return (3, len(n))
                if low in ("mainactivity", "launcheractivity", "splashactivity", "launchactivity"):
                    return (0, len(n))
                if any(good in low for good in ("main", "launch", "splash", "home", "entry", "start")):
                    return (1, len(n))
                return (2, len(n))
            return min(app_owned, key=_score)
        for ab in all_abs:
            if ab.get("name"):
                return ab["name"]
        return ""

    def resolve_main_ability(self, pkg: str) -> str:
        out = self.shell(f"bm dump -n {pkg}", timeout=15)
        if not out:
            return ""
        # Extract JSON block from bm dump -n <pkg>
        idx = out.find("{")
        if idx >= 0:
            try:
                data = json.loads(out[idx:])
                picked = self._pick_ability_from_bm_dump(pkg, data)
                if picked:
                    return picked
            except Exception:
                pass
        m = re.search(r'"mainElementName"\s*:\s*"([^"]+)"', out)
        if m:
            return m.group(1)
        m = re.search(r'"mainAbility"\s*:\s*"([^"]+)"', out)
        if m:
            return m.group(1)
        return ""

    def pids_of(self, pkg: str) -> set[int]:
        """Return all live PIDs belonging to `pkg` (exact process name or `pkg:*` sub-processes)."""
        needle = pkg[:48] if len(pkg) > 48 else pkg
        out = self.shell(f"ps -ef | grep '{needle}' | grep -v grep", timeout=10)
        pids: set[int] = set()
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) >= 2 and parts[1].isdigit():
                proc = parts[-1]
                if (
                    proc == pkg
                    or proc.startswith(pkg + ":")
                    or (len(pkg) > 48 and len(proc) >= 48 and pkg.startswith(proc))
                ):
                    pids.add(int(parts[1]))
        return pids

    def pid_of(self, pkg: str) -> int | None:
        # OHOS `ps -ef` can truncate ultra-long (>64-char) package names in the CMD column.
        needle = pkg[:48] if len(pkg) > 48 else pkg
        out = self.shell(f"ps -ef | grep '{needle}' | grep -v grep", timeout=10)
        # Prefer exact process name == pkg (or truncated prefix of pkg) over sub-processes (:push, :remote).
        # Among sub-processes (e.g. Google Search :googleapp + :search), pick the lowest PID deterministically
        # so spawning an auxiliary sub-process never flips pid_of() away from the primary process.
        exact_pids: list[int] = []
        sub_pids: list[int] = []
        for ln in out.splitlines():
            parts = ln.split()
            if len(parts) >= 2 and parts[1].isdigit():
                pid = int(parts[1])
                proc = parts[-1]
                if proc == pkg or (len(pkg) > 48 and len(proc) >= 48 and pkg.startswith(proc)):
                    exact_pids.append(pid)
                elif proc.startswith(pkg + ":"):
                    sub_pids.append(pid)
        if exact_pids:
            return min(exact_pids)
        if sub_pids:
            return min(sub_pids)
        return None

    def foreground_info(self) -> tuple[str, int | None]:
        out = self.shell("aa dump -a", timeout=15)
        cur_id: int | None = None
        cur_bundle = ""
        for ln in out.splitlines():
            m_id = re.search(r"AbilityRecord ID #(\d+)", ln)
            if m_id:
                cur_id = int(m_id.group(1))
                cur_bundle = ""
                continue
            m_b = re.search(r"bundle name \[([^\]]+)\]", ln)
            if m_b:
                cur_bundle = m_b.group(1)
                continue
            if "state #FOREGROUND" in ln and cur_bundle:
                return cur_bundle, cur_id
        return "", None

    def dump_view_tree(self, ability_id: int | None) -> list[dict[str, Any]]:
        if not ability_id:
            return []
        out = self.shell(f"aa dump -c -i {ability_id}", timeout=12)
        if "VT " not in out:
            return []
        views = []
        for ln in out.splitlines():
            m = VT_RE.search(ln)
            if not m:
                continue
            x, y, w, h = int(m[3]), int(m[4]), int(m[5]), int(m[6])
            if w <= 4 or h <= 4 or m[8] != "1":
                continue
            views.append({
                "cls": m[1],
                "id": m[2],
                "x": x,
                "y": y,
                "w": w,
                "h": h,
                "clickable": m[7] == "1",
                "text": m[9] or "",
            })
        return views

    def home(self) -> None:
        # OHOS KEYCODE_HOME (1) works identically in both portrait and landscape;
        # portrait bottom-edge swipe coordinates (y=2388) fall off-screen in 2400x1080 landscape.
        self.shell("uinput -K -d 1 -u 1 >/dev/null 2>&1", timeout=10)

    def scroll_up(self) -> None:
        cx = self.width // 2
        y1 = int(self.height * 0.72)
        y2 = int(self.height * 0.28)
        self.shell(f"uinput -T -m {cx} {y1} {cx} {y2} 350 >/dev/null 2>&1", timeout=10)

    def tap(self, x: int, y: int) -> None:
        self.shell(f"uinput -T -c {x} {y} >/dev/null 2>&1", timeout=10)

    def back(self) -> None:
        self.shell("uinput -K -d 2 -u 2 >/dev/null 2>&1", timeout=10)

    def hilog_for_pid(self, pid: int | None) -> str:
        if not pid:
            return ""
        return self.shell(f"hilog -z 2000 -P {pid} 2>/dev/null", timeout=15)

    def new_faults(self, pkg: str, marker: str) -> list[str]:
        out = self.shell(f"find /data/log/faultlog/temp -newer {marker} -type f 2>/dev/null", timeout=12)
        hits = []
        for path in out.splitlines():
            path = path.strip()
            if not path:
                continue
            if pkg in path:
                hits.append(Path(path).name)
                continue
            head = self.shell(f"head -n 12 '{path}' 2>/dev/null", timeout=8)
            if f"Process name:{pkg}" in head or f"Module name:{pkg}" in head:
                m = re.search(r"Reason:(.*)", head)
                hits.append(f"{Path(path).name}: {m.group(1).strip() if m else 'crash'}")
        return hits


def image_stddev(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        with Image.open(path) as im:
            g = im.convert("L").resize((135, 300))
            return round(float(ImageStat.Stat(g).stddev[0]), 2)
    except Exception:
        return None


def image_rms_diff(a: Path, b: Path) -> float | None:
    if not a.exists() or not b.exists():
        return None
    try:
        with Image.open(a) as ia, Image.open(b) as ib:
            ga = ia.convert("RGB").resize((135, 300))
            gb = ib.convert("RGB").resize((135, 300))
            diff = ImageChops.difference(ga, gb)
            rms = math.sqrt(sum(v * v for v in ImageStat.Stat(diff).rms) / 3.0)
            return round(rms, 2)
    except Exception:
        return None


def classify_vt_blockers(views: list[dict[str, Any]]) -> tuple[str | None, str]:
    """Inspect ADR-0012 ViewTree text nodes for fatal blocker modals (GMS/DRM/Update/Network)."""
    if not views:
        return None, ""
    joined = " | ".join(v.get("text", "").strip() for v in views if v.get("text", "").strip())
    if not joined:
        return None, ""
    for kind, rx in BLOCKER_VT_PATTERNS:
        m = rx.search(joined)
        if m:
            return kind, m.group(0)[:80]
    return None, ""


def extract_vt_texts(views: list[dict[str, Any]], limit: int = 20) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for v in views:
        t = v.get("text", "").strip()
        if t and t not in seen:
            seen.add(t)
            out.append(t[:80])
            if len(out) >= limit:
                break
    return out


def pick_safe_vt_target(views: list[dict[str, Any]], width: int, height: int) -> tuple[int, int, str] | None:
    # Prefer consent/accept button first, else safe clickable view in middle/lower-middle screen.
    candidates = []
    for v in views:
        txt = v.get("text", "")
        if DENY_RE.search(txt) or DENY_RE.search(v.get("id", "")):
            continue
        cx = v["x"] + v["w"] // 2
        cy = v["y"] + v["h"] // 2
        if not (20 <= cx <= width - 20 and 120 <= cy <= height - 60):
            continue
        if ACCEPT_RE.search(txt):
            return cx, cy, f"vt-accept:{txt[:30]}"
        if v["clickable"]:
            candidates.append((cy, cx, f"vt-click:{(txt or v['id'] or v['cls'])[:30]}"))
    if candidates:
        candidates.sort()
        cy, cx, label = candidates[0]
        return cx, cy, label
    return None


def scan_hilog(hilog_text: str) -> dict[str, list[str]]:
    findings: dict[str, list[str]] = {}
    for ln in hilog_text.splitlines():
        for tag, rx in ERROR_LOG_PATTERNS:
            if rx.search(ln):
                arr = findings.setdefault(tag, [])
                if len(arr) < 5:
                    arr.append(ln.strip()[:220])
    return findings


def run_app_journey(dev: OhDevice, app: dict[str, Any], out_root: Path) -> dict[str, Any]:
    pkg = app["package"]
    name = app["name"]
    app_dir = out_root / pkg
    app_dir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/hk_j_marker"

    res: dict[str, Any] = {
        "package": pkg,
        "name": name,
        "vertical": app.get("vertical", ""),
        "tags": app.get("tags", []),
        "steps": {},
        "verdict": "FAIL",
        "why": "",
    }

    # 0. Clean slate + resolve main ability
    ability = dev.resolve_main_ability(pkg)
    res["main_ability"] = ability
    if not ability:
        res["verdict"] = "FAIL"
        res["why"] = "package not installed or main ability unresolved"
        return res

    dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; touch {marker}", timeout=12)
    time.sleep(0.8)

    # 1. Cold launch + first non-blank frame
    t0 = time.monotonic()
    start_out = dev.shell(f"aa start -b '{pkg}' -a '{ability}' 2>&1", timeout=15)
    pid = None
    ability_id = None
    in_front = False
    for _ in range(12):
        time.sleep(1.5)
        pid = pid or dev.pid_of(pkg)
        fg_pkg, fg_id = dev.foreground_info()
        if fg_pkg == pkg:
            in_front = True
            ability_id = fg_id
        if pid and in_front:
            break
    launch_s = round(time.monotonic() - t0, 1)
    res["steps"]["launch"] = {
        "pid": pid,
        "ability_id": ability_id,
        "in_front": in_front,
        "seconds": launch_s,
        "aa_start": start_out.strip()[:160],
    }

    if not pid:
        res["faults"] = dev.new_faults(pkg, marker)
        res["verdict"] = "FAIL"
        res["why"] = "process did not start"
        return res

    # Wait for first non-blank frame (up to ~17.5s so Android 12+ SplashScreen handoffs
    # like Wikipedia's ~14s cold Fragment.dispatchResume finish before failing blank;
    # fast apps still break on attempt 0 with zero added latency).
    shot1 = app_dir / "01_first.jpeg"
    std1 = None
    views1: list[dict[str, Any]] = []
    for attempt in range(7):
        time.sleep(2.5)
        ok, _ = dev.screenshot(shot1)
        std1 = image_stddev(shot1) if ok else None
        views1 = dev.dump_view_tree(ability_id)
        if std1 is not None and std1 >= 6.0:
            break
        if dev.pid_of(pkg) is None:
            break

    alive_after_draw = dev.pid_of(pkg) is not None
    fg_pkg_draw, fg_id_draw = dev.foreground_info()
    if fg_pkg_draw == pkg and fg_id_draw:
        ability_id = fg_id_draw
    blocker_kind, blocker_match = classify_vt_blockers(views1)
    res["steps"]["first_draw"] = {
        "stddev": std1,
        "non_blank": bool(std1 is not None and std1 >= 6.0),
        "vt_count": len(views1),
        "vt_texts": extract_vt_texts(views1),
        "fg_pkg": fg_pkg_draw,
        "in_front": fg_pkg_draw == pkg,
        "blocker": blocker_kind,
        "blocker_match": blocker_match,
        "alive": alive_after_draw,
    }

    if not alive_after_draw:
        res["hilog_errors"] = scan_hilog(dev.hilog_for_pid(pid))
        res["faults"] = dev.new_faults(pkg, marker)
        res["verdict"] = "FAIL"
        res["why"] = "process died before first draw"
        (app_dir / "journey.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    # 2. Interaction: scroll + safe tap (VT-guided if available, else center-content tap)
    dev.scroll_up()
    time.sleep(1.5)
    shot2 = app_dir / "02_after_scroll.jpeg"
    dev.screenshot(shot2)
    diff_scroll = image_rms_diff(shot1, shot2)
    fg_pkg_scroll, fg_id_scroll = dev.foreground_info()
    if fg_pkg_scroll == pkg and fg_id_scroll:
        ability_id = fg_id_scroll

    views2 = dev.dump_view_tree(ability_id)
    if not blocker_kind:
        blocker_kind, blocker_match = classify_vt_blockers(views2)
    vt_target = pick_safe_vt_target(views2 or views1, dev.width, dev.height)
    if vt_target:
        tx, ty, tap_src = vt_target
    else:
        # Safe mid-screen content tap avoiding system bars & bottom destructive buttons
        tx, ty, tap_src = dev.width // 2, int(dev.height * 0.48), "fallback-center"
    dev.tap(tx, ty)
    time.sleep(2.0)
    shot3 = app_dir / "03_after_interact.jpeg"
    dev.screenshot(shot3)
    diff_tap = image_rms_diff(shot2, shot3)
    std3 = image_stddev(shot3)
    fg_pkg_tap, fg_id_tap = dev.foreground_info()
    pid_after_interact = dev.pid_of(pkg)
    views3 = dev.dump_view_tree(fg_id_tap) if fg_pkg_tap == pkg else []
    if not blocker_kind and views3:
        blocker_kind, blocker_match = classify_vt_blockers(views3)

    exited_to_launcher = fg_pkg_tap in LAUNCHER_BUNDLES
    external_handoff = bool(fg_pkg_tap and fg_pkg_tap != pkg and not exited_to_launcher)
    in_app_after_tap = fg_pkg_tap == pkg and pid_after_interact == pid

    res["steps"]["interact"] = {
        "scroll_rms_diff": diff_scroll,
        "scroll_in_front": fg_pkg_scroll == pkg,
        "tap_xy": [tx, ty],
        "tap_src": tap_src,
        "tap_rms_diff": diff_tap,
        "after_stddev": std3,
        "fg_pkg_after_tap": fg_pkg_tap,
        "in_app_after_tap": in_app_after_tap,
        "exited_to_launcher": exited_to_launcher,
        "external_handoff": fg_pkg_tap if external_handoff else "",
        "vt_texts_after_tap": extract_vt_texts(views3),
        "alive": pid_after_interact is not None,
        "same_pid": pid_after_interact == pid,
    }

    # 3. Background -> Foreground return
    dev.home()
    time.sleep(2.5)
    dev.shell(f"aa start -b '{pkg}' -a '{ability}' >/dev/null 2>&1", timeout=12)
    time.sleep(3.5)
    fg_pkg_ret, _ = dev.foreground_info()
    pid_ret = dev.pid_of(pkg)
    shot4 = app_dir / "04_after_return.jpeg"
    dev.screenshot(shot4)
    std4 = image_stddev(shot4)
    res["steps"]["bg_fg_return"] = {
        "in_front": fg_pkg_ret == pkg,
        "fg_pkg": fg_pkg_ret,
        "alive": pid_ret is not None,
        "same_pid": pid_ret == pid,
        "stddev": std4,
        "non_blank": bool(std4 is not None and std4 >= 6.0),
    }

    # 4. Collect hilog + faultlogs
    hilog_text = dev.hilog_for_pid(pid_ret or pid)
    (app_dir / "hilog.txt").write_text(hilog_text, encoding="utf-8", errors="replace")
    hilog_errors = scan_hilog(hilog_text)
    faults = dev.new_faults(pkg, marker)
    res["hilog_errors"] = hilog_errors
    res["faults"] = faults

    # Clean stop to keep memory fresh for next app
    dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1", timeout=10)

    # Hardened, zero-false-positive verdict classification:
    # - Blocker dialogs (GMS/DRM/ForceUpdate/Network) are NEVER masked as PASS_INTERACTIVE.
    # - Exiting to the OHOS launcher on tap is NEVER counted as in-app visual motion.
    # - PASS_INTERACTIVE requires real in-app visual delta while remaining in foreground
    #   with same_pid (or verified external handoff with process survival) + clean bg/fg return.
    has_fatal = bool(faults or hilog_errors.get("FATAL_EXCEPTION"))
    blank_first = not res["steps"]["first_draw"]["non_blank"]
    died_interact = not res["steps"]["interact"]["alive"]
    ret_ok = (
        res["steps"]["bg_fg_return"]["alive"]
        and res["steps"]["bg_fg_return"]["in_front"]
        and res["steps"]["bg_fg_return"]["non_blank"]
    )
    ret_same_pid = res["steps"]["bg_fg_return"]["same_pid"]
    scroll_moved = (diff_scroll or 0.0) >= 3.0 and fg_pkg_scroll == pkg
    tap_moved_in_app = (diff_tap or 0.0) >= 3.0 and in_app_after_tap

    # Secondary GMS blocker check: hilog proves GMS missing AND app exited or showed static modal
    if not blocker_kind and hilog_errors.get("GMS_OR_PLAY_ERR") and (exited_to_launcher or not ret_same_pid):
        blocker_kind = "BLOCKED_GMS"
        blocker_match = hilog_errors["GMS_OR_PLAY_ERR"][0][:80]

    res["blocker"] = blocker_kind
    res["blocker_match"] = blocker_match

    if has_fatal:
        res["verdict"] = "FAIL"
        res["why"] = f"crash/fatal (faults={len(faults)}, fatal={bool(hilog_errors.get('FATAL_EXCEPTION'))})"
    elif blocker_kind in ("BLOCKED_GMS", "BLOCKED_DRM", "BLOCKED_FORCE_UPDATE", "BLOCKED_NETWORK"):
        res["verdict"] = blocker_kind
        res["why"] = f"blocker={blocker_kind} match={blocker_match!r} exited={exited_to_launcher} died={died_interact} same_pid={ret_same_pid}"
    elif died_interact:
        res["verdict"] = "FAIL"
        res["why"] = f"process died on interact (tap={tap_src}, faults={len(faults)})"
    elif blank_first:
        res["verdict"] = "FAIL"
        res["why"] = f"blank first screen (stddev={std1})"
    elif exited_to_launcher:
        res["verdict"] = "FAIL_EXITED"
        res["why"] = f"exited to launcher ({fg_pkg_tap or 'none'}) after tap={tap_src} (diff={diff_tap}, ret_same_pid={ret_same_pid})"
    elif not ret_ok:
        res["verdict"] = "DEGRADED"
        res["why"] = f"bg/fg return issue (in_front={fg_pkg_ret==pkg}, alive={pid_ret is not None}, std={std4})"
    elif not ret_same_pid:
        res["verdict"] = "DEGRADED"
        res["why"] = f"process restarted across interact/bg-fg (same_pid=False, scroll={diff_scroll}, tap={diff_tap})"
    elif scroll_moved or tap_moved_in_app:
        res["verdict"] = "PASS_INTERACTIVE"
        res["why"] = f"in_app_ui_delta(scroll={diff_scroll}, tap={diff_tap}) fg={fg_pkg_tap} same_pid=True"
    elif external_handoff:
        res["verdict"] = "PASS_EXTERNAL_HANDOFF"
        res["why"] = f"handoff->{fg_pkg_tap} tap={tap_src} bg_fg_ok same_pid=True"
    else:
        res["verdict"] = "PASS_STABLE_GATE"
        res["why"] = f"drawn(std={std1}) static/gate screen; fg={fg_pkg_tap} bg_fg_ok same_pid=True"

    (app_dir / "journey.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def build_contact_sheet(results: list[dict[str, Any]], out_root: Path, title: str, sheet_path: Path) -> None:
    cols = 5
    rows = max(1, math.ceil(len(results) / cols))
    tw, th = 220, 440
    header = 56
    canvas = Image.new("RGB", (cols * tw, rows * (th + 40) + header), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    draw.text((16, 16), title, fill=(240, 244, 248))

    colors = {
        "PASS_INTERACTIVE": (60, 210, 110),
        "PASS_EXTERNAL_HANDOFF": (70, 215, 195),
        "PASS_STABLE_GATE": (90, 185, 250),
        "BLOCKED_GMS": (255, 130, 50),
        "BLOCKED_DRM": (230, 95, 160),
        "BLOCKED_NETWORK": (245, 190, 60),
        "BLOCKED_FORCE_UPDATE": (245, 160, 60),
        "DEGRADED": (245, 190, 60),
        "FAIL_EXITED": (240, 90, 60),
        "FAIL": (240, 65, 65),
    }

    for idx, r in enumerate(results):
        row, col = divmod(idx, cols)
        x0 = col * tw
        y0 = header + row * (th + 40)
        # For blocker/exit cases, show 01_first.jpeg so the actual blocker modal is visible!
        if r["verdict"].startswith("BLOCKED_") or r["verdict"] == "FAIL_EXITED":
            shot = out_root / r["package"] / "01_first.jpeg"
        else:
            shot = out_root / r["package"] / "03_after_interact.jpeg"
            if not shot.exists():
                shot = out_root / r["package"] / "01_first.jpeg"
        if shot.exists():
            try:
                with Image.open(shot) as im:
                    im = im.convert("RGB").resize((tw - 10, th - 10))
                    canvas.paste(im, (x0 + 5, y0 + 5))
            except Exception:
                pass
        c = colors.get(r["verdict"], (200, 200, 200))
        draw.rectangle([x0 + 4, y0 + 4, x0 + tw - 5, y0 + th - 5], outline=c, width=3)
        badge = r["verdict"].replace("PASS_", "")
        draw.text((x0 + 8, y0 + th + 2), f"{r['name'][:15]} [{badge}]", fill=c)
        draw.text((x0 + 8, y0 + th + 18), f"{r['vertical'][:24]}", fill=(180, 185, 195))

    canvas.save(sheet_path, quality=86)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    ap.add_argument("--label", default="")
    ap.add_argument("--matrix", type=Path, required=True)
    ap.add_argument("--set", default="dual_device_25")
    ap.add_argument("--only", default="", help="Comma-separated package filter")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    matrix = json.loads(args.matrix.read_text())
    apps = list(matrix[args.set])
    if args.only:
        want = {p.strip() for p in args.only.split(",") if p.strip()}
        if not want or any(not any(w == a["package"] or w.lower() == a["name"].lower() for a in apps) for w in want):
            ap.error("unknown or empty --only selection")
        apps = [a for a in apps if a["package"] in want or a["name"].lower() in {w.lower() for w in want}]
    if args.limit > 0:
        apps = apps[: args.limit]
    if not apps:
        ap.error("no selected applications")

    args.out.mkdir(parents=True, exist_ok=True)
    dev = OhDevice(args.hdc, args.serial)
    results = []
    t_all = time.monotonic()

    for i, app in enumerate(apps, 1):
        print(f"[{i}/{len(apps)}] {app['name']} ({app['package']}) ...", flush=True)
        r = run_app_journey(dev, app, args.out)
        results.append(r)
        print(
            f"  -> {r['verdict']} | launch={r['steps'].get('launch', {}).get('seconds')}s "
            f"std={r['steps'].get('first_draw', {}).get('stddev')} "
            f"scroll={r['steps'].get('interact', {}).get('scroll_rms_diff')} "
            f"tap={r['steps'].get('interact', {}).get('tap_rms_diff')} "
            f"ret={r['steps'].get('bg_fg_return', {}).get('in_front')} "
            f"faults={len(r.get('faults', []))} | {r['why']}",
            flush=True,
        )
        # Incremental save after every app
        counts: dict[str, int] = {}
        for item in results:
            counts[item["verdict"]] = counts.get(item["verdict"], 0) + 1
        summary = {
            "run_id": args.run_id,
            "label": args.label or args.serial,
            "set": args.set,
            "planned": [app["package"] for app in apps],
            "elapsed_s": round(time.monotonic() - t_all, 1),
            "counts": counts,
            "apps": results,
        }
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")

    label = args.label or args.serial
    sheet = args.out / f"contact_sheet_{label}.jpg"
    build_contact_sheet(results, args.out, f"HK1000 Full-Feature Journey ({label}) - {counts}", sheet)
    print(f"\nDONE ({round(time.monotonic() - t_all, 1)}s): {json.dumps(counts)}", flush=True)
    print(f"Contact sheet: {sheet}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
