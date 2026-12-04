# Stage-2 Next-Phase Plan: Driving OH 7.0 Compatibility to ≥ 99% Determinism Without Developer Modifications

**Date:** 2026-12-03  
**Related Runbook:** [ADR-0010-RUNBOOK.md](ADR-0010-RUNBOOK.md)  
**Stage-1 Baseline (Waves 1–6, dual-board `OP8T` + `OP6T`, `OpenHarmony-7.0.0.38` `mesa-adreno`):**
- **L1 Wire Contracts (`oh_wire_contract.py --include-behavior`):** `8/8` liveness + `7/7` behavioral PASS (`overall_passed=True`, `half_timeout_faults=0`, `leaked_after_stop=0`) on both boards
- **L2 White-Box Contract Suites (`probes/suite.json`):** All `16/16` OH 7.0 suites = **`109/109 PASS` (`0` FAIL)** on both boards
- **L2 Security (`security_audit.py` + `security-isolation`):** `6/6` host PASS (`p0_failed=0`) + `10/10` probe PASS on both boards
- **L2 Graphics (`dEQP-EGL.functional.query_context.*`):** `25/25 Pass, 0 Fail`, `0` regressions vs. stock Android 17, `0` exit crashes
- **L3 Unseen Blind Holdouts (2 consecutive zero-overlap draws, 40 unseen apps):** **`27/31` (`87.1%`)** policy-clean human-eye verified working (`17/18 = 94.4%` in Wave-4 Holdout-20; `10/13 = 76.9%` in Wave-6 Round-5 Holdout-20), **`0` new P0 platform root causes**, **`0/40` `RC-05` `LIFECYCLE_TIMEOUT` freezes**, **`0/40` `RC-03` GMS `libsensor.so` aborts**

> **Core Strategic Conclusion:**  
> Stage 1 has converged the **L1/L2/L3 platform foundation** — systemic high-multiplier blockers are cleared. However, **L1/L2/L3 convergence alone cannot certify or deliver a ≥ 99% customer SLA without developer modifications.** Reaching deterministic ≥ 99% compatibility requires transitioning into **Stage 2: Full-Corpus Static Dependency Closure + Paired Full-Corpus L4 Sweep + Systematic Long-Tail Burndown**.

---

## 1. Why Stage-2 Full L4 Sweep Is Non-Negotiable for ≥ 99% Determinism

### 1.1 Statistical Sample-Size Bound
Small blind holdouts prove that **high-multiplier (`≥ 5–10%`) systemic bugs** are gone, but cannot statistically bound failure rates below `1%`:

| Unseen Test Sample Size (`N`) | 95% Upper Bound on Failure Rate (`k = 0` failures) | 95% Upper Bound (`k = 3` failures) | Engineering Interpretation |
|---|---|---|---|
| `20` apps (single Holdout-20) | `≤ 13.9%` (`≥ 86.1%` pass) | `≤ 37.9%` | Catches common platform blockers only |
| `40` apps (2 consecutive Holdouts) | `≤ 7.2%` (`≥ 92.8%` pass) | `≤ 20.4%` | **Current Stage-1 milestone** — systemic P0s cleared |
| `300` apps | `≤ 1.0%` (`≥ 99.0%` pass) | `≤ 2.9%` | Minimum sample for 99% certification *only if `k = 0`* |
| **`1,000` apps (Full Corpus L4)** | **`≤ 0.30%` (`≥ 99.7%` pass)** | **`≤ 0.87%` (`≥ 99.1%` pass)** | **Required to certify ≥ 99.0% SLA with real-world tolerance** |

