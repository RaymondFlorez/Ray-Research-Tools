"""Immutable raw store and versioned processed store.

Raw files live in ``data/raw`` and are described by ``data/raw/MANIFEST.json``.
A raw file is never modified: ``fetch`` refuses to overwrite a file whose hash
differs from the manifest, and writes the new bytes under a versioned name
instead, so an upstream revision becomes a new artifact rather than a silent
change. ``verify`` re-hashes every file and fails loudly on drift.

Processed tables are Parquet files named by the hash of their inputs, and a
DuckDB catalog views them, so any table can be traced to the raw bytes that
produced it.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from ..paths import PROCESSED, RAW
from .schema import RawArtifact

MANIFEST = RAW / "MANIFEST.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(path: Path = MANIFEST) -> dict[str, RawArtifact]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    return {k: RawArtifact(**v) for k, v in data.items()}


def save_manifest(entries: dict[str, RawArtifact], path: Path = MANIFEST) -> None:
    payload = {k: v.model_dump(mode="json") for k, v in sorted(entries.items())}
    path.write_text(json.dumps(payload, indent=2) + "\n")


def verify(path: Path = MANIFEST) -> list[str]:
    """Return a list of problems. Empty list means every raw file matches its recorded hash."""
    problems = []
    for name, art in load_manifest(path).items():
        f = path.parent / name
        if not f.exists():
            problems.append(f"missing: {name}")
        elif sha256_file(f) != art.sha256:
            problems.append(f"hash drift: {name}")
    return problems


def fetch(url: str, name: str, *, publisher: str, upstream_dataset: str,
          upstream_version: str | None = None, timeout: int = 60,
          raw_dir: Path = RAW) -> RawArtifact:
    """Download ``url`` into the raw store without ever overwriting existing bytes."""
    manifest_path = raw_dir / "MANIFEST.json"
    entries = load_manifest(manifest_path)
    tmp = raw_dir / f".{name}.part"
    with urllib.request.urlopen(url, timeout=timeout) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    digest = sha256_file(tmp)
    target = raw_dir / name
    if name in entries and entries[name].sha256 != digest:
        stem, dot, ext = name.partition(".")
        name = f"{stem}@{digest[:12]}{dot}{ext}"
        target = raw_dir / name
    if target.exists() and sha256_file(target) == digest:
        tmp.unlink()
    else:
        tmp.rename(target)
    art = RawArtifact(name=name, sha256=digest, url=url,
                      retrieved_at=datetime.now(timezone.utc), publisher=publisher,
                      upstream_dataset=upstream_dataset, upstream_version=upstream_version)
    entries.setdefault(name, art)
    save_manifest(entries, manifest_path)
    return entries[name]


def write_processed(df: pd.DataFrame, table: str, inputs: list[str]) -> Path:
    """Write a processed table versioned by the hashes of the raw inputs that produced it."""
    PROCESSED.mkdir(parents=True, exist_ok=True)
    entries = load_manifest()
    key = hashlib.sha256("|".join(sorted(entries[i].sha256 if i in entries else i for i in inputs)).encode())
    path = PROCESSED / f"{table}__{key.hexdigest()[:12]}.parquet"
    df.to_parquet(path, index=False)
    latest = PROCESSED / f"{table}.parquet"
    df.to_parquet(latest, index=False)
    return path


def catalog(db_path: Path | None = None):
    """Open a DuckDB connection with a view over every latest processed table."""
    import duckdb

    con = duckdb.connect(str(db_path) if db_path else ":memory:")
    for p in sorted(PROCESSED.glob("*.parquet")):
        if "__" in p.stem:
            continue
        con.execute(f"CREATE OR REPLACE VIEW {p.stem} AS SELECT * FROM read_parquet('{p.as_posix()}')")
    return con
