"""phone.py -- what device/phone's tools share: the board over hdc, its screen and input as a user has them.

Everything goes through OH's own input and screen: taps and swipes (uinput), OH's on-screen keyboard for text,
OH's layout dump (uitest dumpLayout) to find a home-screen icon by its label, screenshots (snapshot_display).
Nothing reaches into an app's process. Positions that depend on the board (the keyboard's keys, the Play
Store's search and install controls) come from a profile (profiles/<name>.json).

Settings, as device/config.sh names them: HDC (a Linux hdc, or a Windows hdc.exe under WSL), HDC_TARGET.
"""
import json
import os
import re
import subprocess
import time
from pathlib import Path

DEVICE = Path(__file__).resolve().parents[1]
PROFILES = Path(__file__).resolve().parent / 'profiles'
REQUESTS = '/data/service/el1/public/appspawnx/install-requests'
INSTALLED = '/data/service/el1/public/appspawnx/installed'
REGISTRY = '/data/service/el1/public/westlake-registry/managed'
STAGE = '/data/local/tmp/a2hlab-installed'


def need(*names):
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise SystemExit(f"set {' '.join(missing)} (see device/config.sh)")


def _hdc():
    need('HDC', 'HDC_TARGET')
    hdc = os.environ['HDC']
    if hdc.endswith('.exe'):   # the board on USB under WSL: through hdc_wsl.sh, as device/config.sh does
        os.environ['HDC_EXE'] = hdc
        return [str(DEVICE / 'hdc_wsl.sh'), '-t', os.environ['HDC_TARGET']]
    return [hdc, '-t', os.environ['HDC_TARGET']]


def sh(command: str, timeout: int = 120, tries: int = 3) -> str:
    """A shell command on the board; its output without carriage returns ('' on a timeout). hdc's own failure
    lines ("[F][...] connect failed") are not the command's output: such a call is made again."""
    out = ''
    for _ in range(tries):
        try:
            out = subprocess.run(_hdc() + ['shell', command], capture_output=True, text=True, timeout=timeout,
                                 stdin=subprocess.DEVNULL).stdout.replace('\r', '')
        except subprocess.TimeoutExpired:
            return ''
        if not re.search(r'^\[F\]\[', out, re.M):
            return out
        time.sleep(3)
    return '\n'.join(line for line in out.splitlines() if not line.startswith('[F]['))


