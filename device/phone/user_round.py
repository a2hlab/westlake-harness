#!/usr/bin/env python3
"""user_round.py [--profile P] [--wait S] <tag> "<Store name>|<package>"...

A round the way a user meets each app on a phone with Westlake's on-device installer (westlake #194): open its
Play Store page (its Play link; --search: type its name on OH's keyboard), install it, accept Westlake's
install confirmation; then wait for
the installer to make it an OH app, find its icon on the home screen by its label, tap it, and judge what
is on screen. Every step is OH input on the screen; nothing reaches into an app.

Per app, $WL_SC/inputs/logs/<tag>/<package>/user-path.json and its screenshots (search, launch); the round's
summary in $WL_SC/inputs/logs/<tag>/user-path.json. An app the Store shows as installed already is not
installed again; the rest of its steps run.

Steps and what each records:
  store    the app's Store page (details.jpeg, or search.jpeg) and the Install tap (stops if no Install button)
  publish  Westlake's installer published the package (installed/<package>), within 5 min of the confirmation,
           which comes once the download is done (within 8 min of the Install tap)
  oh_app   westlake_installd's RESULT for it (installed uid=..., or failed: <why>), within 5 min
  icon     its label (the installer's request) found on a home page: page and position
  launch   after the tap: OH has its ability in front, its process runs, the screen is not one flat colour,
           no crash report since the tap (phone.judge_launch); on_screen when all four hold
"""
import argparse
import json
import os
import sys
import re
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone  # noqa: E402

PREPARED = 'request.properties'


def install_y(shot: Path, prof: dict) -> int | None:
    """The Install button of the first result, found as runs of the Store's blue in the button column (a
    button reads as two runs, split by its white label). A button starting above y=400 on a 2280-high screen
    belongs to a sponsored first card, so the next one is the app's. None when there is no blue button."""
    from PIL import Image
    store = prof['store']
    im = Image.open(shot).convert('RGB')
    sx, sy = im.width / prof['screen'][0], im.height / prof['screen'][1]
    runs, cur = [], []
    for y in range(150, 1400):
        r, g, b = im.getpixel((int(store['install_column_x'] * sx), int(y * sy)))
        if b > 180 and r < 60 and 60 < g < 120:
            cur.append(y)
        elif cur:
            if len(cur) > 20:
                runs.append([cur[0], cur[-1]])
            cur = []
    buttons = []
    for r in runs:
        if buttons and r[0] - buttons[-1][1] < 20:
            buttons[-1][1] = r[1]
        else:
            buttons.append(r)
    if not buttons:
        return None
    first = buttons[1] if buttons[0][0] > 400 and len(buttons) > 1 else buttons[0]
    return sum(first) // 2


def blue_button(shot: Path, prof: dict, x: int) -> int | None:
    """The middle of the first button of the Store's blue (a run of 60+ rows) down column x, or None."""
    from PIL import Image
    im = Image.open(shot).convert('RGB')
    sx, sy = im.width / prof['screen'][0], im.height / prof['screen'][1]
    run = []
    for y in range(300, prof['screen'][1] - 200):
        r, g, b = im.getpixel((int(x * sx), int(y * sy)))
        if b > 180 and r < 60 and 60 < g < 120:
            run.append(y)
        elif run:
            if len(run) >= 60:
                return (run[0] + run[-1]) // 2
            run = []
    return None


def open_details(store: dict, pkg: str, link: str, tries: int = 3) -> bool:
    """A fresh Store given the app's link; True once the Store's log shows it received that link."""
    for _ in range(tries):
        for pid in phone.pids(store['bundle']) + phone.pids(store['bundle'] + ':background'):
            phone.sh(f'kill -9 {pid}')
        time.sleep(2)
        phone.sh(f"aa start -b {store['bundle']} -a {store['ability']} -U '{link}' -A android.intent.action.VIEW"
                 f" >/dev/null")
        for _ in range(6):
            time.sleep(5)
            for pid in phone.pids(store['bundle']):
                log = f'/data/service/el1/public/appspawnx/adapter_child_{pid}.stderr'
                if phone.sh(f"grep -c 'details?id={pkg}' {log} 2>/dev/null").strip() not in ('', '0'):
                    return True
    return False


def confirm_y(shot: Path, default: int) -> int:
    """Where the confirmation's INSTALL button is: 84 px above the bottom edge of the dialog's white box, found in a
    column right of the button's text. The dialog's height follows its text (Teams on a OnePlus 6: the button at y 1268;
    Anki 1362; the N30 1383): the profile's fixed point missed it once."""
    try:
        from PIL import Image
        im = Image.open(shot).convert('RGB')
    except Exception:
        return default
    x = min(980, im.width - 20)
    start, best = None, None
    for y in range(im.height):
        r, g, b = im.getpixel((x, y))
        white = r > 235 and g > 235 and b > 235
        if white and start is None:
            start = y
        if (not white or y == im.height - 1) and start is not None:
            if 300 < y - start < 1000 and start > 500:
                best = y - 1
            start = None
    return best - 84 if best else default


