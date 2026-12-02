# 01. Research plan and data availability audit

## Question

What is the probability distribution of the remaining duration of an ongoing interstate war, and how do
national demographic, economic and institutional conditions evolve over that horizon? Case study:
Russia-Ukraine (full-scale war from 2022-02-24). Scope is restricted to aggregate national conditions and
strategic-level duration. No operational, targeting or campaign data are collected or modelled.

## Plan (as executed)

| Phase | What | Where |
|---|---|---|
| 0 | Data audit, provenance store, evidence schema | `ingest/live.py`, `provenance/` |
| 1 | Literature database and review | `data/literature/literature.yaml`, `docs/02` |
| 2 | Historical database with explicit termination definitions | `history/build.py`, `docs/03` |
| 3 | Survival model zoo, rolling-origin tournament | `survival/`, `validation/tournament.py` |
| 4 | Regime models (Markov, duration-dependent, HMM) | `regimes/multistate.py` |
| 5 | Bayesian measurement model for contested Ukrainian quantities | `measurement/model.py` |
| 6 | SDE engine, demography, coupled national-conditions simulator | `sde/`, `systems/` |
| 7 | Scenario lab (conditional only), sensitivity, value of information | `scenarios/`, `sensitivity/` |
| 8 | Sequential updating + immutable forecast ledger | `forecast/` |
| 9 | API, dashboard, docs, audit | `api/`, `dashboard/`, `docs/` |

Decision rule fixed before results: the headline forecast model is whichever model has the best mean
out-of-sample conditional log score in the pooled tournament (`run_ukraine.py` reads it from
`tournament_summary.csv`; it is not hand-picked).

## Data availability audit (2026-12-02)

The build container's network policy allows GitHub and package registries but returns HTTP 403 for primary
statistical APIs. `python -m alphalytica.ingest.live` re-runs the probe.

| Source | Primary endpoint | Status | What was used instead |
|---|---|---|---|
| COW inter/intra-state wars, NMC, majors, states | correlatesofwar.org | blocked | peacesciencer GitHub mirror (.rda), SHA-256 in `data/raw/MANIFEST.json` |
| UCDP/PRIO ACD v24 | ucdp.uu.se | blocked | peacesciencer mirror (year resolution plus start dates) |
| UCDP Conflict Termination, ICB | ucdp.uu.se, duke.edu | blocked | **gap**: no termination-type coding for UCDP episodes |
| World Bank WDI (population, GDP) | api.worldbank.org | blocked | datahub GitHub mirror (machine-read) |
| UNHCR refugee data | api.unhcr.org | blocked | web-transcribed values with URLs (`data/evidence/ukraine_observations.yaml`) |
| IOM DTM, Ukrstat, NBU, IMF, Kiel tracker, RDNA | various | blocked | web-transcribed headline values with URLs; Kiel cumulative total recorded as missing |
| ACLED, GDELT | n/a | not used | out of scope (event-level, operationally sensitive) |

Consequences:
* Historical data are at **year resolution** for COW (interval censored) and mixed date precision for UCDP.
* All contemporary Ukrainian quantities are **web-transcribed** headline numbers (26 observations), labelled
  `acquisition: web_transcribed`, with publisher, root source, instrument, URL and stated limitations. They
  were not re-checked against the primary tables.
* Adding the hosts listed in `ingest/live.py::SOURCES` to the environment allowlist would let
  `fetch_worldbank` / `fetch_unhcr` replace transcribed values with machine-read ones; the provenance store
  versions rather than overwrites.

## Facts versus latent quantities

Observed facts: source-reported numbers with their provenance (Observation records), historical war start and
end years. Latent: true resident population, refugee stock, IDP stock, instrument biases, regime state, hazard
of termination, cohesion, output and capital paths. Latent quantities are only ever reported as posterior or
simulated distributions.
