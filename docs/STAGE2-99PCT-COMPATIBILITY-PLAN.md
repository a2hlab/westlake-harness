# Stage-2 Next-Phase Plan: Driving OH 7.0 Compatibility to ≥ 99% Determinism (CN A/B Control + GMS Customer Track)

**Date:** 2026-12-03  
**Related Runbook:** [ADR-0010-RUNBOOK.md](ADR-0010-RUNBOOK.md)  
**Stage-1 Baseline (Waves 1–6, dual-board `OP8T` + `OP6T`, `OpenHarmony-7.0.0.38` `mesa-adreno`):**
- **L1 Wire Contracts (`oh_wire_contract.py --include-behavior`):** `8/8` liveness + `7/7` behavioral PASS (`overall_passed=True`, `half_timeout_faults=0`, `leaked_after_stop=0`) on both boards
- **L2 White-Box Contract Suites (`probes/suite.json`):** All `16/16` OH 7.0 suites = **`109/109 PASS` (`0` FAIL)** on both boards
- **L2 Security (`security_audit.py` + `security-isolation`):** `6/6` host PASS (`p0_failed=0`) + `10/10` probe PASS on both boards
- **L2 Graphics (`dEQP-EGL.functional.query_context.*`):** `25/25 Pass, 0 Fail`, `0` regressions vs. stock Android 17, `0` exit crashes
- **L3 Unseen Blind Holdouts (2 consecutive zero-overlap draws, 40 unseen apps):** **`27/31` (`87.1%`)** policy-clean human-eye verified working (`17/18 = 94.4%` in Wave-4 Holdout-20; `10/13 = 76.9%` in Wave-6 Round-5 Holdout-20), **`0` new P0 platform root causes**, **`0/40` `RC-05` `LIFECYCLE_TIMEOUT` freezes**, **`0/40` `RC-03` GMS `libsensor.so` aborts**

> **Core Strategic Conclusion & Locked Product Scope:**  
> Stage 1 has converged the **L1/L2/L3 platform foundation** — systemic high-multiplier blockers are cleared. However, **L1/L2/L3 convergence alone cannot certify or deliver a ≥ 99% customer SLA without developer modifications.**  
> Stage 2 adopts a **Dual-Track A/B Verification Strategy** aligned to the customer's real GMS deployment model:
> 1. **Arm A — Domestic Mainland China (CN) A/B Control Corpus:** Zero-GMS, zero-PairIP baseline to isolate pure Android-to-OH runtime/framework/driver compatibility without Google ecosystem confounding.
> 2. **Arm B — Customer GMS Target Corpus (`HK1000` / Global):** Evaluated under **microG + true board ID** (genuine certified hardware identity on OnePlus 8T/6T/N30 + microG/two-path Google services), explicitly separating platform gaps from the two agreed external hard exclusions (**certification/Play-Integrity-restricted apps** and **Widevine DRM playback**).

---

## 1. Locked SLA Scope & Exclusion Boundary (Customer GMS Model)

| Category | In ≥ 99.0% SLA Denominator? | Architecture / Verification Rule |
|---|---|---|
| **Arm A: Domestic CN Apps (A/B Control)** | **Yes (≥ 99.0% target)** | Pure Android-to-OH platform benchmark (WeChat, Alipay, Taobao, Xiaohongshu, Amap, Didi, Bilibili, Douyin/Toutiao, JD, PDD, Meituan, Weibo, Baidu, WPS, NetEase, iQIYI, etc.). Any failure here is 100% platform/driver/env-parity owned. |
| **Arm B: Standard GMS Customer Apps** | **Yes (≥ 99.0% target)** | Runs on **microG + true board ID** (genuine hardware board identity / fingerprint + microG GmsCore / two-path Google services for Sign-In/OAuth, FCM push, Maps, Location, Firebase, Ads, Billing UI). PairIP-protected packages must be tested via valid installer/store delivery (not broken raw sideloads that also fail on stock Android). |
| **Google Certification / Strict Play Integrity Apps** | **Excluded (explicit boundary)** | Apps strictly gated on Google Play Protect certification or hardware Play Integrity attestation (`MEETS_STRONG_INTEGRITY`) that reject uncertified OS builds by cryptographic design. Logged & tracked transparently via paired stock-Android oracle. |
| **Widevine DRM Playback (`L1`/`L3`)** | **Excluded (explicit boundary)** | Confirmed out of scope for current phase. Platform guarantees non-crashing truthful query behavior (`RC-23`: `MediaDrm.isCryptoSchemeSupported()` returns `false` cleanly so apps like Disney+ still launch UI cleanly without crashing), while DRM-encrypted media playback itself is outside the 99% denominator. |

