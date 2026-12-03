# ADR-0010 Verification Pyramid Runbook (`westlake-harness`)

Single-harness operational guide covering **Layers 1–4** of ADR-0010 (plus ADR-0011 Stage 1 ABI gates,
ADR-0012 Stage 0 negative security checks, and Bridge × WMS Route-C 14-class contracts).

## Layer 1 — Build-Time Static & OH Host Wire Contracts (0 s device / <15 s board smoke)

```bash
# L1.1a: Corpus static scan (p_align 16KB, DF_STATIC_TLS, 32-bit-only, symbol versions, min/targetSdk, policy walls)
PYTHONPATH=harness python3 -m westlake_gap.cli cluster-gate \
  --apk-dir <hk1000-dl-dir> --apps-csv <apps.csv> --out <out>/l1-corpus

# L1.1b: Build-time NDK .map.txt export gate + Bionic-vs-OH-musl dual-header parity matrix
PYTHONPATH=harness python3 -m westlake_gap.cli abi-gate \
  --ndk-api-dir "$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/33" \
  --map-txt libc.so=<bionic>/libc/libc.map.txt \
  --map-txt libm.so=<bionic>/libm/libm.map.txt \
  --map-txt libdl.so=<bionic>/libdl/libdl.map.txt \
  --map-txt libstdc++.so=<bionic>/libc/libstdc++.map.txt \
  --bionic-clang "$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android30-clang" \
  --musl-root <oh-musl-root> \
  --out <out>/l1-abi

# L1.2: OH host wire-contract liveness + 7 behavioral contracts (V10-2) & firmware ABI capture/diff (Mali OH 6.1 & Mesa OH 7.0)
probes/oh_wire_contract.py probe-behavior --hdc <hdc> --serial <device> --device-label OP8T \
  --l2-results <out>/probe-results.json --out <out>/wire-op8t.json
probes/oh_wire_contract.py capture --hdc <hdc> --serial <device> --from-manifest oh61-firmware-abi.json --out <out>/oh70-firmware-abi.json
probes/oh_wire_contract.py diff --base oh61-firmware-abi.json --target <out>/oh70-firmware-abi.json --out <out>/abi-diff.json
```

## Layer 2 — Upstream Conformance & ADR-0012 Security Suite

```bash
# Build native/Java conformance probes (set BIONIC_TESTS_DIR to link curated upstream bionic-android15 tests)
BIONIC_TESTS_DIR=<bionic-android15/tests> probes/bionic-conformance/build.sh
probes/libcore-conformance/build.sh
probes/security-isolation/build.sh
probes/wms-contracts/build.sh
probes/compat-contracts/build.sh

# Run full white-box suite via native OH BMS (nanhaiplus OH 7.0), Westlake launcher (OH 6.1), or Native Android 17 oracle (--mode android)
probes/run_suite.py --mode android --adb <adb> --serial <android17-serial> --gpu-stack adreno-native \
  --work <out>/work-a17 --results <out>/probe-results-a17.json
probes/run_suite.py --mode bms --hdc <hdc> --serial <device> --gpu-stack mesa-adreno \
  --work <out>/work-oh70 --results <out>/probe-results-oh70.json

# Host-side ADR-0012 privilege, ownership, socket-mode, and static reflection-strip audit
probes/security_audit.py --hdc <hdc> --serial <device> --device-label OP8T --westlake-source <westlake> --out <out>/security-audit.json

# Khronos dEQP runner (paired Android 17 oracle + OH 7.0) & .qpa parser
probes/run_deqp.py run-android --adb <adb> --serial <android17-serial> --apk <dEQP.apk> \
  --device-label N30 --gpu-stack adreno-native --case "dEQP-GLES3.functional.fbo.completeness.renderable.renderbuffer.color0.*" --out-dir <out>/deqp-a17
probes/run_deqp.py run-oh --hdc <hdc> --serial <device> --apk <dEQP.apk> \
  --device-label OP8T --gpu-stack mesa-adreno --case "dEQP-GLES3.functional.fbo.completeness.renderable.renderbuffer.color0.*" \
  --baseline <out>/deqp-a17/deqp-report.json --out-dir <out>/deqp-oh70
```

## Layer 3 & Layer 4 — Parallel Fleet Fast-Gate, Tier 1–5 Journeys & H9 Bisection

```bash
# L3: 16-app 17/17-cluster fast-gate in parallel across OH fleet (with H3 Back/Home/Kill-Restore, H4 forensics, H5 attribution)
device/l3_fast_gate.py \
  --gate corpus/l3-fast-gate-hk1000.json \
  --apk-dir <hk1000-dl-dir> \
  --hdc <hdc> \
  --devices "<serial1>:OP8T:mesa-adreno,<serial2>:OP6T:mesa-adreno" \
  --lifecycle-kill-restore --cleanup \
  --out <out>/l3

# L4: Matrix-ordered HK1000 tier sweep (e.g. --tiers 1,2)
device/l3_fast_gate.py \
  --gate <corpus-matrix.json> --tiers 1,2 \
  --apk-dir <hk1000-dl-dir> \
  --hdc <hdc> --devices "<serials>" \
  --lifecycle-kill-restore --cleanup \
  --out <out>/l4-t12

# H9: Regression bisection across git commits or build lists
device/bisect_gate.py --repo <westlake> --good <good-sha> --bad <bad-sha> \
  --check-cmd '<deploy-and-probe-cmd {candidate}>' --out <out>/bisect.json
```

## Unified Release Scorecard & Regression Gate (ADR-0010 Section 3)

```bash
PYTHONPATH=harness python3 -m westlake_gap.cli release-scorecard \
  --release-label <rc-label> --commit <commit-sha> \
  --l1-corpus corpus/hk1000-l1-summary.json \
  --l1-wire <out>/wire-op8t.json --l1-wire <out>/wire-d600.json \
  --l2-probe <out>/probe-results.json \
  --l2-security <out>/security-audit-op8t.json --l2-security <out>/security-audit-d600.json \
  --l3-scorecard <out>/l3/l3-scorecard.json \
  --l4-scorecard <out>/l4/l3-scorecard.json \
  --baseline <prev-release-scorecard.json> --fail-on-regression \
  --out <out>/release-scorecard
```
