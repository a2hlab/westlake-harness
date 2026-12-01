#!/usr/bin/env python3
"""aurora_install.py -- install apps from Aurora Store (with microG) on a Westlake board, as a user does: the app's
details page (Aurora's market:// link), its Install button, then Westlake's install confirmation; the installer
publishes the package to installed/<package> (ADR-0006).

    aurora_install.py --hdc <hdc> --serial <board> --out <dir> (--list <tier.txt> | "<name>|<package>"... | <package>...)

Buttons are found in Aurora's own view dump (explore.py's board layer), by their words: Install / 安装 on the details
page, and in the confirmation the control that confirms (Install / 安装 / OK / 确定). The confirmation comes once the
download is done; it is known by Aurora's log line "[WL-INSTALL] asking the user: install <package>". An app that is
published already is not installed again. Aurora is opened first as a user opens it (it signs in), and each link
goes to the running Aurora. Install is tapped only when the page shows the app's name (when the name is known): on
2026-12-02, before Westlake delivered links to running apps, a link left Aurora on another app's page, and Install
went to that app.

Per package one line of JSON on stdout: {"package", "result": published | already published | no details page |
wrong page | no Install button | no confirmation | not published, "seconds"}; screenshots in
<out>/<package with _ for .>-*.jpeg.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from explore import Board  # noqa: E402

AURORA = "com.aurora.store"
INSTALLED = "/data/service/el1/public/appspawnx/installed"
INSTALL = re.compile(r"^(install|安装|安裝)$", re.I)
CONFIRM = re.compile(r"^(install|安装|安裝|ok|确定|確定|continue|继续)$", re.I)


def published(board: Board, package: str) -> bool:
    # The installer publishes a package by renaming its whole staging directory into place, so base.apk is there
    # only once the publish is complete.
    return board.shell(f"[ -f {INSTALLED}/{package}/base.apk ] && echo y").strip() == "y"


def aurora_pids(board: Board) -> list[int]:
    return [int(p) for p in board.shell(f"pidof {AURORA}").split() if p.isdigit()]


def asked(board: Board, package: str) -> int:
    pids = " ".join(map(str, aurora_pids(board)))
    out = board.shell(f"for q in {pids}; do cat /data/service/el1/public/appspawnx/adapter_child_$q.stderr; done"
                      f" 2>/dev/null | grep -c 'asking the user: install {package} '")
    return int(out.strip()) if out.strip().isdigit() else 0


def all_views(board: Board) -> list:
    """The views of every window, in creation order: explore.py's views() keeps one window (the last with something to
    tap), and Westlake's install confirmation is a window of its own that it passed over (NordVPN, 2026-12-02: the
    dialog was never tapped, and the next app's link closed it as declined)."""
    size = board.shell(f"wc -c < {board.log}").strip()
    start = int(size) + 1 if size.isdigit() else 1
    board.send("v")
    text = ""
    for _ in range(10):
        time.sleep(1)
        text = board.shell(f"tail -c +{start} {board.log} | grep 'VT '", timeout=60)
        if board.DUMP_END in text:
            break
    return [v for block in text.split("VT ==== root[")[1:] for v in board.parse(block)]


def button(board: Board, words: re.Pattern, every_window: bool = False):
    views = all_views(board) if every_window else board.views()
    hits = [v for v in views if words.match(v.text.strip())]
    clickable = [v for v in hits if v.clickable]
    return (clickable or hits or [None])[0]


def shows_name(board: Board, name: str) -> bool:
    """Whether a view on screen carries the app's name: its first word of three or more letters, case and spacing
    ignored (Play titles add slogans: "NordVPN: private & secure VPN" shows as "NordVPN")."""
    words = [w for w in re.split(r"[^\w]+", name.casefold()) if len(w) >= 3] or [name.casefold().strip()]
    texts = [re.sub(r"\s+", "", v.text.casefold()) for v in board.views() if v.text.strip()]
    return any(words[0] in t for t in texts)


