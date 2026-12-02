"""Repository-relative paths. Everything resolves from the project root so runs are reproducible."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW = DATA / "raw"
EVIDENCE = DATA / "evidence"
PROCESSED = DATA / "processed"
RESULTS = ROOT / "results"
LEDGER = ROOT / "ledger"
DOCS = ROOT / "docs"
SCENARIO_SPECS = Path(__file__).resolve().parent / "scenarios" / "specs"
