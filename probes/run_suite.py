#!/usr/bin/env python3
"""Run every white-box probe against one Westlake build and record the verdicts.

One command per build, so a regression shows up in the probes before it shows up in an app:

    probes/run_suite.py --manifest <launcher repo> --workspace <source workspace> \\
        --westlake-source <westlake tree> --framework-report <device-report.json> \\
        --hdc <hdc> --serial <device> --results <probe-results.json> --work <scratch dir>

For each probe in probes/suite.json it checks the APK against its pin in the launcher's
app-inputs.lock.json, stages it (prepare_app.py), launches it on the build under test
(probe_source_app.py), watches the probe's log for its pass and fail markers, performs its
interaction (a tap at the coordinates the probe logs), then stops it. Results are merged into the
probe-results file that `gap-map --probe-results` reads, keyed by the exact Westlake commit; a
build from a dirty tree is recorded as "dirty-<commit>", which never matches a clean commit.

--launch-args passes the provider's own launch arguments (the WebView input, the bionic shim build,
runtime-library overrides), so a probe runs on the provider the corpus runs on. Before each probe
the board is cleared of leftover launcher processes and app stages, as the corpus launches do.

A contract probe ("contracts" in suite.json) exercises several contracts in one launch and prints
one line per contract: <prefix><name> <ok|absent|fail token> <detail>. Each line becomes a result of
its own, "<probe>/<name>", and its name is the gap-map row it measures (contract probes name rows by
id), so the result lands on that row in every map that has it. The probe's own result passes when
it finished and no contract failed. An older probe whose line already measures a row names it under
"rows" (row id -> pass and fail markers), and that line becomes the row's result the same way.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CHILD_LOG = "/data/service/el1/public/appspawnx/adapter_child_{pid}.stderr"
TAP_CHANNEL = "/data/local/tmp/noice_tap"


# ---- pure logic (unit-tested) ------------------------------------------------------------------

def evaluate(lines: list[str], probe: dict[str, Any], hilog: list[str] | None = None) -> str:
    """'fail' if any fail marker appeared, in the probe's log or (fail_hilog) in its process's hilog,
    'pass' once every pass marker has, else 'pending'. A platform fault the app survives this time
    shows only in the hilog: gl-contracts' consumer-stall passed in-app on the old GL bindings
    while OH's buffer queue logged the failed buffer request that crashed Telegram."""
    text = "\n".join(lines)
    if any(marker in text for marker in probe.get("fail", [])):
        return "fail"
    if any(marker in line for marker in probe.get("fail_hilog", []) for line in hilog or []):
        return "fail"
    if all(marker in text for marker in probe["pass"]):
        return "pass"
    return "pending"


def tap_target(lines: list[str], probe: dict[str, Any]) -> tuple[int, int] | None:
    tap = probe.get("tap")
    if not tap:
        return None
    for line in lines:
        match = re.search(tap["pattern"], line)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


