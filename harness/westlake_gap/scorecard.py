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
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

GRADES = ("works", "login-gated", "degraded", "fails", "install-failed", "invalid")

_RAW_SERIAL_RE = re.compile(r"^[0-9a-fA-F]{8,}$|^[A-Z0-9]{10,}$")


def sanitize_device_label(
    raw: str | None,
    *,
    explicit_label: str | None = None,
    model: str | None = None,
    device_map: dict[str, str] | None = None,
) -> str:
    """Return a human-readable device label, never a raw hardware board serial (Review V10-13)."""
    if explicit_label and not _RAW_SERIAL_RE.match(explicit_label):
        return explicit_label
    if raw and device_map and raw in device_map:
        return device_map[raw]
    if raw and not _RAW_SERIAL_RE.match(raw):
        return raw
    if model and not _RAW_SERIAL_RE.match(model):
        if raw:
            tag = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:4]
            return f"{model}-{tag}"
        return model
    if raw:
        tag = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:6]
        return f"board-{tag}"
    return "unknown"


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _summarize_l1(
    corpus_doc: dict[str, Any] | None,
    wire_docs: list[dict[str, Any]],
    *,
    abi_docs: list[dict[str, Any]] | None = None,
    device_map: dict[str, str] | None = None,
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
        # Review V10-4: always publish static DEX/ELF hits as `references_*`, not proven runtime requirements.
        for new_k, legacy_k in (
            ("references_anti_cheat_or_packer", "anti_cheat_or_packer"),
            ("references_play_integrity", "play_integrity"),
            ("references_widevine_drm", "widevine_drm"),
        ):
            val = pw.get(new_k) if isinstance(pw.get(new_k), dict) else pw.get(legacy_k)
            if isinstance(val, dict):
                exclusions[new_k] = f"{val.get('count', 0)} ({val.get('pct', 0)}%)"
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

    abi_evals: list[dict[str, Any]] = []
    for adoc in abi_docs or []:
        ev = adoc.get("evaluation") or {}
        if ev.get("status") == "evaluated":
            abi_evals.append({
                "api_level": adoc.get("api_level"),
                "sources": ev.get("sources") or [],
                "covered": int(ev.get("total_covered") or 0),
                "required": int(ev.get("total_required") or 0),
                "coverage_pct": float(ev.get("coverage_pct") or 0.0),
                "missing_symbols": int(ev.get("missing_symbols_total") or 0),
                "core_libs_present": len(ev.get("deployed_core_libraries_present") or []),
                "core_libs_missing": ev.get("deployed_core_libraries_missing") or [],
                "gate_passed": bool(ev.get("gate_passed")),
            })

    wire_runs: list[dict[str, Any]] = []
    wire_failed = 0
    beh_failed_total = 0
    behavioral_statuses: set[str] = set()
    for doc in wire_docs:
        checks = doc.get("checks") or doc.get("results") or []
        fw_info = doc.get("firmware_info") or {}
        liveness_checks = [c for c in checks if c.get("category") != "behavioral" and not str(c.get("name") or "").startswith("oh:behavior:")]
        beh_checks = [c for c in checks if c.get("category") == "behavioral" or str(c.get("name") or "").startswith("oh:behavior:")]
        liveness_passed_cnt = sum(1 for c in liveness_checks if c.get("passed") or c.get("status") == "pass")
        liveness_failed_cnt = len(liveness_checks) - liveness_passed_cnt
        beh_passed_cnt = sum(1 for c in beh_checks if c.get("passed") or c.get("status") == "pass")
        beh_failed_cnt = len(beh_checks) - beh_passed_cnt
        passed = liveness_passed_cnt + beh_passed_cnt
        failed = liveness_failed_cnt + beh_failed_cnt
        if liveness_failed_cnt:
            wire_failed += liveness_failed_cnt
        if beh_failed_cnt:
            beh_failed_total += beh_failed_cnt
        beh_status = doc.get("behavioral_gate_status") or (
            "not_implemented" if doc.get("probe_scope") == "liveness_only" or not beh_checks
            else "evaluated"
        )
        behavioral_statuses.add(beh_status)
        label = sanitize_device_label(
            doc.get("serial") or doc.get("device"),
            explicit_label=doc.get("device_label"),
            model=fw_info.get("model"),
            device_map=device_map,
        )
        wire_runs.append({
            "device": label,
            "firmware": doc.get("firmware") or doc.get("oh_version") or fw_info.get("fullname") or "unknown",
            "gpu_stack": doc.get("gpu_stack") or fw_info.get("gpu_stack") or "unknown",
            "probe_scope": doc.get("probe_scope") or ("liveness_and_behavioral" if beh_checks else "liveness_only"),
            "behavioral_gate_status": beh_status,
            "liveness_passed": liveness_passed_cnt,
            "liveness_failed": liveness_failed_cnt,
            "behavioral_passed": beh_passed_cnt,
            "behavioral_total": len(beh_checks),
            "behavioral_failed": beh_failed_cnt,
            "behavioral_details": [
                {
                    "name": c.get("name"),
                    "status": c.get("status") or ("pass" if c.get("passed") else "fail"),
                    "passed": bool(c.get("passed")),
                    "detail": str(c.get("detail") or "")[:180],
                }
                for c in beh_checks
            ],
            "passed": passed,
            "failed": failed,
            "total": len(checks),
            "failing_checks": [
                c.get("name") or c.get("id") or "unknown"
                for c in checks
                if not (c.get("passed") or c.get("status") == "pass")
            ],
        })
    if not behavioral_statuses:
        overall_beh = "not_implemented"
    elif behavioral_statuses == {"evaluated"}:
        overall_beh = "evaluated"
    elif "evaluated" in behavioral_statuses or "partial" in behavioral_statuses:
        overall_beh = "partial"
    else:
        overall_beh = "not_implemented"
    return {
        "corpus": corpus_summary,
        "abi_evaluations": abi_evals,
        "wire_contracts": wire_runs,
        "wire_all_passed": wire_failed == 0 and beh_failed_total == 0 and len(wire_runs) > 0,
        "wire_failed_count": wire_failed,
        "behavioral_failed_count": beh_failed_total,
        "behavioral_gate_status": overall_beh,
    }


def _extract_l2_probe_entries(
    doc: dict[str, Any],
    *,
    device_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Accept both `probes/run_suite.py` results documents and per-probe contract snapshots."""
    entries: list[dict[str, Any]] = []
    if "results" in doc and isinstance(doc["results"], list):
        children_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in doc["results"]:
            pname = str(r.get("probe") or "")
            if "/" in pname:
                children_by_parent[pname.split("/", 1)[0]].append(r)
        for r in doc["results"]:
            pname = str(r.get("probe") or "unknown")
            if "/" not in pname and pname in children_by_parent:
                # Only suppress the parent summary row if its children already reflect any failure.
                if r.get("passed") or any(not c.get("passed") for c in children_by_parent[pname]):
                    continue
            dev_label = sanitize_device_label(
                r.get("device") or doc.get("device"),
                explicit_label=r.get("device_label") or doc.get("device_label"),
                device_map=device_map,
            )
            entries.append({
                "suite": pname,
                "device": dev_label,
                "gpu_stack": r.get("gpu_stack") or doc.get("gpu_stack") or "unknown",
                "firmware": r.get("firmware") or doc.get("firmware") or "unknown",
                "outcome": r.get("outcome") or ("pass" if r.get("passed") else "fail"),
                "passed": bool(r.get("passed")),
                "detail": str(r.get("verdict") or r.get("detail") or "")[:240],
            })
        return entries

    probe_name = doc.get("probe") or doc.get("suite") or "probe"
    device = sanitize_device_label(
        doc.get("device") or doc.get("serial"),
        explicit_label=doc.get("device_label"),
        device_map=device_map,
    )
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
    *,
    device_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    contracts: list[dict[str, Any]] = []
    for doc in probe_docs:
        contracts.extend(_extract_l2_probe_entries(doc, device_map=device_map))

    by_probe: dict[str, dict[str, Any]] = {}
    sec_contract_failures: list[dict[str, Any]] = []
    for item in contracts:
        root_probe = item["suite"].split("/", 1)[0]
        key = f"{root_probe}@{item['device']}({item['gpu_stack']})"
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
            if root_probe == "security-isolation" or "/sec:" in item["suite"]:
                sec_contract_failures.append({
                    "device": item["device"],
                    "gpu_stack": item["gpu_stack"],
                    "contract": item["suite"],
                    "detail": item["detail"],
                })

    deqp_runs: list[dict[str, Any]] = []
    for doc in deqp_docs:
        counts = doc.get("status_counts") or doc.get("counts") or doc.get("summary") or {}
        dev_label = sanitize_device_label(
            doc.get("serial") or doc.get("device"),
            explicit_label=doc.get("device_label"),
            device_map=device_map,
        )
        passed_d = int(doc.get("passed") if "passed" in doc else counts.get("Pass", counts.get("pass", 0)))
        failed_d = int(doc.get("failed") if "failed" in doc else counts.get("Fail", counts.get("fail", 0)))
        ns_d = int(doc.get("not_supported") if "not_supported" in doc else counts.get("NotSupported", counts.get("not_supported", 0)))
        crash_d = int(counts.get("Crash", counts.get("crash", 0)))
        total_d = int(
            doc.get("total")
            or doc.get("total_cases")
            or sum(int(v) for v in counts.values() if isinstance(v, (int, float)))
        )
        deqp_runs.append({
            "suite": doc.get("suite") or doc.get("case_list") or "deqp",
            "device": dev_label,
            "gpu_stack": doc.get("gpu_stack") or "unknown",
            "passed": passed_d,
            "failed": failed_d,
            "not_supported": ns_d,
            "crashed": crash_d,
            "regressions_vs_baseline": int(doc.get("regressions_vs_baseline_count") or 0),
            "total": total_d,
        })

    sec_runs: list[dict[str, Any]] = []
    p0_failures: list[dict[str, Any]] = []
    for doc in security_docs:
        checks = doc.get("checks") or []
        passed = sum(1 for c in checks if c.get("passed"))
        failed = sum(1 for c in checks if not c.get("passed"))
        p0_fail = [c for c in checks if not c.get("passed") and c.get("severity") == "p0"]
        dev_label = sanitize_device_label(
            doc.get("serial"),
            explicit_label=doc.get("device_label"),
            device_map=device_map,
        )
        for c in p0_fail:
            p0_failures.append({
                "device": dev_label,
                "id": c.get("id"),
                "detail": c.get("detail"),
            })
        sec_runs.append({
            "device": dev_label,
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
            "security_contracts_failed": len(sec_contract_failures),
        },
        "p0_security_failures": p0_failures,
        "security_contract_failures": sec_contract_failures,
    }


def _summarize_journeys(
    scorecards: list[dict[str, Any]],
    scope_label: str,
    *,
    device_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    apps: list[dict[str, Any]] = []
    for doc in scorecards:
        for item in doc.get("apps") or doc.get("results") or []:
            apps.append(item)

    grade_counts = Counter(a.get("grade", "fails") for a in apps)
    by_gpu: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    by_tier: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    by_cluster: dict[str, dict[str, int]] = defaultdict(lambda: {g: 0 for g in GRADES})
    by_base: dict[str, dict[str, Any]] = {}
    firmwares: set[str] = set()
    gpu_stacks: set[str] = set()
    pkgs_by_gpu: dict[str, dict[str, str]] = defaultdict(dict)
    oracle_paired = 0
    westlake_gaps = 0

    app_index: dict[str, dict[str, Any]] = {}
    for a in apps:
        pkg = a.get("package") or a.get("pkg") or "unknown"
        gpu = a.get("gpu_stack") or a.get("gpu") or "unknown"
        dev_label = sanitize_device_label(
            a.get("device"),
            explicit_label=a.get("device_label"),
            device_map=device_map,
        )
        raw_tier = a.get("tier")
        tier = (f"tier_{raw_tier}" if isinstance(raw_tier, int) else str(raw_tier)) if raw_tier is not None else "unassigned"
        grade = a.get("grade") or "fails"
        fw = a.get("firmware") or a.get("oh_version") or ""
        runtime_base = a.get("runtime_base") or "unknown"
        install_path = a.get("install_path") or "unknown"
        android_grade = a.get("android_grade")
        delta = a.get("delta") or ("no-oracle" if not android_grade else "unknown")
        if android_grade:
            oracle_paired += 1
            if delta == "westlake-gap":
                westlake_gaps += 1
        if fw:
            firmwares.add(fw)
        gpu_stacks.add(gpu)
        pkgs_by_gpu[gpu][pkg] = grade

        base_bucket = by_base.setdefault(runtime_base, {
            "runtime_base": runtime_base,
            "journeys": 0,
            "firmwares": set(),
            "gpu_stacks": set(),
            "install_paths": set(),
            "grades": {g: 0 for g in GRADES},
        })
        base_bucket["journeys"] += 1
        if fw:
            base_bucket["firmwares"].add(fw)
        base_bucket["gpu_stacks"].add(gpu)
        base_bucket["install_paths"].add(install_path)
        if grade in base_bucket["grades"]:
            base_bucket["grades"][grade] += 1

        if grade in by_gpu[gpu]:
            by_gpu[gpu][grade] += 1
        if grade in by_tier[tier]:
            by_tier[tier][grade] += 1
        clusters = a.get("clusters") or ([a["primary_cluster"]] if a.get("primary_cluster") else [])
        for cl in clusters:
            if grade in by_cluster[cl]:
                by_cluster[cl][grade] += 1

        # Key by package + device label + GPU so multiple devices on the same stack never collide.
        app_index[f"{pkg}@{dev_label}({gpu})"] = {
            "package": pkg,
            "gpu_stack": gpu,
            "device": dev_label,
            "firmware": fw or "unknown",
            "runtime_base": runtime_base,
            "install_path": install_path,
            "tier": tier,
            "primary_cluster": a.get("primary_cluster") or (clusters[0] if clusters else ""),
            "grade": grade,
            "why": a.get("why") or "",
            "android_grade": android_grade,
            "delta": delta,
            "kill_restore_ok": a.get("kill_restore_ok"),
            "hidden_cpu_pct": a.get("hidden_cpu_pct"),
            "crashes": a.get("crash_count", a.get("crashes", 0)),
        }

    # Matched Mali vs Mesa comparison (Review V10-10): compare only packages tested on BOTH stacks.
    matched_mali_mesa: list[dict[str, str]] = []
    if "mali" in pkgs_by_gpu and "mesa-adreno" in pkgs_by_gpu:
        common_pkgs = sorted(set(pkgs_by_gpu["mali"]) & set(pkgs_by_gpu["mesa-adreno"]))
        for p in common_pkgs:
            matched_mali_mesa.append({
                "package": p,
                "mali": pkgs_by_gpu["mali"][p],
                "mesa_adreno": pkgs_by_gpu["mesa-adreno"][p],
            })

    by_base_serializable = {
        k: {
            "runtime_base": v["runtime_base"],
            "journeys": v["journeys"],
            "firmwares": sorted(v["firmwares"]),
            "gpu_stacks": sorted(v["gpu_stacks"]),
            "install_paths": sorted(v["install_paths"]),
            "grades": v["grades"],
        }
        for k, v in sorted(by_base.items())
    }

    total = len(apps)
    valid_total = total - grade_counts.get("invalid", 0)
    works = grade_counts.get("works", 0)
    delta_counts = Counter(
        a.get("delta") or ("no-oracle" if not a.get("android_grade") else "unknown")
        for a in apps
    )
    rt_policy: dict[str, dict[str, int]] = {}
    for k, static_k in (
        ("widevine_drm", "widevine_drm"),
        ("play_integrity", "play_integrity"),
        ("anti_tamper", "anti_cheat_or_packer"),
    ):
        s_cnt = sum(1 for a in apps if bool((a.get("static_policy_refs") or {}).get(static_k)))
        r_cnt = sum(1 for a in apps if bool((a.get("runtime_policy_hits") or {}).get(k)))
        if s_cnt or r_cnt:
            rt_policy[k] = {"static_referenced": s_cnt, "runtime_hit": r_cnt}
    return {
        "scope": scope_label,
        "total_journeys": total,
        "valid_journeys": valid_total,
        "oracle_paired_journeys": oracle_paired,
        "oracle_present": oracle_paired > 0,
        "attributed_westlake_gaps": westlake_gaps if oracle_paired > 0 else None,
        "deltas": dict(sorted(delta_counts.items())),
        "runtime_policy_summary": rt_policy,
        "works_rate_pct": round((100.0 * works / valid_total), 1) if valid_total else 0.0,
        "grades": {g: grade_counts.get(g, 0) for g in GRADES},
        "gpu_stacks": sorted(gpu_stacks),
        "firmwares": sorted(firmwares),
        "clusters_referenced": len(by_cluster),
        "clusters_covered": len(by_cluster),
        "by_gpu_stack": dict(sorted(by_gpu.items())),
        "by_runtime_base": by_base_serializable,
        "matched_mali_mesa": matched_mali_mesa,
        "by_tier": dict(sorted(by_tier.items())),
        "by_cluster": dict(sorted(by_cluster.items())),
        "app_index": app_index,
    }


def _contract_key(c: dict[str, Any]) -> str:
    """Key L2 contracts per device + GPU so two phones on the same stack never collapse (V10-11)."""
    return f"{c['suite']}@{c.get('device', 'unknown')}({c.get('gpu_stack', 'unknown')})"


def compute_regressions(
    current: dict[str, Any],
    baseline: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare current release scorecard against a baseline and enforce hard security/L1/L2 gates (Review V10-11)."""
    eng = current.get("engineering_health") or {}
    l1 = eng.get("l1_static_and_wire") or {}
    l2 = eng.get("l2_conformance") or {}
    l2_totals = l2.get("totals") or {}

    blockers: list[str] = []
    sec_p0 = int(l2_totals.get("security_p0_failed") or 0)
    sec_c_fail = int(l2_totals.get("security_contracts_failed") or 0)
    l1_wire_fail = int(l1.get("wire_failed_count") or 0)
    l1_beh_fail = int(l1.get("behavioral_failed_count") or 0)

    if sec_p0 > 0:
        blockers.append(f"host security P0 failures: {sec_p0}")
    if sec_c_fail > 0:
        blockers.append(f"L2 security-isolation contract failures: {sec_c_fail}")
    if l1_wire_fail > 0:
        blockers.append(f"L1 OH host liveness failures: {l1_wire_fail}")
    if l1_beh_fail > 0:
        blockers.append(f"L1 OH behavioral wire-contract failures: {l1_beh_fail}")

    if not baseline:
        if not blockers:
            blockers.append("no baseline scorecard supplied")
        return {
            "baseline_present": False,
            "gate_status": "fail" if (sec_p0 or sec_c_fail or l1_wire_fail or l1_beh_fail) else "no-baseline",
            "journey_regressions": [],
            "journey_improvements": [],
            "missing_baseline_apps": [],
            "contract_regressions": [],
            "missing_baseline_contracts": [],
            "works_to_fails_count": 0,
            "works_downgrade_count": 0,
            "security_p0_failures": sec_p0,
            "security_contract_failures": sec_c_fail,
            "l1_wire_failures": l1_wire_fail,
            "l1_behavioral_failures": l1_beh_fail,
            "blockers": blockers,
            "gate_passed": False,
        }

    journey_regressions: list[dict[str, Any]] = []
    journey_improvements: list[dict[str, Any]] = []
    missing_baseline_apps: list[dict[str, Any]] = []
    rank = {"works": 5, "login-gated": 4, "degraded": 3, "fails": 2, "install-failed": 1, "invalid": 0}

    for section in ("l3_fast_gate", "l4_journeys"):
        cur_idx = (current.get("product_compatibility", {}).get(section) or {}).get("app_index") or {}
        base_idx = (baseline.get("product_compatibility", {}).get(section) or {}).get("app_index") or {}
        # Match by exact key first, or fallback to legacy `pkg@gpu` key if baseline used v1 schema.
        cur_by_pkg_gpu = {
            f"{v.get('package')}@{v.get('gpu_stack')}": v
            for v in cur_idx.values()
        }
        for key, base_app in sorted(base_idx.items()):
            cur_app = cur_idx.get(key)
            if cur_app is None:
                legacy_key = f"{base_app.get('package')}@{base_app.get('gpu_stack')}"
                cur_app = cur_by_pkg_gpu.get(legacy_key)
            if cur_app is None:
                missing_baseline_apps.append({
                    "layer": section,
                    "key": key,
                    "package": base_app.get("package"),
                    "device": base_app.get("device"),
                    "gpu_stack": base_app.get("gpu_stack"),
                    "from": base_app.get("grade", "fails"),
                    "to": "missing",
                })
                continue
            prev_grade = base_app.get("grade", "fails")
            new_grade = cur_app.get("grade", "fails")
            if prev_grade == new_grade:
                continue
            delta = {
                "layer": section,
                "key": key,
                "package": cur_app.get("package"),
                "device": cur_app.get("device"),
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
        _contract_key(c): c
        for c in (l2.get("contracts") or [])
    }
    base_contracts = {
        _contract_key(c): c
        for c in (baseline.get("engineering_health", {}).get("l2_conformance", {}).get("contracts") or [])
    }
    contract_regressions: list[dict[str, Any]] = []
    missing_baseline_contracts: list[dict[str, Any]] = []
    for key, base_c in sorted(base_contracts.items()):
        if not base_c.get("passed"):
            continue
        cur_c = cur_contracts.get(key)
        if cur_c is None:
            missing_baseline_contracts.append({
                "key": key,
                "from": base_c.get("outcome"),
                "to": "missing",
            })
            continue
        if not cur_c.get("passed"):
            contract_regressions.append({
                "key": key,
                "from": base_c.get("outcome"),
                "to": cur_c.get("outcome"),
                "detail": cur_c.get("detail", ""),
            })

    works_to_fails = sum(
        1 for r in journey_regressions
        if r["from"] == "works" and r["to"] in ("fails", "install-failed")
    )
    works_downgrades = sum(
        1 for r in journey_regressions
        if r["from"] == "works"
    ) + sum(
        1 for m in missing_baseline_apps
        if m["from"] == "works"
    )

    if works_downgrades > 0:
        blockers.append(f"works downgrades (including works->degraded/fails/missing): {works_downgrades}")
    if missing_baseline_apps:
        blockers.append(f"baseline apps missing from current run: {len(missing_baseline_apps)}")
    if contract_regressions:
        blockers.append(f"L2 contract regressions: {len(contract_regressions)}")
    if missing_baseline_contracts:
        blockers.append(f"passing baseline L2 contracts missing from current run: {len(missing_baseline_contracts)}")

    gate_passed = len(blockers) == 0
    return {
        "baseline_present": True,
        "gate_status": "pass" if gate_passed else "fail",
        "baseline_release": baseline.get("metadata", {}).get("release_label", ""),
        "baseline_commit": baseline.get("metadata", {}).get("runtime_commit", ""),
        "journey_regressions": journey_regressions,
        "journey_improvements": journey_improvements,
        "missing_baseline_apps": missing_baseline_apps,
        "contract_regressions": contract_regressions,
        "missing_baseline_contracts": missing_baseline_contracts,
        "works_to_fails_count": works_to_fails,
        "works_downgrade_count": works_downgrades,
        "security_p0_failures": sec_p0,
        "security_contract_failures": sec_c_fail,
        "l1_wire_failures": l1_wire_fail,
        "blockers": blockers,
        "gate_passed": gate_passed,
    }


def build_release_scorecard(
    *,
    release_label: str,
    runtime_commit: str,
    l1_corpus: dict[str, Any] | None = None,
    l1_abi: list[dict[str, Any]] | None = None,
    l1_wire: list[dict[str, Any]] | None = None,
    l2_probes: list[dict[str, Any]] | None = None,
    l2_deqp: list[dict[str, Any]] | None = None,
    l2_security: list[dict[str, Any]] | None = None,
    l3_scorecards: list[dict[str, Any]] | None = None,
    l4_scorecards: list[dict[str, Any]] | None = None,
    baseline: dict[str, Any] | None = None,
    device_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    l1 = _summarize_l1(l1_corpus, l1_wire or [], abi_docs=l1_abi or [], device_map=device_map)
    l2 = _summarize_l2(l2_probes or [], l2_deqp or [], l2_security or [], device_map=device_map)
    l3 = _summarize_journeys(l3_scorecards or [], "L3 cluster-derived fast-gate", device_map=device_map)
    l4 = _summarize_journeys(l4_scorecards or [], "L4 HK1000 matrix-ordered journeys", device_map=device_map)

    oracle_present = bool(l3["oracle_present"] or l4["oracle_present"])
    claim_scope = (
        "L4 matrix-ordered HK1000 tier journeys"
        if l4["total_journeys"] > 0
        else "L3 cluster-derived sample only (L4 HK1000 tier sweep NOT RUN; not a full-corpus claim)"
    )

    doc: dict[str, Any] = {
        "schema": "westlake.release_scorecard.v2",
        "metadata": {
            "release_label": release_label,
            "runtime_commit": runtime_commit,
            "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "claim_scope": claim_scope,
            "oracle_status": "paired" if oracle_present else "no-oracle",
            "gpu_stacks": sorted(set(l3["gpu_stacks"]) | set(l4["gpu_stacks"])),
            "runtime_bases": sorted(set(l3["by_runtime_base"]) | set(l4["by_runtime_base"])),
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

    oracle_tag = " [NO ORACLE]" if meta.get("oracle_status") != "paired" else ""
    lines: list[str] = [
        f"# Westlake Release Scorecard — {meta['release_label']}{oracle_tag}",
        "",
        f"- **Runtime commit:** `{meta['runtime_commit']}`",
        f"- **Generated:** `{meta['generated_at']}`",
        f"- **Claim scope:** {meta['claim_scope']}",
        f"- **Stock Android oracle:** `{meta.get('oracle_status', 'no-oracle')}`"
        + (" (unpaired OH run: failures are NOT attributed as Westlake deltas)" if meta.get("oracle_status") != "paired" else ""),
        f"- **GPU stacks:** {', '.join(f'`{g}`' for g in meta['gpu_stacks']) or 'none'}",
        f"- **Runtime bases observed:** {', '.join(f'`{b}`' for b in meta.get('runtime_bases') or []) or 'unknown'}",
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
            if key == "l4_journeys":
                lines.append("_Not run (L4 requires a per-tier HK1000 sweep; L3 cluster samples are reported separately below)._")
            else:
                lines.append("_No journeys included in this scorecard._")
            lines.append("")
            continue

        g = sec["grades"]
        delta_line = ""
        if sec.get("oracle_present") and sec.get("deltas"):
            dparts = [f"`{dk}`={dv}" for dk, dv in sorted(sec["deltas"].items())]
            delta_line = f"- **Paired Android Oracle deltas ({sec['oracle_paired_journeys']}/{sec['total_journeys']} paired):** " + ", ".join(dparts)
        rt_line = ""
        if sec.get("runtime_policy_summary"):
            rparts = [
                f"`{rk}`: {rv['runtime_hit']} runtime hits / {rv['static_referenced']} static refs"
                for rk, rv in sorted(sec["runtime_policy_summary"].items())
            ]
            rt_line = "- **Runtime policy-wall telemetry (V10-4, static ref vs live hit):** " + "; ".join(rparts)
        lines.extend([
            f"### {heading}",
            "",
            f"- **Journeys:** {sec['total_journeys']} (valid: {sec['valid_journeys']}, invalid/0-frame: {g['invalid']}) · "
            f"**Referenced-API clusters sampled:** {sec['clusters_referenced']} · "
            f"**`works` rate (of valid):** {sec['works_rate_pct']}%",
            f"- **Grades:** `works`={g['works']}, `login-gated`={g['login-gated']}, "
            f"`degraded`={g['degraded']}, `fails`={g['fails']}, `install-failed`={g['install-failed']}, `invalid`={g['invalid']}",
            *([delta_line] if delta_line else []),
            *([rt_line] if rt_line else []),
            "",
            "| GPU Stack | works | login-gated | degraded | fails | install-failed | invalid |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ])
        for gpu, counts in sec["by_gpu_stack"].items():
            lines.append(
                f"| `{gpu}` | {counts['works']} | {counts['login-gated']} | "
                f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} | {counts['invalid']} |"
            )
        lines.append("")
        if sec.get("by_runtime_base"):
            lines.extend([
                "| Runtime Base | Journeys | OH Firmware(s) | GPU(s) | Install Path(s) | works | degraded | fails | invalid |",
                "|---|---:|---|---|---|---:|---:|---:|---:|",
            ])
            for base, binfo in sec["by_runtime_base"].items():
                bg = binfo["grades"]
                lines.append(
                    f"| `{base}` | {binfo['journeys']} | {', '.join(f'`{f}`' for f in binfo['firmwares']) or '-'} | "
                    f"{', '.join(f'`{x}`' for x in binfo['gpu_stacks']) or '-'} | "
                    f"{', '.join(f'`{x}`' for x in binfo['install_paths']) or '-'} | "
                    f"{bg['works']} | {bg['degraded']} | {bg['fails']} | {bg['invalid']} |"
                )
            lines.append("")
        if sec.get("matched_mali_mesa"):
            lines.extend([
                f"**Matched Mali vs. Mesa comparison ({len(sec['matched_mali_mesa'])} shared apps only):**",
                "",
                "| App | Mali | Mesa/Adreno |",
                "|---|---|---|",
            ])
            for row in sec["matched_mali_mesa"]:
                lines.append(f"| `{row['package']}` | `{row['mali']}` | `{row['mesa_adreno']}` |")
            lines.append("")
        elif len(sec["by_gpu_stack"]) > 1:
            lines.append("_Note: Mali and Mesa ran disjoint app sets; do not compare stack rates across unmatched app lists._")
            lines.append("")
        if sec["by_tier"]:
            lines.extend([
                "| Tier | works | login-gated | degraded | fails | install-failed | invalid |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ])
            for tier, counts in sec["by_tier"].items():
                lines.append(
                    f"| `{tier}` | {counts['works']} | {counts['login-gated']} | "
                    f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} | {counts['invalid']} |"
                )
            lines.append("")
        if sec["by_cluster"]:
            lines.extend([
                "| Journeys of Apps Referencing X (Multi-Label) | works | login-gated | degraded | fails | install-failed | invalid |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ])
            for cl, counts in sec["by_cluster"].items():
                lines.append(
                    f"| `{cl}` | {counts['works']} | {counts['login-gated']} | "
                    f"{counts['degraded']} | {counts['fails']} | {counts['install-failed']} | {counts['invalid']} |"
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
        "### Layer 1 — Static Corpus & OH Host Liveness Checks",
        "",
    ])
    if l1["corpus"]:
        lines.append(f"- **Scanned corpus APKs:** {l1['corpus'].get('total_apks', 0)}")
        excl = l1["corpus"].get("exclusions") or {}
        if excl:
            parts = [f"`{k}`={v}" for k, v in sorted(excl.items())]
            lines.append("- **Static API/library reference & ABI shares (not runtime requirement proof):** " + ", ".join(parts))
    lines.append(f"- **OH behavioral host wire gate:** `{l1.get('behavioral_gate_status', 'not_implemented')}`")
    if l1.get("abi_evaluations"):
        lines.extend([
            "",
            "| Deployed ABI Evaluation | Target API | Covered / Required | Coverage | Missing | Core Libs | Verdict |",
            "|---|---:|---:|---:|---:|---:|---|",
        ])
        for ae in l1["abi_evaluations"]:
            srcs = ", ".join(ae["sources"]) or "-"
            verdict = "PASS" if ae["gate_passed"] else "FAIL"
            lines.append(
                f"| `{srcs}` | {ae['api_level']} | {ae['covered']}/{ae['required']} | "
                f"{ae['coverage_pct']}% | {ae['missing_symbols']} | {ae['core_libs_present']}/9 | {verdict} |"
            )
    if l1["wire_contracts"]:
        lines.extend([
            "",
            "| Device | Firmware | GPU | Scope | Liveness | Behavioral | Failing Checks |",
            "|---|---|---|---|---:|---:|---|",
        ])
        for w in l1["wire_contracts"]:
            fails = ", ".join(w["failing_checks"]) or "-"
            l_str = f"{w.get('liveness_passed', w['passed'])}/{w.get('liveness_passed', w['passed']) + w.get('liveness_failed', w['failed'])}"
            b_tot = w.get("behavioral_total", 0)
            b_str = f"{w.get('behavioral_passed', 0)}/{b_tot}" if b_tot else w.get("behavioral_gate_status", "not_implemented")
            lines.append(
                f"| `{w['device']}` | `{w['firmware']}` | `{w['gpu_stack']}` | "
                f"`{w['probe_scope']}` | {l_str} | {b_str} | {fails} |"
            )
    else:
        lines.append("_No L1 OH host liveness snapshots attached._")

    lines.extend([
        "",
        "### Layer 2 — Upstream Conformance & ADR-0012 Security Suite",
        "",
        f"- **Contract totals:** `PASS`={l2['totals']['contracts_passed']}, "
        f"`ABSENT`={l2['totals']['contracts_absent']}, `FAIL`={l2['totals']['contracts_failed']} · "
        f"**Host security P0 failures:** {l2['totals']['security_p0_failed']} · "
        f"**L2 security-isolation failures:** {l2['totals']['security_contracts_failed']}",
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
                f"| `{s['device']}` | `{s['firmware']}` | `{s['selinux']}` | "
                f"{s['passed']} | {s['failed']} | {s['p0_failed']} |"
            )
        lines.append("")

    lines.extend([
        "---",
        "",
        "## 3. Release & Regression Gate",
        "",
    ])
    status = reg["gate_status"].upper()
    if not reg["baseline_present"]:
        lines.append(f"- **Gate verdict:** **{status}** (no baseline scorecard supplied)")
    else:
        lines.append(
            f"- **Gate verdict:** **{status}** vs `{reg.get('baseline_release')}` (`{reg.get('baseline_commit')}`)"
        )
        lines.append(
            f"- **Journey regressions:** {len(reg['journey_regressions'])} "
            f"(`works` downgrades: {reg['works_downgrade_count']}, `works -> fails`: {reg['works_to_fails_count']}) · "
            f"**Missing baseline apps:** {len(reg['missing_baseline_apps'])} · "
            f"**Journey improvements:** {len(reg['journey_improvements'])} · "
            f"**L2 contract regressions:** {len(reg['contract_regressions'])} "
            f"(missing passing contracts: {len(reg['missing_baseline_contracts'])})"
        )
    if reg.get("blockers"):
        lines.append("- **Gate blockers:**")
        for b in reg["blockers"]:
            lines.append(f"  - BLOCKER: {b}")
    for r in reg["journey_regressions"]:
        lines.append(f"  - REGRESSION `{r['package']}` ({r.get('device', '?')}/{r['gpu_stack']}): `{r['from']}` -> `{r['to']}` ({r['why']})")
    for m in reg["missing_baseline_apps"]:
        lines.append(f"  - MISSING APP `{m['package']}` ({m.get('device', '?')}/{m['gpu_stack']}): `{m['from']}` -> `missing`")
    for c in reg["contract_regressions"]:
        lines.append(f"  - CONTRACT REGRESSION `{c['key']}`: `{c['from']}` -> `{c['to']}` ({c['detail']})")
    for mc in reg["missing_baseline_contracts"]:
        lines.append(f"  - MISSING CONTRACT `{mc['key']}`: `{mc['from']}` -> `missing`")

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build unified ADR-0010 L1-L4 release scorecard.")
    ap.add_argument("--release-label", required=True, help="Release candidate / snapshot label.")
    ap.add_argument("--commit", required=True, help="Runtime commit SHA or ref label.")
    ap.add_argument("--l1-corpus", type=Path, help="L1 corpus summary JSON.")
    ap.add_argument("--l1-abi", action="append", type=Path, default=[], help="L1 deployed ndk-export-gate.json (repeatable).")
    ap.add_argument("--l1-wire", action="append", type=Path, default=[], help="L1 OH wire-contract JSON (repeatable).")
    ap.add_argument("--l2-probe", action="append", type=Path, default=[], help="L2 probe results JSON (repeatable).")
    ap.add_argument("--l2-deqp", action="append", type=Path, default=[], help="L2 dEQP QPA summary JSON (repeatable).")
    ap.add_argument("--l2-security", action="append", type=Path, default=[], help="L2 host security_audit JSON (repeatable).")
    ap.add_argument("--l3-scorecard", action="append", type=Path, default=[], help="L3 fleet fast-gate scorecard JSON (repeatable).")
    ap.add_argument("--l4-scorecard", action="append", type=Path, default=[], help="L4 journey scorecard JSON (repeatable).")
    ap.add_argument("--device-map", action="append", default=[], help="Optional `serial=label` mapping to redact raw serials (repeatable).")
    ap.add_argument("--baseline", type=Path, help="Prior release-scorecard.json for regression gating.")
    ap.add_argument("--fail-on-regression", action="store_true", help="Exit 1 if release/regression gate does not pass.")
    ap.add_argument("--out", required=True, type=Path, help="Output directory for release-scorecard.json and RELEASE-SCORECARD.md.")
    args = ap.parse_args(argv)

    dev_map: dict[str, str] = {}
    for spec in args.device_map:
        if "=" in spec:
            k, v = spec.split("=", 1)
            dev_map[k.strip()] = v.strip()

    scorecard = build_release_scorecard(
        release_label=args.release_label,
        runtime_commit=args.commit,
        l1_corpus=_read_json(args.l1_corpus) if args.l1_corpus else None,
        l1_abi=[_read_json(p) for p in args.l1_abi],
        l1_wire=[_read_json(p) for p in args.l1_wire],
        l2_probes=[_read_json(p) for p in args.l2_probe],
        l2_deqp=[_read_json(p) for p in args.l2_deqp],
        l2_security=[_read_json(p) for p in args.l2_security],
        l3_scorecards=[_read_json(p) for p in args.l3_scorecard],
        l4_scorecards=[_read_json(p) for p in args.l4_scorecard],
        baseline=_read_json(args.baseline) if args.baseline else None,
        device_map=dev_map or None,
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
