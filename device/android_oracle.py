#!/usr/bin/env python3
"""Native Android Reference Oracle Runner for L3 Cluster-Derived Fast-Gate (ADR-0010 V10-5).

Runs the same L3 Fast-Gate app cohort (default: ``corpus/l3-fast-gate-hk1000.json``)
against a native Android (AOSP 17 / API 37) reference phone over ``adb`` using the
identical split-APK selection, perceptual screen-diff, H3 lifecycle, and deterministic
grading rules from ``device/l3_fast_gate.py``.

Outputs:
  <out>/android-oracle.json          {package: grade} map for `l3_fast_gate.py --android-oracle`
  <out>/android-oracle-details.json  Full per-app evidence, timing, and crash forensics
  <out>/<package>/journey.json + screen-*.png
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import l3_fast_gate as l3  # noqa: E402
from explore import View, choose, grid_points, screen_of  # noqa: E402
from journey import ERROR, LOGIN, flat  # noqa: E402


BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def find_live_wsl_interop() -> str | None:
    """Locate a live WSL interop socket when invoking Windows adb.exe from WSL."""
    run_wsl = Path("/run/WSL")
    if not run_wsl.is_dir():
        return None
    socks = sorted(run_wsl.glob("*_interop"), key=lambda p: p.stat().st_mtime, reverse=True)
    for sock in socks:
        env = {**os.environ, "WSL_INTEROP": str(sock)}
        try:
            res = subprocess.run(
                ["/mnt/c/Windows/System32/whoami.exe"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                return str(sock)
        except Exception:
            continue
    return None


def parse_uiautomator_views(xml_text: str, pkg: str) -> list[View]:
    """Parse Android `uiautomator dump` XML into `explore.View` entries for `pkg` and system dialogs."""
    idx = xml_text.find("<hierarchy")
    if idx < 0:
        return []
    try:
        root = ET.fromstring(xml_text[idx:])
    except ET.ParseError:
        return []
    allowed_pkgs = {pkg, "com.android.permissioncontroller", "com.google.android.permissioncontroller", "android"}
    out: list[View] = []
    for node in root.iter("node"):
        npkg = node.get("package") or ""
        if npkg and npkg not in allowed_pkgs:
            continue
        m = BOUNDS_RE.match(node.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = (int(v) for v in m.groups())
        if x2 - x1 <= 4 or y2 - y1 <= 4:
            continue
        cls = node.get("class", "View").rsplit(".", 1)[-1]
        vid = (node.get("resource-id") or "-").rsplit("/", 1)[-1]
        txt = (node.get("text") or node.get("content-desc") or "").strip()
        out.append(View(cls, vid, x1, y1, x2 - x1, y2 - y1, node.get("clickable") == "true", txt))
    return out


def parse_crash_lines(crash_log: str, pkg: str, limit: int = 3) -> list[str]:
    """Extract concise fatal crash headlines attributed to `pkg` from `logcat -b crash`."""
    if not pkg or pkg not in crash_log:
        return []
    out: list[str] = []
    for line in crash_log.splitlines():
        if any(tok in line for tok in ("FATAL EXCEPTION", "Fatal signal", f"Process: {pkg}")):
            out.append(line.strip()[:160])
            if len(out) >= limit:
                break
    return out


def build_install_cmd(files: list[str]) -> list[str]:
    """Build the adb install / install-multiple argv with low-targetSdk bypass for Android 14–17."""
    if len(files) == 1:
        return ["install", "-r", "-g", "--bypass-low-target-sdk-block", files[0]]
    return ["install-multiple", "-r", "-g", "--bypass-low-target-sdk-block", *files]


def find_bundle(apk_dir: Path, app: dict[str, Any]) -> Path | None:
    fn = app.get("filename")
    if fn and (apk_dir / fn).is_file():
        return apk_dir / fn
    pkg = app["package"]
    for cand in sorted(apk_dir.glob(f"{pkg}@*")):
        if cand.is_file():
            return cand
    return None


class AdbPhone:
    """Resilient native Android phone transport over adb."""

    def __init__(self, adb: str, serial: str, staging_dir: Path | None = None):
        self.adb = adb
        self.serial = serial
        self.staging_dir = staging_dir
        if self.staging_dir is not None:
            self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.env = dict(os.environ)
        if adb.endswith(".exe"):
            sock = find_live_wsl_interop()
            if sock:
                self.env["WSL_INTEROP"] = sock
        size_out = self.shell("wm size", timeout=15)
        m = re.search(r"(\d+)x(\d+)", size_out)
        self.width, self.height = (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

    def _run(self, args: list[str], timeout: int = 60, binary: bool = False) -> subprocess.CompletedProcess:
        return subprocess.run(
            shlex.split(self.adb) + ["-s", self.serial] + args,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=not binary,
            errors=None if binary else "replace",
            timeout=timeout,
            check=False,
        )

    def shell(self, cmd: str, timeout: int = 30) -> str:
        try:
            r = self._run(["shell", cmd], timeout=timeout)
            return (r.stdout or "").replace("\r", "")
        except subprocess.TimeoutExpired:
            return ""

    def host_path(self, p: Path) -> str:
        if self.adb.endswith(".exe"):
            return subprocess.check_output(["wslpath", "-w", str(p)], text=True).strip()
        return str(p)

    def install_bundle(self, bundle: Path, pkg: str) -> tuple[bool, str]:
        stage_root = self.staging_dir if self.staging_dir is not None else Path("/tmp/wl-android-oracle")
        work = stage_root / f"pkg_{pkg}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        try:
            files: list[str] = []
            obbs: list[Path] = []
            if bundle.suffix.lower() in (".xapk", ".apkm", ".zip"):
                with zipfile.ZipFile(bundle, "r") as zf:
                    names = zf.namelist()
                    apks = l3.select_install_splits([n for n in names if n.lower().endswith(".apk")])
                    if not apks:
                        return False, "no apk inside archive"
                    for i, name in enumerate(apks):
                        dst = work / f"{i:02d}_{Path(name).name}"
                        with zf.open(name) as src, open(dst, "wb") as out:
                            shutil.copyfileobj(src, out)
                        files.append(self.host_path(dst))
                    for name in names:
                        if name.lower().endswith(".obb"):
                            dst = work / Path(name).name
                            with zf.open(name) as src, open(dst, "wb") as out:
                                shutil.copyfileobj(src, out)
                            obbs.append(dst)
            else:
                dst = work / f"{pkg}.apk"
                shutil.copy2(bundle, dst)
                files.append(self.host_path(dst))

            r = self._run(build_install_cmd(files), timeout=240)
            out = ((r.stdout or "") + "\n" + (r.stderr or "")).replace("\r", "").strip()
            ok = r.returncode == 0 and "Success" in out
            if ok and obbs:
                self.shell(f"mkdir -p /sdcard/Android/obb/{shlex.quote(pkg)}", timeout=15)
                for obb in obbs:
                    self._run(["push", self.host_path(obb), f"/sdcard/Android/obb/{pkg}/{obb.name}"], timeout=180)
            return ok, out[-240:]
        except Exception as exc:
            return False, f"exception: {exc}"
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def pidof(self, pkg: str) -> int | None:
        out = self.shell(f"pidof {shlex.quote(pkg)}", timeout=10).strip()
        for tok in out.split():
            if tok.isdigit():
                return int(tok)
        return None

    def rss_kb(self, pid: int) -> int | None:
        out = self.shell(f"grep VmRSS /proc/{pid}/status 2>/dev/null", timeout=10)
        m = re.search(r"VmRSS:\s+(\d+)", out)
        return int(m.group(1)) if m else None

    def top_package(self) -> str:
        out = self.shell(
            "dumpsys activity activities 2>/dev/null | grep -E 'mResumedActivity|topResumedActivity' | head -3",
            timeout=15,
        )
        m = re.search(r"([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)/", out)
        return m.group(1) if m else ""

    def screenshot(self, dst: Path) -> bool:
        try:
            r = self._run(["exec-out", "screencap", "-p"], timeout=30, binary=True)
            if r.returncode == 0 and r.stdout and r.stdout.startswith(b"\x89PNG"):
                dst.write_bytes(r.stdout)
                return True
        except Exception:
            pass
        return False

    def views(self, pkg: str) -> list[View]:
        xml = self.shell(
            "uiautomator dump /data/local/tmp/wl_ui.xml >/dev/null 2>&1 "
            "&& cat /data/local/tmp/wl_ui.xml && rm -f /data/local/tmp/wl_ui.xml",
            timeout=25,
        )
        return parse_uiautomator_views(xml, pkg)


def run_app_oracle(
    phone: AdbPhone,
    app: dict[str, Any],
    apk_dir: Path,
    out_dir: Path,
    seconds: int,
    kill_restore: bool,
    cleanup: bool,
) -> dict[str, Any]:
    pkg = app["package"]
    app_out = out_dir / pkg
    app_out.mkdir(parents=True, exist_ok=True)
    bundle = find_bundle(apk_dir, app)
    res: dict[str, Any] = {
        "package": pkg,
        "tier": app.get("tier"),
        "primary_cluster": app.get("primary_cluster"),
        "clusters": app.get("clusters") or [],
        "bundle": bundle.name if bundle else None,
        "steps": {},
    }

    if not bundle:
        grade, why = l3.grade_journey(
            installed=False, pid=None, first_flat=None, visual_screens=0, view_screens=0,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=None, hilog_faults=[], shots_captured=0,
        )
        res["grade"], res["why"] = grade, "bundle not found"
        (app_out / "journey.json").write_text(json.dumps(res, indent=2) + "\n")
        return res

    phone.shell(f"am force-stop {shlex.quote(pkg)} 2>/dev/null; pm uninstall {shlex.quote(pkg)} >/dev/null 2>&1 || true", timeout=25)
    t_inst = time.monotonic()
    ok, inst_msg = phone.install_bundle(bundle, pkg)
    res["install"] = {"ok": ok, "elapsed_s": round(time.monotonic() - t_inst, 2), "detail": inst_msg}
    if not ok:
        grade, _ = l3.grade_journey(
            installed=False, pid=None, first_flat=None, visual_screens=0, view_screens=0,
            died_at=None, crashes=[], errors=[], login_gate=[], return_ok=None, hilog_faults=[], shots_captured=0,
        )
        res["grade"], res["why"] = grade, f"install failed: {inst_msg[:120]}"
        (app_out / "journey.json").write_text(json.dumps(res, indent=2) + "\n")
        return res

    phone._run(["logcat", "-c"], timeout=15)
    phone.shell("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard; input keyevent KEYCODE_HOME", timeout=15)
    t_launch = time.monotonic()
    phone.shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=20)

    pid = None
    for _ in range(16):
        pid = phone.pidof(pkg)
        if pid:
            break
        time.sleep(0.5)
    cold_start_s = round(time.monotonic() - t_launch, 2) if pid else None
    rss_kb = phone.rss_kb(pid) if pid else None
    res["steps"]["launch"] = {"pid": pid, "cold_start_s": cold_start_s, "rss_kb": rss_kb}

    shots_captured = 0
    first_flat: bool | None = None
    visual_hashes: list[str] = []
    view_screens_set: set[str] = set()
    all_texts: list[str] = []
    errors: list[str] = []
    login_gate: list[str] = []
    died_at: float | None = None

    def record_shot(name: str) -> tuple[bool, bool | None]:
        nonlocal shots_captured
        p = app_out / name
        if not phone.screenshot(p):
            return False, None
        shots_captured += 1
        dh = l3.image_dhash(p)
        if dh and all(l3.hamming_hex(dh, prev) >= 8 for prev in visual_hashes):
            visual_hashes.append(dh)
        try:
            is_fl = flat(p)
        except Exception:
            is_fl = False
        return True, is_fl

    return_ok: bool | None = None
    kill_restore_ok: bool | None = None

    if pid:
        time.sleep(2.5)
        for _ in range(4):
            ok_s, is_fl = record_shot("screen-01-first.png")
            if ok_s:
                first_flat = is_fl
                if not is_fl:
                    break
            time.sleep(2.0)

        tried: set[str] = set()
        t_exp = time.monotonic()
        step_i = 0
        grid = grid_points(phone.width, phone.height)
        grid_idx = 0
        while time.monotonic() - t_exp < seconds:
            if not phone.pidof(pkg):
                died_at = round(time.monotonic() - t_launch, 2)
                break
            vs = phone.views(pkg)
            if vs:
                view_screens_set.add(screen_of(vs))
                for v in vs:
                    if v.text:
                        all_texts.append(v.text)
                        if ERROR.search(v.text) and v.text not in errors:
                            errors.append(v.text[:120])
                        if LOGIN.search(v.text) and v.text not in login_gate:
                            login_gate.append(v.text[:120])
                consent_v = next(
                    (v for v in vs if v.clickable and v.text and l3.CONSENT_BTN.match(v.text.strip()) and v.key() not in tried),
                    None,
                )
                pick = consent_v or choose(vs, tried)
                if pick:
                    tried.add(pick.key())
                    cx, cy = pick.x + pick.w // 2, pick.y + pick.h // 2
                    phone.shell(f"input tap {cx} {cy}", timeout=10)
                else:
                    cx = phone.width // 2
                    phone.shell(f"input swipe {cx} {phone.height * 3 // 4} {cx} {phone.height // 4} 300", timeout=10)
            else:
                if grid_idx < len(grid):
                    _, gx, gy = grid[grid_idx]
                    grid_idx += 1
                    phone.shell(f"input tap {gx} {gy}", timeout=10)
                else:
                    cx = phone.width // 2
                    phone.shell(f"input swipe {cx} {phone.height * 3 // 4} {cx} {phone.height // 4} 300", timeout=10)
            time.sleep(2.2)
            step_i += 1
            record_shot(f"screen-{step_i + 1:02d}.png")
            top = phone.top_package()
            if top and top != pkg and "permissioncontroller" not in top and "gms" not in top:
                phone.shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=15)
                time.sleep(1.5)

        if not phone.pidof(pkg) and died_at is None:
            died_at = round(time.monotonic() - t_launch, 2)

        if died_at is None:
            phone.shell("input keyevent KEYCODE_HOME", timeout=10)
            time.sleep(5.0)
            phone.shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=15)
            time.sleep(2.5)
            top_after = phone.top_package()
            return_ok = bool(phone.pidof(pkg)) and (
                top_after == pkg or "permissioncontroller" in top_after or "gms" in top_after or not top_after
            )
            record_shot("screen-return.png")
        res["steps"]["return"] = {"ok": return_ok}

        if kill_restore and died_at is None:
            phone.shell(f"am force-stop {shlex.quote(pkg)}", timeout=15)
            time.sleep(2.0)
            phone.shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1", timeout=20)
            kill_restore_ok = False
            for _ in range(16):
                if phone.pidof(pkg):
                    kill_restore_ok = True
                    break
                time.sleep(0.5)
        res["steps"]["kill_restore"] = {"ok": kill_restore_ok}

    crash_log = phone._run(["logcat", "-d", "-b", "crash"], timeout=20).stdout.replace("\r", "")
    (app_out / "crash.log").write_text(crash_log, encoding="utf-8")
    crashes = parse_crash_lines(crash_log, pkg)
    main_log = phone._run(["logcat", "-d", "-t", "500"], timeout=20).stdout.replace("\r", "")
    res["runtime_policy_hits"] = l3.detect_runtime_policy_hits(main_log.splitlines(), errors + login_gate)
    res["static_policy_refs"] = app.get("policy_walls") or {}

    res["steps"]["explore"] = {
        "visual_screens": len(visual_hashes),
        "view_screens": len(view_screens_set),
        "shots_captured": shots_captured,
        "first_flat": first_flat,
        "died_at": died_at,
        "errors": errors[:5],
        "login_gate": login_gate[:5],
    }
    res["crashes"] = crashes

    grade, why = l3.grade_journey(
        installed=True,
        pid=pid,
        first_flat=first_flat,
        visual_screens=len(visual_hashes),
        view_screens=len(view_screens_set),
        died_at=died_at,
        crashes=crashes,
        errors=errors,
        login_gate=login_gate,
        return_ok=return_ok,
        hilog_faults=[],
        kill_restore_ok=kill_restore_ok,
        shots_captured=shots_captured,
    )
    attr_kind, attr_detail = l3.attribute_failure(
        grade, why, texts=all_texts, hilog_faults=[], crashes=crashes, login_gate=login_gate, app_meta=app
    )
    res["grade"] = grade
    res["why"] = why
    res["attribution"] = {"kind": attr_kind, "detail": attr_detail}

    phone.shell(f"am force-stop {shlex.quote(pkg)} >/dev/null 2>&1 || true", timeout=15)
    if cleanup:
        phone.shell(f"pm uninstall {shlex.quote(pkg)} >/dev/null 2>&1 || true; rm -rf /sdcard/Android/obb/{shlex.quote(pkg)}", timeout=25)
    (app_out / "journey.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gate", type=Path, default=REPO_ROOT / "corpus/l3-fast-gate-hk1000.json")
    ap.add_argument("--apk-dir", type=Path, required=True, help="Directory holding APK/XAPK/APKM corpus files")
    ap.add_argument("--adb", default="adb", help="adb executable (Windows adb.exe supported under WSL)")
    ap.add_argument("--serial", required=True, help="Target native Android reference device serial")
    ap.add_argument("--staging-dir", type=Path, default=None, help="Optional host staging directory (WSL-friendly)")
    ap.add_argument("--out", type=Path, required=True, help="Output directory for oracle JSON and screenshots")
    ap.add_argument("--seconds", type=int, default=25, help="Bounded interactive explore duration per app")
    ap.add_argument("--lifecycle-kill-restore", action="store_true", help="Include H3 kill/restore lifecycle check")
    ap.add_argument("--cleanup", action="store_true", help="Uninstall each app after its oracle run")
    ap.add_argument("--only", action="append", default=[], help="Optional package filter (repeatable)")
    args = ap.parse_args(argv)

    gate = json.loads(args.gate.read_text())
    apps = gate["apps"]
    if args.only:
        want = set(args.only)
        apps = [a for a in apps if a["package"] in want]
    args.out.mkdir(parents=True, exist_ok=True)
    phone = AdbPhone(args.adb, args.serial, args.staging_dir)
    phone.shell(
        "svc power stayon usb; settings put global verifier_verify_adb_installs 0; "
        "settings put global package_verifier_enable 0",
        timeout=15,
    )

    rel = phone.shell("getprop ro.build.version.release").strip()
    sdk = phone.shell("getprop ro.build.version.sdk").strip()
    lineage = phone.shell("getprop ro.lineage.version").strip()
    print(f"=== Native Android {rel} (API {sdk}, {lineage}) L3 Oracle: {len(apps)} apps ===", flush=True)

    oracle_path = args.out / "android-oracle.json"
    details_path = args.out / "android-oracle-details.json"
    oracle_map: dict[str, str] = json.loads(oracle_path.read_text()) if oracle_path.exists() else {}
    existing_by_pkg: dict[str, dict[str, Any]] = {}
    if details_path.exists():
        for a in json.loads(details_path.read_text()).get("apps") or []:
            existing_by_pkg[a["package"]] = a

    try:
        for i, app in enumerate(apps, 1):
            r = run_app_oracle(phone, app, args.apk_dir, args.out, args.seconds, args.lifecycle_kill_restore, args.cleanup)
            existing_by_pkg[r["package"]] = r
            oracle_map[r["package"]] = r["grade"]
            oracle_path.write_text(json.dumps(oracle_map, indent=2) + "\n")
            print(
                f"[{i:02d}/{len(apps):02d}] {r['grade']:14s} {r['package']:38s} "
                f"vis={r['steps'].get('explore', {}).get('visual_screens', 0)} "
                f"views={r['steps'].get('explore', {}).get('view_screens', 0)} "
                f"why={r['why'][:60]}",
                flush=True,
            )
    finally:
        phone.shell("svc power stayon false", timeout=15)

    results = [existing_by_pkg[a["package"]] for a in gate["apps"] if a["package"] in existing_by_pkg]
    summary = Counter(oracle_map.values())
    details = {
        "os": f"Android {rel} (API {sdk})",
        "build": lineage,
        "generated_at": l3.utc_now(),
        "counts": dict(summary),
        "oracle": oracle_map,
        "apps": results,
    }
    details_path.write_text(json.dumps(details, indent=2, ensure_ascii=False) + "\n")
    print(f"=== ANDROID ORACLE DONE: {dict(summary)} ===", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
