#!/usr/bin/env python3
"""journey.py -- Level 3: one app's core-function journey on a Westlake board, the way a user meets the app on the
home screen, graded app by app (analysis/HK1000-FUNCTION-VERIFICATION-PLAN.md, section 4).

    journey.py --hdc <hdc> --serial <board> --tag <tag> [--seconds 120] (--list <tier.txt> | <package>...)

The apps must be installed as home-screen (managed) apps already. Per app, in order:

  launch      Home, then page through the launcher for the icon whose id names the package (AppIcon_Image_<package>)
              and tap it; the app's process starts and OH has its ability in front, within 60 s.
  first       consent notices accepted (checks.py's consent step), then the first screen: not one flat colour,
              and the app's view dump not empty.
  explore     explore.py for --seconds: screens reached, taps, whether the process died.
  return      Home for 5 s, then the icon again: the same process comes back in front (Android keeps it).
  crash       no crash report for the package since the launch.

The words seen on every screen are checked for an error dialog (the app says it cannot run here, Play services
are missing or outdated, there is no connection) and for a login gate (sign in to continue). A login gate is not a
failure: the journey graded what came before it.

Grade (one per app):
  works       launched, first screen drawn, 3 or more screens, no death, no crash, no error dialog, came back
  login-gated launched and drew, fewer than 3 screens, and a login gate on them: graded up to the login
  degraded    launched and drew, but fewer than 3 screens, an error dialog, or it did not come back
  fails       no launch, a blank first screen, or the process died or crashed
Writes $WL_SC/inputs/logs/<tag>/<package>/journey.json (with explore.json, checks.json and screenshots beside it)
and the round's summary in <tag>/journey.json.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from explore import Board, explore  # noqa: E402
import checks  # noqa: E402

ERROR = re.compile(r"(not (compatible|supported) (with|on) (this|your) device|device (is )?not supported|"
                   r"(update|install|enable) google play services|google play services (is|are) (not|un)|"
                   r"no (internet|network) connection|check your (internet|network)|unable to connect|"
                   r"something went wrong|an error (has )?occurred|app (is )?not available|"
                   r"不支持|无法连接|网络(连接)?(异常|错误|不可用)|出错了)", re.I)
LOGIN = re.compile(r"^(sign in|log ?in|continue with (google|facebook|email|phone)|sign up|create (an )?account|"
                   r"登录|登入|註冊|注册)\b", re.I)


class Launcher:
    """OH's home screen on the board: icons carry the bundle in their id."""

    def __init__(self, board: Board, work: Path):
        self.b, self.work = board, work
        self.w, self.h = board.width, board.height

    def home(self) -> None:
        # OH's home gesture: up from the bottom edge.
        x = self.w // 2
        self.b.shell(f"uinput -T -m {x} {self.h - 10} {x} {self.h * 4 // 7} 300 >/dev/null; sleep 2")

    def find(self, package: str):
        self.b.shell("rm -f /data/local/tmp/jl.json; uitest dumpLayout -p /data/local/tmp/jl.json >/dev/null 2>&1",
                     60)
        local = self.work / "layout.json"
        local.unlink(missing_ok=True)
        subprocess.run(self.b.cmd + ["file", "recv", "/data/local/tmp/jl.json", local.name], cwd=self.work,
                       capture_output=True, timeout=60)
        try:
            tree = json.loads(local.read_text())
        except (OSError, ValueError):
            return None
        stack = [tree]
        while stack:
            node = stack.pop()
            a = node.get("attributes", {})
            if a.get("type") == "Image" and a.get("id", "").startswith("AppIcon_Image_" + package):
                x1, y1, x2, y2 = map(int, re.findall(r"-?\d+", a["bounds"]))
                return (x1 + x2) // 2, (y1 + y2) // 2
            stack.extend(node.get("children", []))
        return None

    def open(self, package: str):
        """Taps the package's icon; its page and position, or None when no page has it."""
        self.home()
        y, left, right = self.h * 52 // 100, self.w // 6, self.w * 5 // 6
        for _ in range(6):   # to the first page
            self.b.shell(f"uinput -T -m {left} {y} {right} {y} 250 >/dev/null; sleep 1")
        last = None
        for page in range(30):
            # The page must have settled: a dump taken during the page animation misplaces the icons.
            time.sleep(3)
            xy = self.find(package)
            if xy:
                self.b.shell(f"uinput -T -c {xy[0]} {xy[1]} >/dev/null")
                return {"page": page, "xy": list(xy)}
            # The last page: a swipe left the icons where they were (the D600 had 8+ pages on 2026-12-02).
            icons = self.icons()
            if icons == last:
                break
            last = icons
            self.b.shell(f"uinput -T -m {right} {y} {left} {y} 250 >/dev/null")
        return None

    def icons(self) -> list:
        try:
            tree = json.loads((self.work / "layout.json").read_text())
        except (OSError, ValueError):
            return []
        found, stack = [], [tree]
        while stack:
            node = stack.pop()
            a = node.get("attributes", {})
            if a.get("id", "").startswith("AppIcon_Image_"):
                found.append((a["id"], a.get("bounds")))
            stack.extend(node.get("children", []))
        return sorted(found)


