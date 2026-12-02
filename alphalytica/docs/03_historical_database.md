# 03. Historical conflict database

Built by `alphalytica.history.build` from the raw mirrors in `data/raw/` (hash-verified on load).
Termination definitions are in the module docstring and repeated here.

## COW interstate wars (`build_cow`)

* 95 wars, 1823-2003 onsets (COW v4.0 coverage ends 2007).
* Duration is **interval censored** in years: a war observed in years s..e has duration in
  (max(e-s-1, 0), e-s+1].
* Termination causes: decisive (COW outcomes 1/2) 74, non-decisive (3 compromise, 6 stalemate) 10,
  transformed (4) 8, unknown 3. Unknown causes are marginalised in the Bayesian competing-risk model.
* Pre-onset covariates (capabilities from NMC in year s-1, onset participants only): log capability
  ratio, missing-capability flag, log joint CINC share, major-power involvement, log number of onset states,
  post-1945 indicator. Battle deaths are stored but never used as predictors (they are an outcome of duration).
* Assumption A-HIS-1: the COW major-power list ends in 2016; status is carried forward.

## UCDP interstate episodes (`build_ucdp`)

* 72 interstate conflict episodes (25+ deaths), 27 reaching war level (1,000+ in a year).
* Sides are the union across the onset year's dyad rows (fixes multi-actor conflicts split across rows).
* Start-date precision codes are converted to intervals (A-HIS-2), so imprecise dates no longer create
  one-day wars.
* Simultaneous dyads sharing a state and starting within 31 days are merged into one war (A-HIS-3); this
  removed triple counting of 1967 and double counting of 1973.
* Episodes active in 2024 are right censored at 2024-12-31.

## Russia-Ukraine record (`russia_ukraine`)

`UCDP-13243-2022-02-24`, war level, major power involved, censored. For forecasting the age is computed at the
reference date (2026-12-02, about 4.77 years) using the 2026-11-30 "no ceasefire" observation. A 2014 start is
reported as a sensitivity case.

## Datasets used by the tournament

* `pooled_cow_ucdp`: COW wars plus UCDP war-level episodes starting in 2004 or later (no overlap with COW).
* `ucdp_war_level`: UCDP war-level episodes only (low power: 7 wars in conditional test windows).

## Known limitations

* Year resolution for COW makes sub-year hazards weakly identified.
* No UCDP termination-type coding (data gap), so the competing-risk model is COW-only for causes.
* Interstate wars are rare and heterogeneous; 95 + 27 cases span two centuries of changing technology,
  institutions and norms. The post-1945 indicator and era random effect are the only nonstationarity controls.
