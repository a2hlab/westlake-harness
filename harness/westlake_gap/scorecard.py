"""Unified ADR-0010 L1-L4 release scorecard generator and regression gate.

Implements ADR-0010 Section 3 ("Compatibility claims policy"):
  1. Product compatibility claim (primary metric): measured L3/L4 app-journey
     grades broken down by GPU stack, tier, and technical cluster, annotated
     with exact runtime commit, OH firmware build(s), and run date.
  2. Engineering health metrics (beside, not instead of, journeys):
     L1 corpus/wire-contract gates and L2 conformance/security probe rates.
  3. Regression comparison against a prior release-scorecard.json baseline
     enforcing zero unexplained `works -> fails` regressions.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

GRADES = ("works", "login-gated", "degraded", "fails", "install-failed")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _summarize_l1(
    corpus_doc: dict[str, Any] | None,
    wire_docs: list[dict[str, Any]],
) -> dict[str, Any]:
    corpus_summary: dict[str, Any] = {}
    if corpus_doc:
        total = int(
            corpus_doc.get("total_apps")
            or corpus_doc.get("total_apks")
            or corpus_doc.get("apk_count")
            or 0
        )
        exclusions: dict[str, Any] = dict(
            corpus_doc.get("exclusion_shares") or corpus_doc.get("exclusions") or {}
        )
        abi_bd = corpus_doc.get("abi_breakdown") or {}
        if isinstance(abi_bd.get("is_32bit_only"), dict):
            exclusions["32bit_only"] = f"{abi_bd['is_32bit_only'].get('count', 0)} ({abi_bd['is_32bit_only'].get('pct', 0)}%)"
        pw = corpus_doc.get("policy_walls") or {}
        for k in ("anti_cheat_or_packer", "play_integrity", "widevine_drm"):
            if isinstance(pw.get(k), dict):
                exclusions[k] = f"{pw[k].get('count', 0)} ({pw[k].get('pct', 0)}%)"
        pg16 = corpus_doc.get("page_size_16k") or {}
        if pg16:
            exclusions["page_size_16k_ready"] = f"{pg16.get('ready', 0)}/{pg16.get('arm64_apps_evaluated', 0)} ({pg16.get('ready_pct_of_arm64_native', 0)}%)"
        stls = corpus_doc.get("static_tls") or {}
        if stls:
            exclusions["df_static_tls"] = f"{stls.get('apps_with_df_static_tls', 0)} (max_pt_tls={stls.get('max_pt_tls_memsz', 0)}B)"
        abi = corpus_doc.get("abi_summary") or corpus_doc.get("elf_summary") or abi_bd
        sdk = corpus_doc.get("sdk_summary") or corpus_doc.get("sdk_distributions") or {}
        corpus_summary = {
            "total_apks": total,
            "exclusions": exclusions,
            "abi_summary": abi,
            "sdk_summary": sdk,
            "cluster_counts": corpus_doc.get("cluster_counts") or {},
        }

    wire_runs: list[dict[str, Any]] = []
    wire_failed = 0
    for doc in wire_docs:
        checks = doc.get("checks") or doc.get("results") or []
        fw_info = doc.get("firmware_info") or {}
        passed = sum(1 for c in checks if c.get("passed") or c.get("status") == "pass")
        failed = sum(1 for c in checks if not (c.get("passed") or c.get("status") == "pass"))
        if failed:
            wire_failed += failed
        wire_runs.append({
            "serial": doc.get("serial") or doc.get("device") or fw_info.get("model") or "unknown",
            "firmware": doc.get("firmware") or doc.get("oh_version") or fw_info.get("fullname") or "unknown",
            "gpu_stack": doc.get("gpu_stack") or fw_info.get("gpu_stack") or "unknown",
            "passed": passed,
            "failed": failed,
            "total": len(checks),
            "failing_checks": [
                c.get("name") or c.get("id") or "unknown"
                for c in checks
                if not (c.get("passed") or c.get("status") == "pass")
            ],
        })
    return {
        "corpus": corpus_summary,
        "wire_contracts": wire_runs,
        "wire_all_passed": wire_failed == 0 and len(wire_runs) > 0,
    }


def _extract_l2_probe_entries(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Accept both `probes/run_suite.py` results documents and per-probe contract snapshots."""
    entries: list[dict[str, Any]] = []
    if "results" in doc and isinstance(doc["results"], list):
        # Deduplicate parent summary rows when granular `probe/contract` child rows exist.
        parents_with_children = {
            r.get("probe", "").split("/", 1)[0]
            for r in doc["results"]
            if "/" in str(r.get("probe") or "")
        }
        for r in doc["results"]:
            pname = str(r.get("probe") or "unknown")
            if "/" not in pname and pname in parents_with_children:
                continue
            entries.append({
                "suite": pname,
                "device": r.get("device") or doc.get("device") or "unknown",
                "gpu_stack": r.get("gpu_stack") or doc.get("gpu_stack") or "unknown",
                "firmware": r.get("firmware") or doc.get("firmware") or "unknown",
                "outcome": r.get("outcome") or ("pass" if r.get("passed") else "fail"),
                "passed": bool(r.get("passed")),
                "detail": str(r.get("verdict") or r.get("detail") or "")[:240],
            })
        return entries

    # Single-probe snapshot format: {probe, device, gpu_stack, firmware, contracts: [{name, outcome, detail}]}
    probe_name = doc.get("probe") or doc.get("suite") or "probe"
    device = doc.get("device") or doc.get("serial") or "unknown"
    gpu = doc.get("gpu_stack") or "unknown"
    fw = doc.get("firmware") or "unknown"
    for c in doc.get("contracts") or []:
        outcome = str(c.get("outcome") or "").lower()
        passed = outcome in ("pass", "absent")
        entries.append({
            "suite": f"{probe_name}/{c.get('name', 'check')}",
            "device": device,
            "gpu_stack": gpu,
            "firmware": fw,
            "outcome": outcome or ("pass" if passed else "fail"),
            "passed": passed,
            "detail": str(c.get("detail") or "")[:240],
        })
    return entries


