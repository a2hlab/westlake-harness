# HK top-1000: full app function verification

Status: proposal (2026-11-30). Follows [E2E-FUNCTIONAL-HARNESS-PLAN.md](E2E-FUNCTIONAL-HARNESS-PLAN.md) and keeps the
harness's working method: light runs find a failing API, Westlake shims it, and the shim is verified on every app
that uses the same API.

## 1. Why this stage

- **Start-up is nearly done; function is not.** On the D600, almost every app in the 327-app round launches and
  draws. A round scores start-up only: launch, first frame, blockers. "Draws" is not "works".
- **Function bugs hide behind a clean start-up.** Five Westlake gaps fixed in one week (westlake #191, #192) all
  left apps starting cleanly but failing in use:
  - content observers were dropped outside one process, so Gmail's account list never filled;
  - sync adapters never ran;
  - account-change broadcasts reached only the authenticator;
  - there was no `statsmanager` service, so official Play services killed itself;
  - Play package answers vanished while the Store host was down.
- **The corpus has not been run in full.** Only 327 of the 1,000 have been in a round.

## 2. What "verified" means

Each app gets a short list of its core functions, and each function gets one grade:

| Grade | Meaning |
|---|---|
| works | the step completes and produces its result (content shown, video plays, result returned) |
| degraded | the step completes with a visible defect (missing images, error toast, slow beyond a limit) |
| fails | the step does not complete, or the app crashes, stalls or shows an error dialog |
| not testable | needs an account, phone number or payment we do not have; tested up to that screen |

- **Only differences from Android count.** A grade counts as a Westlake gap only when the same step works on an
  Android reference phone in the same Google mode (section 5).
- **Off-limits:** an app's own bugs, geo-blocks and Google's device rating are not Westlake gaps and are recorded
  separately.

## 3. The app matrix: easy to hard

The corpus is ordered by difficulty so that fixes found on easy apps carry forward to harder ones.

**Inputs:** each app's `scan.json` (the scanner's inventory: the classes making platform calls, permissions,
native libraries) and its Play category from the HK chart list.

**Tags per app:**

| Tag | Values |
|---|---|
| Google | none; light (push, ads, analytics only); core (Google sign-in, Maps, Play Integrity/SafetyNet) |
| Google parts | sign-in, maps, integrity, billing |
| Login | sign-in kits present (Google, Facebook, WeChat, phone number); login-gated categories (finance, social, communication, dating, business, shopping, travel, food) |
| Payment | Play billing only, or outside payment kits (Alipay, WeChat Pay, Stripe, PayPal, Adyen, Braintree) |
| Hardware | camera, microphone, location, Bluetooth scanning, NFC |
| Engine | Unity, Unreal, Cocos, Flutter, React Native; video playback |

**Tiers.** Difficulty points:

| Signal | Points |
|---|---|
| Google sign-in | 1 |
| Maps | 1 |
| Play Integrity | 2 |
| login-gated category | 2 |
| outside payment | 2 |
| location | 1 |
| camera | 1 |
| NFC | 2 |
| Bluetooth scanning | 2 |
| game engine | 1 |

The total sets the tier: 0 → tier 1; 1–2 → tier 2; 3–4 → tier 3; 5–6 → tier 4; 7 or more → tier 5.

First result (982 of the 1,000 apps scanned; start-up results from the 11-25 round):

| Tier | Apps | Typical | In a round so far | Start-up strict clean |
|---|---|---|---|---|
| 1 | 109 | tools, comics, education: no Google core, no login, no hardware | 33 | 15 |
| 2 | 344 | push/ads only, or optional Google sign-in; many games | 105 | 45 |
| 3 | 297 | Google sign-in with Play Integrity, camera or location | 106 | 35 |
| 4 | 143 | login-gated categories, Maps, several hardware needs | 53 | 22 |
| 5 | 89 | social, chat, travel, dating, finance, shopping with outside payments, NFC or Bluetooth | 30 | 16 |

Across the 982:
- Google use: 594 core, 366 light, 22 none.
- 276 reference Play Integrity, which microG cannot pass.
- 464 include Google sign-in.
- 70 use outside payment kits.

**Caveat:** the tags are static. A kit present in the app (often pulled in by an ad library) is not proof the app
needs it. The journeys (section 4) record what each app actually uses, and the matrix is rebuilt from that.