---

## 2. Why Stage-2 Full L4 Sweep Is Non-Negotiable for ≥ 99% Determinism

### 2.1 Statistical Sample-Size Bound
Small blind holdouts prove that **high-multiplier (`≥ 5–10%`) systemic bugs** are gone, but cannot statistically bound failure rates below `1%`:

| Unseen Test Sample Size (`N`) | 95% Upper Bound on Failure Rate (`k = 0` failures) | 95% Upper Bound (`k = 3` failures) | Engineering Interpretation |
|---|---|---|---|
| `20` apps (single Holdout-20) | `≤ 13.9%` (`≥ 86.1%` pass) | `≤ 37.9%` | Catches common platform blockers only |
| `40` apps (2 consecutive Holdouts) | `≤ 7.2%` (`≥ 92.8%` pass) | `≤ 20.4%` | **Current Stage-1 milestone** — systemic P0s cleared |
| `300` apps | `≤ 1.0%` (`≥ 99.0%` pass) | `≤ 2.9%` | Minimum sample for 99% certification *only if `k = 0`* |
| **`1,000` apps (Full Corpus L4)** | **`≤ 0.30%` (`≥ 99.7%` pass)** | **`≤ 0.87%` (`≥ 99.1%` pass)** | **Required to certify ≥ 99.0% SLA with real-world tolerance** |

### 2.2 Empirical Long-Tail Behavior (236+ Live Tested Apps)
- Stage-1 high-leverage fixes (`RC-01` EGL/BufferQueue, `RC-02` Media bridge, `RC-03` `libsensor.so` GMS crash loop, `RC-05` 5s OH AMS `LIFECYCLE_TIMEOUT` watchdog, `RC-06b` permission/CPU livelock, `RC-07` audio ports, `RC-08` `recreate()`/window attachment, `RC-11` framework services & `:remote` provider filtering, `RC-17`/`21`/`23`/`24`/`25`/`28`/`30`) moved policy-clean unseen blind holdout working rates to **`87.1%` (`27/31`)**.
- The remaining **~5–13% gap** is dominated by **low-frequency (`0.1%–1%`) long-tail dependencies and edge cases** — exemplified by **`com.roblox.client`** requiring `libOpenMAXAL.so` (missed by small random draws until targeted), Unity `BootActivity.onPause` (`com.huuuge.casino.slots`), blank-surface transitions (`com.kakao.talk`), and secondary-process native loading (`com.chat.moko:core` Agora `fdkaac`). Only full-corpus static + dynamic coverage flushes out a `0.5%` long tail.

---

## 3. Empirical 4-Bucket Decomposition of the Remaining Gap (`~87% → ≥ 99%`)

Every non-passing app observed across our 236-app empirical campaign maps cleanly to one of four buckets:

