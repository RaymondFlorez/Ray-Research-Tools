# Per-phase acceptance criteria and measured outcomes

| Phase | Criterion (fixed before running) | Measured | Pass |
|---|---|---|---|
| Data store | Every raw file hashed; re-verification clean; nothing overwritten | 11 files, `verify()` = [] | ✅ |
| Evidence | Every observation has source, root source, URL, method, units, period, publication date, limitations, reliability, acquisition mode; validators reject inconsistent records | 26 observations pass pydantic validation; tests cover bad periods/values | ✅ |
| Evidence | No missing value stored as zero | Kiel aid stored as `null` | ✅ |
| History | Termination definitions explicit; durations interval censored; no in-war covariates | 95 COW wars, 72 UCDP episodes (27 war level); leakage tests pass | ✅ |
| Survival | ≥ 1 baseline beaten out of sample by a proper score | Weibull conditional log score −1.384 vs reference class −4.396, mean-duration Brier(1y) 0.677 vs 0.300 | ✅ |
| Survival | Covariates kept only if they improve out-of-sample score | Weibull+X worse than Weibull by 0.246 (95% CI −0.391 to −0.096): covariates dropped from headline | ✅ (negative result) |
| Calibration | 80% interval coverage within ±10 pts of nominal | Weibull 74.1% | ✅ (borderline, under-covers) |
| Bayesian | Divergences ≤ 1% of draws, R-hat ≤ 1.01, bulk ESS ≥ 400 | measurement: 0 / 1.006 / 884; survival CR: 0 / 1.002 / 1,470 | ✅ |
| Regimes | Richer model kept only if held-out likelihood improves | duration-dependent chain −1094 beats HMM K=4 −1137 and Markov −1268 | ✅ |
| Measurement | Conservation exact; identifiability reported; leave-one-instrument-out | P = R+O+A by construction; contraction reported; LOO for 7 instruments | ✅ |
| SDE | EM strong order 0.5 ± 0.1, Milstein 1.0 ± 0.1 on GBM; OU variance within 3 MCSE | 0.50, 0.96; 0.0638 / 0.0626 vs 0.0625 | ✅ |
| Simulator | Population conserved; zero-link simulator reproduces empirical survival | conservation error 0; constant-hazard check 0.716 vs 0.713 | ✅ |
| Scenarios | No scenario probability; assumptions and evidence attached; common random numbers | enforced in `scenarios.yaml` schema and outputs | ✅ |
| Sensitivity | Sobol with bootstrap CIs; Morris; tornado; VOI | 1,664 Sobol runs, CIs reported; Morris and tornado agree on ranking | ✅ |
| Scenarios | Link-free scenarios leave duration unchanged (CRN) | identical P(end) across 6 link-free scenarios; test added | ✅ |
| Forecast quality on the case | Replay forecasts calibrated on resolved horizons | 2y Brier 0.46, 3y 0.66 (n = 1 war) | ❌ (disclosed) |
| Ledger | Append-only, hash chained, explained revisions, verify clean | `ledger.verify()` = []; every non-first record has an `explanation` | ✅ |
| Tests | Suite passes | 43 passed | ✅ |