def declined(board: Board, package: str) -> int:
    pids = " ".join(map(str, aurora_pids(board)))
    out = board.shell(f"for q in {pids}; do cat /data/service/el1/public/appspawnx/adapter_child_$q.stderr; done"
                      f" 2>/dev/null | grep -c 'the user declined: install {package}$'")
    return int(out.strip()) if out.strip().isdigit() else 0


def confirm(board: Board, probe: Board, package: str, target, shot: Path, attempt: int) -> str:
    """One Install tap and its confirmation: published, no confirmation, declined, or not published."""
    before, refused = asked(probe, package), declined(probe, package)
    board.tap(*target.centre())
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline and asked(probe, package) <= before and not published(probe, package):
        time.sleep(5)
    if published(probe, package):
        return "published"
    if asked(probe, package) <= before:
        board.screenshot(Path(f"{shot}-waiting{attempt}"))
        return "no confirmation"
    time.sleep(4)
    board.screenshot(Path(f"{shot}-confirm{attempt}"))
    if declined(probe, package) > refused:
        return "declined before it could be answered"
    # The confirmation's window is the newest: its matching control is the last one.
    hits = [v for v in all_views(board) if CONFIRM.match(v.text.strip())]
    ok = ([v for v in hits if v.clickable] or hits or [None])[-1]
    if ok is None:
        return "confirmation without a control to confirm"
    board.tap(*ok.centre())
    for _ in range(30):
        if published(probe, package):
            return "published"
        time.sleep(10)
    return "not published"


def install(hdc: str, serial: str, package: str, out: Path, name: str = "") -> dict:
    probe = Board(hdc, serial, 0)
    t0 = time.monotonic()
    shot = out / package.replace(".", "_")
    r = {"package": package}
    if published(probe, package):
        r["result"] = "already published"
        return r
    probe.shell("power-shell wakeup >/dev/null 2>&1")
    if not aurora_pids(probe):
        # Opened as a user opens it, so that it signs in (through microG) first: a cold start straight into a link
        # left the details page loading for good (2026-12-02).
        probe.shell(f"aa start -b {AURORA} -a com.aurora.store.ComposeActivity >/dev/null 2>&1")
        time.sleep(45)
    # Into the running Aurora (Westlake delivers a new want to a running app since westlake managed/new-want).
    probe.shell(f"aa start -b {AURORA} -a com.aurora.store.ComposeActivity -U market://details?id={package}"
                f" -A ohos.want.action.viewData >/dev/null 2>&1")
    pids = []
    for _ in range(15):
        time.sleep(2)
        pids = aurora_pids(probe)
        if pids:
            break
    if not pids:
        r["result"] = "no details page"
        return r
    board = Board(hdc, serial, pids[0])
    target = None
    for _ in range(12):   # the details page loads from the network
        time.sleep(4)
        target = button(board, INSTALL)
        if target is not None:
            break
    board.screenshot(Path(f"{shot}-details"))
    if target is None:
        r["result"] = "no Install button"
        return r
    if name and not shows_name(board, name):
        r["result"] = "wrong page"
        return r
    r["attempts"] = []
    for attempt in range(3):
        # Westlake's confirmation can go away by itself just after it opens (2026-12-02: Aurora opened a window
        # of its own at the same moment, and the dismissal counts as declined); Aurora then offers Install again.
        if attempt:
            target = None
            for _ in range(6):
                time.sleep(4)
                target = button(board, INSTALL)
                if target is not None:
                    break
            if target is None:
                break
        r["attempts"].append(confirm(board, probe, package, target, shot, attempt))
        if published(probe, package):
            break
    r["result"] = "published" if published(probe, package) else (r["attempts"][-1] if r["attempts"] else
                                                                     "not published")
    r["seconds"] = round(time.monotonic() - t0, 1)
    return r


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hdc", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--list", type=Path, help="name|package lines (the matrix's tier lists)")
    p.add_argument("apps", nargs="*")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    apps = list(a.apps) + (a.list.read_text().splitlines() if a.list else [])
    for app in filter(str.strip, apps):
        name, _, package = app.rpartition("|")
        print(json.dumps(install(a.hdc, a.serial, package.strip(), a.out, name.strip())), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
