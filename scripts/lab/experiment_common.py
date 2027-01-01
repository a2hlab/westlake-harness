#!/usr/bin/env python3
"""experiment_common.py -- Shared experiment preparation, pinning, and evidence helpers.

Consolidates the duplicated boilerplate previously copy-pasted across 74 per-experiment
`prepare.py` and 54 `collect.py` files under `benchmark/` (pruned in r6d).
New benchmark experiments MUST keep only configuration, manifests, and immutable
evidence artifacts under `benchmark/<experiment>/`, reusing this module (and
`harness/westlake_gap/predict_first.py` + `calibration_scorer.py`) for execution.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 seconds format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json_bytes(payload: Any) -> bytes:
    """Deterministic UTF-8 JSON encoding used for cryptographic forecast/record digests."""
    return (json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def atomic_write_json(path: Path, payload: Any, *, indent: int = 2) -> Path:
    """Write JSON atomically via sibling tempfile + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=indent, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def portable_path(path: Path, *, repo_root: Path | None = None, home: Path | None = None) -> str:
    """Strip host-specific home/repo prefixes so evidence artifacts stay machine-portable."""
    resolved = str(path.resolve())
    if repo_root is not None:
        rr = str(repo_root.resolve())
        if resolved.startswith(rr):
            return "$REPO" + resolved[len(rr):]
    h = str((home or Path.home()).resolve())
    if resolved.startswith(h):
        return "$HOME" + resolved[len(h):]
    return resolved


def collect_file_pins(
    paths: list[Path],
    *,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic SHA-256 + byte-length pin records for a set of artifacts."""
    pins: list[dict[str, Any]] = []
    for p in sorted(paths, key=lambda x: str(x)):
        resolved = p.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"pin target missing or not a regular file: {p}")
        pins.append({
            "path": portable_path(resolved, repo_root=repo_root),
            "sha256": sha256_file(resolved),
            "bytes": resolved.stat().st_size,
        })
    return pins


def verify_file_pins(
    pins: list[dict[str, Any]],
    *,
    repo_root: Path | None = None,
    home: Path | None = None,
) -> tuple[bool, list[str]]:
    """Verify every pinned file still exists and matches its recorded SHA-256 digest."""
    errors: list[str] = []
    rr = str(repo_root.resolve()) if repo_root is not None else ""
    hh = str((home or Path.home()).resolve())
    for item in pins:
        raw = str(item.get("path", ""))
        if raw.startswith("$REPO") and rr:
            p = Path(rr + raw[len("$REPO"):])
        elif raw.startswith("$HOME"):
            p = Path(hh + raw[len("$HOME"):])
        else:
            p = Path(raw)
        if not p.is_file():
            errors.append(f"missing:{raw}")
            continue
        actual = sha256_file(p)
        expected = str(item.get("sha256", ""))
        if actual != expected:
            errors.append(f"sha256_mismatch:{raw}:expected={expected[:12]}:actual={actual[:12]}")
    return (len(errors) == 0, errors)


def freeze_record(payload: dict[str, Any], *, digest_key: str = "record_sha256") -> dict[str, Any]:
    """Attach a deterministic SHA-256 digest over payload (excluding digest_key)."""
    body = {k: v for k, v in payload.items() if k != digest_key}
    out = dict(body)
    out[digest_key] = sha256_bytes(canonical_json_bytes(body))
    return out


def verify_frozen_record(record: dict[str, Any], *, digest_key: str = "record_sha256") -> bool:
    """Return True iff `record[digest_key]` matches the canonical SHA-256 of the payload."""
    recorded = str(record.get(digest_key) or "")
    if len(recorded) != 64:
        return False
    body = {k: v for k, v in record.items() if k != digest_key}
    return sha256_bytes(canonical_json_bytes(body)) == recorded
