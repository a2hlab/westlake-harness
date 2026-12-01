# device/phone — apps the way a phone user meets them

On a phone set up with Westlake's on-device installer (westlake #194; westlake-oneplus `westlake/08-installer.sh`),
an app installed from the Play Store becomes an OH app: its own bundle, uid and home-screen icon, started by
OH when the icon is tapped. These tools test that path end to end, from outside the apps, with OH's own input:
taps and swipes (`uinput`), OH's on-screen keyboard for text, OH's layout dump to find an icon by its label,
screenshots. Nothing is staged by the PC and nothing reaches into an app's process.

| Tool | Does |
|---|---|
| `user_round.py <tag> "<name>\|<package>"...` | per app: open its Play Store page (its Play link, as a tap on such a link opens it; `--search` types its name on OH's keyboard instead), tap Install, accept Westlake's install confirmation, wait for the installer to make it an OH app, find its icon on the home pages by its label, tap it, judge the launch |
| `reboot_check.py <tag> ["<label>\|<package>"...]` | reboot, then: did the boot service bring up the spawn router, the installer helper, Play services and the Play Store; and does each named app open from its icon (`--no-reboot` reads the running board) |
| `phone.py` | what both share: hdc, wake/unlock, taps, the keyboard, screenshots, the icon finder, the launch judgement |
| `profiles/<board>.json` | positions that depend on the board: OH's keyboard keys, the Store's controls (`oneplus6-oh70`: OnePlus 6, 1080x2280, OH 7.0 + SceneBoard; `oneplus-nord-n30`: Nord N30 5G, 1080x2400, OH 7.0, westlake-oneplus ports/larry) |

Settings as `device/config.sh` names them: `WL_SC` (evidence goes to `$WL_SC/inputs/logs/<tag>/`), `HDC`,
`HDC_TARGET`. A Windows `hdc.exe` under WSL goes through `device/hdc_wsl.sh`.

## A launch's judgement

Read from outside the app, ~20–60 s after the tap (`--wait`):

- `foreground`: OH has the bundle's ability in front (`aa dump -a`), or Play services' (a sheet it opened over the
  app, as Google's "Sign in to <app>": `covered_by`) while the app's process runs;
- `process`: a process of the bundle runs;
- `blank`: the screenshot below the status bar is one flat colour (a window that draws nothing);
- `crash_dumps`: OH crash reports for the bundle written since the tap.

`on_screen` when it is in front, running, not blank and not crashed. A crash report about a process the launch never
saw among the app's (a helper it forked: DuckDuckGo's Crashpad handler, which dies at its `execve` on OH) does not fail a
launch that is in front and draws; such reports are listed apart (`helper_crash_dumps`). The D600 rounds' host-screen check
(`lifecycle.screen_state`) compares with the window host's own page; a managed app has no host page, so it does
not apply here.

Each launch also keeps what an attribution step reads (in `user-path.json` / `reboot-check.json` under
`launch`): `identity` (model, OS, the app's runtime and the md5 of its Westlake framework jar, and whether that is
the framework the Play Store host runs; `WL_FRAMEWORK_ID` names the build), `tap_ms` (epoch ms, for cutting
log windows), `pids` (every process of the bundle seen while waiting), and `evidence`: each pid's Westlake stderr
copied into the evidence directory (pids repeat; a later launch or cleanup deletes the board's copy), the crash
reports copied by name, and `hilog.txt`, the hilog lines of those pids from 5 s before the tap on.

## What the tools found on their first runs (2026-11-30, OnePlus 6, OH 7.0)

- An app whose launcher entry is an activity-alias was installed and got its icon, but its process exited on the
  tap (Pocket Casts: the installer named the alias, not its target class). Fixed in westlake
  `installer/launcher-alias`; the round then opened it.
- The Store's search can list a sponsored app first, with its own Install button: the Play link (the default)
  opens the wanted app's own page.
- An hdc failure line ("connect failed") can arrive as a command's output; `phone.sh` repeats such calls.
- After a reboot: router, helper and both Play hosts up within ~2 min of boot; Speedtest and Feedly open from
  their icons in 23 s.
- Open: a Store uninstall removes Westlake's package but leaves the OH bundle and its icon.
- Apps the on-device installer set up ran an older Westlake framework than the Play hosts: their runtimes are
  cloned from an installed app's, and a restage renews only the hosts' (`identity.framework_current` false).

## OnePlus Nord N30 (2026-11-30)

Set up like the OnePlus 6 on its OH 7.0 port (Wi-Fi, framework, Play hosts signed in, installer), then
`user_round.py --profile oneplus-nord-n30`: 8 of 8 apps installed from the Play Store (or already installed) open
from their icons (Speedtest, Goodreads, Pocket Casts, Simplenote, Files by Google, Microsoft To Do, Wikipedia,
Feedly). On the way the round found: a fresh phone's first Store install had no runtime to clone (westlake #197),
and a Store the boot script restarted in between ignored the app link and showed its home page, where the round's
Install search tapped into another app's page (nothing was installed); the round now taps nothing until the Store's
log shows it took the app's own link.

After the N30 got Westlake's boot service and bundle manager extension in its images (westlake-oneplus #10),
`reboot_check.py` found the boot service had started the router, the installer helper and both Play hosts by
itself; 7 of the 8 apps opened from their icons. Goodreads crashed on every start since that reboot, in its Bugsnag
NDK library (the round kept the crash reports and stderr; it opens on a OnePlus 6). Google Keep then installed
from the Store unsigned and opened.

## Lessons kept in the tools

- Nothing comes to the front while the phone is locked: every step wakes and unlocks first, and the run keeps
  the screen on.
- The Store keeps its page when it is running: the link is given to a fresh start, and nothing is tapped until
  the Store's log shows it received that link (`open_details`).
- Westlake's install confirmation comes once the download is done (on the N30 about 4 min). It is known by the
  Store's log line `[WL-INSTALL] asking the user: install <package>`, not by a window (the Store's details sheet is a
  sub-window of type 1001 too); the round waits up to 8 min for it and taps only when a Store sub-window has the
  focus (the recent-apps view once covered the Store; Back closes it). A tap too early lands on the page, and the
  next app's tap then answers this app's dialog.
- OH's launcher adds a new bundle's icon some seconds after the install: the icon finder looks again.
- An app is an OH app when it is registered for the spawn router (its `.start`), whatever its installer
  request's RESULT says (an app the PC set up after a failed request keeps the old RESULT).
- Text typed through OH's `uitest` or key events never reaches a Westlake view; taps on OH's keyboard do.
