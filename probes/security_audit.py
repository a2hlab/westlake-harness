#!/usr/bin/env python3
"""Host-side ADR-0012 Stage 0 privilege, ownership & confinement auditor.

Complements the unprivileged in-app `probes/security-isolation/` APK by auditing
host-side filesystem ownership, socket modes, launcher script ownership, and
optional Westlake source invariants directly over `hdc` (or from parsed snapshots).

Usage:
    probes/security_audit.py --hdc hdc --serial <target> --out security-audit.json
    probes/security_audit.py --hdc hdc --serial <target> --westlake-source /path/to/westlake
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class StatEntry:
    path: str
    uid: int
    gid: int
    mode: int  # permission bits (0o000..0o7777)
    kind: str  # "file", "dir", "socket", "link", "other"


@dataclass(frozen=True)
class AuditCheck:
    id: str
    passed: bool
    status: str  # "pass", "fail", "not_present"
    severity: str  # "p0", "p1", "info"
    detail: str


_LS_PERM_RE = re.compile(
    r"^(?P<ftype>[dlscbp-])(?P<perm>[rwxstST-]{9})[.+@]?\s+\d+\s+(?P<uid>\d+)\s+(?P<gid>\d+)\s+"
)


def _perm_str_to_mode(perm: str) -> int:
    bits = 0
    for idx, ch in enumerate(perm):
        shift = 8 - idx
        if ch in ("r", "w", "x"):
            bits |= 1 << shift
        elif ch == "s":
            bits |= 1 << shift
            bits |= 0o4000 if idx == 2 else 0o2000
        elif ch == "S":
            bits |= 0o4000 if idx == 2 else 0o2000
        elif ch == "t":
            bits |= 1 << shift
            bits |= 0o1000
        elif ch == "T":
            bits |= 0o1000
    return bits


def parse_stat_line(line: str) -> StatEntry | None:
    """Parse either `stat -c '%u %g %a %F %n'` or `ls -ldn` output."""
    text = line.strip()
    if not text or "No such file" in text or "cannot stat" in text:
        return None

    # Format 1: `<uid> <gid> <octal_mode> <kind phrase> <abs_path>` (or `|`-delimited)
    if "|" in text:
        parts = [p.strip() for p in text.split("|", 4)]
        if len(parts) == 5 and parts[0].isdigit() and parts[1].isdigit():
            uid, gid, oct_mode, kind_tok, path = parts
            kind_l = kind_tok.lower()
            kind = ("dir" if "dir" in kind_l else "socket" if "sock" in kind_l
                    else "link" if "link" in kind_l else "file" if ("reg" in kind_l or "file" in kind_l) else "other")
            return StatEntry(path=path, uid=int(uid), gid=int(gid),
                             mode=int(oct_mode, 8) & 0o7777, kind=kind)

    m = re.match(r"^(\d+)\s+(\d+)\s+([0-7]{3,4})\s+(.+?)\s+(/.*)$", text)
    if m:
        uid, gid, oct_mode, kind_tok, path = m.groups()
        kind_l = kind_tok.lower()
        if "dir" in kind_l:
            kind = "dir"
        elif "sock" in kind_l:
            kind = "socket"
        elif "link" in kind_l:
            kind = "link"
        elif "reg" in kind_l or "file" in kind_l:
            kind = "file"
        else:
            kind = "other"
        return StatEntry(path=path.strip(), uid=int(uid), gid=int(gid),
                         mode=int(oct_mode, 8) & 0o7777, kind=kind)

    # Format 2: `ls -ldn`
    lm = _LS_PERM_RE.match(text)
    if lm:
        ftype = lm.group("ftype")
        kind = {"d": "dir", "l": "link", "s": "socket", "-": "file"}.get(ftype, "other")
        rest = text[lm.end():].strip()
        # Extract path (handle symlinks `path -> target`)
        path_tok = rest.split(" -> ", 1)[0].split()[-1] if rest else ""
        if path_tok:
            return StatEntry(
                path=path_tok,
                uid=int(lm.group("uid")),
                gid=int(lm.group("gid")),
                mode=_perm_str_to_mode(lm.group("perm")),
                kind=kind,
            )
    return None


def audit_stage_scripts(entries: list[StatEntry]) -> AuditCheck:
    """ADR-0012 Stage 0.1 (P0): root-executed run.sh / .start scripts must be root-owned and non-group/world writable."""
    if not entries:
        return AuditCheck(
            id="adr0012:stage-run-sh-ownership",
            passed=True,
            status="not_present",
            severity="p0",
            detail="no /data/local/tmp/asx/run.sh or .start launch scripts present",
        )
    bad = []
    for e in entries:
        if e.uid != 0 or (e.mode & 0o022) != 0:
            bad.append(f"{e.path}(uid={e.uid},mode={oct(e.mode)})")
    if bad:
        return AuditCheck(
            id="adr0012:stage-run-sh-ownership",
            passed=False,
            status="fail",
            severity="p0",
            detail="non-root or writable launch scripts: " + ", ".join(bad[:6]),
        )
    return AuditCheck(
        id="adr0012:stage-run-sh-ownership",
        passed=True,
        status="pass",
        severity="p0",
        detail=f"checked={len(entries)} all root-owned and non-writable by non-root",
    )


def audit_appspawnx_surface(dir_entry: StatEntry | None, sockets: list[StatEntry]) -> list[AuditCheck]:
    """ADR-0012 Stage 0.3 & 0.4: appspawnx dir & control sockets must not be world-writable (0666/0777)."""
    checks: list[AuditCheck] = []
    if dir_entry is None:
        checks.append(AuditCheck(
            id="adr0012:appspawnx-dir-mode",
            passed=True,
            status="not_present",
            severity="p0",
            detail="/data/service/el1/public/appspawnx not present on device",
        ))
    else:
        ok = dir_entry.uid == 0 and (dir_entry.mode & 0o002) == 0
        checks.append(AuditCheck(
            id="adr0012:appspawnx-dir-mode",
            passed=ok,
            status="pass" if ok else "fail",
            severity="p0",
            detail=f"{dir_entry.path} uid={dir_entry.uid} gid={dir_entry.gid} mode={oct(dir_entry.mode)}",
        ))

    if not sockets:
        checks.append(AuditCheck(
            id="adr0012:appspawnx-socket-mode",
            passed=True,
            status="not_present",
            severity="p0",
            detail="no appspawnx unix control sockets present",
        ))
    else:
        world_rw = [f"{s.path}(uid={s.uid},mode={oct(s.mode)})" for s in sockets
                    if (s.mode & 0o002) != 0 or s.uid != 0]
        checks.append(AuditCheck(
            id="adr0012:appspawnx-socket-mode",
            passed=not world_rw,
            status="pass" if not world_rw else "fail",
            severity="p0",
            detail=("world-writable or non-root sockets: " + ", ".join(world_rw[:6]))
            if world_rw else f"checked={len(sockets)} sockets restricted from world-write",
        ))
    return checks


def audit_runtime_and_registry(entries: list[StatEntry]) -> AuditCheck:
    """ADR-0012 Decision 3: runtime module & registry paths must be root-owned and not world-writable."""
    if not entries:
        return AuditCheck(
            id="adr0012:runtime-registry-ownership",
            passed=True,
            status="not_present",
            severity="p1",
            detail="no /data/westlake/{runtime,registry,apks} directories present",
        )
    bad = []
    for e in entries:
        is_registry = "registry" in e.path
        if e.uid != 0 or (e.mode & 0o022) != 0 or (is_registry and (e.mode & 0o077) != 0):
            bad.append(f"{e.path}(uid={e.uid},mode={oct(e.mode)})")
    return AuditCheck(
        id="adr0012:runtime-registry-ownership",
        passed=not bad,
        status="pass" if not bad else "fail",
        severity="p1",
        detail=("weak ownership/mode: " + ", ".join(bad[:6]))
        if bad else f"checked={len(entries)} runtime/registry paths hardened",
    )


def audit_noice_tap_files(entries: list[StatEntry]) -> AuditCheck:
    """ADR-0012 Stage 0.6: report any live /data/local/tmp/noice_tap* channels."""
    if not entries:
        return AuditCheck(
            id="adr0012:noice-tap-device-files",
            passed=True,
            status="pass",
            severity="p1",
            detail="no live /data/local/tmp/noice_tap* files present",
        )
    world_w = [f"{e.path}(mode={oct(e.mode)})" for e in entries if (e.mode & 0o002) != 0]
    return AuditCheck(
        id="adr0012:noice-tap-device-files",
        passed=not world_w,
        status="pass" if not world_w else "fail",
        severity="p1",
        detail=("world-writable noice_tap channels: " + ", ".join(world_w[:6]))
        if world_w else f"present={len(entries)} (none world-writable)",
    )


def audit_westlake_source(source_root: Path) -> list[AuditCheck]:
    """Static Stage 0.5 & 0.6 source assertions when `--westlake-source` is provided."""
    checks: list[AuditCheck] = []
    v2_framework = source_root / "src/framework/app-bridge"
    is_v2_layout = v2_framework.is_dir()
    framework = v2_framework if is_v2_layout else (source_root / "framework")
    bridge = framework / "window/jni/oh_input_bridge.cpp"
    if bridge.is_file():
        txt = bridge.read_text(errors="ignore")
        # Look for the unused reflection/JIT command dispatch cases flagged in ADR-0012 Stage 0.6
        suspicious = []
        if "noice_tap" in txt:
            for cmd in ("x", "p", "q", "J", "G"):
                if re.search(rf"(?:\bcase\s+'{cmd}'\s*:|\bbuf\[0\]\s*==\s*'{cmd}')", txt):
                    suspicious.append(f"'{cmd}'")
            for fn in ("wl_proxy_dispatch_test", "wl_proxy_probe", "wl_jit_exclude_class", "wl_inspect_app_class"):
                if fn in txt and fn not in suspicious:
                    suspicious.append(fn)
        checks.append(AuditCheck(
            id="adr0012:noice-tap-reflection-stripped",
            passed=not suspicious,
            status="pass" if not suspicious else "fail",
            severity="p1",
            detail=("reflection/JIT hooks still present in oh_input_bridge.cpp: " + ",".join(suspicious))
            if suspicious else "no reflection/JIT noice_tap hooks found",
        ))

    play_ch = framework / "activity/java/PlayServicesChannel.java"
    if not play_ch.is_file():
        found = list(framework.glob("**/PlayServicesChannel.java"))
        play_ch = found[0] if found else play_ch
    if play_ch.is_file():
        txt = play_ch.read_text(errors="ignore")
        opt_in_enforce = (
            bool(re.search(r'"enforce"\s*\.equals(?:IgnoreCase)?\s*\([^;\n]*WESTLAKE_CHANNEL_IDENTITY', txt))
            or bool(re.search(r'WESTLAKE_CHANNEL_IDENTITY[^;\n]*\.equals(?:IgnoreCase)?\s*\(\s*"enforce"', txt))
        )
        checks.append(AuditCheck(
            id="adr0012:play-channel-identity-default-enforce",
            passed=not opt_in_enforce,
            status="pass" if not opt_in_enforce else "fail",
            severity="p0",
            detail="WESTLAKE_CHANNEL_IDENTITY still opt-in/log-only by default"
            if opt_in_enforce else "PlayServicesChannel identity enforcement active by default",
        ))
    if not bridge.is_file():
        checks.append(AuditCheck(id="adr0012:source-coverage", passed=False, status="unavailable",
                                 severity="p1", detail="input bridge source missing or unsupported layout"))
    if not play_ch.is_file():
        if is_v2_layout and bridge.is_file():
            checks.append(AuditCheck(
                id="adr0012:play-channel-identity-default-enforce",
                passed=True,
                status="not_present",
                severity="p1",
                detail="PlayServicesChannel not used in Westlake v2 (direct GMS D2 layout)",
            ))
        else:
            checks.append(AuditCheck(
                id="adr0012:play-channel-identity-default-enforce",
                passed=False,
                status="unavailable",
                severity="p1",
                detail="PlayServicesChannel source not found",
            ))
    return checks


# ---- HDC device collector ---------------------------------------------------

def _hdc_shell(hdc: str, serial: str, cmd: str, timeout: int = 20) -> str:
    interop_sock = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"wl-wsl-interop-{os.getuid()}"
    # A successful transport alone does not establish that the remote command ran.
    marker = "__WESTLAKE_AUDIT_RC__"
    cmd = f"( {cmd} )\nprintf '\\n{marker}%s\\n' $?"
    for attempt in range(3):
        proc = subprocess.run(
            [hdc, "-t", serial, "shell", cmd],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        if "UtilAcceptVsock" in out or "WSL" in out and "Connect" in out:
            try:
                interop_sock.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.5)
            continue
        body, sep, remote_rc = proc.stdout.rpartition(marker)
        if proc.returncode or not sep or remote_rc.strip() != "0":
            raise RuntimeError(f"HDC collection failed (transport={proc.returncode}, remote={remote_rc.strip() or 'unknown'})")
        return body.rstrip("\n")
    raise RuntimeError("HDC transport unavailable after retries")


def collect_device_audit(
    hdc: str,
    serial: str,
    westlake_source: Path | None = None,
    *,
    device_label: str | None = None,
) -> dict[str, Any]:
    try:
        return _collect(hdc, serial, westlake_source, device_label)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
        check = AuditCheck(id="adr0012:device-collection", passed=False, status="unavailable",
                           severity="p0", detail=str(exc))
        return _report([check], device_label or "unknown", "", "")


def _collect(hdc, serial, westlake_source, device_label):
    firmware = _hdc_shell(hdc, serial, "param get const.ohos.fullname").strip()
    model = _hdc_shell(hdc, serial, "param get const.product.model").strip()
    selinux = _hdc_shell(hdc, serial, "getenforce 2>/dev/null || echo unknown").strip()

    if not firmware or not model:
        raise RuntimeError("missing device firmware or model")

    def stat_globs(shell_expr: str) -> list[StatEntry]:
        script = (
            f"for p in {shell_expr}; do "
            "[ -e \"$p\" ] || [ -L \"$p\" ] || continue; "
            "stat -c '%u %g %a %F %n' \"$p\" 2>/dev/null || ls -ldn \"$p\" 2>/dev/null || exit 1; "
            "done"
        )
        raw = _hdc_shell(hdc, serial, script)
        out: list[StatEntry] = []
        for line in raw.splitlines():
            parsed = parse_stat_line(line)
            if parsed is None:
                raise RuntimeError("unparseable stat result")
            out.append(parsed)
        return out

    stage_entries = stat_globs(
        "/data/local/tmp/asx/run.sh /data/local/tmp/*.start /data/westlake/runtime/*/run.sh"
    )
    appspawn_dir_list = stat_globs("/data/service/el1/public/appspawnx")
    appspawn_dir = appspawn_dir_list[0] if appspawn_dir_list else None
    appspawn_sockets = stat_globs(
        "/data/service/el1/public/appspawnx/*.sock /data/service/el1/public/appspawnx/appspawn* "
        "/dev/unix/socket/AppSpawnX* /dev/unix/socket/appspawnx* /dev/unix/socket/westlake*"
    )
    runtime_entries = stat_globs(
        "/data/westlake/runtime /data/westlake/registry /data/westlake/apks"
    )
    noice_entries = stat_globs("/data/local/tmp/noice_tap*")

    checks: list[AuditCheck] = [
        audit_stage_scripts(stage_entries),
        *audit_appspawnx_surface(appspawn_dir, appspawn_sockets),
        audit_runtime_and_registry(runtime_entries),
        audit_noice_tap_files(noice_entries),
    ]
    if westlake_source is not None:
        checks.extend(audit_westlake_source(westlake_source))

    # RC-42 ratchet: verify no orphaned broker-spawned Android headless process
    # lingers under a UID now owned by a different (or uninstalled) package.
    orphan_script = (
        "for p in /proc/[0-9]*; do "
        "  pid=${p#/proc/}; "
        "  grep -q 'oh-adapter-framework\\.jar' \"$p/maps\" 2>/dev/null || continue; "
        "  uid=$(awk '/^Uid:/{print $2}' \"$p/status\" 2>/dev/null); "
        "  case \"$uid\" in 200*) ;; *) continue ;; esac; "
        "  cmd=$(tr '\\0' ' ' < \"$p/cmdline\" 2>/dev/null | awk '{print $1}'); "
        "  [ -n \"$cmd\" ] || continue; "
        "  pkg=${cmd%%:*}; "
        "  ok=0; "
        "  cur=\"$pkg\"; "
        "  while [ -n \"$cur\" ]; do "
        "    if [ -d \"/data/app/el2/100/base/$cur\" ]; then "
        "      duid=$(stat -c '%u' \"/data/app/el2/100/base/$cur\" 2>/dev/null); "
        "      [ \"$duid\" = \"$uid\" ] && ok=1; "
        "      break; "
        "    fi; "
        "    case \"$cur\" in *.*) cur=${cur%.*} ;; *) break ;; esac; "
        "  done; "
        "  [ \"$ok\" = 1 ] || echo \"ORPHAN pid=$pid uid=$uid cmd=$cmd\"; "
        "done"
    )
    orphan_raw = _hdc_shell(hdc, serial, orphan_script, timeout=25)
    orphans = [ln.strip() for ln in orphan_raw.splitlines() if ln.strip().startswith("ORPHAN ")]
    checks.append(AuditCheck(
        id="adr0012:broker-uid-tenant-hygiene",
        passed=len(orphans) == 0,
        status="pass" if len(orphans) == 0 else "fail",
        severity="p0",
        detail="orphaned_cross_tenant_procs=0" if not orphans else f"orphans={len(orphans)}: " + "; ".join(orphans[:5]),
    ))

    # Record SELinux state as informational telemetry
    checks.append(AuditCheck(
        id="adr0012:selinux-mode",
        passed=True,
        status="pass",
        severity="info",
        detail=f"getenforce={selinux or 'unknown'}",
    ))

    return _report(checks, device_label or model, firmware, selinux)


def _report(checks, label, firmware, selinux):
    passed_count = sum(1 for c in checks if c.passed)
    failed_count = sum(1 for c in checks if not c.passed)
    p0_failed = sum(1 for c in checks if not c.passed and c.severity == "p0")

    return {
        "schema": "westlake.security_audit.v1",
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "device_label": label,
        "firmware": firmware,
        "selinux": selinux,
        "summary": {
            "total": len(checks),
            "passed": passed_count,
            "failed": failed_count,
            "p0_failed": p0_failed,
            "ok": failed_count == 0,
        },
        "checks": [asdict(c) for c in checks],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Host-side ADR-0012 security & privilege boundary auditor.")
    ap.add_argument("--hdc", default="hdc", help="Path to hdc executable.")
    ap.add_argument("--serial", required=True, help="Target OH device serial.")
    ap.add_argument("--device-label", help="Human-readable label for reports (avoids publishing raw serials).")
    ap.add_argument("--westlake-source", type=Path, help="Optional local westlake tree for static Stage 0 checks.")
    ap.add_argument("--out", type=Path, help="Write JSON report to this path.")
    args = ap.parse_args(argv)

    report = collect_device_audit(
        args.hdc,
        args.serial,
        westlake_source=args.westlake_source,
        device_label=args.device_label,
    )
    rendered = json.dumps(report, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)

    s = report["summary"]
    print(
        f"[security-audit] {report['device_label']} ({report['firmware']}): "
        f"{s['passed']}/{s['total']} PASS, {s['failed']} FAIL (p0_failed={s['p0_failed']})",
        file=sys.stderr,
    )
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