def _summarize_l2(
    probe_docs: list[dict[str, Any]],
    deqp_docs: list[dict[str, Any]],
    security_docs: list[dict[str, Any]],
) -> dict[str, Any]:
    contracts: list[dict[str, Any]] = []
    for doc in probe_docs:
        contracts.extend(_extract_l2_probe_entries(doc))

    by_probe: dict[str, dict[str, Any]] = {}
    for item in contracts:
        root_probe = item["suite"].split("/", 1)[0]
        key = f"{root_probe}@{item['gpu_stack']}({item['device']})"
        bucket = by_probe.setdefault(key, {
            "probe": root_probe,
            "device": item["device"],
            "gpu_stack": item["gpu_stack"],
            "firmware": item["firmware"],
            "passed": 0,
            "absent": 0,
            "failed": 0,
            "failures": [],
        })
        if item["outcome"] == "absent":
            bucket["absent"] += 1
        elif item["passed"]:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
            bucket["failures"].append({"contract": item["suite"], "detail": item["detail"]})

    deqp_runs: list[dict[str, Any]] = []
    for doc in deqp_docs:
        counts = doc.get("counts") or doc.get("summary") or {}
        deqp_runs.append({
            "suite": doc.get("suite") or doc.get("case_list") or "deqp",
            "device": doc.get("serial") or doc.get("device") or "unknown",
            "gpu_stack": doc.get("gpu_stack") or "unknown",
            "passed": int(counts.get("Pass", counts.get("pass", 0))),
            "failed": int(counts.get("Fail", counts.get("fail", 0))),
            "not_supported": int(counts.get("NotSupported", counts.get("not_supported", 0))),
            "crashed": int(counts.get("Crash", counts.get("crash", 0))),
            "total": int(doc.get("total_cases") or sum(int(v) for v in counts.values() if isinstance(v, (int, float)))),
        })

    sec_runs: list[dict[str, Any]] = []
    p0_failures: list[dict[str, Any]] = []
    for doc in security_docs:
        checks = doc.get("checks") or []
        passed = sum(1 for c in checks if c.get("passed"))
        failed = sum(1 for c in checks if not c.get("passed"))
        p0_fail = [c for c in checks if not c.get("passed") and c.get("severity") == "p0"]
        for c in p0_fail:
            p0_failures.append({
                "device": doc.get("serial") or "unknown",
                "id": c.get("id"),
                "detail": c.get("detail"),
            })
        sec_runs.append({
            "serial": doc.get("serial") or "unknown",
            "firmware": doc.get("firmware") or "unknown",
            "selinux": doc.get("selinux") or "unknown",
            "passed": passed,
            "failed": failed,
            "p0_failed": len(p0_fail),
            "failing_checks": [
                {"id": c.get("id"), "severity": c.get("severity"), "detail": c.get("detail")}
                for c in checks if not c.get("passed")
            ],
        })

    return {
        "probe_groups": list(by_probe.values()),
        "contracts": contracts,
        "deqp": deqp_runs,
        "security_audits": sec_runs,
        "totals": {
            "contracts_passed": sum(1 for c in contracts if c["passed"] and c["outcome"] != "absent"),
            "contracts_absent": sum(1 for c in contracts if c["outcome"] == "absent"),
            "contracts_failed": sum(1 for c in contracts if not c["passed"]),
            "security_p0_failed": len(p0_failures),
        },
        "p0_security_failures": p0_failures,
    }


