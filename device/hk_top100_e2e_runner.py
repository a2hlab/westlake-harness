#!/usr/bin/env python3
"""hk_top100_e2e_runner.py -- Hardened L3+L4 End-to-End Validator for Hong Kong Top-100 Apps.

Builds on `hk1000_journey.py`, `l4_oracles.py`, and `l4_functional_journeys.py` to deliver
high-confidence, fail-closed, resumable end-to-end verification across the official HK Top-100
corpus (`$WORKSPACES/source-closure/inputs/corpus-hk/hk-top1000.csv`):

  - Automatic arm64 split-aware installation from `corpus-hk/dl` (`.apk` / `.xapk` / `.apkm`)
    via `bm install -p`, without deleting existing user app data.
  - Continuous background streamed `hilog` capture per app (zero ring-buffer wrap blind spots)
    plus `/data/log/faultlog/{temp,faultlogger}` tombstone scanning.
  - OHOS native permission auto-grant (`com.ohos.permissionmanager`) + EN/TC/SC onboarding &
    consent modal dismissal.
  - Multi-step interactive L4 exploration (ViewTree-guided & visual CTA taps, feed scroll,
    distinct tab/card/search/back actions, optional 3-frame video motion & SA 3009 RUNNING audio).
  - Full 99%-confidence fail-closed oracles: `detect_poison_viewtree`, `detect_window_clip`,
    PID continuity (`same_pid`), BG->FG lifecycle return, and honest policy/blocker attribution.
  - Incremental resumable scorecard (`hk_top100_scorecard.json`), Markdown report, and labeled
    visual contact sheets (`contact_sheet_*.jpg`) for human/agent screenshot audit.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hk1000_journey as hk  # noqa: E402
import l4_confidence as l4_conf  # noqa: E402
import l4_functional_journeys as l4j  # noqa: E402
import l4_ocr  # noqa: E402
import l4_oracles as oracles  # noqa: E402

CORPUS_DIR = hk.CORPUS_DIR
DEFAULT_CSV = CORPUS_DIR / "hk-top1000.csv"
DEFAULT_DL_JSON = CORPUS_DIR / "downloads-hk.json"
DEFAULT_DL_DIR = CORPUS_DIR / "dl"

CONFLICTING_32BIT_SPLIT_RE = re.compile(
    r"(^|[._-])(armeabi|armeabi_v7a|armeabi-v7a|x86|mips)([._-]|$)", re.I
)

CONSENT_RX = (
    r"^(agree|accept|allow|continue|get started|start|next|ok|okay|got it|i agree|"
    r"accept all|allow all|skip|not now|no thanks|later|maybe later|dismiss|close|"
    r"continue as guest|browse as guest|skip for now|enter|let'?s go|done|"
    r"yes,?\s*i\s*am\s*18(\s*or\s*older)?|i\s*am\s*18(\s*or\s*older)?|"
    r"同意|接受|允許|允许|繼續|继续|開始|开始|知道了|好的|確定|确定|跳過|跳过|"
    r"暫不|暂不|稍後|稍后|稍後再說|以后再说|關閉|关闭|下一步|立即體驗|立即体验|"
    r"先逛逛|遊客模式|游客模式|同意並繼續|同意并继续|我同意|已滿18|已满18)$"
)

# Safe OCR bounding-box CTA patterns for ViewTree-blind onboarding/consent/permission dialogs
# (Flutter, RN, Compose, GLES, CJK privacy modals, OHOS permission cards).
# Strictly excludes login bypass, CAPTCHA, subscriptions/trials, and destructive actions.
OCR_CTA_DISMISS_RX = (
    r"^(agree|accept|accept all|accept\s*&\s*continue|agree\s*&\s*continue|agree and continue|"
    r"allow|allow all|while using the app|only while using the app|continue|continue without account|"
    r"continue as guest|browse as guest|get started|got it|next|skip|skip for now|not now|"
    r"no thanks|maybe later|later|ok|okay|let'?s go|start now|confirm|"
    r"同意并继续|同意並繼續|同意|接受|允许|允許|仅使用期间允许|僅使用期間允許|始终允许|始終允許|"
    r"继续|繼續|下一步|跳过|跳過|知道了|好的|立即体验|立即體驗|先逛逛|暂不|暫不|稍后|稍後|开始|開始)$"
)

OCR_CTA_DENY_RX = (
    r"(free trial|subscribe|premium|upgrade|pro|buy|purchase|pay|billing|per week|per month|"
    r"sign in|log in|login|register|sign up|create account|delete|uninstall|logout|log out|"
    r"human|captcha|robot|verify|cancel|decline|reject|don'?t allow|deny|禁止|取消|退出|关闭|關閉)"
)

OCR_NAV_CTA_RX = (
    r"^(search|explore|discover|home|browse|trending|popular|categories|library|news|shop|"
    r"play|games|videos|shorts|music|maps|settings|menu|"
    r"搜索|搜尋|发现|發現|首页|首頁|分类|分類|热门|熱門|推荐|推薦|广场|廣場|我的|设置|設定)$"
)

LOGIN_GATE_RE = re.compile(
    r"\b(sign in|log in|login|create account|create new account|register|sign up|"
    r"continue with google|continue with email|continue with phone|enter your phone|"
    r"enter your email|phone number|password|verification code|"
    r"log in with instagram|use without a profile|welcome to whatsapp|welcome to discord)\b|"
    r"登錄|登录|登入|註冊|注册|手機號碼|手机号码|驗證碼|验证码|密碼|密码|建立帳戶|创建账号|使用手機號|微信登錄|微信登录",
    re.I,
)

POLICY_BLOCK_RE = re.compile(
    r"(play integrity|device is not certified|uncertified device|rooted device|"
    r"rootdetectionsecurityexception|security policy violation:\s*s=root|"
    r"your device is not supported|device is not supported|"
    r"check that google play is enabled|google play is (not )?enabled|"
    r"get .* from google play|install .* from google play|app not licensed|google play licensing|"
    r"download failed because the resources could not be found|"
    r"widevine|drm error|not available in your (country|region)|unavailable in your region|"
    r"geo.?blocked|region (is )?not supported|service unavailable in your area|"
    r"update required|this version is no longer supported|please update .* to continue|"
    r"update your .* app|please update app to latest version|version .* is out of date|"
    r"your version is too old|the new version has been released|the new version is now available|"
    r"released a major new update|update needed!|version outdated|update to continue playing|"
    r"version update found|new version update|a new update is now available|new update available|"
    r"upgrade alert|a new version of the game is available|please update the game|"
    r"please update to the latest version|update the app to continue|please download the latest version|"
    r"needs an update|go to update|update to play|"
    r"will be shut down on|has been shut down|service has been discontinued|"
    r"confirm you are a human|verify you are a human|press\s*&\s*hold to confirm.*human|human verification|"
    r"liapp alert|"
    r"當前地區不支援|当前地区不支持|暫不支援您所在的地區|版本過舊|需要更新|"
    r"有新版本可用|請更新到最新版本|请更新到最新版本|"
    r"새로운 버전의 앱이 있습니다|업데이트 후 이용)",
    re.I,
)

RASP_POLICY_CRASH_RE = re.compile(
    r"(RootDetectionSecurityException|Security policy violation:\s*s=root)",
    re.I,
)


def check_zygote_gms_d2_ready(dev: l4j.FunctionalDevice) -> tuple[bool, str]:
    """Verify running zygote matches the bound /system/bin/app_process64 and has gms_d2=true.

    Guards against silent post-reboot drift where overlay files are re-bound on disk
    while an older pre-overlay zygote process is still alive (running with gms_d2=false).
    """
    z_raw = dev.shell("pidof zygote", timeout=10)
    zpids = [int(tok) for tok in z_raw.split() if tok.isdigit()]
    if not zpids:
        return False, "zygote not running"
    # Parent zygote always has the lowest PID even if a transient fork child briefly shares its name.
    zpid = min(zpids)
    raw = dev.shell(
        f"stat -L -c '%i %s' /proc/{zpid}/exe /system/bin/app_process64 2>&1; "
        "echo PROP=$(cat /data/service/el1/public/zygote/props/persist.oh.adapter.gms_d2 2>/dev/null)",
        timeout=10,
    )
    prop = ""
    stats: list[tuple[str, str]] = []
    for ln in raw.splitlines():
        s = ln.strip()
        if s.startswith("PROP="):
            prop = s[5:].strip().lower()
        else:
            parts = s.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                stats.append((parts[0], parts[1]))
    if prop != "true":
        return False, f"persist.oh.adapter.gms_d2 prop={prop!r} (expected 'true')"
    if len(stats) < 2:
        return False, f"unable to stat zygote exe vs /system/bin/app_process64 (zpid={zpid})"
    if stats[0] != stats[1]:
        return (
            False,
            f"stale zygote pid={zpid} exe={stats[0][0]}/{stats[0][1]}B != "
            f"bound /system/bin/app_process64={stats[1][0]}/{stats[1][1]}B (restart zygote!)",
        )
    return True, f"zpid={zpid} inode={stats[0][0]} size={stats[0][1]}B gms_d2=true"


def ensure_display_snapshot_ready(
    dev: l4j.FunctionalDevice,
    max_recoveries: int = 2,
    sleep_fn: Any = time.sleep,
) -> tuple[bool, str]:
    """Verify OHOS RenderService snapshot_display works and screen is awake.

    After mid-wave com.ohos.sceneboard crashes/restarts under heavy bundle churn,
    OHOS RenderService can leave RSLogicalDisplayNode contentRect uninitialized
    (GetRowDataSizeByPixelFormat rowDataSize overflowed), causing every subsequent
    snapshot_display call to fail (missing_file). Restarting com.ohos.sceneboard
    and waking/unlocking the display cleanly re-initializes the logical display node.
    """
    probe_cmd = (
        "power-shell wakeup >/dev/null 2>&1; "
        "power-shell timeout -o 86400000 >/dev/null 2>&1; "
        "rm -f /data/local/tmp/wl_snap_probe.jpeg; "
        "snapshot_display -f /data/local/tmp/wl_snap_probe.jpeg >/dev/null 2>&1 && "
        "rm -f /data/local/tmp/wl_snap_probe.jpeg && echo SNAP_OK || echo SNAP_FAIL"
    )
    for attempt in range(max_recoveries + 1):
        out = dev.shell(probe_cmd, timeout=15)
        if "SNAP_OK" in out:
            return True, "snapshot_ok" if attempt == 0 else f"recovered_after_{attempt}_sceneboard_restart"
        if attempt >= max_recoveries:
            break
        scb_raw = dev.shell("pidof com.ohos.sceneboard", timeout=10)
        scb_pids = [tok for tok in scb_raw.split() if tok.isdigit()]
        if scb_pids:
            dev.shell(f"kill -9 {' '.join(scb_pids)} >/dev/null 2>&1", timeout=10)
        sleep_fn(5.0)
        dev.shell(
            "power-shell wakeup >/dev/null 2>&1; "
            "power-shell timeout -o 86400000 >/dev/null 2>&1; "
            "uinput -T -m 540 2000 540 500 200 >/dev/null 2>&1",
            timeout=15,
        )
        sleep_fn(1.5)
    return False, f"snapshot_display failed after {max_recoveries} sceneboard recovery attempts"


def has_visual_interaction(inter: dict[str, Any], min_rms: float = 1.5) -> bool:
    """Return True when scroll/tap1/tap2 produced a visible frame delta above idle drift."""
    diffs = [
        float(inter.get("diff_scroll") or 0.0),
        float((inter.get("tap1") or {}).get("rms_diff") or 0.0),
        float((inter.get("tap2") or {}).get("rms_diff") or 0.0),
    ]
    idle_drift = float(inter.get("idle_drift_rms") or 0.0)
    vt_changed = bool(inter.get("vt_changed"))
    if idle_drift >= 3.0 and not vt_changed:
        # Cap idle_drift baseline at 18.0 so rich auto-playing hero carousels/video feeds
        # (idle_drift ~30-50, real scroll ~25-35) are not misclassified as tiny spinners.
        return max(diffs) >= max(min_rms, min(idle_drift, 18.0) * 1.35)
    return max(diffs) >= min_rms

EXIT_TAP_RE = re.compile(
    r"^(close|exit|quit|cancel|no,?\s*i\s*am\s*under\s*18|under\s*18|關閉|关闭|退出|取消|未滿18|未满18)$",
    re.I,
)

LEGAL_OR_CMP_LINK_RE = re.compile(
    r"(privacy\s*policy|terms\s+of\s+(?:use|service)|terms\s*&\s*conditions|user\s*agreement|"
    r"manage\s+(?:our\s+)?partners|learn\s+more|do\s+not\s+(?:share\s+or\s+)?sell|"
    r"管理(?:我们|我們)?的合作商|选择合作商|選擇合作商|隐私政策|隱私政策|隐私权政策|隱私權政策|"
    r"用户协议|用戶協議|服务条款|服務條款|《[^》]{1,12}(?:协议|協議|条款|條款|隐私|隱私)》)",
    re.I,
)

MEDIA_GENRE_HINTS = (
    "spotify", "douyin", "drama", "short", "bigo", "joox", "iqiyi", "kkbox",
    "apple.android.music", "bilibili", "mytvsuper", "youtube", "qqlive", "viu",
    "twitch", "disney", "netflix", "poppo", "audible", "shorttv", "flickreels",
    "freereels", "blink.drama", "storymatrix", "newleaf",
)


def content_stddev(shot: Path) -> float:
    """Stddev strictly inside the app content region (excluding status bar & bottom gesture pill)."""
    if not shot.exists():
        return 0.0
    try:
        with Image.open(shot) as im:
            g = im.convert("L")
            w, h = g.size
            y0 = int(h * 0.055)
            y1 = int(h * 0.955)
            crop = g.crop((0, y0, w, max(y0 + 1, y1)))
            px = list(crop.get_flattened_data()) if hasattr(crop, "get_flattened_data") else list(crop.getdata())
            if not px:
                return 0.0
            mean = sum(px) / len(px)
            var = sum((p - mean) ** 2 for p in px) / len(px)
            return round(math.sqrt(var), 2)
    except Exception:
        return 0.0


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def select_install_splits(apk_names: list[str]) -> list[str]:
    apks = [n for n in apk_names if n.lower().endswith(".apk")]
    has_arm64 = any("arm64" in n.lower() for n in apks)
    selected: list[str] = []
    for name in sorted(apks):
        low = Path(name).name.lower()
        if has_arm64 and "arm64" not in low and CONFLICTING_32BIT_SPLIT_RE.search(low):
            continue
        selected.append(name)
    return selected


def to_hdc_host_path(hdc: str, p: Path) -> str:
    real = str(p.resolve())
    if os.name != "nt" and hdc.endswith(".exe"):
        r = subprocess.run(["wslpath", "-w", real], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return real


def send_file_abs(dev: l4j.FunctionalDevice, local: Path, remote: str, timeout: int = 120) -> tuple[bool, str]:
    host_p = to_hdc_host_path(dev.hdc, local)
    try:
        r = subprocess.run(
            dev.base + ["file", "send", host_p, remote],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
        ok = r.returncode == 0 and "Fail" not in (r.stdout + r.stderr)
        return ok, (r.stdout + " " + r.stderr).strip()[:200]
    except subprocess.TimeoutExpired:
        return False, f"TIMEOUT({timeout}s)"


def find_artifact(pkg: str, dl_meta: dict[str, Any], dl_dir: Path) -> Path | None:
    entry = dl_meta.get(f"hk-{pkg}") or {}
    fname = entry.get("download", "")
    if fname:
        cand = dl_dir / fname
        if cand.exists():
            return cand
    if dl_dir.exists():
        for ext in ("@play.xapk", "@arm64-v8a.xapk", "@play.apk", "@arm64-v8a.apk"):
            c = dl_dir / f"{pkg}{ext}"
            if c.exists():
                return c
        matches = sorted(dl_dir.glob(f"{pkg}@*"))
        if matches:
            return matches[0]
    return None


def install_succeeded(output: str) -> bool:
    return re.fullmatch(r"install bundle successfully\.?", output.strip(), re.I) is not None


def is_installed(dev: l4j.FunctionalDevice, pkg: str) -> bool:
    return hk.package_present(dev, pkg) is True


def ensure_installed(
    dev: l4j.FunctionalDevice,
    pkg: str,
    dl_meta: dict[str, Any],
    dl_dir: Path,
) -> dict[str, Any]:
    present = hk.package_present(dev, pkg)
    if present is None:
        return {"status": "query_failed", "ok": False, "detail": "BMS package state unknown"}
    if present:
        return {"status": "already_installed", "ok": True, "detail": "present_in_bms"}

    art = find_artifact(pkg, dl_meta, dl_dir)
    if not art or not art.exists():
        return {"status": "missing_artifact", "ok": False, "detail": f"no file in {dl_dir}"}

    remote_dir = f"/data/local/tmp/hk_inst_{re.sub(r'[^a-zA-Z0-9_]', '_', pkg)}"
    dev.shell(f"rm -rf {remote_dir} && mkdir -p {remote_dir}", timeout=15)
    t0 = time.monotonic()
    tmp_dir: Path | None = None
    try:
        apks_to_push: list[Path] = []
        if art.suffix.lower() == ".apk":
            apks_to_push = [art]
        else:
            # .xapk / .apkm archive
            tmp_dir = Path(tempfile.mkdtemp(prefix="hk_xapk_"))
            with zipfile.ZipFile(art, "r") as zf:
                names = select_install_splits(zf.namelist())
                if not names:
                    return {"status": "bad_archive", "ok": False, "detail": f"no .apk inside {art.name}"}
                for idx, member in enumerate(names):
                    safe_name = f"{idx:02d}_{Path(member).name}"
                    dst = tmp_dir / safe_name
                    with zf.open(member) as src, open(dst, "wb") as out_f:
                        shutil.copyfileobj(src, out_f)
                    apks_to_push.append(dst)

        for idx, apk in enumerate(apks_to_push):
            rname = f"s{idx:02d}_{re.sub(r'[^a-zA-Z0-9._-]', '_', apk.name)}"
            ok_send, msg = send_file_abs(dev, apk, f"{remote_dir}/{rname}", timeout=180)
            if not ok_send:
                return {
                    "status": "push_failed",
                    "ok": False,
                    "artifact": art.name,
                    "detail": f"send {apk.name}: {msg}",
                }

        install_out = dev.shell(f"bm install -p {remote_dir} 2>&1", timeout=180)
        ok_inst = install_succeeded(install_out)
        retried = not ok_inst and "install internal error" in install_out.lower()
        if retried:
            # Transient OHOS BMS/installs internal lock during back-to-back wave installs: retry once.
            time.sleep(3.0)
            install_out = dev.shell(f"bm install -p {remote_dir} 2>&1", timeout=180)
            ok_inst = install_succeeded(install_out)
        if ok_inst:
            # Let OHOS installs/BMS settle APK cluster timestamps & dexopt dirs before first cold launch.
            time.sleep(4.0)
        return {
            "status": "installed" if ok_inst else "install_failed",
            "cleanup_id": hk.fresh_install_id(dev, pkg) if ok_inst and not retried else None,
            "ok": ok_inst,
            "artifact": art.name,
            "splits": len(apks_to_push),
            "seconds": round(time.monotonic() - t0, 1),
            "detail": install_out.strip().splitlines()[-1][:200] if install_out.strip() else "empty_output",
        }
    except Exception as exc:
        return {"status": "install_exception", "ok": False, "artifact": art.name, "detail": str(exc)[:200]}
    finally:
        dev.shell(f"rm -rf {remote_dir}", timeout=15)
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


def check_new_faultlogs(dev: l4j.FunctionalDevice, pkg: str, marker: str) -> list[str]:
    cmd = (
        f"find /data/log/faultlog/temp /data/log/faultlog/faultlogger -newer {marker} -type f 2>/dev/null"
    )
    out = dev.shell(cmd, timeout=12)
    hits: list[str] = []
    for path in out.splitlines():
        path = path.strip()
        if not path:
            continue
        base = Path(path).name
        if base.startswith("stacktrace-"):
            # Skip non-fatal debuggerd samples unless they contain fatal signal
            head = dev.shell(f"head -n 20 '{path}' 2>/dev/null", timeout=8)
            if "SIGUSR1" in head or "debuggerd signal" in head:
                continue
        if pkg in base:
            head = dev.shell(f"head -n 16 '{path}' 2>/dev/null", timeout=8)
            m = re.search(r"Reason:(.*)", head)
            hits.append(f"{base}: {m.group(1).strip()[:100] if m else 'crash'}")
            continue
        head = dev.shell(f"head -n 16 '{path}' 2>/dev/null", timeout=8)
        if f"Process name:{pkg}" in head or f"Module name:{pkg}" in head or f"Cmdline: {pkg}" in head:
            m = re.search(r"Reason:(.*)", head)
            hits.append(f"{base}: {m.group(1).strip()[:100] if m else 'crash'}")
    return hits


def pick_distinct_vt_targets(
    views: list[dict[str, Any]], width: int, height: int, used_xy: list[tuple[int, int]]
) -> list[tuple[int, int, str]]:
    """Rank safe, non-destructive, spatially distinct clickable targets from ViewTree."""
    cands: list[tuple[int, int, int, str]] = []
    for v in views:
        txt = (v.get("text") or "").strip()
        vid = (v.get("id") or "").strip()
        if hk.DENY_RE.search(txt) or hk.DENY_RE.search(vid) or EXIT_TAP_RE.match(txt) or LEGAL_OR_CMP_LINK_RE.search(txt):
            continue
        cx = v["x"] + v["w"] // 2
        cy = v["y"] + v["h"] // 2
        if not (24 <= cx <= width - 24 and 110 <= cy <= height - 70):
            continue
        if any(abs(cx - ux) < 70 and abs(cy - uy) < 70 for ux, uy in used_xy):
            continue
        if not v.get("clickable") and not txt:
            continue
        # Score: prefer navigation tabs / search / explore / primary action CTAs / content cards
        score = 10
        if v.get("clickable"):
            score += 30
        if re.search(r"(search|explore|discover|home|browse|trend|popular|tab|search_bar|menu|category|搜索|搜尋|發現|发现|首頁|首页|分類|分类)", txt + " " + vid, re.I):
            score += 40
        elif re.search(r"(edittext|search)", v.get("cls", ""), re.I):
            score += 35
        elif re.match(r"^(get started|continue|start|next|skip|agree|accept|ok|got it|开始|開始|继续|繼續|下一步|跳过|跳過)$", txt, re.I):
            score += 32
        elif cy >= int(height * 0.80):
            # Bottom nav tab!
            score += 25
        elif int(height * 0.22) <= cy <= int(height * 0.72) and v["w"] >= 180 and v["h"] >= 60:
            # Main content card or CTA button
            score += 20
        if not v.get("clickable") and (re.search(r"\blogo\b", txt, re.I) or len(txt) > 40):
            score -= 20
        label = f"vt:{(txt or vid or v.get('cls', ''))[:28]}"
        cands.append((score, cx, cy, label))

    cands.sort(key=lambda t: (-t[0], t[2], t[1]))
    picked: list[tuple[int, int, str]] = []
    for _, cx, cy, label in cands:
        if any(abs(cx - px) < 90 and abs(cy - py) < 90 for px, py, _ in picked):
            continue
        picked.append((cx, cy, label))
        if len(picked) >= 4:
            break
    return picked


def filter_app_hilog(raw_log: Path, pkg: str, pid: int | None) -> tuple[str, dict[str, list[str]], list[str]]:
    if not raw_log.exists():
        return "", {}, []
    text = raw_log.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if pid is None:
        # Infer PID even if app crashed before first pid_of poll!
        pat_spawn = re.compile(rf"spawned pname_{re.escape(pkg)}, pid_(\d+)|Process: {re.escape(pkg)}, PID: (\d+)")
        for ln in lines:
            m = pat_spawn.search(ln)
            if m:
                pid = int(m.group(1) or m.group(2))
                break
    pid_s = f" {pid} " if pid else None
    app_lines: list[str] = []
    gms_d2_lines: list[str] = []
    in_app_stack = False
    suppressed_spam = 0
    for ln in lines:
        is_app = (pid_s is not None and pid_s in ln) or (pkg in ln)
        if is_app:
            if (
                "PackageParser: Unknown element under" in ln
                or "PackageParsing: Unknown element under" in ln
                or "GetAppProvisionInfo failed" in ln
            ):
                suppressed_spam += 1
                continue
            app_lines.append(ln)
            if (
                "FATAL EXCEPTION" in ln
                or "AndroidRuntime" in ln
                or "OhZygote" in ln
                or "Exception:" in ln
                or "Fatal signal" in ln
            ):
                in_app_stack = True
        elif in_app_stack and ("\tat " in ln or "Caused by:" in ln or "AndroidRuntime:" in ln):
            app_lines.append(ln)
        else:
            in_app_stack = False
        if any(tok in ln for tok in ("Foreign PM caller", "UNSUPPORTED_CROSS_UID", "Observer permission", "GmsProviderRuntime", "D2ObserverRuntime", "OH_D2")):
            if len(gms_d2_lines) < 20:
                gms_d2_lines.append(ln[:220])

    if suppressed_spam:
        app_lines.insert(0, f"[harness] suppressed {suppressed_spam} noisy PackageParser/GetAppProvisionInfo lines")
    joined = "\n".join(app_lines)
    errs = hk.scan_hilog(joined)
    # Also explicitly check OhZygote child fatal throw
    for ln in app_lines:
        if "OhZygote: child: ActivityThread.main threw" in ln or "FATAL EXCEPTION" in ln:
            errs.setdefault("FATAL_EXCEPTION", []).append(ln.strip()[:220])
            break
    return joined, errs, gms_d2_lines


def run_hk_app_e2e(
    dev: l4j.FunctionalDevice,
    row: dict[str, str],
    dl_meta: dict[str, Any],
    dl_dir: Path,
    out_root: Path,
    *,
    auto_install: bool = True,
    use_ocr: bool = True,
    ocr_url: str = "",
) -> dict[str, Any]:
    rank = int(row["rank"])
    pkg = row["appId"].strip()
    title = row["title"].strip()
    app_dir = out_root / f"{rank:03d}_{pkg}"
    app_dir.mkdir(parents=True, exist_ok=True)
    marker = "/data/local/tmp/hk100_marker"

    res: dict[str, Any] = {
        "rank": rank,
        "package": pkg,
        "title": title,
        "timestamp_utc": utc_now(),
        "verdict": "FAIL",
        "why": "",
        "steps": {},
    }

    # 0. Ensure installed
    if auto_install:
        inst = ensure_installed(dev, pkg, dl_meta, dl_dir)
    else:
        present = hk.package_present(dev, pkg)
        inst = {"status": {True: "already_installed", False: "not_installed", None: "query_failed"}[present],
                "ok": present is True}
    res["install"] = inst
    if not inst.get("ok"):
        res["verdict"] = "FAIL_INSTALL"
        res["why"] = f"install failed: {inst.get('status')} ({inst.get('detail', '')[:120]})"
        (app_dir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    ability = dev.resolve_main_ability(pkg)
    res["main_ability"] = ability
    if not ability:
        res["verdict"] = "FAIL_INSTALL"
        res["why"] = "installed in BMS but main ability unresolved"
        (app_dir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    # 1. Clean slate + start live streamed hilog
    dev.shell(
        f"aa force-stop {pkg} >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; "
        f"power-shell setmode 602 >/dev/null 2>&1; touch {marker}; hilog -r >/dev/null 2>&1",
        timeout=15,
    )
    time.sleep(0.6)

    raw_hilog_path = app_dir / "hilog_stream.log"
    hilog_f = open(raw_hilog_path, "wb")
    hilog_proc = subprocess.Popen(
        dev.base + ["shell", "hilog"],
        stdin=subprocess.DEVNULL,
        stdout=hilog_f,
        stderr=subprocess.STDOUT,
    )

    pid: int | None = None
    aid: int | None = None
    early_crash_why: str = ""
    all_vt: list[str] = []
    is_login_gated = False
    is_policy_blocked = False
    policy_m = None
    try:
        # 2. Cold launch + permission auto-grant + wait for non-blank first render
        t0 = time.monotonic()
        start_out = dev.shell(f"aa start -b '{pkg}' -a '{ability}' 2>&1", timeout=15)
        if ("10106102" in start_out) or ("10108101" in start_out):
            # Screen locked or transient com.ohos.sceneboard restart: wake/unlock & retry launch once.
            dev.shell(
                "power-shell wakeup >/dev/null 2>&1; "
                "power-shell timeout -o 86400000 >/dev/null 2>&1; "
                "uinput -T -m 540 2000 540 500 200 >/dev/null 2>&1",
                timeout=15,
            )
            time.sleep(2.5)
            ensure_display_snapshot_ready(dev, max_recoveries=1)
            start_out = dev.shell(f"aa start -b '{pkg}' -a '{ability}' 2>&1", timeout=15)
        in_front = False
        for _ in range(14):
            time.sleep(1.2)
            dev.allow_oh_permission_dialogs(max_dialogs=2)
            pid = pid or dev.pid_of(pkg)
            fg_pkg, fg_id = dev.foreground_info()
            if fg_pkg == pkg:
                in_front = True
                aid = fg_id
            if pid and in_front:
                break
        launch_s = round(time.monotonic() - t0, 1)
        res["steps"]["launch"] = {
            "pid": pid,
            "ability_id": aid,
            "in_front": in_front,
            "seconds": launch_s,
            "aa_start": start_out.strip()[:160],
        }

        if not pid:
            time.sleep(1.5)
            early_crash_why = f"process did not start ({start_out.strip()[:100]})"
        else:
            shot1 = app_dir / "01_launch.jpeg"
            std1 = 0.0
            views1: list[dict[str, Any]] = []
            for attempt in range(5):
                time.sleep(2.2)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                if dev.pid_of(pkg) is None:
                    break
                fg_pkg, fg_id = dev.foreground_info()
                if fg_pkg == pkg and fg_id:
                    aid = fg_id
                ok, _ = dev.screenshot(shot1)
                std1 = content_stddev(shot1) if ok else 0.0
                views1 = dev.dump_view_tree(aid)
                if std1 >= 5.0 and (views1 or attempt >= 2):
                    break

            alive_draw = dev.pid_of(pkg) is not None
            fg_draw, aid_draw = dev.foreground_info()
            if fg_draw == pkg and aid_draw:
                aid = aid_draw
            vt1 = hk.extract_vt_texts(views1, 25)
            clip1 = oracles.detect_window_clip(shot1)
            res["steps"]["first_draw"] = {
                "alive": alive_draw,
                "in_front": fg_draw == pkg,
                "fg_pkg": fg_draw,
                "stddev": std1,
                "non_blank": std1 >= 5.0,
                "vt_count": len(views1),
                "vt_texts": vt1[:12],
                "clip_info": clip1,
            }

            if not alive_draw:
                early_crash_why = "process died before first draw"
            else:
                # 3. Consent / onboarding / permission dismissal (EN + TC + SC; ViewTree first, RapidOCR bbox fallback)
                dismissed: list[str] = []
                cur_views = views1
                cur_shot_for_consent = shot1
                for c_step in range(4):
                    cur_vt_joined = " | ".join(hk.extract_vt_texts(cur_views, 25))
                    if POLICY_BLOCK_RE.search(cur_vt_joined):
                        break
                    btn = dev.find_vt(cur_views, text_rx=CONSENT_RX, min_y=80)
                    if btn:
                        dev.tap(*l4j.center_of(btn))
                        dismissed.append((btn.get("text") or "")[:24])
                    elif use_ocr and cur_shot_for_consent.exists():
                        ocr_boxes, _ = l4_ocr.extract_ocr_boxes(cur_shot_for_consent, ocr_url=ocr_url)
                        ocr_joined = l4_ocr.normalize_nospace(" | ".join(b["text"] for b in ocr_boxes))
                        if l4_ocr.OCR_POLICY_WALL_RE.search(ocr_joined) or l4_ocr.OCR_PAYWALL_ONLY_RE.search(ocr_joined):
                            break
                        # If a privacy/terms checkbox sits directly above the consent button, tick it first
                        chk_box = l4_ocr.find_ocr_box(
                            None,
                            r"(本人同意|i have read and agree|i agree to the|read and agree)",
                            deny_pattern=OCR_CTA_DENY_RX,
                            min_y=int(dev.height * 0.45),
                            max_y=int(dev.height * 0.90),
                            prefer="bottom",
                            boxes=ocr_boxes,
                        )
                        if chk_box and c_step == 0:
                            # Tap near left edge of the checkbox row (checkbox circle/box)
                            chk_x = max(48, int(chk_box["bbox"][0]) - 28)
                            dev.tap(chk_x, chk_box["cy"])
                            time.sleep(0.5)
                        ocr_btn = l4_ocr.find_ocr_box(
                            None,
                            OCR_CTA_DISMISS_RX,
                            deny_pattern=OCR_CTA_DENY_RX,
                            min_x=24,
                            max_x=dev.width - 24,
                            min_y=int(dev.height * 0.12),
                            max_y=int(dev.height * 0.95),
                            prefer="bottom",
                            boxes=ocr_boxes,
                        )
                        if not ocr_btn:
                            break
                        dev.tap(ocr_btn["cx"], ocr_btn["cy"])
                        dismissed.append(f"ocr:{ocr_btn['text'][:20]}")
                    else:
                        break
                    time.sleep(1.8)
                    dev.allow_oh_permission_dialogs(max_dialogs=2)
                    fg_c, aid_c = dev.foreground_info()
                    if fg_c == pkg and aid_c:
                        aid = aid_c
                    cur_views = dev.dump_view_tree(aid)
                    if use_ocr:
                        step_shot = app_dir / f"01c_consent_{c_step + 1}.jpeg"
                        dev.screenshot(step_shot)
                        cur_shot_for_consent = step_shot

                shot2 = app_dir / "02_ready.jpeg"
                dev.screenshot(shot2)
                std2 = content_stddev(shot2)
                diff_consent = l4j.region_rms_diff(shot1, shot2) or 0.0
                vt2 = hk.extract_vt_texts(cur_views, 25)
                # Idle-drift baseline (1.6s no-input check to distinguish self-animating loaders/progress bars).
                # If the first check catches a large one-time splash->home transition (rms>=20), take one
                # post-settle idle pair (02b_idle -> 02c_idle2) so settled apps aren't penalized by load-in.
                time.sleep(1.6)
                shot2b = app_dir / "02b_idle.jpeg"
                dev.screenshot(shot2b)
                idle_drift_rms = l4j.region_rms_diff(shot2, shot2b) or 0.0
                idle_ref_shot = shot2b if shot2b.exists() else shot2
                if idle_drift_rms >= 20.0:
                    time.sleep(1.5)
                    shot2c = app_dir / "02c_idle2.jpeg"
                    dev.screenshot(shot2c)
                    if shot2c.exists():
                        idle_drift_rms = l4j.region_rms_diff(shot2b, shot2c) or 0.0
                        idle_ref_shot = shot2c
                res["steps"]["consent"] = {
                    "dismissed": dismissed,
                    "stddev": std2,
                    "rms_diff": diff_consent,
                    "idle_drift_rms": idle_drift_rms,
                    "vt_texts": vt2[:12],
                }

                # 4. Multi-step L4 interaction
                used_xy: list[tuple[int, int]] = []
                transitions = 0
                vt_changed = False
                if diff_consent >= 3.0:
                    transitions += 1

                # Action 1: Feed scroll
                dev.scroll_up()
                time.sleep(1.6)
                dev.allow_oh_permission_dialogs(max_dialogs=1)
                shot3 = app_dir / "03_after_scroll.jpeg"
                dev.screenshot(shot3)
                diff_scroll = l4j.region_rms_diff(idle_ref_shot, shot3) or 0.0
                fg_s, aid_s = dev.foreground_info()
                if fg_s == pkg and aid_s:
                    aid = aid_s
                views3 = dev.dump_view_tree(aid) if fg_s == pkg else []
                vt3 = hk.extract_vt_texts(views3, 25)
                if fg_s == pkg and set(vt3) != set(vt2):
                    vt_changed = True
                if fg_s == pkg and (diff_scroll >= 3.0 or set(vt3) != set(vt2)):
                    transitions += 1

                # Action 2: Safe ViewTree-guided tap (or OCR nav/dismiss CTA, visual CTA button, or safe center tap)
                targets = pick_distinct_vt_targets(views3 or cur_views, dev.width, dev.height, used_xy)
                if targets:
                    tx1, ty1, tap1_src = targets[0]
                else:
                    ocr_nav1 = None
                    if use_ocr and shot3.exists():
                        ocr_boxes3, _ = l4_ocr.extract_ocr_boxes(shot3, ocr_url=ocr_url)
                        ocr_nav1 = l4_ocr.find_ocr_box(
                            None,
                            OCR_CTA_DISMISS_RX,
                            deny_pattern=OCR_CTA_DENY_RX,
                            min_x=24, max_x=dev.width - 24,
                            min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.95),
                            prefer="bottom",
                            boxes=ocr_boxes3,
                        ) or l4_ocr.find_ocr_box(
                            None,
                            OCR_NAV_CTA_RX,
                            deny_pattern=OCR_CTA_DENY_RX,
                            min_x=24, max_x=dev.width - 24,
                            min_y=int(dev.height * 0.12), max_y=int(dev.height * 0.96),
                            prefer="bottom",
                            boxes=ocr_boxes3,
                        )
                    if ocr_nav1:
                        tx1, ty1, tap1_src = ocr_nav1["cx"], ocr_nav1["cy"], f"ocr:{ocr_nav1['text'][:22]}"
                    else:
                        vis = (
                            l4j.find_visual_button(shot3, "blue")
                            or l4j.find_visual_button(shot3, "green")
                            or l4j.find_visual_button(shot3, "orange")
                        )
                        if vis:
                            tx1, ty1, tap1_src = vis[0], vis[1], "visual-cta"
                        else:
                            tx1, ty1, tap1_src = dev.width // 2, int(dev.height * 0.50), "fallback-mid"
                used_xy.append((tx1, ty1))
                dev.tap(tx1, ty1)
                time.sleep(2.4)
                dev.allow_oh_permission_dialogs(max_dialogs=2)
                shot4 = app_dir / "04_interact1.jpeg"
                dev.screenshot(shot4)
                diff_tap1 = l4j.region_rms_diff(shot3, shot4) or 0.0
                fg_t1, aid_t1 = dev.foreground_info()
                if fg_t1 == pkg and aid_t1:
                    aid = aid_t1
                views4 = dev.dump_view_tree(aid) if fg_t1 == pkg else []
                vt4 = hk.extract_vt_texts(views4, 25)
                if fg_t1 == pkg and set(vt4) != set(vt3):
                    vt_changed = True
                if fg_t1 == pkg and (diff_tap1 >= 3.0 or set(vt4) != set(vt3)):
                    transitions += 1

                # Action 3: Second distinct interactive step (if still in app)
                diff_tap2 = 0.0
                tap2_src = "skipped"
                fg_t2 = fg_t1
                vt5 = vt4
                shot5 = app_dir / "05_interact2.jpeg"
                if fg_t1 == pkg:
                    targets2 = pick_distinct_vt_targets(views4, dev.width, dev.height, used_xy)
                    if targets2:
                        tx2, ty2, tap2_src = targets2[0]
                        used_xy.append((tx2, ty2))
                        dev.tap(tx2, ty2)
                        time.sleep(2.2)
                        dev.allow_oh_permission_dialogs(max_dialogs=1)
                    else:
                        ocr_nav2 = None
                        if use_ocr and shot4.exists():
                            ocr_boxes4, _ = l4_ocr.extract_ocr_boxes(shot4, ocr_url=ocr_url)
                            cand_boxes4 = [
                                b for b in ocr_boxes4
                                if all(abs(b["cx"] - ux) >= 70 or abs(b["cy"] - uy) >= 70 for ux, uy in used_xy)
                            ]
                            ocr_nav2 = l4_ocr.find_ocr_box(
                                None,
                                OCR_CTA_DISMISS_RX,
                                deny_pattern=OCR_CTA_DENY_RX,
                                min_x=24, max_x=dev.width - 24,
                                min_y=int(dev.height * 0.14), max_y=int(dev.height * 0.95),
                                prefer="bottom",
                                boxes=cand_boxes4,
                            ) or l4_ocr.find_ocr_box(
                                None,
                                OCR_NAV_CTA_RX,
                                deny_pattern=OCR_CTA_DENY_RX,
                                min_x=24, max_x=dev.width - 24,
                                min_y=int(dev.height * 0.12), max_y=int(dev.height * 0.96),
                                prefer="bottom",
                                boxes=cand_boxes4,
                            )
                        if ocr_nav2:
                            tx2, ty2, tap2_src = ocr_nav2["cx"], ocr_nav2["cy"], f"ocr:{ocr_nav2['text'][:22]}"
                            used_xy.append((tx2, ty2))
                            dev.tap(tx2, ty2)
                            time.sleep(2.2)
                            dev.allow_oh_permission_dialogs(max_dialogs=1)
                        else:
                            tx2, ty2, tap2_src = int(dev.width * 0.72), int(dev.height * 0.90), "fallback-tab"
                            dev.tap(tx2, ty2)
                            time.sleep(2.0)
                    dev.screenshot(shot5)
                    diff_tap2 = l4j.region_rms_diff(shot4, shot5) or 0.0
                    fg_t2, aid_t2 = dev.foreground_info()
                    if fg_t2 == pkg and aid_t2:
                        aid = aid_t2
                    views5 = dev.dump_view_tree(aid) if fg_t2 == pkg else []
                    vt5 = hk.extract_vt_texts(views5, 25)
                    if fg_t2 == pkg and set(vt5) != set(vt4):
                        vt_changed = True
                    if fg_t2 == pkg and (diff_tap2 >= 3.0 or set(vt5) != set(vt4)):
                        transitions += 1

                # Optional media telemetry for audio/video apps
                av_info: dict[str, Any] = {}
                is_media = any(h in pkg.lower() for h in MEDIA_GENRE_HINTS)
                if is_media and fg_t2 == pkg:
                    f0, f1, f2 = app_dir / "av_f0.jpeg", app_dir / "av_f1.jpeg", app_dir / "av_f2.jpeg"
                    dev.screenshot(f0)
                    time.sleep(1.0)
                    dev.screenshot(f1)
                    audio = dev.audio_streams_snapshot(expected_pkg=pkg, expected_pid=pid)
                    time.sleep(1.0)
                    dev.screenshot(f2)
                    motion = oracles.check_temporal_video_motion([f0, f1, f2])
                    av_info = {
                        "motion": motion,
                        "audio": {
                            "active": audio["active"],
                            "running_streams": audio["running_streams"],
                            "hpae_verified": audio.get("hpae_verified", False),
                            "muted": audio.get("muted", False),
                        },
                    }

                pid_after_interact = dev.pid_of(pkg)
                post_shot = shot5 if shot5.exists() else shot4
                post_std = content_stddev(post_shot)
                vis_post = oracles.detect_visual_anomaly(post_shot)
                clip_post = vis_post.get("clip") or oracles.detect_window_clip(post_shot)
                res["steps"]["interact"] = {
                    "transitions": transitions,
                    "idle_drift_rms": idle_drift_rms,
                    "vt_changed": vt_changed,
                    "diff_scroll": diff_scroll,
                    "tap1": {"xy": [tx1, ty1], "src": tap1_src, "rms_diff": diff_tap1, "fg": fg_t1},
                    "tap2": {"src": tap2_src, "rms_diff": diff_tap2, "fg": fg_t2},
                    "alive": pid_after_interact is not None,
                    "same_pid": pid_after_interact == pid,
                    "post_content_stddev": post_std,
                    "vt_texts_post": vt5[:12],
                    "clip_post": clip_post,
                    "visual_anomaly_post": vis_post,
                    "av_info": av_info,
                }

                # 5. BG -> FG lifecycle return & same-PID continuity
                shot6 = app_dir / "06_bg_fg.jpeg"
                ret = l4j.bg_fg_check(dev, pkg, ability, pid, shot6)
                ret["content_stddev"] = content_stddev(shot6)
                if ret.get("in_front") and ret.get("alive") and ret["content_stddev"] < 5.0:
                    # Allow resumed activity window fade-in / re-draw to complete before failing blank
                    time.sleep(2.5)
                    dev.screenshot(shot6)
                    ret["content_stddev"] = content_stddev(shot6)
                ret["non_blank"] = ret["content_stddev"] >= 5.0
                ret_vis = oracles.detect_visual_anomaly(shot6)
                ret["visual_anomaly"] = ret_vis
                ret["clip"] = ret_vis.get("clip") or oracles.detect_window_clip(shot6)
                res["steps"]["bg_fg_return"] = ret

                all_vt = list(dict.fromkeys(vt1 + vt2 + vt3 + vt4 + vt5))
                joined_vt = " | ".join(all_vt)
                is_login_gated = bool(LOGIN_GATE_RE.search(joined_vt))
                is_policy_blocked = bool(POLICY_BLOCK_RE.search(joined_vt))
                policy_m = POLICY_BLOCK_RE.search(joined_vt)

        time.sleep(0.8)
        dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1", timeout=10)
    finally:
        try:
            hilog_proc.terminate()
            hilog_proc.wait(timeout=5)
        except Exception:
            try:
                hilog_proc.kill()
            except Exception:
                pass
        hilog_f.close()

    # 6. Forensics: streamed hilog + faultlogs
    app_log_text, hilog_errs, gms_d2_notes = filter_app_hilog(raw_hilog_path, pkg, pid)
    if len(app_log_text) > 350_000:
        app_log_text = app_log_text[:150_000] + "\n...[middle truncated]...\n" + app_log_text[-200_000:]
    (app_dir / "hilog_app.log").write_text(app_log_text, encoding="utf-8", errors="replace")
    # Remove huge raw stream after extracting app slice (keep disk clean!)
    try:
        raw_hilog_path.unlink(missing_ok=True)
    except Exception:
        pass
    faults = check_new_faultlogs(dev, pkg, marker)
    res["hilog_errors"] = hilog_errs
    res["gms_d2_notes"] = gms_d2_notes[:10]
    res["faults"] = faults

    # 7. Honest, fail-closed L4 verdict adjudication
    fatal_blob = "\n".join(hilog_errs.get("FATAL_EXCEPTION") or [])
    rasp_m = RASP_POLICY_CRASH_RE.search(fatal_blob) or RASP_POLICY_CRASH_RE.search(app_log_text)
    if early_crash_why:
        if rasp_m:
            res["verdict"] = "BLOCKED_POLICY"
            res["why"] = f"RASP anti-root policy block: {rasp_m.group(0)[:80]}"
        else:
            res["verdict"] = "FAIL_CRASH"
            detail = ""
            if hilog_errs.get("FATAL_EXCEPTION"):
                detail = f" | {hilog_errs['FATAL_EXCEPTION'][0][:120]}"
            elif faults:
                detail = f" | {faults[0][:120]}"
            res["why"] = early_crash_why + detail
        (app_dir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
        return res

    has_fatal = bool(faults or hilog_errs.get("FATAL_EXCEPTION"))
    inter = res["steps"].get("interact", {})
    ret_s = res["steps"].get("bg_fg_return", {})
    fd_s = res["steps"].get("first_draw", {})
    all_vt_post = list(dict.fromkeys((fd_s.get("vt_texts") or []) + (inter.get("vt_texts_post") or [])))
    poisoned, pcat, ptxt = oracles.detect_poison_viewtree(all_vt_post)
    clipped = bool((fd_s.get("clip_info") or {}).get("clipped") or (inter.get("clip_post") or {}).get("clipped") or (ret_s.get("clip") or {}).get("clipped"))

    fg_final = inter.get("tap2", {}).get("fg") or inter.get("tap1", {}).get("fg") or ""
    exited_launcher = fg_final in hk.LAUNCHER_BUNDLES
    external_handoff = bool(fg_final and fg_final != pkg and not exited_launcher)
    post_vis = (inter.get("visual_anomaly_post") or {}).get("kind", "")
    ret_vis = (ret_s.get("visual_anomaly") or {}).get("kind", "")
    ret_ok = bool(
        ret_s.get("in_front")
        and ret_s.get("alive")
        and ret_s.get("non_blank")
        and ret_vis != "blurred_wallpaper"
    )
    ret_same_pid = bool(ret_s.get("same_pid"))
    same_pid_interact = bool(inter.get("same_pid"))
    alive_interact = bool(inter.get("alive"))
    transitions = int(inter.get("transitions") or 0)
    visual_interactive = has_visual_interaction(inter)
    av_ok = bool((inter.get("av_info") or {}).get("motion", {}).get("moving") and (inter.get("av_info") or {}).get("audio", {}).get("active"))

    if (has_fatal or not alive_interact) and rasp_m:
        res["verdict"] = "BLOCKED_POLICY"
        res["why"] = f"RASP anti-root policy block: {rasp_m.group(0)[:80]}"
    elif has_fatal or not alive_interact:
        res["verdict"] = "FAIL_CRASH"
        res["why"] = f"crash/fatal faults={len(faults)} fatal={bool(hilog_errs.get('FATAL_EXCEPTION'))} alive={alive_interact}"
    elif clipped:
        res["verdict"] = "FAIL_WINDOW_CLIP"
        res["why"] = "partial-screen compositor window clip detected"
    elif is_policy_blocked:
        res["verdict"] = "BLOCKED_POLICY"
        res["why"] = f"policy/geo/drm/update wall: {policy_m.group(0)[:80] if policy_m else 'matched'}"
    elif poisoned:
        res["verdict"] = "FAIL_POISON"
        res["why"] = f"poisoned ViewTree [{pcat}]: {ptxt}"
    elif not fd_s.get("non_blank") or (
        float(inter.get("post_content_stddev", 99.0)) < 4.5
        and float(ret_s.get("content_stddev", 99.0)) < 4.5
    ) or (
        post_vis in {"dead_black_void", "dead_white_void"}
        and ret_vis in {"dead_black_void", "dead_white_void"}
    ):
        res["verdict"] = "FAIL_BLANK"
        res["why"] = (
            f"blank/dead-void content area (first_std={fd_s.get('stddev')}, "
            f"post_std={inter.get('post_content_stddev')}, bg_fg_std={ret_s.get('content_stddev')}, "
            f"post_vis={post_vis})"
        )
    elif exited_launcher and not ret_ok:
        res["verdict"] = "FAIL_EXITED"
        res["why"] = f"exited to launcher ({fg_final}) and failed BG/FG return"
    elif not ret_ok or not ret_same_pid or not same_pid_interact or post_vis == "blurred_wallpaper":
        res["verdict"] = "DEGRADED"
        res["why"] = (
            f"lifecycle continuity issue (ret_ok={ret_ok}, post_vis={post_vis or 'none'}, "
            f"ret_vis={ret_vis or 'none'}, ret_same_pid={ret_same_pid}, "
            f"interact_same_pid={same_pid_interact}, exited={exited_launcher})"
        )
    elif av_ok and transitions >= 1:
        res["verdict"] = "PASS_L4_FULL_AV"
        res["why"] = f"full AV (3-frame motion + SA3009 RUNNING) + transitions={transitions} + BG/FG same_pid=True"
    elif is_login_gated and (transitions >= 1 or external_handoff):
        res["verdict"] = "PASS_L4_LOGIN_GATED"
        res["why"] = f"login/auth-gated UI verified (transitions={transitions}, handoff={external_handoff}, std={fd_s.get('stddev')}) + BG/FG same_pid=True"
    elif (transitions >= 1 and visual_interactive) or (external_handoff and transitions >= 1):
        res["verdict"] = "PASS_L4_INTERACTIVE"
        res["why"] = f"interactive E2E verified (transitions={transitions}, scroll={inter.get('diff_scroll')}, tap1={inter.get('tap1', {}).get('rms_diff')}, tap2={inter.get('tap2', {}).get('rms_diff')}) + BG/FG same_pid=True"
    elif is_login_gated:
        res["verdict"] = "PASS_L4_LOGIN_GATED"
        res["why"] = f"clean auth gate rendered (std={fd_s.get('stddev')}, vt={fd_s.get('vt_count')}) + BG/FG same_pid=True"
    elif transitions >= 1 and not visual_interactive:
        res["verdict"] = "DEGRADED"
        res["why"] = (
            f"zero visual response across scroll+2 taps (scroll={inter.get('diff_scroll')}, "
            f"tap1={inter.get('tap1', {}).get('rms_diff')}, tap2={inter.get('tap2', {}).get('rms_diff')}); "
            f"possible stuck splash/loader"
        )
    else:
        res["verdict"] = "DEGRADED"
        res["why"] = f"rendered (std={fd_s.get('stddev')}) but 0 UI state transitions across scroll+2 taps"

    # 7b. GPU/Remote PaddleOCR Phase A v6 fail-closed refinement on PASS_L4_* candidates + stipple/shimmer telemetry
    shot4_p = app_dir / "04_interact1.jpeg"
    shot6_p = app_dir / "06_bg_fg.jpeg"
    shot5_p = app_dir / "05_interact2.jpeg"
    if not shot5_p.exists():
        shot5_p = shot4_p
    if shot6_p.exists():
        res["visual_quality"] = {"stipple": oracles.detect_periodic_stipple(shot6_p)}
    if use_ocr and str(res.get("verdict", "")).startswith("PASS_L4_"):
        ocr4_txt, _ = l4_ocr.extract_ocr_text(shot4_p, ocr_url=ocr_url) if shot4_p.exists() else ("", "")
        ocr5_txt, ocr5_be = l4_ocr.extract_ocr_text(shot5_p, ocr_url=ocr_url)
        ocr6_txt, ocr6_be = l4_ocr.extract_ocr_text(shot6_p, ocr_url=ocr_url)
        shimmer5 = oracles.detect_shimmer_skeleton(shot5_p, ocr5_txt) if shot5_p.exists() else {"shimmer": False}
        shimmer6 = oracles.detect_shimmer_skeleton(shot6_p, ocr6_txt) if shot6_p.exists() else {"shimmer": False}
        res.setdefault("visual_quality", {})["shimmer_post"] = shimmer5
        res["visual_quality"]["shimmer_bg_fg"] = shimmer6
        res["ocr_audit"] = {
            "backend": ocr6_be or ocr5_be,
            "prev_text": ocr4_txt[:600],
            "post_text": ocr5_txt[:1200],
            "bg_fg_text": ocr6_txt[:1200],
        }
        ov_verdict, ov_reason = l4_ocr.evaluate_ocr_verdict_gate(
            raw_verdict=res["verdict"],
            ocr_post=ocr5_txt,
            ocr_bg_fg=ocr6_txt,
            inter=inter,
            transitions=transitions,
            vt_count=int(fd_s.get("vt_count") or 0),
            external_handoff=external_handoff,
            ocr_prev=ocr4_txt,
            shimmer_post=bool(shimmer5.get("shimmer")),
            shimmer_bg_fg=bool(shimmer6.get("shimmer")),
        )
        if ov_verdict:
            res["ocr_audit"]["raw_verdict_before_ocr"] = res["verdict"]
            res["ocr_audit"]["downgrade_reason"] = ov_reason
            res["verdict"] = ov_verdict
            res["why"] = f"{ov_reason} (raw={res['ocr_audit']['raw_verdict_before_ocr']})"

    # Choose best hero screenshot for contact sheet (highest content richness among captured frames)
    best_cand: Path | None = None
    best_std = -1.0
    for cand in (app_dir / "04_interact1.jpeg", app_dir / "05_interact2.jpeg", app_dir / "02_ready.jpeg", app_dir / "03_after_scroll.jpeg", app_dir / "01_launch.jpeg"):
        if cand.exists():
            sc = content_stddev(cand)
            if sc > best_std:
                best_std = sc
                best_cand = cand
    if best_cand is not None:
        res["hero_shot"] = str(best_cand)

    (app_dir / "result.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def build_contact_sheet(results: list[dict[str, Any]], title: str, sheet_path: Path) -> None:
    if not results:
        return
    cols = 5
    rows = max(1, math.ceil(len(results) / cols))
    tw, th = 220, 440
    header = 56
    canvas = Image.new("RGB", (cols * tw, rows * (th + 42) + header), (20, 22, 26))
    draw = ImageDraw.Draw(canvas)
    draw.text((16, 18), title, fill=(240, 244, 248))

    colors = {
        "PASS_L4_FULL_AV": (40, 235, 130),
        "PASS_L4_INTERACTIVE": (60, 210, 110),
        "PASS_L4_LOGIN_GATED": (85, 185, 250),
        "BLOCKED_POLICY": (255, 150, 60),
        "DEGRADED": (245, 200, 65),
        "FAIL_POISON": (240, 110, 60),
        "FAIL_WINDOW_CLIP": (235, 85, 150),
        "FAIL_EXITED": (240, 90, 60),
        "FAIL_BLANK": (240, 80, 80),
        "FAIL_CRASH": (240, 55, 55),
        "FAIL_INSTALL": (190, 90, 190),
    }

    for idx, r in enumerate(results):
        row, col = divmod(idx, cols)
        x0 = col * tw
        y0 = header + row * (th + 42)
        shot = Path(r.get("hero_shot", ""))
        if shot.exists():
            try:
                with Image.open(shot) as im:
                    canvas.paste(im.convert("RGB").resize((tw - 10, th - 10)), (x0 + 5, y0 + 5))
            except Exception:
                pass
        c = colors.get(r["verdict"], (200, 200, 200))
        draw.rectangle([x0 + 4, y0 + 4, x0 + tw - 5, y0 + th - 5], outline=c, width=3)
        badge = r["verdict"].replace("PASS_L4_", "")
        draw.text((x0 + 8, y0 + th + 2), f"#{r['rank']} {r['title'][:13]} [{badge}]", fill=c)
        draw.text((x0 + 8, y0 + th + 20), r["package"][:28], fill=(175, 180, 190))

    canvas.save(sheet_path, quality=85)


def resume_key(dev, args, pkg: str) -> str | None:
    """Cache only when the device, runtime, installed app and oracle settings match."""
    # Match /system/android/etc/ld.config.txt search order: /system/android/lib64 precedes oh-kit/.
    runtime = dev.shell(
        "bridge=/system/android/lib64/liboh_adapter_bridge.so; "
        '[ -f "$bridge" ] || bridge=/system/android/lib64/oh-kit/liboh_adapter_bridge.so; '
        'sha256sum /system/android/framework/oh-adapter-framework.jar "$bridge"',
        timeout=20,
    )
    hashes = re.findall(r"(?m)^([0-9a-f]{64})\s+", runtime)
    info = dev.shell(f"bm dump -n {pkg}", timeout=15)
    version = re.search(r'"versionCode"\s*:\s*(\d+)', info)
    if len(hashes) != 2 or not version:
        return None
    fields = [args.serial, args.label, pkg, version[1], hashes, args.no_ocr, args.ocr_url,
              os.environ.get("WESTLAKE_OCR_URL"), args.no_install, args.keep_gms]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def write_summary(out_dir: Path, label: str, results: list[dict[str, Any]], elapsed_s: float) -> None:
    counts: dict[str, int] = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    passed = sum(v for k, v in counts.items() if k.startswith("PASS_L4_"))
    cached = sum(1 for row in results if row.get("cached"))
    conf_telemetry = l4_conf.summarize_scorecard_confidence(results)
    card = {
        "label": label,
        "updated_utc": utc_now(),
        "total_tested": len(results),
        "tested_this_run": len(results) - cached,
        "reused_from_cache": cached,
        "total_passed": passed,
        "elapsed_s": round(elapsed_s, 1),
        "counts": counts,
        "confidence_telemetry": conf_telemetry,
        "apps": results,
    }
    (out_dir / "hk_top100_scorecard.json").write_text(json.dumps(card, indent=2, ensure_ascii=False) + "\n")

    lines = [
        f"# HK Top-100 End-to-End L3+L4 Validation ({label})",
        "",
        f"- **Updated (UTC):** {card['updated_utc']}",
        f"- **Total:** {len(results)} | **This run:** {len(results) - cached} | **Cached:** {cached}",
        f"- **Passed (`PASS_L4_*`):** {passed}",
        f"- **Counts:** `{json.dumps(counts)}`",
        f"- **L3+L4 Oracle Telemetry:** OCR audited=`{conf_telemetry['ocr_audited_candidates']}` "
        f"(coverage=`{conf_telemetry['ocr_coverage_pct']}%`, downgraded=`{conf_telemetry['ocr_downgraded']}`, "
        f"shimmer=`{conf_telemetry['shimmer_downgraded']}`), "
        f"L3 same-PID=`{conf_telemetry['l3_same_pid_pass_ratio_pct']}%`, "
        f"non-blank=`{conf_telemetry['l3_non_blank_pass_ratio_pct']}%`",
        "",
        "| Rank | Package | Title | Verdict | Transitions | SamePID | Evidence |",
        "| ---: | :--- | :--- | :--- | ---: | :--- | :--- |",
    ]
    for r in sorted(results, key=lambda x: x["rank"]):
        inter = r.get("steps", {}).get("interact", {})
        ret = r.get("steps", {}).get("bg_fg_return", {})
        lines.append(
            f"| {r['rank']} | `{r['package']}` | {r['title'][:28]} | **{r['verdict']}** | "
            f"{inter.get('transitions', '-')} | {ret.get('same_pid', '-')} | {r['why'][:90]} |"
        )
    (out_dir / "HK_TOP100_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hdc", default=os.environ.get("HDC") or shutil.which("hdc") or "hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--label", default="op8t-hk100")
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--dl-json", type=Path, default=DEFAULT_DL_JSON)
    ap.add_argument("--dl-dir", type=Path, default=DEFAULT_DL_DIR)
    ap.add_argument("--start-rank", type=int, default=1)
    ap.add_argument("--end-rank", type=int, default=100)
    ap.add_argument("--only", default="", help="Comma-separated package names")
    ap.add_argument("--skip", default="", help="Comma-separated package names to skip")
    ap.add_argument("--installed-only", action="store_true")
    ap.add_argument("--no-install", action="store_true")
    ap.add_argument("--resume", action="store_true", help="Skip packages already PASS_L4_* in out/hk_top100_scorecard.json")
    ap.add_argument("--keep-gms", action="store_true", help="Ensure com.google.android.gms stays alive before wave")
    ap.add_argument("--ocr-url", default="", help="Optional remote PaddleOCR HTTP JSON endpoint (default: WESTLAKE_OCR_URL)")
    ap.add_argument("--no-ocr", action="store_true", help="Disable OCR verdict refinement gate")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    dev = l4j.FunctionalDevice(args.hdc, args.serial)
    dl_meta = json.loads(args.dl_json.read_text()) if args.dl_json.exists() else {}
    with open(args.csv, encoding="utf-8", errors="replace") as csv_f:
        rows = [
            r for r in csv.DictReader(csv_f)
            if args.start_rank <= int(r["rank"]) <= args.end_rank
        ]
    if args.only:
        want = {p.strip() for p in args.only.split(",") if p.strip()}
        rows = [r for r in rows if r["appId"].strip() in want]
    if args.skip:
        skip = {p.strip() for p in args.skip.split(",") if p.strip()}
        rows = [r for r in rows if r["appId"].strip() not in skip]

    existing_by_pkg: dict[str, dict[str, Any]] = {}
    sc_path = args.out / "hk_top100_scorecard.json"
    if args.resume and sc_path.exists():
        try:
            old = json.loads(sc_path.read_text())
            selected = {row["appId"].strip() for row in rows}
            for item in old.get("apps", []):
                if item["package"] in selected:
                    existing_by_pkg[item["package"]] = item
        except Exception:
            pass

    if args.installed_only:
        inst_set = {ln.strip() for ln in dev.shell("bm dump -a", timeout=15).splitlines() if ln.strip()}
        rows = [r for r in rows if r["appId"].strip() in inst_set]

    if not rows:
        ap.error("no applications selected")
    cached = existing_by_pkg
    existing_by_pkg = {}

    def wait_system_ready() -> None:
        """Guard against transient OHOS render_service/foundation auto-restart mid-wave."""
        for attempt in range(15):
            out = dev.shell("pidof foundation; pidof render_service", timeout=10)
            pids = [tok for tok in out.split() if tok.isdigit()]
            if len(pids) >= 2:
                if attempt > 0:
                    time.sleep(3.0)
                snap_ok, snap_detail = ensure_display_snapshot_ready(dev)
                if not snap_ok:
                    print(f"  [health] WARNING: {snap_detail}", flush=True)
                elif snap_detail != "snapshot_ok":
                    print(f"  [health] display snapshot healed: {snap_detail}", flush=True)
                return
            print(f"  [health] waiting for foundation/render_service recovery (attempt {attempt + 1})...", flush=True)
            time.sleep(2.0)

    def ensure_gms_alive() -> None:
        if not args.keep_gms:
            return
        z_ok, z_detail = check_zygote_gms_d2_ready(dev)
        if not z_ok:
            raise RuntimeError(f"GMS D2 preflight failed before wave: {z_detail}")
        if dev.pid_of("com.google.android.gms"):
            return
        dev.shell(
            "aa start -b com.google.android.gms -a com.google.android.gms.app.settings.licenses.LicensesActivity >/dev/null 2>&1",
            timeout=15,
        )
        for _ in range(9):
            time.sleep(1.0)
            if dev.pid_of("com.google.android.gms"):
                time.sleep(4.0)
                break
        dev.home()
        time.sleep(1.2)

    wait_system_ready()
    ensure_gms_alive()

    t0 = time.monotonic()
    for idx, r in enumerate(rows, 1):
        pkg = r["appId"].strip()
        prev = cached.get(pkg)
        if (args.resume and not args.only and prev and str(prev.get("verdict", "")).startswith("PASS_L4_")
                and prev.get("resume_key") and prev["resume_key"] == resume_key(dev, args, pkg)):
            existing_by_pkg[pkg] = dict(prev, cached=True, rank=int(r["rank"]))
            print(f"[{idx}/{len(rows)}] #{r['rank']} {pkg} -> CACHED {prev['verdict']}", flush=True)
            continue
        wait_system_ready()
        ensure_gms_alive()
        print(f"[{idx}/{len(rows)}] #{r['rank']} {r['title']} ({pkg}) ...", flush=True)
        res = run_hk_app_e2e(
            dev,
            r,
            dl_meta,
            args.dl_dir,
            args.out,
            auto_install=not args.no_install,
            use_ocr=not args.no_ocr,
            ocr_url=args.ocr_url,
        )
        if str(res.get("verdict", "")).startswith("PASS_L4_"):
            res["resume_key"] = resume_key(dev, args, pkg)
        existing_by_pkg[pkg] = res
        ordered = sorted(existing_by_pkg.values(), key=lambda x: x["rank"])
        n_pass = sum(1 for x in ordered if str(x.get("verdict", "")).startswith("PASS_L4_"))
        print(f"  -> {res['verdict']} | {res['why']}  [total PASS={n_pass}/{len(ordered)}]", flush=True)
        write_summary(args.out, args.label, ordered, time.monotonic() - t0)

    ordered = sorted(existing_by_pkg.values(), key=lambda x: x["rank"])
    write_summary(args.out, args.label, ordered, time.monotonic() - t0)
    # Build paginated contact sheets (25 apps per sheet for crisp visual audit)
    for page_idx in range(0, len(ordered), 25):
        chunk = ordered[page_idx : page_idx + 25]
        sheet_p = args.out / f"contact_sheet_{args.label}_p{page_idx // 25 + 1}.jpg"
        build_contact_sheet(
            chunk,
            f"HK Top-100 E2E ({args.label}) page {page_idx // 25 + 1} ({len(chunk)} apps)",
            sheet_p,
        )
    print(f"\nDONE ({round(time.monotonic() - t0, 1)}s): {sc_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
