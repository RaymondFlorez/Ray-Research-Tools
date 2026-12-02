"""Append-only forecast ledger.

Every forecast is one JSON line in ``ledger/forecasts.jsonl``. Records are never
edited: each carries the SHA-256 of the previous record (a hash chain), so any
retroactive change breaks ``verify()``. A revision is a new record with
``parent_id`` pointing at the forecast it revises and a structured explanation
of what changed and why.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from ..paths import LEDGER

LEDGER_FILE = LEDGER / "forecasts.jsonl"
GENESIS = "0" * 64


def _hash(rec: dict) -> str:
    body = {k: v for k, v in rec.items() if k != "record_hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def read(path: Path = LEDGER_FILE) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def verify(path: Path = LEDGER_FILE) -> list[str]:
    problems, prev = [], GENESIS
    for i, r in enumerate(read(path)):
        if r.get("prev_hash") != prev:
            problems.append(f"record {i} ({r.get('forecast_id')}): chain broken")
        if _hash(r) != r.get("record_hash"):
            problems.append(f"record {i} ({r.get('forecast_id')}): content altered")
        prev = r.get("record_hash")
    return problems


def append(record: dict, path: Path = LEDGER_FILE) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read(path)
    if verify(path):
        raise RuntimeError("ledger failed verification; refusing to append")
    ids = {r["forecast_id"] for r in existing}
    if record["forecast_id"] in ids:
        raise ValueError(f"forecast_id {record['forecast_id']} already recorded; forecasts are immutable")
    rec = dict(record)
    rec.setdefault("recorded_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    rec["prev_hash"] = existing[-1]["record_hash"] if existing else GENESIS
    rec["record_hash"] = _hash(rec)
    with open(path, "a") as f:
        f.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
    return rec


def latest(path: Path = LEDGER_FILE, series: str | None = None) -> dict | None:
    recs = [r for r in read(path) if series is None or r.get("series") == series]
    return recs[-1] if recs else None