| Bucket | Scope & Failure Mechanism | Concrete Evidence Observed on `OP8T`/`OP6T` | Stage-2 Ownership & Action |
|---|---|---|---|
| **A. Platform & Driver Long-Tail** | Remaining NDK libs/symbols, unbridged optional services, Mesa/Adreno GPU quirks, multi-split BMS installer edge cases, lifecycle/rendering corner cases | • `RC-13`: remaining 3.4% API 37 NDK (`4,426/4,581 = 96.6%` after landing `libOpenMAXAL.so`; missing `libcamera2ndk.so` 69, `libneuralnetworks.so` 69, `libamidi.so` 14, `strtoq`/`strtouq`, `eglCreateNativeClientBufferANDROID`)<br>• 8 truthfully-absent L2 surfaces (`Sensor`, `Vibrator`, `Camera2`, `Biometric`, `VirtualDisplay`, etc.)<br>• `RC-22`/`RC-29`: Mesa `libgallium` crashes & NV12 `TextureView` video black frames<br>• `RC-20`: BMS 15-split dual-ABI XAPK install (`sg.omi`) & intermittent `foundation` crash<br>• Long-tail app failures: `com.kakao.talk` (blank white screen), `com.huuuge.casino.slots` (black screen + `BootActivity.onPause`), `com.gamovation.mahjongclub` (blur stall), `com.chat.moko:core` (`LoadNativeLibrary` `SIGSEGV`) | **100% platform-owned.** Drive to `< 1.0%` on both Arm A (CN) and Arm B (GMS). |
| **B. Production Environment Parity (Anti-Tamper, Packers & True Board ID)** | Commercial protectors/root-detectors exiting on eng-build root paths, permissive SELinux, generic `eng`/`default/default` build fingerprints, or non-standard `/proc`/ELF traits | • `com.hketransport`: queries `Superuser.apk`/`KingoRoot`/`towelroot` via `PackageManager` → calls `Process.killProcess()`<br>• `com.sf.hmto`: `NagaLinker v8.93` DEX-to-LLVM packer refuses dynamic JNI registration<br>• `com.fdzq.app` (`RC-19`): native ELF scan hits `SEGV_ACCERR`<br>• Current eng build exposes `Oneplus/default/default:17/.../eng.*` instead of genuine board identity | **100% platform-owned via authentic user-build parity:** SELinux Enforcing, zero root/debug traces, genuine **true board ID / board properties**, authentic Android `/proc`, `PackageManager`, and ELF mapping semantics. |
| **C. GMS / microG Integration Layer** | GMS API coverage, OAuth/Sign-In token exchange, FCM push, Maps/Location, Dynamite/module loading, Store/installer provenance (PairIP) | • Current `OP8T`/`OP6T` test images run official uncertified GMS + raw `bm install` sideloads → **23%–35%** of HK1000 `@play.xapk` sideloads hit PairIP (`Local install check failed due to wrong installer`)<br>• Occasional background `com.google.android.gms` `SIGSEGV@0x0` | **Platform + GMS Track B owned:** Validate **microG + true board ID** (and two-path Google services / valid store installer provenance) via A/B comparison against Arm A (CN) and stock Android oracle. |
| **D. Agreed Hard Exclusions** | Strict Play Protect certification / Play Integrity attestation & Widevine DRM playback; AOSP 17 upstream-broken legacy APKs (`both-fail`) | • `POLICY:play-integrity-certification` (strict attestation banking/anti-cheat)<br>• `POLICY:widevine-drm` (DRM streaming decryption)<br>• `both-fail` legacy APKs (e.g., `com.larus.nova` `libtttext_lite.so` crashing identically on stock A17 due to ICU 78) | **Explicitly excluded from 99% denominator** after oracle verification; platform must still guarantee non-crashing graceful degradation. |

---

## 4. Stage-2 Execution Architecture (A/B Dual-Track 99% Burndown)

