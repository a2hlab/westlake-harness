#!/usr/bin/env python3
"""reboot_check.py [--no-reboot] <tag> "<label>|<package>"...

Whether a phone's Westlake apps survive a reboot with no PC: reboot the board, wait for OH, then read what
the boot service (westlake_boot, westlake-oneplus device/board/oneplus 0007 + westlake/boot/westlake-boot.sh)
brought up, and open each named app from its home-screen icon, as user_round.py does.

Checks, in $WL_SC/inputs/logs/<tag>/reboot-check.json:
  boot       the boot service's log for this boot (westlake-boot.sh appends to a2hlab-installed/boot.log)
  router     the spawn router runs (appspawn-x --route): OH can start a managed app's spawner after a boot
  installer  westlake_installd runs, and the bundle manager lets it install (its last log line)
  play       Play services and the Play Store run (apps need both)
  apps       per app: its icon found and opened, judged as user_round.py judges a launch
--no-reboot reads the same on the running board (after a boot someone else made).
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone  # noqa: E402
import user_round  # noqa: E402


def wait_boot(limit: int = 420) -> bool:
    start = time.time()
    while time.time() - start < limit:
        if phone.sh('param get bootevent.boot.completed', timeout=20).strip() == 'true':
            return True
        time.sleep(10)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--no-reboot', action='store_true')
    ap.add_argument('--wait', type=int, default=60)
    ap.add_argument('--settle', type=int, default=120, help='seconds after boot for the boot service')
    ap.add_argument('tag')
    ap.add_argument('apps', nargs='*', help='"<label>|<package>"')
    a = ap.parse_args()
    phone.need('WL_SC')
    logs = Path(os.environ['WL_SC']) / 'inputs/logs' / a.tag
    logs.mkdir(parents=True, exist_ok=True)
    report = {'started': time.strftime('%F %T'), 'rebooted': not a.no_reboot}
    if not a.no_reboot:
        phone.sh('sync; reboot', timeout=20)
        time.sleep(60)
        report['booted'] = wait_boot()
        if not report['booted']:
            (logs / 'reboot-check.json').write_text(json.dumps(report, indent=1))
            raise SystemExit('the board did not finish booting')
        time.sleep(a.settle)
    report['uptime'] = phone.sh('uptime').strip()
    log = phone.sh(f'cat {phone.STAGE}/boot.log 2>/dev/null').splitlines()
    starts = [i for i, line in enumerate(log) if 'westlake boot' in line]
    report['boot'] = log[starts[-1]:] if starts else []
    # The router's arguments, as ps shows them (its /proc cmdline is NUL-separated).
    report['router'] = 'CJAppSpawn --route' in phone.sh('ps -eo args | grep appspawn-x')
    report['installer'] = {'running': bool(phone.pids('westlake_installd')),
                           'last_log': phone.sh(f'tail -1 {phone.STAGE}/installd.log 2>/dev/null').strip()}
    report['play'] = {b: bool(phone.pids(b)) for b in ('com.google.android.gms', 'com.android.vending')}
    report['apps'] = []
    for item in a.apps:
        label, _, pkg = item.partition('|')
        out = logs / pkg
        out.mkdir(parents=True, exist_ok=True)
        step = user_round.launch(pkg, label, a.wait, out)
        step['package'] = pkg
        report['apps'].append(step)
        print(f"{pkg}: icon={step.get('icon')} on_screen={step.get('on_screen')}", flush=True)
    report['ok'] = bool(report['router'] and report['installer']['running'] and all(report['play'].values())
                        and all(s.get('on_screen') for s in report['apps']))
    (logs / 'reboot-check.json').write_text(json.dumps(report, indent=1))
    print(f"router={report['router']} installer={report['installer']['running']} play={report['play']} "
          f"apps={sum(bool(s.get('on_screen')) for s in report['apps'])}/{len(report['apps'])} ok={report['ok']}")


if __name__ == '__main__':
    main()