def dialog_focused(store: dict) -> bool:
    """Whether OH's focused window is a sub-window (type 1001) of the Store: Westlake's install confirmation."""
    dump = phone.sh("hidumper -s WindowManagerService -a '-a' 2>/dev/null")
    focus = re.search(r'Focus window: (\d+)', dump)
    if not focus:
        return False
    for line in dump.splitlines():
        cols = line.split()
        if len(cols) > 4 and cols[0].startswith(store['bundle']) and cols[3] == focus.group(1) and cols[4] == '1001':
            return True
    return False


def store_install(name: str, pkg: str, prof: dict, out: Path, search: bool) -> dict:
    """Installs pkg from the Play Store as a user does: its details page, opened by the app's Play link (as a tap
    on such a link in a browser or message opens it), or with search, its name typed on OH's keyboard and the
    first result's Install (a sponsored result can come first: the link is the default for that reason)."""
    store = prof['store']
    step = {'already_published': phone.sh(f'[ -d {phone.INSTALLED}/{pkg} ] && echo yes').strip() == 'yes',
            'via': 'search' if search else 'link'}
    if step['already_published']:
        return step
    for pid in phone.pids(store['bundle']) + phone.pids(store['bundle'] + ':background'):
        phone.sh(f'kill -9 {pid}')
    phone.wake()
    if search:
        # A fresh Store, its search tab, the field (OH's keyboard opens), the name typed and searched.
        phone.sh(f"aa start -b {store['bundle']} -a {store['ability']} >/dev/null; sleep {store['start_wait']}")
        phone.tap(*store['search_tab'], wait=6)
        phone.tap(*store['search_field'], wait=4)
        phone.type_text(prof, name)
        time.sleep(10)
        shot = out / 'search.jpeg'
        phone.screenshot(shot)
        y = install_y(shot, prof) if shot.exists() else None
        step['install_y'] = y
        if y is None:
            step['result'] = 'no Install button on the search page'
            return step
        x = store['install_tap_x']
    else:
        # The Store started on the app's details page (a cold start: a running Store keeps its page). Nothing is
        # tapped until the Store's own log shows it took this link: a Store something else restarted in between
        # (the boot script keeps it running) shows its home page, where a tap could open another app's page.
        link = f'https://play.google.com/store/apps/details?id={pkg}'
        if not open_details(store, pkg, link):
            step['result'] = 'the Store did not take the app link'
            return step
        shot = out / 'details.jpeg'
        # The page or its sheet form (the Store shows either): its full-width button is the first tall run of
        # the Store's blue down a column left of its label (details_install[0]).
        x, y = store['details_install'][0], None
        for _ in range(store['details_wait'] // 10):
            time.sleep(10)
            if phone.screenshot(shot):
                y = blue_button(shot, prof, x)
                if y:
                    break
        step['install_y'] = y
        if not y:
            step['result'] = 'no Install button on the details page'
            return step
    # Install; Westlake's confirmation (a sub-window of type 1001 of the Store) comes once the download is
    # done: wait for it (the search path closes OH's keyboard first), confirm. Then the published package.
    # The confirmation comes once the download is done (the N30: about 4 min). It is known by the Store's log line
    # "[WL-INSTALL] asking the user: install <package>", not by a window: the Store's details sheet is a sub-window of
    # type 1001 too, and a tap before the dialog lands on the page (the next app's tap then answered this one's).
    asked = (f"for q in $(pidof {store['bundle']}); do cat /data/service/el1/public/appspawnx/adapter_child_$q.stderr;"
             f" done 2>/dev/null | grep -c 'asking the user: install {pkg} '")
    before = phone.sh(asked).strip() or '0'
    shown = phone.sh(f"uinput -T -c {x} {y} >/dev/null 2>&1;"
                     f" for i in $(seq 1 96); do sleep 5; n=$({asked}); [ \"$n\" -gt {int(before) if before.isdigit() else 0} ] && echo shown && break; done",
                     timeout=600)
    if 'shown' not in shown:
        step['result'] = 'no install confirmation within 8 min (download not done?)'
        return step
    if search:
        phone.tap(*store['close_keyboard'])
    time.sleep(8)
    # The tap goes to the confirmation only when a Store sub-window has the focus: the recent-apps view can cover the
    # Store (the N30, 2026-11-30). Back closes such a view; then look again.
    for _ in range(3):
        if dialog_focused(store):
            break
        phone.sh('uinput -K -d 2 -u 2 >/dev/null; sleep 3')
    else:
        phone.screenshot(out / 'confirm.jpeg')
        step['result'] = 'the install confirmation does not have the focus'
        return step
    phone.screenshot(out / 'confirm.jpeg')
    cx, cy = store['confirm']
    cy = confirm_y(out / 'confirm.jpeg', cy)
    step['confirm_tap'] = [cx, cy]
    phone.tap(cx, cy)
    for _ in range(30):
        if phone.sh(f'[ -d {phone.INSTALLED}/{pkg} ] && echo yes').strip() == 'yes':
            step['result'] = 'published'
            return step
        time.sleep(10)
    step['result'] = 'not published within 5 min of the confirmation'
    return step


def oh_app(pkg: str, since: int = 0) -> dict:
    """The installer helper's RESULT for the package, written at or after since (board epoch seconds): a request
    directory keeps the RESULT of the request before it (an uninstall's \"failed: not an app Westlake set up\" was read
    as the new install's result, Zoom 11-30)."""
    result = ''
    for _ in range(30):
        stamp = phone.sh(f'stat -c %Y {phone.REQUESTS}/{pkg}/RESULT 2>/dev/null').strip()
        if stamp.isdigit() and int(stamp) >= since:
            result = phone.sh(f'cat {phone.REQUESTS}/{pkg}/RESULT 2>/dev/null').strip()
            if result:
                break
        time.sleep(10)
    props = phone.sh(f'cat {phone.REQUESTS}/{pkg}/{PREPARED} 2>/dev/null')
    fields = dict(line.split('=', 1) for line in props.splitlines() if '=' in line)
    # Registered for the spawn router: an OH app however it was set up (an app the PC set up after a failed
    # on-device request keeps that request's old RESULT).
    registered = phone.sh(f'[ -f {phone.REGISTRY}/{pkg}.start ] && echo yes').strip() == 'yes'
    return {'result': result or 'no result within 5 min', 'label': fields.get('label'),
            'activity': fields.get('activity'), 'registered': registered,
            'installed': result.startswith('installed') or registered}


def launch(pkg: str, label: str, wait: int, out: Path) -> dict:
    step = {'label': label}
    phone.wake()
    found = phone.find_icon(label)
    if not found:
        step['icon'] = None
        return step
    page, x, y = found
    step['icon'] = {'page': page, 'x': x, 'y': y}
    mark = time.time()
    phone.tap(x, y)
    seen = set()
    for _ in range(max(1, wait // 5)):
        time.sleep(5)
        seen |= set(phone.bundle_pids(pkg))
        if phone.foreground(pkg) and time.time() - mark >= 20:
            break
    step.update(phone.judge_launch(pkg, out / 'launch.jpeg', mark, seen))
    step['seconds'] = round(time.time() - mark)
    phone.home()
    return step


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--profile', default='oneplus6-oh70')
    ap.add_argument('--wait', type=int, default=60, help='seconds to wait for the app after the tap')
    ap.add_argument('--search', action='store_true', help="find the app by typing its name, not by its Play link")
    ap.add_argument('tag')
    ap.add_argument('apps', nargs='+', help='"<Store name>|<package>"')
    a = ap.parse_args()
    phone.need('WL_SC')
    prof = phone.profile(a.profile)
    logs = Path(os.environ['WL_SC']) / 'inputs/logs' / a.tag
    summary = []
    for item in a.apps:
        name, _, pkg = item.partition('|')
        if not pkg:
            raise SystemExit(f'{item}: give "<Store name>|<package>"')
        out = logs / pkg
        out.mkdir(parents=True, exist_ok=True)
        record = {'package': pkg, 'name': name, 'started': time.strftime('%F %T')}
        board_now = phone.sh('date +%s').strip()
        since = int(board_now) if board_now.isdigit() else 0
        record['store'] = store_install(name, pkg, prof, out, a.search)
        if record['store'].get('already_published') or record['store'].get('result') == 'published':
            # a fresh install's result is one written after this app's turn began
            record['oh_app'] = oh_app(pkg, 0 if record['store'].get('already_published') else since)
            if record['oh_app']['installed'] and record['oh_app']['label']:
                record['launch'] = launch(pkg, record['oh_app']['label'], a.wait, out)
        record['on_screen'] = bool(record.get('launch', {}).get('on_screen'))
        (out / 'user-path.json').write_text(json.dumps(record, indent=1))
        summary.append(record)
        print(f"{pkg}: store={record['store'].get('result', 'already')}"
              f" oh_app={record.get('oh_app', {}).get('result', '-')[:40]}"
              f" icon={record.get('launch', {}).get('icon')} on_screen={record['on_screen']}", flush=True)
    (logs / 'user-path.json').write_text(json.dumps(summary, indent=1))
    print(f"{sum(r['on_screen'] for r in summary)}/{len(summary)} on screen from their icon")


if __name__ == '__main__':
    main()