```mermaid
flowchart TD
    P0["Phase 0: Lock Dual-Track Corpora (Arm A: CN Control + Arm B: GMS HK1000) & microG + True Board ID Profile"] --> P1["Phase 1: Full-Corpus Static Dependency Audit (CN + HK1000, ~5 min)"]
    P1 --> P1Fix["Pre-Sweep Closure: Land All Referenced NDK .so / Symbols + BMS Multi-Split Fix"]
    P1Fix --> P2A["Phase 2A: Arm A CN A/B Control Sweep (Zero-GMS Runtime Ground Truth)"]
    P1Fix --> P2B["Phase 2B: Arm B GMS Sweep (microG + True Board ID vs Stock Android Oracle)"]
    P2A --> Triage["A/B Differential Forensic Triage & Root-Cause Clustering"]
    P2B --> Triage
    Triage --> Split{"Attribution?"}
    Split -- "Bucket D: Certification / Widevine / Both-Fail" --> PolicyLog["Log Verified Exclusion (Non-Crashing Verified)"]
    Split -- "Bucket A/B: Runtime, Driver, Env Parity (Both A & B)" --> FixCore["Phase 3A: Fix Platform/Driver/User-Build Parity + Ratchet L2/L3"]
    Split -- "Bucket C: GMS / microG / Board ID Delta (Arm B Only)" --> FixGms["Phase 3B: Fix microG / True Board ID / Installer Provenance + Ratchet L2/L3"]
    FixCore --> Check{"Arm A >= 99.0% AND Arm B (excl. Cert/Widevine) >= 99.0%?"}
    FixGms --> Check
    Check -- "No" --> P2A
    Check -- "Yes" --> P4["Phase 4: GA Sign-Off & Tiered CI/Release Governance"]
```

---

## 5. Detailed 5-Phase Execution Plan

### Phase 0 — Dual-Track Corpus & microG/True-Board-ID Profile Lock (0.5–1 Day)
- **Arm A (Domestic CN A/B Control Corpus):**
  - Start immediately with the **33+ CN flagship apps already present in local corpus** (`com.tencent.mm`, `com.eg.android.AlipayGphone`, `hk.alipay.wallet`, `com.taobao.taobao`, `com.xingin.xhs`, `com.autonavi.minimap`, `com.sdu.didi.psnger`, `com.alibaba.wireless`, `com.bilibili.*`, `com.meitu.*`, `com.iqiyi.i18n`, `com.tencent.qqlivei18n`, `com.youku.international.phone`, `cn.wps.moffice_eng`, `com.sankuai.sailor.afooddelivery`, `com.netease.*`, `com.miHoYo.GenshinImpact`, `com.HoYoverse.*`, `com.kurogame.*`, `prep-toutiao`), and expand to a **CN Top-100 / Top-300 A/B set** (adding Douyin CN, JD, Pinduoduo, Meituan CN, Weibo, Baidu, QQ, Zhihu, NetEase Cloud Music, Kuaishou, DingTalk, Feishu, 12306, banking apps).
- **Arm B (Customer GMS Corpus — `HK1000`):**
  - Configure and fingerprint the **microG + True Board ID** device profile (genuine board hardware identity/build fingerprint replacing `default/default eng`, microG `GmsCore` / two-path Google services, and clean Store/installer provenance) alongside a **Stock Android Oracle** for exact delta attribution.
- **Pass Criteria ("Runs Normally"):**
  - Clean install (`bm install`), cold launch `< 5s` foreground ack (`0` `LIFECYCLE_TIMEOUT`), visually verified non-blank UI, interactive exploration (`≥ 2` screens or verified login/consent wall), `0` native/Java crashes or `faultlogger` traces, `H3` kill/restore pass, non-game `H6` hidden CPU `≤ 25%`.
  - Plus **scripted/manual post-login E2E checks** on Top-50 flagship apps (both CN and GMS).

