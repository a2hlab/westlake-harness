#!/usr/bin/env python3
"""ADR-0010 H9 deploy-gate bisection helper across commit or build-artifact sequences.

Given an ordered list of candidates (either commits between `--good` and `--bad` in a git
repository, or an explicit `--candidates` JSON/text list of build IDs/paths) and a shell
predicate (`--check-cmd`, with `{candidate}` substituted), performs binary search to locate
the first regressing candidate and emits a structured JSON bisection report.

Examples:
    # Bisect a westlake regression using a deterministic L2 probe or L3 fast-gate check
    device/bisect_gate.py --repo /path/to/westlake --good abc123 --bad def456 \\
        --check-cmd 'deploy_and_test.sh {candidate}' --out bisect-report.json

    # Bisect an explicit list of pre-built deployment directories
    device/bisect_gate.py --candidates builds.txt \\
        --check-cmd 'probes/run_suite.py --mode bms --only gl-contracts ...' \\
        --out bisect-report.json
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable


def bisect_sequence(
    candidates: list[str],
    predicate: Callable[[str], tuple[bool, str]],
    *,
    verify_endpoints: bool = False,
) -> dict[str, Any]:
    """Binary-search an ordered sequence [good ... bad] to find the first failing candidate.

    `predicate(candidate)` returns `(passed: bool, detail: str)`.
    Convention: `candidates[0]` is known-good, `candidates[-1]` is known-bad.
    """
    if len(candidates) < 2:
        return {
            "status": "insufficient_candidates",
            "first_bad": None,
            "last_good": candidates[0] if candidates else None,
            "steps": [],
        }

    steps: list[dict[str, Any]] = []

    def eval_idx(idx: int) -> bool:
        cand = candidates[idx]
        ok, detail = predicate(cand)
        steps.append({"index": idx, "candidate": cand, "passed": ok, "detail": detail[:240]})
        return ok

    lo = 0
    hi = len(candidates) - 1
    if verify_endpoints:
        if not eval_idx(lo):
            return {
                "status": "good_endpoint_failed",
                "first_bad": candidates[lo],
                "last_good": None,
                "steps": steps,
            }
        if eval_idx(hi):
            return {
                "status": "bad_endpoint_passed",
                "first_bad": None,
                "last_good": candidates[hi],
                "steps": steps,
            }

    while hi - lo > 1:
        mid = (lo + hi) // 2
        if eval_idx(mid):
            lo = mid
        else:
            hi = mid

    return {
        "status": "located",
        "last_good": candidates[lo],
        "first_bad": candidates[hi],
        "total_candidates": len(candidates),
        "probes_run": len(steps),
        "steps": steps,
    }


def git_rev_list(repo: Path, good: str, bad: str) -> list[str]:
    """Return chronological [good, ..., bad] commit list for linear history."""
    out = subprocess.check_output(
        ["git", "-C", str(repo), "rev-list", "--reverse", "--ancestry-path", f"{good}..{bad}"],
        text=True,
    )
    revs = [line.strip() for line in out.splitlines() if line.strip()]
    good_full = subprocess.check_output(["git", "-C", str(repo), "rev-parse", good], text=True).strip()
    return [good_full] + revs


def load_candidates_file(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8").strip()
    if raw.startswith("["):
        return [str(x) for x in json.loads(raw)]
    return [line.strip() for line in raw.splitlines() if line.strip() and not line.strip().startswith("#")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ADR-0010 H9 regression bisection runner.")
    ap.add_argument("--repo", type=Path, help="Git repository to bisect.")
    ap.add_argument("--good", help="Known-good git rev (used with --repo).")
    ap.add_argument("--bad", help="Known-bad git rev (used with --repo).")
    ap.add_argument("--candidates", type=Path, help="JSON list or newline file of ordered candidates [good..bad].")
    ap.add_argument("--check-cmd", required=True, help="Shell check command; `{candidate}` is replaced per step. Exit 0 = pass.")
    ap.add_argument("--verify-endpoints", action="store_true", help="Verify first candidate passes and last fails before bisecting.")
    ap.add_argument("--timeout", type=int, default=600, help="Per-step check timeout in seconds.")
    ap.add_argument("--out", type=Path, required=True, help="Write JSON bisection report here.")
    args = ap.parse_args(argv)

    if args.candidates:
        candidates = load_candidates_file(args.candidates)
    elif args.repo and args.good and args.bad:
        candidates = git_rev_list(args.repo, args.good, args.bad)
    else:
        ap.error("Specify either --candidates or (--repo, --good, --bad)")

    def run_check(candidate: str) -> tuple[bool, str]:
        cmd = args.check_cmd.replace("{candidate}", candidate)
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=args.timeout)
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()
        detail = tail[-1] if tail else f"exit={proc.returncode}"
        print(f"[bisect] {candidate[:16]} -> {'PASS' if proc.returncode == 0 else 'FAIL'} ({detail[:100]})", flush=True)
        return proc.returncode == 0, detail

    report = bisect_sequence(candidates, run_check, verify_endpoints=args.verify_endpoints)
    report["generated_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    report["check_cmd"] = args.check_cmd
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"bisect status={report['status']} first_bad={report.get('first_bad')} -> {args.out}")
    return 0 if report["status"] == "located" else 1


if __name__ == "__main__":
    raise SystemExit(main())