The matrix script (`app_matrix.py`, today outside the repo) is to move into `harness/westlake_gap/`. It writes a
CSV/JSON of the tags, points, tier and latest verdict per app, and one run list per tier (`name|package` lines,
the input format of `device/phone/user_round.py`).

## 4. The functions checked per app

**Every app:**
1. opens from its home-screen icon;
2. gets past consent, permission and onboarding screens;
3. the main screen loads real content (not empty, not a spinner);
4. scrolls;
5. navigates to two or three main sections;
6. search returns results, where the app has search;
7. survives going to the background and back, and a rotation where the app supports it;
8. registers for push (FCM token or the app's own channel);
9. shows no error dialog ("device not compatible", "update Play services", "no connection").

**By tag**, added from the matrix:

| Tag | Extra check |
|---|---|
| video / music | playback starts: frames decoded or audio written |
| maps | the map draws; a place search finds a result |
| Google sign-in | sign in with the test Google account, then the account's own content loads |
| camera | preview frames arrive |
| location | a fix arrives |
| game engine | reaches gameplay (past loading and tutorials) |
| WebView / auth pages | pages load, in-page links work |
| share / pickers | the result comes back to the app |

**Never done:** posting, sending messages, buying, booking, or creating accounts. Verification codes and CAPTCHAs
stop the journey and are reported for a person to handle.

## 5. The loop (the harness method, per gap)

```
light run  ->  name the failing API  ->  shim it  ->  verify on every app using that API  ->  lock it in
   ^                                                                                              |
   +----------------------------------------- next pass ------------------------------------------+
```

| Step | What happens | Harness pieces | Status |
|---|---|---|---|
| 1. Know each app | the APIs and contracts the app references; its tags; its function checklist | `westlake_gap/scanner.py`, `contracts.py`, the matrix | scanner and matrix exist; checklist generator new |
| 2. Install like a user | Store or Aurora install, then the home-screen icon | D600: managed install + store watcher; phones: `device/phone/user_round.py` | exists |
| 3. Start-up check | launch, first frame, blockers | `device/play/run_all.sh`, `westlake_gap/lifecycle.py` | exists |
| 4. Journeys | the checklist of section 4, driven automatically | **journey driver**: one checklist engine with two backends; on Westlake, a test agent inside the framework that reads the real view tree, network calls, media output and dialogs; on the Android phone, the same steps through Android's UI automation | new |
| 5. Android reference | the same journey on the reference phone (OnePlus 6, Android 15), same Google mode | the driver's Android backend | new |
| 6. Name the failing API | each failed step is traced, through the app's Westlake stderr and the system log around the step, to the API that answered wrongly | extends `lifecycle.py`'s blocker classification and `gapmap.py` to journey steps; phone evidence from `user-path.json` | extend |
| 7. Shim and verify | fix the API; the scanner lists every app that reaches it; those apps run the same day with the fix on and off; only apps that differ the same way in repeated runs count | scanner cohort + A/B rounds | exists (the content-observer A/B, 11-29/30) |
| 8. Lock it in | a probe for that API joins the contract suite and runs every build, so a later change that breaks it is caught without running apps | `probes/run_suite.py`, `probes/suite.json` | probes exist; the suite grows with each fix |

Probes and calibration flows (`probes/run_flows.py`) also measure how well steps 4 and 6 predict. The ~10 apps
already verified by hand (Gmail, YouTube, Maps, Aurora, camera apps) are the first truth set for the journey
driver.

## 6. Outputs per pass

- **Per app:** a result file with each function's grade, the evidence (screenshots, the app's stderr, the system
  log slice, crash dumps) and the named API for each failure.
- **The gap map:** each failing API, the number of apps and functions it blocks, by tier, with an effort estimate.
- **A tier dashboard:** the share of apps whose core functions all work; per function family (playback, sign-in,
  push, maps, ...) the pass rate; Westlake vs Android.
- **Per build:** the contract-suite table (conformant, truthfully absent, wrong answer, crash).

## 7. Order and pace

- **Tiers:** 1 → 5. A tier is closed when its remaining failures are named and either fixed, accepted as
  not testable, or attributed outside Westlake.
- **Time:** about 5–8 minutes of journeys per app, so about 12 board-hours for tier 1 and about 100 for the
  whole corpus per pass. With the D600 and two phones, that is one full pass every few days; more boards shorten
  it.