### Phase 1 — Full-Corpus Static Dependency & Policy Pre-Audit (2–4 Days)
- **Objective:** Eliminate every statically detectable library/symbol/install crash *before* spending overnight device hours, and pre-tag certification/Widevine/PairIP populations across both corpora.
- **Steps:**
  1. Run host-side static scan across **100% of Arm A (CN) + Arm B (`HK1000`, ~982 APKs)** (~5 min total):
     - Audit every `arm64-v8a` `.so` (`DT_NEEDED` & `UND` dynamic symbols) against deployed `/system/android/lib64/` + `public.libraries.txt`.
     - Map exact app counts referencing remaining `RC-13` NDK libs (`libcamera2ndk.so`, `libneuralnetworks.so`, `libamidi.so`, `eglCreateNativeClientBufferANDROID`, `strtoq`/`strtouq`).
     - Statically classify `Widevine DRM`, `Play Integrity`, `PairIP`, `GMS modules` (Maps/FCM/Auth/Billing/Ads/Location), engines (Unity/Unreal/Flutter/RN/Agora), and CN commercial packers (360/Bangcle/Tencent Legu/NagaLinker).
  2. **Pre-sweep platform closure:**
     - Implement and expose every corpus-referenced missing NDK library with real OH backend bridges (zero stubs).
     - Fix BMS multi-split installer edge cases (`RC-20` / 15-split dual-ABI XAPKs) to drive valid arm64 install success rate to `≥ 99.8%`.

### Phase 2 — A/B Multi-Board Paired L4 Sweep (CN Control vs. GMS microG + True Board ID)
- **Step 2A — Fast CN A/B Control Baseline (~1–2 Hours on `OP8T` + `OP6T`):**
  - Run Arm A (CN Top-35 → Top-100/300) first to establish a pure zero-GMS/zero-PairIP compatibility score and immediately expose any non-GMS runtime, driver, or packer/anti-tamper defects.
- **Step 2B — GMS A/B Comparison (`microG + True Board ID` vs. current uncertified GMS vs. Stock Android Oracle):**
  - Run a controlled **A/B split on 50–100 GMS-dependent HK1000 apps** (comparing current GMS image vs. **microG + true board ID** image) to verify real uplift on Sign-In, Maps, Push, Ads, Firebase, and installer provenance, and cleanly tag the exact subset blocked by strict certification (`MEETS_STRONG_INTEGRITY`) or Widevine DRM.
- **Step 2C — Overnight Full-Corpus L4 Sweep (`~1,000` apps across `OP8T` + `OP6T`):**
  - Run `device/l3_fast_gate.py --seconds 25 --lifecycle-kill-restore --cleanup` with enhanced full Java `Caused by:` capture, per-app `/data/log/faultlog` deltas, and perceptual blank/blur/splash detection. Pair all OH non-passes against the Stock Android Oracle.

### Phase 3 — Iterative Long-Tail Burndown & L2/L3 Ratcheting (2–4 Weeks, Multi-Wave)
Drive failures down monotonically (`~13% → < 5% → < 2% → < 1.0%`) across three parallel tracks:
1. **Track 3A — Graphics, Media & Runtime Long-Tail (Shared by Arm A & Arm B):**
   - Fix `RC-22` (`libgallium` `unsafe_free` / `batch_draw_tracking` `SIGSEGV`) and `RC-29` (NV12 dmabuf `eglCreateImageKHR` black video cards in `TextureView`).
   - Resolve remaining app-level long-tail failures (`com.kakao.talk` blank surface, `com.huuuge.casino.slots` black screen + `onPause`, `com.gamovation.mahjongclub` blur stall, `com.chat.moko:core` `LoadNativeLibrary` `SIGSEGV`).
   - Bridge any of the 8 currently-`ABSENT` L2 services (`Sensor`, `Vibrator`, `Camera2`, `Biometric`, `VirtualDisplay`) proven to block apps in Phase 2.
2. **Track 3B — Production User-Build Parity & True Board ID (Arm A Packers + Arm B GMS):**
   - Replace `eng`/`default/default` build properties with genuine **true board ID** metadata.
   - Move release image to **SELinux Enforcing** + clean non-root filesystem layout (no root/debug artifacts in `PATH`/`/data/local/tmp`, authentic `PackageManager` visibility, clean ELF/W^X mapping semantics) so CN/global anti-tamper & packers (`com.hketransport`, `com.sf.hmto`, `com.fdzq.app`, banking apps) run naturally.