### 1.2 Empirical Long-Tail Behavior (236+ Live Tested Apps)
- Stage-1 high-leverage fixes (`RC-01` EGL/BufferQueue, `RC-02` Media bridge, `RC-03` `libsensor.so` GMS crash loop, `RC-05` 5s OH AMS `LIFECYCLE_TIMEOUT` watchdog, `RC-06b` permission/CPU livelock, `RC-07` audio ports, `RC-08` `recreate()`/window attachment, `RC-11` framework services & `:remote` provider filtering, `RC-17`/`21`/`23`/`24`/`25`/`28`/`30`) moved policy-clean unseen blind holdout working rates to **`87.1%` (`27/31`)**.
- The remaining **~5–13% gap** is dominated by **low-frequency (`0.1%–1%`) long-tail dependencies and edge cases** — exemplified by **`com.roblox.client`** requiring `libOpenMAXAL.so` (missed by small random draws until targeted), Unity `BootActivity.onPause` (`com.huuuge.casino.slots`), blank-surface transitions (`com.kakao.talk`), and secondary-process native loading (`com.chat.moko:core` Agora `fdkaac`). Random 20-app samples cannot flush out a `0.5%` long tail; full-corpus static + dynamic coverage is required.

---

## 2. Empirical 4-Bucket Decomposition of the Remaining Gap (`~87% → ≥ 99%`)

Every non-passing app observed across our 236-app empirical campaign maps cleanly to one of four buckets:

| Bucket | Scope & Failure Mechanism | Concrete Evidence Observed on `OP8T`/`OP6T` | Fixable Purely in Platform (0 App Changes)? |
|---|---|---|---|
| **A. Platform & Driver Long-Tail** | Remaining NDK libs/symbols, unbridged optional services, Mesa/Adreno GPU quirks, multi-split BMS installer edge cases, lifecycle/rendering corner cases | • `RC-13`: remaining 3.4% API 37 NDK (`4,426/4,581 = 96.6%` after landing `libOpenMAXAL.so`; missing `libcamera2ndk.so` 69, `libneuralnetworks.so` 69, `libamidi.so` 14, `strtoq`/`strtouq`, `eglCreateNativeClientBufferANDROID`)<br>• 8 truthfully-absent L2 surfaces (`Sensor`, `Vibrator`, `Camera2`, `Biometric`, `VirtualDisplay`, etc.)<br>• `RC-22`/`RC-29`: Mesa `libgallium` crashes & NV12 `TextureView` video black frames<br>• `RC-20`: BMS 15-split dual-ABI XAPK install (`sg.omi`) & intermittent `foundation` crash<br>• Long-tail app failures: `com.kakao.talk` (blank white screen), `com.huuuge.casino.slots` (black screen + `BootActivity.onPause`), `com.gamovation.mahjongclub` (blur stall), `com.chat.moko:core` (`LoadNativeLibrary` `SIGSEGV`) | **Yes — 100% platform-owned.** Must drive to `< 1.0%` of target corpus. |
| **B. Production Environment Parity (Anti-Tamper & Packers)** | Commercial protectors/root-detectors exiting on eng-build root paths, permissive SELinux, or non-standard `/proc` / ELF traits | • `com.hketransport`: queries `Superuser.apk`/`KingoRoot`/`towelroot` via `PackageManager` → calls `Process.killProcess()`<br>• `com.sf.hmto`: `NagaLinker v8.93` DEX-to-LLVM packer refuses dynamic JNI registration<br>• `com.fdzq.app` (`RC-19`): native ELF scan hits `SEGV_ACCERR` | **Yes — via authentic user-build parity** (SELinux Enforcing, zero root/debug traces, authentic Android `/proc`, `PackageManager`, and memory-mapping semantics — never anti-tamper bypasses). |
| **C. AOSP 17 Forward-Compat Drift** | Unmodified legacy APKs that crash **even on stock Android 17** due to upstream ABI/ICU changes | • `com.larus.nova` (ByteDance `libtttext_lite.so` hardcoding pre-ICU-78 symbols — `both-fail` on stock A17 & OH 7.0) | **Conditional** — requires product policy on target AOSP baseline (or targeted symbol-compat shims for major legacy SDKs). |
| **D. External Ecosystem & Distribution Walls** | Cryptographic store/license checks & proprietary Google services that fail identically on stock uncertified/sideloaded Android | • **Google Play PairIP** (`com.pairip.licensecheck`): **7/20 (`35%`)** in Round-5 Holdout-20 and **7/30 (`23%`)** in Round-4 Holdout-30 exited with `Local install check failed due to wrong installer` — identical ~4s exit on stock Android 17 sideload<br>• Play Integrity / Widevine L1 DRM / GMS Core auth & billing | **No — cannot be solved by AOSP shim code alone.** Must be explicitly scoped in the SLA & product architecture (Domestic CN store corpus vs. authorized store / certified GMS distribution). |

