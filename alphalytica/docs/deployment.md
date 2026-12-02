# Deployment and reproduction

## Install

```bash
cd alphalytica
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

Python ≥ 3.11. JAX runs on CPU; no GPU needed. Raw data are committed (`data/raw/`, ~MBs) with SHA-256
manifests; `alphalytica.provenance.store.verify()` must return `[]`.

## Reproduce results

```bash
pytest -q                                  # 43 tests, ~25 s
python experiments/run_tournament.py       # ~13 min on 4 CPUs -> results/tournament_*
python experiments/run_ukraine.py          # ~25-40 min -> results/ukraine_forecast.json etc., appends to ledger
python -m alphalytica.dashboard.build      # -> dashboard/index.html (static, self-contained)
uvicorn alphalytica.api.app:app --port 8000
```

Every experiment writes `results/manifest_<name>.json` (git commit, dirty flag, package versions, input
and output hashes, runtime). Seeds are fixed in the scripts.

## Live data

The build environment blocked primary statistical APIs. To enable machine-read ingestion, allow the hosts in
`alphalytica.ingest.live.SOURCES` (e.g. `api.worldbank.org`, `api.unhcr.org`, `ucdp.uu.se`) and run
`python -m alphalytica.ingest.live`. New files are stored under versioned names; nothing is overwritten.

## Updating the forecast

1. Add new observations to `data/evidence/ukraine_observations.yaml` (with `published` date and URL).
2. Update `LAST_ONGOING` / `REF_DATE` in `experiments/run_ukraine.py`.
3. Re-run `run_ukraine.py`; it appends a ledger record that hashes the previous one and explains the revision.
4. `alphalytica.forecast.ledger.verify()` must return `[]`; never edit `ledger/forecasts.jsonl` by hand.

## Serving the dashboard

`dashboard/index.html` is a static file with data inlined; serve it from any static host. It has no
external dependencies (no CDN), so it works offline.