3. **Track 3C — microG / GMS Contract Completeness (Arm B Only):**
   - Close every Arm-B-only GMS gap surfaced by the A/B delta (cross-package `PendingIntent`, `AccountManager`/OAuth broker contracts, Maps/Location/FCM bridges, installer-package metadata consistency, eliminating background GMS `SIGSEGV@0x0`).
4. **Mandatory Ratchet Discipline:**
   - Every root cause fixed in Phase 3 MUST add a permanent **L2 white-box probe** under `probes/` and promote its triggering app(s) into the permanent **L3 Regression Set**.
- **Phase-3 Exit Gate:**
  - **Arm A (CN A/B Control):** `≥ 99.0%` pass rate (`0` failures on Top-50 CN flagships).
  - **Arm B (Customer GMS under microG + True Board ID, excl. verified certification-gated & Widevine DRM apps):** `≥ 99.0%` oracle-normalized pass rate (`0` failures on Top-50 global flagships).
  - **L1/L2/Security/Faultlog:** `100%` L2 PASS (`0` FAIL), `6/6` `security_audit.py` PASS (SELinux Enforcing), `8/8 + 7/7` L1 PASS, `0` unexpected `faultlogger` entries over the full overnight sweep.

### Phase 4 — Post-99% Tiered CI & Release Governance (Ongoing)

| Gate Tier | Cadence | Suite Contents | Runtime | Release Rule |
|---|---|---|---|---|
| **Tier 1 — PR / Commit Gate** | Every PR | L1 (`8/8+7/7`) + All L2 white-box suites (`109+` checks, growing with Phase-3 ratchets) + `security_audit.py` (`6/6`) + Khronos `dEQP` subset | ~5–8 min | **Hard block** on any failure or faultlog crash |
| **Tier 2 — Nightly / Weekly Gate** | Nightly / Weekly | Full-corpus static dependency diff + L3 Cluster & Dual-Track Top-100 Flagship Regression (CN + GMS) + fresh **Blind Holdout-30** | ~30–45 min | `0` regressions on Top-100; `scorecard.py --baseline` exit `0` |
| **Tier 3 — Customer RC / GA Gate** | Every customer release | **Full-Corpus Dual-Track L4 Sweep (CN + GMS `microG + True Board ID`)** + **Top-50 Post-Login E2E Verification** | Overnight (automated) | **Mandatory ≥ 99.0% pass on both Arm A & Arm B (excl. Cert/Widevine)** + `0` P0 regressions vs. prior GA |

---

## 6. Ready-to-Execute Kickoff Sequence (Immediate Next Steps)

1. **Immediate Step 1 (Host-only, ~5 min):** Run **Phase 1 Full-Corpus Static Dependency & Exclusion Audit** across all `982` `HK1000` packages + existing local CN APKs to produce the exact missing NDK/symbol BOM and exact counts of `Widevine DRM`, `Play Integrity`, `PairIP`, and `GMS-module` apps.
2. **Immediate Step 2 (~45 min on `OP8T` + `OP6T`):** Run **Phase 2A Arm-A CN Baseline** across the 33+ domestic CN apps already on disk (WeChat, Alipay CN, Taobao, Xiaohongshu, Amap, Didi, Bilibili, iQIYI, WPS, Meitu, NetEase, Hoyoverse, etc.) to establish the zero-GMS A/B control benchmark.
3. **Immediate Step 3 (A/B GMS Setup):** Configure the **microG + True Board ID** profile on one board (`OP6T` or `OP8T`) while keeping the peer board on current GMS for a clean **A/B GMS comparison** before launching the overnight full-corpus L4 sweep.