> **Critical SLA Definition Risk:**  
> On sideloaded global Google Play APKs (`HK1000`), **23%–35%** of apps are terminated by Google Play PairIP installer/license checks regardless of platform correctness. Any customer commitment of **≥ 99% compatibility** MUST explicitly lock:
> 1. **Target Corpus & Market** (e.g., Domestic CN Top-1000/3000 without PairIP/GMS vs. Global corpus delivered through an authorized store channel), and
> 2. **Paired Stock-Android Oracle Denominator** (`OH 7.0 pass rate / Stock Android pass rate` on the identical distribution channel).

---

## 3. Stage-2 Execution Architecture (Closed-Loop 99% Burndown)

```mermaid
flowchart TD
    P0["Phase 0: Lock Target Corpus & 99% SLA Oracle Definition"] --> P1["Phase 1: Full-Corpus Static Dependency Audit (All ~1,000 APKs, Minutes)"]
    P1 --> P1Fix["Pre-Sweep Closure: Land All Referenced Missing NDK .so / Symbols / Manifest Services"]
    P1Fix --> P2["Phase 2: Multi-Board Paired Full-Corpus L4 Sweep (OP8T + OP6T + Stock Android Oracle)"]
    P2 --> Triage["Automated Forensic Triage & Root-Cause Clustering"]
    Triage --> Split{"Attribution?"}
    Split -- "Bucket D: Ecosystem / Both-Fail" --> PolicyLog["Log Verified Oracle-Matched Boundary"]
    Split -- "Bucket A/B/C: OH-Only Gap" --> Fix["Phase 3: Fix Root Cause (Zero Hacks/Stubs) + Production Parity"]
    Fix --> Ratchet["Ratchet Fix into Permanent L2 Probe + L3 Regression Case"]
    Ratchet --> Reverify["Re-Run Failed Cluster + L1/L2/Security Gate"]
    Reverify --> Check{"Oracle-Normalized Full-Corpus Pass >= 99.0%?"}
    Check -- "No" --> P2
    Check -- "Yes" --> P4["Phase 4: GA Sign-Off & Tiered CI/Release Governance"]
```

---

## 4. Detailed 5-Phase Execution Plan

### Phase 0 — Corpus & SLA Lock (0.5 Day)
- **Objective:** Eliminate ambiguity on the exact numerator and denominator of the ≥ 99% SLA.
- **Deliverables:**
  1. Freeze the **Customer Target Corpus** (e.g., Domestic Top-1000 / Top-2000 APK set, or HK1000 non-PairIP subset + Top-100 commercial must-pass list).
  2. Freeze the **Pass Criteria ("Runs Normally")**:
     - Clean install (`bm install`), cold launch within SLA (`< 5s` foreground ack, `0` `LIFECYCLE_TIMEOUT`), non-blank rendered UI (perceptual + visual audit), interactive navigation (`≥ 2` screens or verified login/consent wall), `0` native/Java crashes or `faultlogger` traces, `H3` kill/restore pass, non-game `H6` background CPU `≤ 25%`.
     - For **Top-50 Flagship Commercial Apps**, add **scripted/manual post-login E2E scenarios** (media playback, WebView, payments UI, camera/audio, share intents) since automated unauthenticated sweeps stop at login gates.
  3. Run a **Paired Stock Android Oracle** on the identical APKs and install path to separate `OH-only gap` from `both-fail` / `POLICY:pairip`.