def recv(remote: str, local: Path, timeout: int = 60) -> bool:
    """A board file to local. From inside the local directory with a relative name, so a Windows hdc works."""
    local.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(_hdc() + ['file', 'recv', remote, local.name], cwd=local.parent, capture_output=True,
                       timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False
    return local.exists() and local.stat().st_size > 0


def profile(name: str) -> dict:
    return json.loads((PROFILES / f'{name}.json').read_text())


def wake(stay_on: bool = True):
    """The screen on and unlocked (a swipe up; boards here have no lock code), and kept on for the run."""
    sh('power-shell wakeup >/dev/null; sleep 1' +
       ('; power-shell setmode 602 >/dev/null; power-shell timeout -o 86400000 >/dev/null' if stay_on else '') +
       '; uinput -T -m 540 1900 540 500 300 >/dev/null; sleep 2')


def tap(x: int, y: int, wait: float = 0):
    sh(f'uinput -T -c {x} {y} >/dev/null' + (f'; sleep {wait}' if wait else ''))


def home():
    sh('uinput -K -d 1 -u 1 >/dev/null; sleep 2')


def type_text(prof: dict, text: str, enter: bool = True):
    """Taps OH's on-screen keyboard (open over the focused field), as a user types."""
    keys = prof['keyboard']
    taps = []
    for ch in text.lower() + ('\n' if enter else ''):
        name = {' ': 'space', '\n': 'enter'}.get(ch, ch)
        if name not in keys:
            raise ValueError(f'no key for {ch!r} in the profile')
        x, y = keys[name]
        taps.append(f'uinput -T -c {x} {y} >/dev/null; sleep 0.4')
    sh('; '.join(taps), timeout=60 + 2 * len(taps))


def screenshot(local: Path) -> bool:
    remote = '/data/local/tmp/wl-phone-shot.jpeg'
    sh(f'rm -f {remote}; snapshot_display -f {remote} >/dev/null 2>&1')
    return recv(remote, local)


def layout_texts() -> list[tuple[str, tuple[int, int, int, int]]]:
    """Every text on screen with its bounds (OH's layout dump: OH's own UI, the home screen included)."""
    remote = '/data/local/tmp/wl-phone-layout.json'
    sh(f'rm -f {remote}; uitest dumpLayout -p {remote} >/dev/null 2>&1')
    text = sh(f'cat {remote}', timeout=60)
    try:
        tree = json.loads(text)
    except json.JSONDecodeError:
        return []
    found = []

    def walk(node):
        attrs = node.get('attributes', {})
        m = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', attrs.get('bounds', ''))
        if attrs.get('text') and m:
            found.append((attrs['text'], tuple(int(v) for v in m.groups())))
        for child in node.get('children', []):
            walk(child)
    walk(tree)
    return found


def find_icon(label: str, pages: int = 8, tries: int = 3) -> tuple[int, int, int] | None:
    """The home-screen icon labelled label: (page, x, y) of the icon above its label, or None. From the first
    page on, one page to the left at a time; again after 10 s while not found (OH's launcher adds a new bundle's
    icon some seconds after the install)."""
    for attempt in range(tries):
        found = _find_icon_once(label, pages)
        if found or attempt == tries - 1:
            return found
        time.sleep(10)
    return None


def _find_icon_once(label: str, pages: int) -> tuple[int, int, int] | None:
    home()
    for _ in range(pages):   # back to the first page
        sh('uitest uiInput swipe 150 1100 950 1100 2000 >/dev/null; sleep 1')
    for page in range(1, pages + 1):
        for text, (x1, y1, x2, y2) in layout_texts():
            if text.strip() == label.strip() and y1 > 200:
                # the icon sits right above its label
                return page, (x1 + x2) // 2, y1 - 110
        sh('uitest uiInput swipe 950 1100 150 1100 2000 >/dev/null; sleep 1')
    return None


def pids(name: str) -> list[int]:
    return [int(p) for p in sh(f'pidof {name}').split() if p.isdigit()]


def foreground(bundle: str) -> bool:
    """Whether OH has the bundle's ability in front."""
    dump = sh('aa dump -a')
    at = dump.find(f'bundle name [{bundle}]')
    state = re.search(r'state #(\w+)', dump[at:]) if at >= 0 else None
    return bool(state) and state.group(1) == 'FOREGROUND'


def crash_dumps_since(mark: float, bundle: str) -> list[str]:
    """Crash reports OH wrote for the bundle's processes after mark (a host time.time())."""
    stamp = time.strftime('%Y%m%d%H%M%S', time.localtime(mark))
    names = sh('ls /data/log/faultlog/faultlogger 2>/dev/null').split()
    out = []
    for n in names:
        m = re.match(r'cppcrash-(.+)-\d+-(\d{14})\d*\.log$', n)
        if m and m.group(1).startswith(bundle) and m.group(2) >= board_stamp(stamp):
            out.append(n)
    return out


def dump_pid(name: str) -> int | None:
    """The pid a crash report is about (its Pid: line)."""
    m = re.search(r'Pid:(\d+)', sh(f"grep -m1 '^Pid:' /data/log/faultlog/faultlogger/{name} 2>/dev/null"))
    return int(m.group(1)) if m else None


def board_stamp(host_stamp: str) -> str:
    """Crash file names carry the board's local time; the board's clock is read once per call."""
    board_now = sh('date +%Y%m%d%H%M%S').strip()
    host_now = time.strftime('%Y%m%d%H%M%S')
    if not board_now.isdigit():
        return host_stamp
    offset = time.mktime(time.strptime(board_now, '%Y%m%d%H%M%S')) - time.mktime(time.strptime(host_now, '%Y%m%d%H%M%S'))
    return time.strftime('%Y%m%d%H%M%S', time.localtime(time.mktime(time.strptime(host_stamp, '%Y%m%d%H%M%S')) + offset))


def blank(image: Path) -> bool | None:
    """Whether a screenshot is one flat colour below the status bar (a window that draws nothing)."""
    try:
        from PIL import Image, ImageStat
    except ImportError:
        return None
    im = Image.open(image).convert('L')
    w, h = im.size
    body = im.crop((0, int(h * 0.08), w, int(h * 0.94)))
    return ImageStat.Stat(body).stddev[0] < 3


def bundle_pids(bundle: str) -> list[int]:
    """Every process of the bundle: its main process and any named <bundle>:<name>."""
    found = []
    for line in sh('ps -eo pid,args').splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].isdigit() and (parts[1] == bundle or parts[1].startswith(bundle + ':')):
            found.append(int(parts[0]))
    return found


def runtime_of(bundle: str) -> str | None:
    """The bundle's own runtime directory, from the start script the spawn router runs."""
    return sh(f"sed -n 's/.*source_app_namespace \\([^ ]*\\) .*/\\1/p' {REGISTRY}/{bundle}.start").strip() or None


def jar_md5(runtime: str | None, jar: str = 'adapter-runtime-bcp.jar') -> str | None:
    out = sh(f'md5sum {runtime}/fw/{jar} 2>/dev/null').split() if runtime else []
    return out[0] if out else None


