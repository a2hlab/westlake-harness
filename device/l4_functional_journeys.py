#!/usr/bin/env python3
"""l4_functional_journeys.py -- Backward-compatible CLI & facade over `device/l4_journeys/`.

The 14,211-line monolith was modularized in r6d into `device/l4_journeys/`:
  - `common.py`        -- FunctionalDevice, launch_clean, bg_fg_check, finalize_app, build_sheet
  - `core_apps.py`     -- Core media/browser/search/superapp journeys
  - `hk_regional.py`   -- Generic onboarding helpers + HK regional/news/lifestyle journeys
  - `extended_apps.py` -- Puzzle, utility, weather, and extended vertical journeys
  - `registry.py`      -- JOURNEYS, JOURNEY_PACKAGES, and PRESETS tables

All public symbols remain re-exported at this module path for backward compatibility.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from l4_journeys import *  # noqa: F401,F403,E402
from l4_journeys import (  # noqa: F401,E402
    JOURNEYS,
    JOURNEY_PACKAGES,
    PRESETS,
    _dismiss_generic_onboarding,
    _run_hk_browse_open_scroll_journey,
    _run_interactive_puzzle_game,
)


def combined_journey_source() -> str:
    """Return concatenated source across all modular `device/l4_journeys/*.py` files."""
    pkg_dir = Path(__file__).resolve().parent / "l4_journeys"
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(pkg_dir.glob("*.py")))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hdc", default="hdc.exe")
    ap.add_argument("--serial", required=True)
    ap.add_argument("--run-id", default="", help=argparse.SUPPRESS)
    ap.add_argument("--label", default="")
    ap.add_argument("--preset", default="", choices=["", *PRESETS.keys()], help="Named journey preset")
    ap.add_argument("--only", default="", help="Comma-separated journey names")
    ap.add_argument("--auto-install", action="store_true", help="Auto-install absent journey APKs from --corpus-dl")
    ap.add_argument("--cleanup-installed", action="store_true", help="Uninstall auto-installed packages on exit")
    ap.add_argument(
        "--corpus-dl",
        type=Path,
        default=hk.CORPUS_DIR / "dl",
        help="Directory holding corpus .apk/.xapk files for --auto-install",
    )
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    dev = FunctionalDevice(args.hdc, args.serial)
    names = list(PRESETS[args.preset]) if args.preset else list(JOURNEYS.keys())
    if args.only:
        want = {n.strip() for n in args.only.split(",") if n.strip()}
        if not want or not want.issubset(names):
            ap.error("unknown or empty journey selection for this preset")
        names = [n for n in names if n in want]

    installer_mod = None
    dl_meta: dict[str, Any] = {}
    if args.auto_install:
        import hk_top100_e2e_runner as hk_inst  # noqa: E402
        installer_mod = hk_inst
        meta_path = args.corpus_dl.parent / "downloads.json"
        if meta_path.exists():
            try:
                dl_meta = json.loads(meta_path.read_text())
            except Exception:
                dl_meta = {}

    PROTECTED_PKGS = {"com.google.android.gms", "com.google.android.gsf", "com.android.vending", "com.google.android.youtube"}
    auto_installed: dict[str, tuple[int, int]] = {}
    results = []
    t0 = time.monotonic()
    try:
        for i, name in enumerate(names, 1):
            print(f"[{i}/{len(names)}] {name} ...", flush=True)
            pkg = JOURNEY_PACKAGES.get(name)
            if pkg:
                present = hk.package_present(dev, pkg)
                if present is not True:
                    inst = {"ok": False, "status": "missing" if present is False else "query_failed"}
                    if present is False and installer_mod is not None:
                        inst = installer_mod.ensure_installed(dev, pkg, dl_meta, args.corpus_dl)
                    if not inst.get("ok"):
                        r = {
                            "journey": name, "package": pkg, "vertical": "Prerequisite",
                            "verdict": "FAIL_BMS_QUERY" if inst["status"] == "query_failed" else "NOT_INSTALLED",
                            "why": f"package {pkg}: {inst['status']} {inst.get('detail', '')}",
                            "steps": {"install": inst}, "hilog_errors": {}, "faults": [], "hero_shot": "",
                        }
                        results.append(r)
                        print(f"  -> {r['verdict']} | {r['why']}", flush=True)
                        continue
                    if inst.get("cleanup_id") and pkg not in PROTECTED_PKGS:
                        auto_installed[pkg] = inst["cleanup_id"]
            r = JOURNEYS[name](dev, args.out)
            results.append(r)
            print(f"  -> {r['verdict']} | {r['why']}", flush=True)
    finally:
        if args.cleanup_installed and auto_installed:
            for pkg, token in auto_installed.items():
                if pkg in PROTECTED_PKGS or hk.fresh_install_id(dev, pkg) != token:
                    print(f"  [cleanup] keeping {pkg}, installation changed or unverified", flush=True)
                    continue
                print(f"  [cleanup] uninstalling {pkg}", flush=True)
                dev.shell(f"aa force-stop {pkg} >/dev/null 2>&1; bm uninstall -n {pkg} >/dev/null 2>&1", timeout=30)

    counts: dict[str, int] = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    label = args.label or args.serial
    summary = {
        "run_id": args.run_id,
        "label": label,
        "elapsed_s": round(time.monotonic() - t0, 1),
        "counts": counts,
        "journeys": results,
        "planned": names,
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    sheet = args.out / f"l4_functional_sheet_{label}.jpg"
    build_sheet(results, f"Westlake v2 L4 Functional Journeys ({label}) - {counts}", sheet)
    print(f"\nDONE ({summary['elapsed_s']}s): {json.dumps(counts)}", flush=True)
    print(f"Contact sheet: {sheet}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