- **Full rounds** still run only for changes that reach every app (runtime, loader/shim, window/input bridge) or
  at milestones. Per build: the contract suite plus the apps that reach the changed API.

## 8. Build order

1. The journey driver: checklist engine and Westlake agent, calibrated on the hand-verified apps.
2. The Android backend and the reference runs.
3. Attribution of journey failures to APIs (step 6), and the per-tier dashboard.
4. Tier 1 through the whole loop; then tiers 2–5.

## 9. Rules and limits

- **Google:**
  - The test Google account is approved for Google sign-in and for "Sign in with Google" in third-party apps.
  - No other accounts or phone numbers are used unless provided.
  - No attestation or certification spoofing, no reset of Play services data, no new device registrations.
  - microG is the stable base while official Play services' device rating changes. Official Play services is
    tested alongside, and each result records which one served it.
- **Apps behind a login or payment** without an account are graded up to that screen ("not testable").
- **Static tags over-count; journeys are the truth.** A journey covers the main paths, not every feature; the
  checklist is the contract, and deeper per-app flows are kept for the top apps by usage.

## 10. Execution (from 2026-12-02)

**Who does what.** Two Westlake sessions share the work, one per device family. Gaps found on one side are
re-verified on the other.

| | D600 board | OnePlus 6 phones (2) |
|---|---|---|
| Google | microG + Aurora | official Play services + Play Store (phone 1 re-registered as a phone, westlake #205) |
| Apps | tier 1, then tier 2, every app through Aurora and the home screen | tier 1 as the second reference; then tier 3+ apps whose Google parts microG cannot serve (Play Integrity, billing) |
| Hardware | none | camera, Bluetooth, audio, sensors, GNSS |
| Harness | journey driver, attribution of failed steps, per-tier dashboard | Play-install path (user_round.py), phone fixes |
| Tags | `d600-j<N>` | `op6-j<N>` |

The Nord N30 does light runs only: its display mapping fails under app load and the phone resets.

**Android reference.** No stock Android phone is attached today. Until one is, a D600 failure is compared with the
same app on the phones (Westlake with official Play services), and a failure on both is checked by hand.

**Pipeline per app (D600).**
1. `device/aurora_install.py`: Aurora's page for the app, Install, Westlake's confirmation, published.
2. The store watcher makes it a home-screen app (its own OH bundle, name and icon).
3. `device/journey.py`: icon tap, consent, first screen, exploration, Home and back, crashes. Grade: works / degraded /
   fails, with the reason and the screen words (error dialogs, login gates).
4. Each *degraded* or *fails* is traced to the API that answered wrongly (section 5, step 6). The fix is verified
   on every app the scanner says reaches that API, then locked in with a probe.

**Harness changes so far.**
- `explore.py` reaches home-screen apps: the framework's per-process mailbox is in the app's private
  `/data/local/tmp`, reached through `/proc/<pid>/root` (westlake-harness #26).
- `journey.py` (Level 3 journeys) and `aurora_install.py` (#26). The Aurora path needs westlake #207.

## 11. Gap list (shared)

| Gap | Seen in | Side | State |
|---|---|---|---|
| A new want for a running app (link, notification tap) was dropped: no onNewIntent | Aurora links; notification taps | both | fixed, westlake #207 |
| Credential Manager sign-in: microG returns the pre-API-34 result form | Medium, Audiomack | D600 | fixed, westlake #203 |
| OH's foreground half-timeout stack dump kills slow starters (microG died about once a minute during sign-ins) | microG, Zalo, Threads | both | fixed, westlake #204 |
| App native libraries staged 0644 (Crashpad cannot execve its handler) | DuckDuckGo, Audiomack | both | fixed, manifest #78 |
| Play lists the phone as a tablet (no telephony feature claimed) | Uber, X, Instagram | phones | fixed, westlake #205 + re-registration |
| The on-device installer read every library at once | Zoom (out of memory) | phones | westlake #206 |
| Zoom says the device CPU is not supported | Zoom | phones | open |
| Crashpad's handler cannot execve (no linker64 on OH) | DuckDuckGo | phones | open (the app works) |
| A finished login screen stays on screen until the app is reopened | Audiomack | D600 | open |
| Play billing unavailable with microG | Audiomack (and every paid in-app purchase) | D600 | by design of the route |