def contract_results(lines: list[str], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """One result per contract line of a contract probe, the last line for a name winning."""
    spec = probe.get("contracts")
    if not spec:
        return []
    tokens = (("pass", spec.get("ok", "PASS")), ("absent", spec.get("absent", "ABSENT")),
              ("fail", spec.get("fail", "FAIL")))
    found: dict[str, dict[str, Any]] = {}
    for line in lines:
        at = line.find(spec["prefix"])
        if at < 0:
            continue
        name, _, rest = line[at + len(spec["prefix"]):].strip().partition(" ")
        outcome = next((kind for kind, token in tokens if rest.startswith(token)), None)
        if not name or outcome is None:
            continue
        found[name] = {"probe": probe["name"] + "/" + name, "row": name, "outcome": outcome,
                       "passed": outcome != "fail", "verdict": rest.strip()[:300]}
    return list(found.values())


def row_results(lines: list[str], probe: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows an older probe measures in a line of its own format ("rows" in suite.json: row id ->
    {"pass": marker, "fail": marker}), so its measurement lands on the row as a contract line's
    does. The last line carrying either marker decides the row."""
    found: dict[str, dict[str, Any]] = {}
    for row, spec in (probe.get("rows") or {}).items():
        for line in lines:
            outcome = next((kind for kind in ("pass", "fail") if spec.get(kind) and spec[kind] in line), None)
            if outcome:
                found[row] = {"probe": probe["name"] + "/" + row, "row": row, "outcome": outcome,
                              "passed": outcome == "pass", "verdict": line.strip()[:300]}
    return list(found.values())


def markers(probe: dict[str, Any]) -> list[str]:
    found = list(probe["pass"]) + list(probe.get("fail", []))
    if probe.get("tap"):
        found.append(probe["tap"]["after"])
    if probe.get("contracts"):
        found.append(probe["contracts"]["prefix"])
    return found


def merge_results(document: dict[str, Any], new: list[dict[str, Any]]) -> dict[str, Any]:
    """Replace any earlier result for the same probe and commit; keep everything else in order."""
    keys = {(r["probe"], r["westlake_commit"]) for r in new}
    kept = [r for r in document.get("results", []) if (r["probe"], r["westlake_commit"]) not in keys]
    return {**document, "results": kept + new}


def dump(document: dict[str, Any]) -> str:
    """The results file's own layout: header keys indented, one result per line."""
    head = [f"  {json.dumps(k)}: {json.dumps(v)}," for k, v in document.items() if k != "results"]
    rows = ",\n".join("    " + json.dumps(r) for r in document.get("results", []))
    return "\n".join(["{", *head, '  "results": [', rows, "  ]", "}"]) + "\n"


def apk_package_name(probe_dir: Path) -> str | None:
    """Extract package name from a probe's AndroidManifest.xml."""
    manifest = probe_dir / "AndroidManifest.xml"
    if not manifest.is_file():
        return None
    m = re.search(r'\bpackage\s*=\s*"([^"]+)"', manifest.read_text(encoding="utf-8", errors="ignore"))
    return m.group(1) if m else None


def apk_main_activity(probe_dir: Path, pkg: str) -> str:
    """Extract the first launchable activity component (`pkg/activity`) from AndroidManifest.xml."""
    manifest = probe_dir / "AndroidManifest.xml"
    if manifest.is_file():
        txt = manifest.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'<activity[^>]*android:name\s*=\s*"([^"]+)"', txt)
        if m:
            act = m.group(1)
            if act.startswith(".") or "." in act:
                return f"{pkg}/{act}"
            return f"{pkg}/.{act}"
    return f"{pkg}/.MainActivity"


def accumulate_lines(acc: list[str], seen: set[str], incoming: list[str]) -> None:
    """Append previously unseen log lines in order (prevents ring-buffer wrap loss across polls)."""
    for ln in incoming:
        if ln not in seen:
            seen.add(ln)
            acc.append(ln)


def filter_suite_for_mode(suite: list[dict[str, Any]], mode: str, only: list[str] | None = None) -> list[dict[str, Any]]:
    """Select probes for the target mode; skip westlake_only probes in android mode unless explicitly named."""
    if only:
        by_name = {p["name"]: p for p in suite}
        seen: set[str] = set()
        ordered: list[dict[str, Any]] = []
        for name in only:
            if name in by_name and name not in seen:
                seen.add(name)
                ordered.append(by_name[name])
        return ordered
    if mode == "android":
        return [p for p in suite if not p.get("westlake_only")]
    return list(suite)


def parse_main_element_name(bm_dump_text: str) -> str | None:
    """Extract mainElementName (or first ability name) from `bm dump -n <pkg>` output."""
    for pat in (r'"mainElementName"\s*:\s*"([^"]+)"', r'"abilityName"\s*:\s*"([^"]+)"'):
        m = re.search(pat, bm_dump_text)
        if m and m.group(1):
            return m.group(1)
    return None


def parse_access_token_id(bm_dump_text: str) -> str | None:
    """Extract numeric accessTokenId from `bm dump -n <pkg>` output for OH `atm perm -g`."""
    m = re.search(r'"accessTokenId"\s*:\s*(\d+)', bm_dump_text)
    return m.group(1) if m else None


def hilog_line_pid(line: str) -> str | None:
    """Extract PID token from an OH hilog line (`MM-DD HH:MM:SS.mmm <PID> <TID> ...`)."""
    m = re.match(r"^\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d+\s+(\d+)\s+\d+\s+", line.strip())
    return m.group(1) if m else None


def filter_bms_fail_hilog(
    raw_lines: list[str], fail_markers: list[str], tracked_pid: str, pkg: str
) -> list[str]:
    """Return fail_hilog hits belonging to the probe process (or referencing its bundle/PID)."""
    if not fail_markers:
        return []
    hits: list[str] = []
    for ln in raw_lines:
        if not any(m in ln for m in fail_markers):
            continue
        if tracked_pid:
            lpid = hilog_line_pid(ln)
            if lpid is not None and lpid != tracked_pid and pkg not in ln and tracked_pid not in ln:
                continue
        elif pkg not in ln:
            # Defer unattributed global hilog lines until tracked_pid is known so an unrelated
            # background service warning cannot false-fail a freshly started probe.
            continue
        hits.append(ln)
    return hits


def westlake_commit(tree: Path) -> str:
    head = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(tree), "status", "--porcelain", "--untracked-files=no"],
                           capture_output=True, text=True).stdout.strip()
    return ("dirty-" + head) if dirty else head


# ---- device side -------------------------------------------------------------------------------