def _summarize_journeys(scorecards: list[dict[str, Any]], scope_label: str) -> dict[str, Any]:
    apps: list[dict[str, Any]] = []
    for doc in scorecards:
        for item in doc.get("apps") or doc.get("results") or []:
            apps.append(item)

    grade_counts = Counter(a.get("grade", "fails") for a in apps)
    by_gpu: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    by_tier: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    by_cluster: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    firmwares: set[str] = set()
    gpu_stacks: set[str] = set()

    app_index: dict[str, dict[str, Any]] = {}
    for a in apps:
        pkg = a.get("package") or a.get("pkg") or "unknown"
        gpu = a.get("gpu_stack") or a.get("gpu") or "unknown"
        raw_tier = a.get("tier")
        tier = (f"tier_{raw_tier}" if isinstance(raw_tier, int) else str(raw_tier)) if raw_tier is not None else "unassigned"
        grade = a.get("grade") or "fails"
        fw = a.get("firmware") or a.get("oh_version") or ""
        if fw:
            firmwares.add(fw)
        gpu_stacks.add(gpu)

        if grade in by_gpu[gpu]:
            by_gpu[gpu][grade] += 1
        if grade in by_tier[tier]:
            by_tier[tier][grade] += 1
        clusters = a.get("clusters") or ([a["primary_cluster"]] if a.get("primary_cluster") else [])
        for cl in clusters:
            if grade in by_cluster[cl]:
                by_cluster[cl][grade] += 1

        app_index[f"{pkg}@{gpu}"] = {
            "package": pkg,
            "gpu_stack": gpu,
            "device": a.get("device_label") or a.get("device") or "unknown",
            "tier": tier,
            "primary_cluster": a.get("primary_cluster") or (clusters[0] if clusters else ""),
            "grade": grade,
            "why": a.get("why") or "",
            "hidden_cpu_pct": a.get("hidden_cpu_pct"),
            "crashes": a.get("crash_count", a.get("crashes", 0)),
        }

    total = len(apps)
    works = grade_counts.get("works", 0)
    return {
        "scope": scope_label,
        "total_journeys": total,
        "works_rate_pct": round((100.0 * works / total), 1) if total else 0.0,
        "grades": {g: grade_counts.get(g, 0) for g in GRADES},
        "gpu_stacks": sorted(gpu_stacks),
        "firmwares": sorted(firmwares),
        "clusters_covered": len(by_cluster),
        "by_gpu_stack": dict(sorted(by_gpu.items())),
        "by_tier": dict(sorted(by_tier.items())),
        "by_cluster": dict(sorted(by_cluster.items())),
        "app_index": app_index,
    }