def pid_of(board: Board, package: str) -> int | None:
    out = board.shell(f"pidof {package}").split()
    return int(out[0]) if out and out[0].isdigit() else None


def in_front(board: Board) -> str:
    text = board.shell('aa dump -a | grep -B3 "  state #FOREGROUND"')
    m = re.search(r"bundle name \[([^\]]+)\]", text)
    return m.group(1) if m else ""


def flat(image: Path) -> bool | None:
    """Whether a screenshot is one flat colour (nothing drawn); None when it cannot be read."""
    try:
        from PIL import Image, ImageStat
        with Image.open(image) as im:
            g = im.convert("L").resize((120, 192))
            return ImageStat.Stat(g).stddev[0] < 4.0
    except Exception:
        return None


def crashes(board: Board, package: str, marker: str) -> list[str]:
    names = board.shell(f"find /data/log/faultlog/temp -newer {marker} -name 'cppcrash-*' 2>/dev/null").split()
    found = []
    for name in names:
        head = board.shell(f"grep -m2 -E '^(Process name|Reason)' {name}")
        if f"Process name:{package}" in head:
            reason = re.search(r"Reason:(.*)", head)
            found.append(f"{Path(name).name}: {reason.group(1).strip() if reason else '?'}")
    return found


def sized(board: Board, size: tuple[int, int]) -> Board:
    board.width, board.height = size
    return board


def journey(hdc: str, serial: str, package: str, out: Path, seconds: int,
            size: tuple[int, int] = (1200, 1920)) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    probe = sized(Board(hdc, serial, 0), size)
    launcher = Launcher(probe, out)
    marker = "/data/local/tmp/journey.start"
    probe.shell(f"aa force-stop {package} >/dev/null 2>&1; power-shell wakeup >/dev/null 2>&1; touch {marker}")
    r = {"package": package, "steps": {}}
    t0 = time.monotonic()
    icon = launcher.open(package)
    r["steps"]["icon"] = icon
    pid, front = None, ""
    if icon:
        for _ in range(30):
            time.sleep(2)
            pid = pid or pid_of(probe, package)
            front = in_front(probe)
            if pid and front == package:
                break
    r["steps"]["launch"] = {"pid": pid, "in_front": front == package,
                            "seconds": round(time.monotonic() - t0, 1)}
    if not pid:
        r["grade"], r["why"] = "fails", "no icon" if not icon else "no process"
        return finish(r, out, probe, package, marker)
    board = sized(Board(hdc, serial, pid), size)
    time.sleep(6)   # the first screen draws
    (out / "consent").mkdir(exist_ok=True)
    consent = checks.run(board, [{"do": "consent"}], out / "consent")
    r["steps"]["consent"] = consent["steps"][0]["matched"] if consent["steps"] else None   # the control tapped
    # The first screen may be a plain loading screen for a while (Medium: white for about 30 s): wait for it to draw.
    waited = 0.0
    while True:
        board.screenshot(out / "first")
        views = board.views()
        drawn = flat(out / "first.jpeg") is False and len(views) > 0
        if drawn or waited >= 30 or not board.alive():
            break
        time.sleep(5)
        waited += 5 + 4   # the sleep, plus about 4 s for the screenshot and the view dump
    r["steps"]["first"] = {"flat": flat(out / "first.jpeg"), "views": len(views), "waited": waited}
    ex = explore(board, seconds, out / "explore", shot_every=8, settle=1.5)
    texts = [t for s in ex.get("steps_detail", []) for t in s.get("texts", [])]
    texts += [v.text for v in views if v.text]
    errors = sorted({t for t in texts if ERROR.search(t)})[:8]
    gate = sorted({t for t in texts if LOGIN.search(t.strip())})[:5]
    r["steps"]["explore"] = {k: ex.get(k) for k in ("screens", "steps", "taps", "empty_dumps", "died_at",
                                                    "died_after")}
    r["errors"], r["login_gate"] = errors, gate
    back = None
    if ex.get("died_at") is None and board.alive():
        launcher.home()
        time.sleep(5)
        again = launcher.open(package)
        time.sleep(8)
        back = bool(again) and pid_of(probe, package) == pid and in_front(probe) == package
    r["steps"]["return"] = back
    return finish(r, out, probe, package, marker)


