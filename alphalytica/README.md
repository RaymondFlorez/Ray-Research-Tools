# Alphalytica

A research codebase for probabilistic forecasts of how long interstate wars last and how they end. It also
models how the conditions of a nation at war change, using Russia-Ukraine as the case study. Every number
traces back to a hashed raw file or a cited source record. The model that gets reported is the one that
won a rolling-origin, out-of-sample tournament.

**Scope.** The work covers aggregate national conditions, humanitarian and economic consequences,
institutional resilience, and war duration at the strategic level. It builds no operational, targeting or
campaign-planning data or tools.

## Start here

| If you want | Read |
|---|---|
| The results in plain English | [`docs/plain_english_report.md`](docs/plain_english_report.md) |
| The full paper | [`docs/paper.md`](docs/paper.md) |
| What is wrong with it | [`docs/audit.md`](docs/audit.md) |
| Every assumption that was not estimated | [`docs/registry/assumptions.md`](docs/registry/assumptions.md) |
| The interactive dashboard | `python -m alphalytica.dashboard.build`, then open `dashboard/index.html` |

## Layout

```
data/raw/            hashed raw mirrors (COW, UCDP, World Bank) + MANIFEST.json
data/evidence/       web-transcribed Ukrainian observations with full provenance
data/literature/     literature database (unverified bibliographic entries, flagged)
src/alphalytica/
  provenance/        Observation schema, content-addressed raw store
  ingest/            evidence loading, dedup by root source, point-in-time filter, live-source probe
  history/           COW + UCDP war databases with explicit termination definitions
  survival/          model zoo, Bayesian competing risks (NumPyro), metrics
  validation/        rolling-origin tournament
  regimes/           Markov, duration-dependent, HMM regime models
  measurement/       Bayesian measurement model for contested population quantities
  sde/               Euler-Maruyama / Milstein integrators with convergence tests
  systems/           age-structured demography, coupled economy-support-cohesion-regime simulator
  scenarios/         conditional scenario lab (specs in specs/scenarios.yaml)
  sensitivity/       Sobol, Morris, tornado, value of information
  forecast/          sequential (particle) updating, hash-chained forecast ledger
  api/               read-only FastAPI service
  dashboard/         static dashboard builder (Scientific / Analyst / Public modes)
experiments/         run_tournament.py, run_ukraine.py (each writes a manifest)
results/             experiment outputs (JSON/CSV/parquet + manifests)
ledger/              append-only forecast ledger (JSONL, hash chained)
tests/               pytest suite
docs/                plan, literature, database, math spec, registry, sensitivity, audit, paper, reports
```

## Quick start

```bash
pip install -e ".[dev]"
pytest -q
alphalytica verify            # raw hashes + ledger chain
alphalytica tournament        # ~13 min
alphalytica ukraine           # ~30 min
alphalytica dashboard
uvicorn alphalytica.api.app:app
```

See [`docs/deployment.md`](docs/deployment.md) and [`docs/api.md`](docs/api.md).

## Data caveat

The build environment blocked the primary statistical APIs, so historical data come from GitHub mirrors
(hash-verified) and the contemporary Ukrainian figures were transcribed from cited web sources. Each figure
is labelled `web_transcribed`. Allow the hosts in `ingest/live.py` to switch to machine-read sources.
