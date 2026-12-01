#!/usr/bin/env python3
"""journey_report.py <tag> [<tag>...] [--matrix app-matrix.json] [--md out.md]  -- the journeys of a round, rolled up.

Reads $WL_SC/inputs/logs/<tag>/<package>/journey.json (journey.py; tier-run's "not installed" records too) and prints:
  - the count per grade (works, degraded, fails, not installed), and per tier and Google use when the matrix is given
    (harness/westlake_gap app matrix: package, tier, google, login, ...);
  - the reasons behind each grade, most common first;
  - the error-dialog words and the login gates seen;
  - one row per app.
With several tags, an app's latest journey counts (the last tag that has it). --md writes the same as Markdown.
"""
import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

ORDER = ["works", "login-gated", "degraded", "fails", "not installed"]


def load(tags: list[str]) -> dict:
    root = Path(os.environ.get("WL_SC", ".")) / "inputs" / "logs"
    apps = {}
    for tag in tags:
        for path in sorted((root / tag).glob("*/journey.json")):
            try:
                r = json.loads(path.read_text())
            except ValueError:
                continue
            if r.get("package"):
                r["tag"] = tag
                apps[r["package"]] = r
    return apps


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("tags", nargs="+")
    p.add_argument("--matrix", type=Path)
    p.add_argument("--md", type=Path)
    a = p.parse_args()
    apps = load(a.tags)
    matrix = {}
    if a.matrix:
        data = json.loads(a.matrix.read_text())
        rows = data if isinstance(data, list) else data.get("apps", [])
        matrix = {row["package"]: row for row in rows}
    lines = [f"# Journeys: {', '.join(a.tags)}", "", f"{len(apps)} apps.", ""]
    grades = Counter(r.get("grade", "?") for r in apps.values())
    lines += ["| Grade | Apps |", "|---|---|"]
    lines += [f"| {g} | {grades[g]} |" for g in ORDER + sorted(set(grades) - set(ORDER)) if grades[g]]
    if matrix:
        by_tier = defaultdict(Counter)
        for pkg, r in apps.items():
            by_tier[matrix.get(pkg, {}).get("tier", "?")][r.get("grade", "?")] += 1
        lines += ["", "| Tier | " + " | ".join(ORDER) + " |", "|---|" + "---|" * len(ORDER)]
        for tier in sorted(by_tier, key=str):
            lines.append(f"| {tier} | " + " | ".join(str(by_tier[tier][g]) for g in ORDER) + " |")
    lines += ["", "## Reasons", ""]
    for g in ORDER:
        why = Counter(r.get("why") or "-" for r in apps.values() if r.get("grade") == g)
        if why:
            lines.append(f"- **{g}**: " + "; ".join(f"{w} ({n})" for w, n in why.most_common()))
    errors = Counter(e for r in apps.values() for e in r.get("errors") or [])
    gates = Counter(g for r in apps.values() for g in r.get("login_gate") or [])
    if errors:
        lines += ["", "## Error dialogs seen", ""] + [f"- {e} ({n})" for e, n in errors.most_common(20)]
    if gates:
        lines += ["", "## Login gates seen", ""] + [f"- {g} ({n})" for g, n in gates.most_common(20)]
    lines += ["", "## Apps", "", "| App | Tier | Google | Grade | Why | Screens | Crashes |", "|---|---|---|---|---|---|---|"]
    for pkg in sorted(apps, key=lambda k: (ORDER.index(apps[k].get("grade")) if apps[k].get("grade") in ORDER
                                         else 9, k)):
        r, m = apps[pkg], matrix.get(pkg, {})
        screens = ((r.get("steps") or {}).get("explore") or {}).get("screens", "")
        lines.append(f"| {pkg} | {m.get('tier', '')} | {m.get('google', '')} | {r.get('grade')} | {r.get('why') or ''}"
                     f" | {screens} | {len(r.get('crashes') or [])} |")
    text = "\n".join(lines) + "\n"
    if a.md:
        a.md.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