def finish(r: dict, out: Path, probe: Board, package: str, marker: str) -> dict:
    r["crashes"] = crashes(probe, package, marker)
    if "grade" not in r:
        s = r["steps"]
        died = s["explore"]["died_at"] is not None
        blank = s["first"]["flat"] is True or (s["first"]["views"] == 0 and s["explore"]["empty_dumps"] ==
                                                 s["explore"]["steps"])
        if died or r["crashes"]:
            r["grade"], r["why"] = "fails", "died" if died else "crash"
        elif blank:
            r["grade"], r["why"] = "fails", "blank first screen"
        elif (s["explore"]["screens"] or 0) < 3 and r["login_gate"] and not r["errors"] and s["return"] is not False:
            # Few screens because the app wants an account first: graded up to its login (plan section 2,
            # "not testable" beyond it), not a defect. Google One's whole app is behind "Sign in".
            r["grade"], r["why"] = "login-gated", "stops at: " + r["login_gate"][0]
        elif (s["explore"]["screens"] or 0) < 3 or r["errors"] or s["return"] is False:
            r["grade"] = "degraded"
            r["why"] = ("error dialog" if r["errors"] else "did not come back" if s["return"] is False
                        else "fewer than 3 screens")
        else:
            r["grade"], r["why"] = "works", ""
    probe.shell(f"aa force-stop {package} >/dev/null 2>&1")
    (out / "journey.json").write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n")
    return r


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--hdc", required=True)
    p.add_argument("--serial", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--seconds", type=int, default=120)
    p.add_argument("--size", default="1200x1920", help="the screen in pixels, WxH (D600 1200x1920)")
    p.add_argument("--list", type=Path, help="name|package lines (the matrix's tier lists)")
    p.add_argument("packages", nargs="*")
    a = p.parse_args()
    packages = list(a.packages)
    if a.list:
        packages += [line.split("|")[-1].strip() for line in a.list.read_text().splitlines() if line.strip()]
    root = Path(os.environ.get("WL_SC", ".")) / "inputs" / "logs" / a.tag
    summary_path = root / "journey.json"
    summary = json.loads(summary_path.read_text()) if summary_path.exists() else {}
    for package in packages:
        size = tuple(int(v) for v in a.size.lower().split("x"))
        r = journey(a.hdc, a.serial, package, root / package, a.seconds, size)
        summary[package] = {k: r.get(k) for k in ("grade", "why", "errors", "login_gate", "crashes")}
        summary_path.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
        print(f"{package}: {r['grade']} {r.get('why', '')}", flush=True)
    counts = {}
    for v in summary.values():
        counts[v["grade"]] = counts.get(v["grade"], 0) + 1
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
