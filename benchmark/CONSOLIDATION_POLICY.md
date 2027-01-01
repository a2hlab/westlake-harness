# Benchmark Consolidation & Script-Hygiene Policy (r6d)

## Why This Exists

Historical experiments from `2026-09` and `2026-10` accumulated **2,578 one-off Python scripts** (`239,619` LOC, including **74** duplicated `prepare.py` and **54** duplicated `collect.py` scripts) inside `benchmark/`. None of those dead per-run scripts were imported by tests, probes, or device runners, yet they made the repository hard to navigate and obscured the reusable harness core.

## What Was Consolidated (r6d)

- **Pruned 2,478 unreferenced historical `.py` scripts (`-96.1%`, `-226,664` LOC):**
  - `prepare.py`: `74 -> 0`
  - `collect.py`: `54 -> 2` (only the 2 inside live-referenced legacy scanners remain)
  - Total `benchmark/**/*.py`: `2,578 -> 100` (exact transitive closure of scripts referenced by `scripts/lab/`)
- **Preserved 100% of historical configurations, manifests, ledgers, reports, and visual/JSON evidence** (all `50,033` non-`.py` artifacts under `benchmark/` remain intact; historical scripts also remain recoverable via Git history).
- **Unified common helper module:** [scripts/lab/experiment_common.py](../scripts/lab/experiment_common.py) centralizes atomic JSON writes, portable path normalization, SHA-256 artifact pinning, and cryptographic forecast/record freezing.
- **Modularized L4 journeys:** The 14,211-line monolith `device/l4_functional_journeys.py` was split into `device/l4_journeys/` (`common.py`, `core_apps.py`, `hk_regional.py`, `extended_apps.py`, `registry.py`) behind a thin backward-compatible facade.

## Policy Going Forward (Enforced by `tests/test_benchmark_hygiene.py`)

1. **No new per-experiment `.py` scripts under `benchmark/`** (especially no `prepare.py`, `collect.py`, `check.py`, `verify.py`, or `gate_master.py` copies).
2. **`benchmark/<experiment>/` stores ONLY configuration, manifests, frozen forecasts, observed receipts, reports, and screenshots/evidence.**
3. **All reusable logic lives in:**
   - `harness/westlake_gap/` (static APK/DEX capability analysis, Predict-First forecaster, calibration scorer, gap maps)
   - `device/` (real-device runners, blind-holdout verifier, modular `l4_journeys/`, visual/audio/lifecycle oracles)
   - `probes/` (L1/L2 hardware & subsystem contract probes)
   - `scripts/lab/experiment_common.py` (shared lab/artifact helpers)