### Phase 1 — Full-Corpus Static Dependency Closure (2–4 Days)
- **Objective:** Eliminate every statically detectable crash (such as `libOpenMAXAL.so` for Roblox) *before* burning device hours on dynamic L4 sweeps.
- **Steps:**
  1. Run a host-side static auditor across **100% of the target corpus** (~3–5 min per 1,000 APKs/XAPKs):
     - Audit every `arm64-v8a` `.so` (`DT_NEEDED` and `UND` dynamic symbols) against deployed `/system/android/lib64/` + `public.libraries.txt`.
     - Audit `AndroidManifest.xml` for `<uses-library>`, `<uses-feature>`, multi-process `ContentProvider`/service topologies, `minSdk`/`targetSdk`, and split-APK structure.
     - Fingerprint engines/SDKs/packers (Unity, Unreal, Cocos, Flutter, React Native, Agora, WebView, ByteDance, Tencent, PairIP, NagaLinker, Bangcle, 360).
  2. **Pre-sweep platform closure:**
     - Implement and expose any corpus-referenced missing NDK libraries (`libcamera2ndk.so`, `libneuralnetworks.so`, `libamidi.so`, `eglCreateNativeClientBufferANDROID`, `strtoq`/`strtouq`) with real OH backend bridges (zero stubs).
     - Resolve BMS multi-split installer edge cases (`RC-20` / 15-split dual-ABI XAPKs) to achieve `0.0%` valid-APK install failures.
- **Phase-1 Exit Gate:** `0` unaddressed corpus-referenced `DT_NEEDED` libraries; valid arm64 install success rate `≥ 99.8%`.

### Phase 2 — Multi-Board Full-Corpus Paired L4 Sweep (1–2 Overnight Runs)
- **Objective:** Measure ground-truth compatibility across the entire target corpus (1,000+ apps) with full forensic capture on every failure.
- **Execution Design:**
  - Shard the corpus in parallel across OH 7.0 boards via `device/l3_fast_gate.py --seconds 25 --lifecycle-kill-restore --cleanup` (2 boards process ~100–120 apps/hr → ~1,000 apps in ~9–10 hrs overnight; 4 boards in ~5 hrs).
  - Extend `l3_fast_gate.py` forensic capture to save full unclipped Java `Caused by:` stack traces, matched `/data/log/faultlog/{faultlogger,temp}` deltas per app, and perceptual blank/blur/splash classification.
  - Pair every OH-failing app against the **Stock Android Oracle** (re-running only non-passing apps on stock Android if no pre-computed oracle exists, saving ~85% oracle device time).
- **Phase-2 Output:** Deduplicated **Full-Corpus Failure Ledger** grouped by exact crash signature, blank-screen mechanism, GPU driver stack, or environment-check signature.