def compute_regressions(
    current: dict[str, Any],
    baseline: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare current release scorecard against a baseline scorecard."""
    if not baseline:
        return {
            "baseline_present": False,
            "journey_regressions": [],
            "journey_improvements": [],
            "contract_regressions": [],
            "works_to_fails_count": 0,
            "gate_passed": True,
        }

    journey_regressions: list[dict[str, Any]] = []
    journey_improvements: list[dict[str, Any]] = []
    rank = {"works": 4, "login-gated": 3, "degraded": 2, "fails": 1, "install-failed": 0}

    for section in ("l3_fast_gate", "l4_journeys"):
        cur_idx = (current.get("product_compatibility", {}).get(section) or {}).get("app_index") or {}
        base_idx = (baseline.get("product_compatibility", {}).get(section) or {}).get("app_index") or {}
        for key, cur_app in sorted(cur_idx.items()):
            if key not in base_idx:
                continue
            prev_grade = base_idx[key].get("grade", "fails")
            new_grade = cur_app.get("grade", "fails")
            if prev_grade == new_grade:
                continue
            delta = {
                "layer": section,
                "key": key,
                "package": cur_app.get("package"),
                "gpu_stack": cur_app.get("gpu_stack"),
                "from": prev_grade,
                "to": new_grade,
                "why": cur_app.get("why", ""),
            }
            if rank.get(new_grade, 0) < rank.get(prev_grade, 0):
                journey_regressions.append(delta)
            else:
                journey_improvements.append(delta)

    cur_contracts = {
        f"{c['suite']}@{c['gpu_stack']}": c
        for c in (current.get("engineering_health", {}).get("l2_conformance", {}).get("contracts") or [])
    }
    base_contracts = {
        f"{c['suite']}@{c['gpu_stack']}": c
        for c in (baseline.get("engineering_health", {}).get("l2_conformance", {}).get("contracts") or [])
    }
    contract_regressions: list[dict[str, Any]] = []
    for key, cur_c in sorted(cur_contracts.items()):
        if key in base_contracts and base_contracts[key].get("passed") and not cur_c.get("passed"):
            contract_regressions.append({
                "key": key,
                "from": base_contracts[key].get("outcome"),
                "to": cur_c.get("outcome"),
                "detail": cur_c.get("detail", ""),
            })

    works_to_fails = sum(
        1 for r in journey_regressions
        if r["from"] == "works" and r["to"] in ("fails", "install-failed")
    )
    gate_passed = (works_to_fails == 0 and len(contract_regressions) == 0)
    return {
        "baseline_present": True,
        "baseline_release": baseline.get("metadata", {}).get("release_label", ""),
        "baseline_commit": baseline.get("metadata", {}).get("runtime_commit", ""),
        "journey_regressions": journey_regressions,
        "journey_improvements": journey_improvements,
        "contract_regressions": contract_regressions,
        "works_to_fails_count": works_to_fails,
        "gate_passed": gate_passed,
    }


def build_release_scorecard(
    *,
    release_label: str,
    runtime_commit: str,
    l1_corpus: dict[str, Any] | None = None,
    l1_wire: list[dict[str, Any]] | None = None,
    l2_probes: list[dict[str, Any]] | None = None,
    l2_deqp: list[dict[str, Any]] | None = None,
    l2_security: list[dict[str, Any]] | None = None,
    l3_scorecards: list[dict[str, Any]] | None = None,
    l4_scorecards: list[dict[str, Any]] | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    l1 = _summarize_l1(l1_corpus, l1_wire or [])
    l2 = _summarize_l2(l2_probes or [], l2_deqp or [], l2_security or [])
    l3 = _summarize_journeys(l3_scorecards or [], "L3 cluster-derived fast-gate")
    l4 = _summarize_journeys(l4_scorecards or [], "L4 HK1000 matrix-ordered journeys")

    claim_scope = (
        "L4 matrix-ordered HK1000 journeys"
        if l4["total_journeys"] > 0
        else "L3 cluster-derived fast-gate (engineering deploy gate; not a full HK1000 claim)"
    )

    doc: dict[str, Any] = {
        "schema": "westlake.release_scorecard.v1",
        "metadata": {
            "release_label": release_label,
            "runtime_commit": runtime_commit,
            "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "claim_scope": claim_scope,
            "gpu_stacks": sorted(set(l3["gpu_stacks"]) | set(l4["gpu_stacks"])),
            "firmwares": sorted(
                set(l3["firmwares"])
                | set(l4["firmwares"])
                | {w["firmware"] for w in l1["wire_contracts"] if w.get("firmware")}
                | {s["firmware"] for s in l2["security_audits"] if s.get("firmware")}
            ),
        },
        "product_compatibility": {
            "l4_journeys": l4,
            "l3_fast_gate": l3,
        },
        "engineering_health": {
            "l1_static_and_wire": l1,
            "l2_conformance": l2,
        },
    }
    doc["regression_gate"] = compute_regressions(doc, baseline)
    return doc


def render_markdown(scorecard: dict[str, Any]) -> str:
    meta = scorecard["metadata"]
    prod = scorecard["product_compatibility"]
    eng = scorecard["engineering_health"]
    reg = scorecard["regression_gate"]

    lines: list[str] = [
        f"# Westlake Release Scorecard — {meta['release_label']}",
        "",
        f"- **Runtime commit:** `{meta['runtime_commit']}`",
        f"- **Generated:** `{meta['generated_at']}`",
        f"- **Claim scope:** {meta['claim_scope']}",
        f"- **GPU stacks:** {', '.join(f'`{g}`' for g in meta['gpu_stacks']) or 'none'}",
        f"- **OH firmware(s):** {', '.join(f'`{f}`' for f in meta['firmwares']) or 'unknown'}",
        "",
        "---",
        "",
        "## 1. Product Compatibility (Primary Metric — L3/L4 App Journeys)",
        "",
    ]

    for heading, key in (("Layer 4 — HK1000 Tier Journeys", "l4_journeys"),
                         ("Layer 3 — Cluster-Derived Fast-Gate", "l3_fast_gate")):
        sec = prod[key]
        if sec["total_journeys"] == 0:
            lines.append(f"### {heading}")
            lines.append("")
            lines.append("_No journeys included in this scorecard._")
            lines.append("")
            continue

        g = sec["grades"]
        lines.extend([
            f"### {heading}",
            "",
            f"- **Journeys:** {sec['total_journeys']} · **Clusters covered:** {sec['clusters_covered']} · "
            f"**`works` rate:** {sec['works_rate_pct']}%",
            f"- **Grades:** `works`={g['works']}, `login-gated`={g['login-gated']}, "
            f"`degraded`={g['degraded']}, `fails`={g['fails']}, `install-failed`={g['install-failed']}",
            "",
            "| GPU Stack | works | login-gated | degraded | fails | install-failed |",
            "|---|---:|---:|---:|---:|---:|",
        ])
        for gpu, counts in sec["by_gpu_stack"].items():
            lines.append(
                f"| `{gpu}` | {counts['works']} | {counts['login-gated']} | "
                f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} |"
            )
        lines.append("")
        if sec["by_tier"]:
            lines.extend([
                "| Tier | works | login-gated | degraded | fails | install-failed |",
                "|---|---:|---:|---:|---:|---:|",
            ])
            for tier, counts in sec["by_tier"].items():
                lines.append(
                    f"| `{tier}` | {counts['works']} | {counts['login-gated']} | "
                    f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} |"
                )
            lines.append("")
        if sec["by_cluster"]:
            lines.extend([
                "| Cluster | works | login-gated | degraded | fails | install-failed |",
                "|---|---:|---:|---:|---:|---:|",
            ])
            for cl, counts in sec["by_cluster"].items():
                lines.append(
                    f"| `{cl}` | {counts['works']} | {counts['login-gated']} | "
                    f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} |"
                )
            lines.append("")

    # Section 2: Engineering Health (L1 + L2)
    l1 = eng["l1_static_and_wire"]
    l2 = eng["l2_conformance"]
    lines.extend([
        "---",
        "",
        "## 2. Engineering Health (Beside Journeys — L1 & L2 Contract Gates)",
        "",
        "### Layer 1 — Static Corpus & OH Host Wire Contracts",
        "",
    ])
    if l1["corpus"]:
        lines.append(f"- **Scanned corpus APKs:** {l1['corpus'].get('total_apks', 0)}")
        excl = l1["corpus"].get("exclusions") or {}
        if excl:
            parts = [f"`{k}`={v}" for k, v in sorted(excl.items())]
            lines.append("- **Measured exclusion/capability shares:** " + ", ".join(parts))
    if l1["wire_contracts"]:
        lines.extend([
            "",
            "| Device | Firmware | GPU | Passed | Failed | Failing Checks |",
            "|---|---|---|---:|---:|---|",
        ])
        for w in l1["wire_contracts"]:
            fails = ", ".join(w["failing_checks"]) or "-"
            lines.append(
                f"| `{w['serial']}` | `{w['firmware']}` | `{w['gpu_stack']}` | "
                f"{w['passed']} | {w['failed']} | {fails} |"
            )
    else:
        lines.append("_No L1 OH wire-contract snapshots attached._")

    lines.extend([
        "",
        "### Layer 2 — Upstream Conformance & ADR-0012 Security Suite",
        "",
        f"- **Contract totals:** `PASS`={l2['totals']['contracts_passed']}, "
        f"`ABSENT`={l2['totals']['contracts_absent']}, `FAIL`={l2['totals']['contracts_failed']} · "
        f"**Host security P0 failures:** {l2['totals']['security_p0_failed']}",
        "",
    ])
    if l2["probe_groups"]:
        lines.extend([
            "| Probe | Device / GPU | Firmware | PASS | ABSENT | FAIL | Failing Contracts |",
            "|---|---|---|---:|---:|---:|---|",
        ])
        for pg in l2["probe_groups"]:
            fail_names = ", ".join(f"`{f['contract']}`" for f in pg["failures"][:4]) or "-"
            lines.append(
                f"| `{pg['probe']}` | {pg['device']} (`{pg['gpu_stack']}`) | `{pg['firmware']}` | "
                f"{pg['passed']} | {pg['absent']} | {pg['failed']} | {fail_names} |"
            )
        lines.append("")

    if l2["deqp"]:
        lines.extend([
            "| dEQP Suite | Device / GPU | Pass | Fail | NotSupported | Crash | Total |",
            "|---|---|---:|---:|---:|---:|---:|",
        ])
        for d in l2["deqp"]:
            lines.append(
                f"| `{d['suite']}` | {d['device']} (`{d['gpu_stack']}`) | {d['passed']} | "
                f"{d['failed']} | {d['not_supported']} | {d['crashed']} | {d['total']} |"
            )
        lines.append("")

    if l2["security_audits"]:
        lines.extend([
            "| Host Security Audit (ADR-0012) | Firmware | SELinux | Pass | Fail | P0 Fail |",
            "|---|---|---|---:|---:|---:|",
        ])
        for s in l2["security_audits"]:
            lines.append(
                f"| `{s['serial']}` | `{s['firmware']}` | `{s['selinux']}` | "
                f"{s['passed']} | {s['failed']} | {s['p0_failed']} |"
            )
        lines.append("")

    lines.extend([
        "---",
        "",
        "## 3. Regression Gate",
        "",
    ])
    if not reg["baseline_present"]:
        lines.append("_No baseline scorecard supplied (initial baseline capture)._")
    else:
        status = "PASS" if reg["gate_passed"] else "FAIL"
        lines.append(
            f"- **Gate verdict:** **{status}** vs `{reg.get('baseline_release')}` (`{reg.get('baseline_commit')}`)"
        )
        lines.append(
            f"- **Journey regressions:** {len(reg['journey_regressions'])} "
            f"(`works -> fails`: {reg['works_to_fails_count']}) · "
            f"**Journey improvements:** {len(reg['journey_improvements'])} · "
            f"**L2 contract regressions:** {len(reg['contract_regressions'])}"
        )
        for r in reg["journey_regressions"]:
            lines.append(f"  - REGRESSION `{r['package']}` ({r['gpu_stack']}): `{r['from']}` -> `{r['to']}` ({r['why']})")
        for c in reg["contract_regressions"]:
            lines.append(f"  - CONTRACT REGRESSION `{c['key']}`: `{c['from']}` -> `{c['to']}` ({c['detail']})")

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build unified ADR-0010 L1-L4 release scorecard.")
    ap.add_argument("--release-label", required=True, help="Release candidate / snapshot label.")
    ap.add_argument("--commit", required=True, help="Runtime commit SHA or ref label.")
    ap.add_argument("--l1-corpus", type=Path, help="L1 corpus summary JSON.")
    ap.add_argument("--l1-wire", action="append", type=Path, default=[], help="L1 OH wire-contract JSON (repeatable).")
    ap.add_argument("--l2-probe", action="append", type=Path, default=[], help="L2 probe results JSON (repeatable).")
    ap.add_argument("--l2-deqp", action="append", type=Path, default=[], help="L2 dEQP QPA summary JSON (repeatable).")
    ap.add_argument("--l2-security", action="append", type=Path, default=[], help="L2 host security_audit JSON (repeatable).")
    ap.add_argument("--l3-scorecard", action="append", type=Path, default=[], help="L3 fleet fast-gate scorecard JSON (repeatable).")
    ap.add_argument("--l4-scorecard", action="append", type=Path, default=[], help="L4 journey scorecard JSON (repeatable).")
    ap.add_argument("--baseline", type=Path, help="Prior release-scorecard.json for regression gating.")
    ap.add_argument("--fail-on-regression", action="store_true", help="Exit 1 if baseline regression gate fails.")
    ap.add_argument("--out", required=True, type=Path, help="Output directory for release-scorecard.json and RELEASE-SCORECARD.md.")
    args = ap.parse_args(argv)

    scorecard = build_release_scorecard(
        release_label=args.release_label,
        runtime_commit=args.commit,
        l1_corpus=_read_json(args.l1_corpus) if args.l1_corpus else None,
        l1_wire=[_read_json(p) for p in args.l1_wire],
        l2_probes=[_read_json(p) for p in args.l2_probe],
        l2_deqp=[_read_json(p) for p in args.l2_deqp],
        l2_security=[_read_json(p) for p in args.l2_security],
        l3_scorecards=[_read_json(p) for p in args.l3_scorecard],
        l4_scorecards=[_read_json(p) for p in args.l4_scorecard],
        baseline=_read_json(args.baseline) if args.baseline else None,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    json_path = args.out / "release-scorecard.json"
    md_path = args.out / "RELEASE-SCORECARD.md"
    json_path.write_text(json.dumps(scorecard, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(scorecard), encoding="utf-8")

    print(f"release-scorecard -> {json_path} & {md_path}")
    if args.fail_on_regression and not scorecard["regression_gate"]["gate_passed"]:
        print("REGRESSION GATE FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