def identity(bundle: str) -> dict:
    """The device, and the Westlake framework the app's own runtime has: each managed app runs from a runtime
    of its own. adapter-runtime-bcp.jar is Westlake's part of the framework (framework.jar, Android's, is the
    same in every build). framework_current: the same jar as the Play Store host's runtime, which a restage
    of the phone's framework always renews."""
    runtime = runtime_of(bundle)
    mine, store = jar_md5(runtime), jar_md5(runtime_of('com.android.vending'))
    return {'model': sh('param get const.product.model').strip(),
            'os': sh('param get const.ohos.fullname').strip(),
            'runtime': runtime,
            'westlake_jar_md5': mine,
            'framework_current': (mine == store) if mine and store else None,
            'framework_id': os.environ.get('WL_FRAMEWORK_ID')}


def keep_evidence(bundle: str, seen: set[int], dumps: list[str], tap_ms: int, out: Path) -> dict:
    """Copies, before anything deletes them: each launched process's Westlake stderr (pids repeat), the crash
    reports, and hilog lines of those pids from 5 s before the tap on (a filtered slice, as a round's log is)."""
    kept = {'stderr': {}, 'crash_dumps': [], 'hilog': None}
    for pid in sorted(seen):
        remote = f'/data/service/el1/public/appspawnx/adapter_child_{pid}.stderr'
        local = out / f'stderr-{pid}.txt'
        if recv(remote, local, timeout=120):
            kept['stderr'][str(pid)] = {'board': remote, 'copy': str(local)}
    for name in dumps:
        local = out / name
        if recv(f'/data/log/faultlog/faultlogger/{name}', local, timeout=120):
            kept['crash_dumps'].append(str(local))
    if seen:
        start = time.strftime('%m-%d %H:%M:%S', time.localtime(tap_ms / 1000 - 5 + board_offset()))
        pattern = '|'.join(f' {p} ' for p in sorted(seen))
        remote = '/data/local/tmp/wl-phone-hilog.txt'
        sh(f"hilog -x 2>/dev/null | grep -E '{pattern}' > {remote}", timeout=180)
        local = out / 'hilog.txt'
        if recv(remote, local, timeout=120):
            # From 5 s before the tap on (hilog's lines start with the board's "MM-DD HH:MM:SS").
            lines = local.read_text(errors='replace').splitlines(keepends=True)
            local.write_text(''.join(line for line in lines if line[:14] >= start))
            kept['hilog'] = str(local)
    return kept


def board_offset() -> float:
    """The board's clock minus the host's, in seconds."""
    board_now = sh('date +%s').strip()
    return float(board_now) - time.time() if board_now.isdigit() else 0.0


def judge_launch(bundle: str, shot: Path, mark: float, seen: set[int] | None = None) -> dict:
    """How a launch ended, read from outside the app: its ability in front, its process, the screen, crashes;
    with the evidence the attribution step reads (identity, tap time, pids and their stderr, crash reports,
    hilog). seen: the bundle's pids observed while waiting (a process that died is no longer listed)."""
    seen = set(seen or ()) | set(bundle_pids(bundle))
    result = {
        'foreground': foreground(bundle),
        'process': bool(pids(bundle)),
        'screenshot': str(shot) if screenshot(shot) else None,
        'crash_dumps': crash_dumps_since(mark, bundle),
        'tap_ms': int(mark * 1000),
        'pids': sorted(seen),
        'identity': identity(bundle),
    }
    result['blank'] = blank(shot) if result['screenshot'] else None
    # An app that opened Play services' sheet over itself (Google's "Sign in to <app>" / account chooser: LinkedIn
    # 11-30) has Play services' ability in front, not its own. It is the app's page all the same: in front for the
    # judgement when the app's process runs and the screen draws, with the covering bundle named.
    if not result['foreground'] and result['process'] and foreground('com.google.android.gms'):
        result['foreground'] = True
        result['covered_by'] = 'com.google.android.gms'
    # A report about a process never seen as one of the app's (a helper it forked, such as Crashpad's handler, which
    # died at its execve: DuckDuckGo 11-30, on screen all the while) does not fail a launch that is in front and
    # draws; it is kept apart. A report about one of the app's own processes, or of an unknown pid, does.
    own, helpers = [], []
    for d in result['crash_dumps']:
        pid = dump_pid(d)
        (helpers if pid is not None and pid not in seen and result['process'] else own).append(d)
    result['helper_crash_dumps'] = helpers
    result['on_screen'] = bool(result['foreground'] and result['process'] and result['blank'] is False and not own)
    result['evidence'] = keep_evidence(bundle, seen, result['crash_dumps'], result['tap_ms'], shot.parent)
    return result