class Device:
    def __init__(self, hdc: str, serial: str, staging_dir: Path | None = None):
        self.transport = shlex.split(hdc) + ["-t", serial]
        self.staging_dir = staging_dir

    def _invalidate_interop(self) -> None:
        cache = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"wl-wsl-interop-{os.getuid()}"
        try:
            cache.unlink(missing_ok=True)
        except OSError:
            pass

    def shell(self, command: str, timeout: int = 60) -> str:
        for attempt in range(3):
            try:
                done = subprocess.run(self.transport + ["shell", command], stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, errors="replace", timeout=timeout)
            except subprocess.TimeoutExpired:
                self._invalidate_interop()
                time.sleep(0.5)
                continue
            combined = (done.stdout or "") + (done.stderr or "")
            if "UtilAcceptVsock" in combined and attempt < 2:
                self._invalidate_interop()
                time.sleep(0.5)
                continue
            return (done.stdout or "").replace("\r", "")
        return ""

    def send_file(self, local_path: Path, remote_path: str, timeout: int = 120) -> bool:
        src = local_path.resolve()
        cwd: Path | None = None
        if self.staging_dir is not None:
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            staged = self.staging_dir.resolve() / local_path.name
            shutil.copy2(src, staged)
            src = staged
        send_arg = str(src)
        if self.transport and self.transport[0].endswith(".exe"):
            try:
                send_arg = subprocess.check_output(["wslpath", "-w", str(src)], text=True).strip()
            except Exception:
                send_arg = str(src)
        elif self.staging_dir is not None:
            send_arg = src.name
            cwd = src.parent
        for attempt in range(3):
            try:
                done = subprocess.run(
                    self.transport + ["file", "send", send_arg, remote_path],
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                self._invalidate_interop()
                time.sleep(0.5)
                continue
            combined = (done.stdout or "") + (done.stderr or "")
            if "UtilAcceptVsock" in combined and attempt < 2:
                self._invalidate_interop()
                time.sleep(0.5)
                continue
            if done.returncode == 0 and "Fail" not in combined:
                return True
        return False

    def grep(self, path: str, patterns: list[str]) -> list[str]:
        # One -F -e per marker: this board's toybox grep does not honour \\| alternation reliably.
        args = " ".join("-e " + json.dumps(p) for p in patterns)
        return [line for line in self.shell(f"grep -h -F {args} {path} 2>/dev/null").splitlines() if line.strip()]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_probe(probe: dict[str, Any], args: argparse.Namespace, device: Device, lock: dict[str, Any]) -> dict[str, Any]:
    result = {"probe": probe["name"], "passed": False}
    apk = HERE / probe["apk"]
    pin = lock["applications"].get(probe["lock_key"], {})
    if not apk.exists():
        return {**result, "verdict": "not run: APK not built (run its build.sh)"}
    if sha256(apk) != pin.get("sha256"):
        return {**result, "verdict": "not run: APK differs from its pin in app-inputs.lock.json"}
    tools = args.manifest / "tools"
    # As the corpus launches do: no leftover launcher, and no stale app stages filling /data.
    device.shell('P=$(pidof appspawn-x); [ -n "$P" ] && kill $P; for d in /data/local/tmp/a2hlab-app-* '
                 '/data/app/el2/100/base/org.westlake.imehost/files/a2hlab-source-*; do [ -e "$d" ] && rm -rf "$d"; done',
                 timeout=300)
    prep = args.work / ("prep-" + probe["name"])
    run = args.work / ("run-" + probe["name"])
    for directory in (prep, run):
        shutil.rmtree(directory, ignore_errors=True)
    subprocess.run([sys.executable, str(tools / "prepare_app.py"), "--apk", str(apk), "--app", probe["lock_key"],
                    "--out", str(prep)], cwd=args.manifest, check=True, capture_output=True, timeout=600)
    launch = subprocess.run([sys.executable, str(tools / "probe_source_app.py"), "--workspace", str(args.workspace),
                             "--westlake-source", str(args.westlake_source), "--framework-report", str(args.framework_report),
                             "--app-input", str(prep), "--app", probe["lock_key"], "--hdc", args.hdc,
                             "--serial", args.serial, "--out", str(run)] + shlex.split(args.launch_args),
                            cwd=args.manifest, capture_output=True, text=True, timeout=1200)
    report_path = run / "device-report.json"
    if launch.returncode != 0 or not report_path.exists():
        return {**result, "verdict": "not run: launch failed: " + (launch.stdout + launch.stderr).strip()[-200:]}
    report = json.loads(report_path.read_text())
    child, parent = report.get("child"), report.get("parent")
    log = CHILD_LOG.format(pid=child)
    status, lines, tapped = "pending", [], False
    deadline = time.monotonic() + args.timeout
    try:
        while time.monotonic() < deadline:
            time.sleep(3)
            lines = device.grep(log, markers(probe))
            target = tap_target(lines, probe)
            if target and not tapped:
                device.shell(f"echo '{target[0]} {target[1]}' > {TAP_CHANNEL}")
                tapped = True
                continue
            status = evaluate(lines, probe)
            if status == "pass" and probe.get("fail_hilog"):
                hilog = device.shell(f"hilog -x -P {child}", timeout=120).splitlines()
                hits = [line for line in hilog if any(m in line for m in probe["fail_hilog"])]
                status = evaluate(lines, probe, hits)
                lines += ["(hilog) " + line.strip() for line in hits[:2]]
            if status != "pending":
                break
            if "EXITED" in device.shell(f"[ -d /proc/{child} ] && echo ALIVE || echo EXITED"):
                status = "fail"
                lines.append("(probe process exited)")
                break
    finally:
        (run / "child.stderr").write_text(device.shell(f"cat {log}", timeout=120))
        device.shell(f"kill -9 {child} {parent} 2>/dev/null")
    contracts = contract_results(lines, probe)
    if contracts:
        failed = [c["row"] for c in contracts if not c["passed"]]
        absent = sum(1 for c in contracts if c["outcome"] == "absent")
        summary = (f"{len(contracts) - len(failed) - absent} pass, {absent} truthfully absent, {len(failed)} fail"
                   + (": " + ", ".join(failed) if failed else ""))
        return {**result, "passed": status == "pass" and not failed, "contracts": contracts,
                "verdict": ("timeout: " if status == "pending" else "") + summary}
    verdict_lines = [line.strip() for line in lines if not (probe.get("tap") and probe["tap"]["after"] in line)]
    rows = row_results(lines, probe)
    return {**result, "passed": status == "pass", **({"contracts": rows} if rows else {}),
            "verdict": ("timeout: " if status == "pending" else "") + " | ".join(verdict_lines)[:400]}


class AdbDevice:
    """Native Android reference device transport over adb (handles Windows adb.exe under WSL)."""

    def __init__(self, adb: str, serial: str, staging_dir: Path | None = None):
        self.adb = adb
        self.serial = serial
        self.staging_dir = staging_dir
        self.env = dict(os.environ)
        if adb.endswith(".exe"):
            self._refresh_wsl_interop()

    def _refresh_wsl_interop(self) -> None:
        run_wsl = Path("/run/WSL")
        if not run_wsl.is_dir():
            return
        socks = sorted(run_wsl.glob("*_interop"), key=lambda p: p.stat().st_mtime, reverse=True)
        for s in socks:
            env = {**os.environ, "WSL_INTEROP": str(s)}
            try:
                r = subprocess.run(
                    ["/mnt/c/Windows/System32/whoami.exe"],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=3,
                )
                if r.returncode == 0:
                    self.env["WSL_INTEROP"] = str(s)
                    return
            except Exception:
                continue

    def _run(self, cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            shlex.split(self.adb) + ["-s", self.serial] + cmd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )

    def shell(self, command: str, timeout: int = 60) -> str:
        try:
            done = self._run(["shell", command], timeout=timeout)
            return (done.stdout or "").replace("\r", "")
        except subprocess.TimeoutExpired:
            return ""

    def logcat_clear(self) -> None:
        try:
            self._run(["logcat", "-c"], timeout=15)
        except subprocess.TimeoutExpired:
            pass

    def logcat_dump(self, timeout: int = 30) -> str:
        try:
            done = self._run(["logcat", "-d"], timeout=timeout)
            return (done.stdout or "").replace("\r", "")
        except subprocess.TimeoutExpired:
            return ""

    def install(self, apk: Path, timeout: int = 90) -> tuple[bool, str]:
        target = apk
        staged: Path | None = None
        if self.staging_dir is not None:
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            staged = self.staging_dir / apk.name
            shutil.copy2(apk, staged)
            target = staged
        try:
            path_arg = str(target)
            if self.adb.endswith(".exe"):
                path_arg = subprocess.check_output(["wslpath", "-w", str(target)], text=True).strip()
            done = self._run(["install", "-r", "-g", path_arg], timeout=timeout)
            out = ((done.stdout or "") + "\n" + (done.stderr or "")).replace("\r", "").strip()
            return (done.returncode == 0 and "Success" in out), out
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


def run_probe_android(probe: dict[str, Any], args: argparse.Namespace, device: AdbDevice) -> dict[str, Any]:
    """Run a white-box probe on a native Android reference phone (`adb install -r -g` + `am start` + `logcat`)."""
    result = {"probe": probe["name"], "passed": False}
    apk = HERE / probe["apk"]
    if not apk.exists():
        return {**result, "verdict": "not run: APK not built (run its build.sh)"}
    pkg = probe.get("package") or apk_package_name(HERE / probe["name"])
    if not pkg:
        return {**result, "verdict": "not run: could not determine package from AndroidManifest.xml"}

    device.shell(f"am force-stop {pkg} >/dev/null 2>&1 || true; pm uninstall {pkg} >/dev/null 2>&1 || true", timeout=30)
    ok, inst_out = device.install(apk, timeout=90)
    if not ok:
        return {**result, "verdict": f"not run: adb install failed: {inst_out[-180:]}"}

    comp = apk_main_activity(HERE / probe["name"], pkg)
    device.logcat_clear()
    device.shell("input keyevent KEYCODE_WAKEUP; wm dismiss-keyguard", timeout=15)
    start_out = device.shell(f"am start -W -n {comp}", timeout=30)
    if "Error" in start_out and "Status: ok" not in start_out:
        device.shell(f"pm uninstall {pkg} >/dev/null 2>&1 || true", timeout=20)
        return {**result, "verdict": f"not run: am start failed: {start_out.strip()[-180:]}"}

    pats = markers(probe)
    status, lines, tapped = "pending", [], False
    seen_lines: set[str] = set()
    deadline = time.monotonic() + min(args.timeout, 60)
    run_dir = args.work / ("android-" + probe["name"])
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        while time.monotonic() < deadline:
            time.sleep(2.0)
            raw_log = device.logcat_dump(timeout=30)
            matched = [ln for ln in raw_log.splitlines() if any(p in ln for p in pats)]
            accumulate_lines(lines, seen_lines, matched)
            target = tap_target(lines, probe)
            if target and not tapped:
                device.shell(f"input tap {target[0]} {target[1]}", timeout=15)
                tapped = True
                continue
            status = evaluate(lines, probe)
            if status != "pending":
                break
            if "FATAL EXCEPTION" in raw_log and pkg in raw_log:
                status = "fail"
                lines.append("(probe crashed with FATAL EXCEPTION)")
                break
        (run_dir / "logcat.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    finally:
        device.shell(f"am force-stop {pkg} >/dev/null 2>&1 || true; pm uninstall {pkg} >/dev/null 2>&1 || true", timeout=30)

    contracts = contract_results(lines, probe)
    if contracts:
        failed = [c["row"] for c in contracts if not c["passed"]]
        absent = sum(1 for c in contracts if c["outcome"] == "absent")
        summary = (f"{len(contracts) - len(failed) - absent} pass, {absent} truthfully absent, {len(failed)} fail"
                   + (": " + ", ".join(failed) if failed else ""))
        return {**result, "passed": status == "pass" and not failed, "contracts": contracts,
                "verdict": ("timeout: " if status == "pending" else "") + summary}
    verdict_lines = [line.strip() for line in lines if not (probe.get("tap") and probe["tap"]["after"] in line)]
    rows = row_results(lines, probe)
    return {**result, "passed": status == "pass", **({"contracts": rows} if rows else {}),
            "verdict": ("timeout: " if status == "pending" else "") + " | ".join(verdict_lines)[:400]}


class HilogStream:
    """Host-side live streaming `hilog | grep -F --line-buffered` collector.

    Prevents 60fps GL/WMS ring-buffer spam (`SetMetadata` / `BufferQueue`) from evicting
    probe verdict lines (`[WL-GL-PROBE]`, `[WL-CONTRACT]`, etc.) between poll cycles.
    """

    def __init__(self, transport: list[str], grep_args: str):
        self._transport = list(transport)
        self._grep_args = grep_args
        self._pidfile = f"/data/local/tmp/wl_hilog_{os.getpid()}_{id(self)}.pid"
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._lines: list[str] = []

    def start(self) -> None:
        # Record the exact device-side hilog PID via `sh -c 'echo $$ > pidfile; exec hilog'`
        # so stop() can reap the remote hilog process cleanly (terminating host hdc.exe alone
        # leaves hdcd child hilog processes running at ~35% CPU each and starves audio/WMS probes).
        cmd = self._transport + [
            "shell",
            f"sh -c 'echo $$ > {self._pidfile}; exec hilog 2>/dev/null' "
            f"| grep -F --line-buffered {self._grep_args} 2>/dev/null",
        ]
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                errors="replace",
                bufsize=1,
            )
        except OSError:
            self._proc = None
            return
        self._thread = threading.Thread(target=self._reader, daemon=True)
        self._thread.start()

    def _reader(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            for raw in self._proc.stdout:
                ln = raw.replace("\r", "").strip()
                if not ln or "ExecuteCommand cmd:" in ln or "HDC_LOG:" in ln:
                    continue
                with self._lock:
                    self._lines.append(ln)
        except Exception:
            pass

    def snapshot(self) -> list[str]:
        with self._lock:
            return list(self._lines)

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        # Reap the exact device-side hilog PID first so the remote pipeline exits cleanly on EOF.
        try:
            subprocess.run(
                self._transport + [
                    "shell",
                    f"if [ -f {self._pidfile} ]; then kill -9 $(cat {self._pidfile}) 2>/dev/null || true; "
                    f"rm -f {self._pidfile}; fi",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8.0,
                check=False,
            )
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:
                pass
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass


def is_bms_screen_locked(wms_dump_text: str) -> bool:
    """Return True when OH WindowManagerService shows an active (ZOrd >= 0) SCBScreenLock window."""
    for line in wms_dump_text.splitlines():
        s = line.strip()
        if "ScreenLock" not in s and "Keyguard" not in s:
            continue
        parts = s.split()
        # WindowName DisplayId Pid WinId Type Mode Flag ZOrd ...
        if len(parts) >= 8:
            try:
                if int(parts[7]) >= 0:
                    return True
            except ValueError:
                pass
    return False


def ensure_bms_unlocked(device: Device) -> None:
    """Wake display and dismiss OH lockscreen if active so `aa start` and vsync do not stall."""
    device.shell("power-shell setmode 602 >/dev/null 2>&1 || true; power-shell wakeup >/dev/null 2>&1 || true", timeout=15)
    wms = device.shell("hidumper -s WindowManagerService -a -a 2>/dev/null", timeout=15)
    if is_bms_screen_locked(wms):
        device.shell("uinput -T -m 540 2000 540 500 250 >/dev/null 2>&1 || true", timeout=15)
        time.sleep(0.8)


def run_probe_bms(probe: dict[str, Any], args: argparse.Namespace, device: Device) -> dict[str, Any]:
    """Run a white-box probe via native OH BMS (`bm install -p` + `aa start` + live `hilog` stream)."""
    result = {"probe": probe["name"], "passed": False}
    apk = HERE / probe["apk"]
    if not apk.exists():
        return {**result, "verdict": "not run: APK not built (run its build.sh)"}
    pkg = probe.get("package") or apk_package_name(HERE / probe["name"])
    if not pkg:
        return {**result, "verdict": "not run: could not determine package from AndroidManifest.xml"}

    remote_dir = f"/data/local/tmp/wl_probe_{probe['name']}"
    remote_apk = f"{remote_dir}/{apk.name}"
    device.shell(f"rm -rf {remote_dir} && mkdir -p {remote_dir}", timeout=30)
    if not device.send_file(apk, remote_apk, timeout=120):
        return {**result, "verdict": "not run: hdc file send failed"}

    inst_out = ""
    for _inst_try in range(2):
        inst_out = device.shell(f"bm uninstall -n {pkg} >/dev/null 2>&1 || true; bm install -p {remote_apk}", timeout=90)
        if "successfully" in inst_out.lower():
            break
        if "9568260" in inst_out or "internal error" in inst_out.lower():
            time.sleep(1.5)
            continue
        break
    if "successfully" not in inst_out.lower():
        device.shell(f"rm -rf {remote_dir}", timeout=20)
        return {**result, "verdict": f"not run: bm install failed: {inst_out.strip()[-180:]}"}
    # Let OHOS SceneBoard finish async PACKAGE_ADDED desktop/session registration before aa start.
    time.sleep(2.0)

    bm_dump = device.shell(f"bm dump -n {pkg}", timeout=30)
    ability = parse_main_element_name(bm_dump) or f"{pkg}.MainActivity"
    oh_perms = probe.get("oh_permissions") or []
    if oh_perms:
        token_id = parse_access_token_id(bm_dump)
        if token_id:
            grant_cmds = "; ".join(
                f"atm perm -g -i {token_id} -p {shlex.quote(p)} >/dev/null 2>&1 || true"
                for p in oh_perms
            )
            device.shell(grant_cmds, timeout=20)

    pats = markers(probe)
    fail_hilog = probe.get("fail_hilog") or []
    all_pats = list(dict.fromkeys(pats + fail_hilog + ["FATAL EXCEPTION", "UnsatisfiedLinkError"]))
    grep_args = " ".join("-e " + json.dumps(p) for p in all_pats)

    # Keep display awake & unlock keyguard so `aa start` and SurfaceView/TextureView vsync never stall.
    ensure_bms_unlocked(device)
    device.shell("hilog -r >/dev/null 2>&1 || true", timeout=15)
    stream = HilogStream(device.transport, grep_args)
    stream.start()
    time.sleep(0.4)

    start_out = device.shell(f"aa start -b {pkg} -a {ability}", timeout=30)
    if "screen cannot be unlocked" in start_out.lower():
        device.shell(
            "power-shell setmode 602 >/dev/null 2>&1 || true; "
            "power-shell wakeup >/dev/null 2>&1; sleep 0.5; "
            "uinput -T -m 540 2100 540 400 300 >/dev/null 2>&1; sleep 0.8; "
            "uinput -T -m 540 2100 540 400 300 >/dev/null 2>&1",
            timeout=15,
        )
        time.sleep(1.0)
        start_out = device.shell(f"aa start -b {pkg} -a {ability}", timeout=30)
    if "error:" in start_out.lower() and "successfully" not in start_out.lower():
        stream.stop()
        device.shell(f"bm uninstall -n {pkg} >/dev/null 2>&1 || true; rm -rf {remote_dir}", timeout=30)
        return {**result, "verdict": f"not run: aa start failed: {start_out.strip()[-180:]}"}

    status, lines, hilog_hits, tapped = "pending", [], [], False
    seen_lines: set[str] = set()
    seen_hilog: set[str] = set()
    tracked_pid = ""
    deadline = time.monotonic() + min(max(args.timeout, 30), 180)
    run_dir = args.work / ("bms-" + probe["name"])
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        while time.monotonic() < deadline:
            time.sleep(2.0)
            ps_out = device.shell(f"ps -ef | grep '{pkg}' | grep -v grep", timeout=8)
            pid = ""
            for _ln in ps_out.splitlines():
                _parts = _ln.split()
                if len(_parts) >= 2 and _parts[1].isdigit() and pkg in _parts[-1]:
                    pid = _parts[1]
                    break
            if pid:
                tracked_pid = pid
            # Combine live streamed lines (immune to ring-buffer wrap) with non-blocking hilog -z fallback.
            raw_lines = stream.snapshot()
            if not raw_lines:
                if tracked_pid:
                    hilog_cmd = f"hilog -z 2000 -P {tracked_pid} 2>/dev/null | grep -F {grep_args} 2>/dev/null"
                else:
                    hilog_cmd = f"hilog -z 2000 2>/dev/null | grep -F {grep_args} 2>/dev/null"
                raw_lines = [ln for ln in device.shell(hilog_cmd, timeout=15).splitlines() if ln.strip()]
                raw_lines = [ln for ln in raw_lines if "ExecuteCommand cmd:hilog" not in ln and "HDC_LOG:" not in ln]
            matched_pats = [ln for ln in raw_lines if any(p in ln for p in pats)]
            if not tracked_pid:
                for _ml in matched_pats:
                    _inferred = hilog_line_pid(_ml)
                    if _inferred:
                        tracked_pid = _inferred
                        break
            accumulate_lines(lines, seen_lines, matched_pats)
            accumulate_lines(hilog_hits, seen_hilog, filter_bms_fail_hilog(raw_lines, fail_hilog, tracked_pid, pkg))
            target = tap_target(lines, probe)
            if target and not tapped:
                device.shell(f"uinput -T -c {target[0]} {target[1]} >/dev/null 2>&1", timeout=15)
                tapped = True
                continue
            status = evaluate(lines, probe, hilog_hits)
            if status != "pending":
                break
            if not pid and time.monotonic() + 5 < deadline and raw_lines:
                if any("FATAL EXCEPTION" in ln or "UnsatisfiedLinkError" in ln for ln in raw_lines):
                    status = "fail"
                    lines.append("(probe crashed: " + next(ln for ln in raw_lines if "FATAL EXCEPTION" in ln or "UnsatisfiedLinkError" in ln)[-160:] + ")")
                    break
        (run_dir / "hilog.txt").write_text("\n".join(lines + ["(hilog) " + h for h in hilog_hits]) + "\n", encoding="utf-8")
    finally:
        stream.stop()
        device.shell(
            f"aa force-stop {pkg} >/dev/null 2>&1 || true; "
            f"bm uninstall -n {pkg} >/dev/null 2>&1 || true; "
            f"rm -rf {remote_dir}",
            timeout=30,
        )
        # Let OHOS SceneBoard finish async PACKAGE_REMOVED / SceneSession teardown (~1.5s)
        # before the next probe installs and starts its Activity.
        time.sleep(2.5)

    if hilog_hits:
        lines += ["(hilog) " + h.strip() for h in hilog_hits[:2]]
    contracts = contract_results(lines, probe)
    if contracts:
        failed = [c["row"] for c in contracts if not c["passed"]]
        absent = sum(1 for c in contracts if c["outcome"] == "absent")
        summary = (f"{len(contracts) - len(failed) - absent} pass, {absent} truthfully absent, {len(failed)} fail"
                   + (": " + ", ".join(failed) if failed else ""))
        return {**result, "passed": status == "pass" and not failed, "contracts": contracts,
                "verdict": ("timeout: " if status == "pending" else "") + summary}
    verdict_lines = [line.strip() for line in lines if not (probe.get("tap") and probe["tap"]["after"] in line)]
    rows = row_results(lines, probe)
    return {**result, "passed": status == "pass", **({"contracts": rows} if rows else {}),
            "verdict": ("timeout: " if status == "pending" else "") + " | ".join(verdict_lines)[:400]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("westlake", "bms", "android"), default="westlake",
                        help="Launch mode: 'westlake' (probe_source_app.py), 'bms' (OH bm install + aa start), "
                             "or 'android' (native Android reference phone via adb).")
    parser.add_argument("--suite", type=Path, default=HERE / "suite.json")
    parser.add_argument("--manifest", type=Path, help="launcher repo: tools/, app-inputs.lock.json (westlake mode)")
    parser.add_argument("--workspace", type=Path, help="source workspace passed to probe_source_app.py (westlake mode)")
    parser.add_argument("--westlake-source", type=Path, help="westlake source tree (westlake mode)")
    parser.add_argument("--framework-report", type=Path, help="device-report.json of the build under test (westlake mode)")
    parser.add_argument("--commit-label", default="", help="commit/build label (used in --mode bms/android)")
    parser.add_argument("--gpu-stack", default="", help="optional GPU stack label recorded in results JSON")
    parser.add_argument("--staging-dir", type=Path, help="optional local staging dir for WSL hdc/adb file transfer")
    parser.add_argument("--hdc", default="", help="OH hdc executable or wrapper (required in westlake/bms modes)")
    parser.add_argument("--adb", default="", help="Android adb executable (required in android mode)")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--work", required=True, type=Path, help="scratch directory for staged inputs and launch reports")
    parser.add_argument("--results", required=True, type=Path, help="probe-results.json to merge into (created if absent)")
    parser.add_argument("--only", action="append", default=[], help="run only these probes; repeat")
    parser.add_argument("--timeout", type=int, default=120, help="seconds to wait for a probe's verdict")
    parser.add_argument("--launch-args", default="",
                        help="the provider's own launch arguments, passed to probe_source_app.py as given")
    args = parser.parse_args()

    raw_suite = json.loads(args.suite.read_text())["probes"]
    suite = filter_suite_for_mode(raw_suite, args.mode, args.only)
    args.work.mkdir(parents=True, exist_ok=True)

    lock: dict[str, Any] = {}
    if args.mode == "android":
        if not args.adb:
            parser.error("--adb is required in --mode android")
        adb_dev = AdbDevice(args.adb, args.serial, staging_dir=args.staging_dir)
        adb_dev.shell("svc power stayon usb", timeout=15)
        rel = adb_dev.shell("getprop ro.build.version.release", timeout=15).strip()
        sdk = adb_dev.shell("getprop ro.build.version.sdk", timeout=15).strip()
        lineage = adb_dev.shell("getprop ro.lineage.version", timeout=15).strip()
        firmware = f"Android-{rel}-API{sdk}" + (f"-{lineage}" if lineage else "")
        commit = args.commit_label or f"android{rel}-api{sdk}-native"
        device: Any = adb_dev
    else:
        if not args.hdc:
            parser.error("--hdc is required in --mode westlake and --mode bms")
        device = Device(args.hdc, args.serial, staging_dir=args.staging_dir)
        if args.mode == "westlake":
            for req in ("manifest", "workspace", "westlake_source", "framework_report"):
                if getattr(args, req) is None:
                    parser.error(f"--{req.replace('_', '-')} is required in --mode westlake")
            lock = json.loads((args.manifest / "app-inputs.lock.json").read_text())
            commit = westlake_commit(args.westlake_source)
        else:
            commit = args.commit_label or (westlake_commit(args.westlake_source) if args.westlake_source else "bms-live")
        firmware = device.shell("param get const.ohos.fullname 2>/dev/null", timeout=15).strip()

    today = datetime.date.today().isoformat()
    new = []
    try:
        for probe in suite:
            if args.mode == "android":
                outcome = run_probe_android(probe, args, device)
            elif args.mode == "bms":
                outcome = run_probe_bms(probe, args, device)
            else:
                outcome = run_probe(probe, args, device, lock)
            meta = {"device": args.serial, "firmware": firmware, **({"gpu_stack": args.gpu_stack} if args.gpu_stack else {})}
            new.append({"probe": outcome["probe"], "westlake_commit": commit, "date": today,
                        "verdict": outcome["verdict"], "passed": outcome["passed"], **meta})
            new += [{"probe": c["probe"], "row": c["row"], "outcome": c["outcome"], "westlake_commit": commit,
                     "date": today, "verdict": c["verdict"], "passed": c["passed"], **meta} for c in outcome.get("contracts", [])]
            print(f"{'PASS' if outcome['passed'] else 'FAIL'} {probe['name']}: {outcome['verdict'][:160]}", flush=True)
    finally:
        if args.mode == "android":
            device.shell("svc power stayon false", timeout=15)

    document = json.loads(args.results.read_text()) if args.results.exists() else {"results": []}
    if firmware:
        document["firmware"] = firmware
    if args.gpu_stack:
        document["gpu_stack"] = args.gpu_stack
    document["device"] = args.serial
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(dump(merge_results(document, new)))
    failed = [r["probe"] for r in new if not r["passed"]]
    print(f"{len(new) - len(failed)}/{len(new)} passed on {args.mode} {commit[:24]}" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