### Phase 3 — Iterative Long-Tail Burndown & L2/L3 Ratcheting (2–4 Weeks, Multi-Wave)
- **Objective:** Drive OH-only failures down monotonically (`~13% → < 5% → < 2% → < 1.0%`).
- **Priority Fix Tracks:**
  1. **Track 3A — Graphics & Media Tail (`Mesa/Adreno` + `liboh_media_bridge`):**
     - Fix `RC-22` (`libgallium` `unsafe_free` & `batch_draw_tracking` `SIGSEGV`) and `RC-29` (NV12 dmabuf `eglCreateImageKHR` black video frames in `TextureView`).
     - Audit Unity/Unreal surface lifecycle (`EGL_BAD_SURFACE`, `com.huuuge.casino.slots` blank screen + `onPause`, `com.gamovation.mahjongclub` blurred load).
  2. **Track 3B — Framework Lifecycle, Native Loader & Remaining Services:**
     - Resolve `com.kakao.talk` (`SplashActivity` white screen after `VRI` teardown) and `com.chat.moko:core` (`libart.so LoadNativeLibrary` `SIGSEGV` in secondary process).
     - Bridge any of the 8 currently-`ABSENT` L2 services (`Sensor`, `Vibrator`, `Camera2`, `Biometric`, `VirtualDisplay`) proven to block apps in the Phase-2 L4 sweep.
     - Eliminate intermittent `libicuuc.so` / SQLite / background GMS `SIGSEGV@0x0` crashes so overnight system faultlog count is strictly `0`.
  3. **Track 3C — Production User-Build Environment Parity (Bucket B):**
     - Certify **SELinux Enforcing** + clean non-root user-build filesystem hygiene (no root/test artifacts in `PATH` or `/data/local/tmp`, authentic `PackageManager` query visibility, clean ELF/W^X mapping semantics).
     - Re-verify commercial anti-tamper/packer and fintech apps (`com.hketransport`, `com.sf.hmto`, `com.fdzq.app`, plus corpus financial apps).
  4. **Mandatory Ratchet Discipline:**
     - Every root cause fixed in Phase 3 MUST add: (a) a white-box **L2 probe** under `probes/` to prevent silent regression, and (b) its triggering app(s) into the permanent **L3 Regression Set**.
- **Phase-3 Exit Gate:**
  - Oracle-normalized full-corpus L4 pass rate **≥ 99.0%** (`≤ 10` OH-only failures per `1,000` stock-Android-passing apps), with **0** failures in the Top-100 commercial flagship list.
  - **100%** of L2 suites (`0` FAIL), `6/6` host `security_audit.py` (`p0_failed=0`, SELinux Enforcing), `8/8 + 7/7` L1 wire contracts, and `0` unexpected `faultlogger` entries across the full overnight sweep.

### Phase 4 — Post-99% Tiered CI & Release Governance (Ongoing)
Once ≥ 99% is certified, enforce a 3-tier verification cadence (avoiding full 1,000-app sweeps on every commit while keeping full L4 mandatory for releases):

| Gate Tier | Cadence | Suite Contents | Runtime | Release Rule |
|---|---|---|---|---|
| **Tier 1 — PR / Commit Gate** | Every PR | L1 (`8/8+7/7`) + All L2 white-box suites (`109+` checks, growing via Phase-3 ratchets) + `security_audit.py` (`6/6`) + Khronos `dEQP` subset | ~5–8 min | **Hard block** on any failure or faultlog crash |
| **Tier 2 — Nightly / Weekly Gate** | Nightly / Weekly | Full-corpus static dependency diff + L3 Cluster & Top-100 Flagship Regression + fresh **Blind Holdout-30** | ~30–45 min | `0` regressions on Top-100; `scorecard.py --baseline` exit `0` |
| **Tier 3 — Customer RC / GA Gate** | Every customer release | **Full-Corpus L4 Sweep (1,000+ apps)** + **Top-50 Post-Login E2E Verification** | Overnight (automated) | **Mandatory ≥ 99.0% oracle-normalized pass** + `0` P0 regressions vs. prior GA |

---

## 5. Decisions Required to Kick Off Phase 1 & Phase 2

1. **Target Corpus Selection:** **(a)** Domestic CN Top-1000+ corpus (minimal PairIP/GMS wall, cleanest path to ≥ 99% raw pass rate), **(b)** Current `HK1000` corpus (with PairIP sideload blocks partitioned via stock Android oracle), or **(c)** Customer-supplied APK manifest?
2. **External Ecosystem Scope:** Will customer devices ship with an authorized app store / GMS distribution path, or target a GMS-free domestic market?
3. **Hardware Parallelism:** Run overnight L4 sweeps on the current 2 OH 7.0 boards (`OP8T` + `OP6T`, ~9–10 hrs per 1,000 apps) or expand the board pool for ~4–5 hr full sweeps?
