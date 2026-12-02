# Independent audit

Written as an adversarial review of this repository by its builder. That is a real limitation: an outside
reviewer would find things this one missed. Findings are graded **fatal** (invalidates a headline claim if
unaddressed), **serious** (material, must be disclosed with the result), or **correctable** (limits
precision or scope). "Status" says what was done.

## A. Fatal-flaw candidates (each checked)

| # | Concern | Finding | Status |
|---|---|---|---|
| A1 | **Leakage in validation.** Training on wars that end after the forecast origin, or using in-war covariates. | `truncate_at` censors every training spell at the origin; covariates are pre-onset only (capabilities year s−1, onset participants); standardisation is fit on training rows. `tests/test_leakage.py` asserts that no training row shows information after the origin. | Addressed; tested |
| A2 | **Selecting the headline model on the test set.** | The headline is the model with the best tournament log score, so the test windows did pick it. The candidate set (13 models) was fixed before results; the winner (covariate-free Weibull) is the simplest non-trivial model. Selection on the test windows makes the reported winner's score optimistic. | Disclosed. Nested tournament on roadmap |
| A3 | **Synthetic results presented as empirical.** | Scenario and sensitivity outputs come from a simulator whose structural parameters are assumptions (registry). Every scenario output carries its assumptions; the dashboard and reports label them "conditional on assumptions". The termination links default to zero, so no structural assumption silently changes the duration forecast. | Addressed |
| A4 | **Fabricated data.** | No values were invented. Missing values are stored as `null` (Kiel cumulative aid). Literature entries are from model knowledge and marked `verified: false`. Web-transcribed observations carry URLs but were not re-checked against primary tables. | Addressed; residual risk of transcription error disclosed |
| A5 | **Double counting dependent sources.** | Reports are deduplicated by `root_source` and period. The IDP portal figure is the IOM survey; the Ministry of Economy refugee figure is UNHCR. Reports sharing an instrument share one bias term. | Addressed |
| A6 | **Russia-Ukraine is unlike the reference class.** | This is the largest open question and it cannot be resolved with data. The war involves a nuclear major power, a large neighbouring state and very heavy external support. The pooled class (95 COW wars from 1823-2003 plus post-2004 UCDP wars) is mostly short wars between unequal parties. Covariates meant to capture the differences did not improve out-of-sample forecasts, so the headline uses none. In effect the forecast says: a war that has lasted 4.8 years behaves like historical wars that lasted that long. Only a handful such wars exist. | **Serious**, disclosed prominently |

## B. Serious limitations

0a. **The headline model is biased short on running wars.** Conditional-forecast PIT for the Weibull has
   mean 0.62, with 36% of mass in the top quintile. Log-logistic is 0.56 and lognormal 0.58. The selection
   rule picked the model with the best log score, and that model is not the best calibrated. This was found
   after the rule was fixed. We kept the rule and disclose the bias instead of switching models after
   seeing results. Correctable: pre-register a calibration constraint, or recalibrate (e.g. a PIT-based
   isotonic map fitted within the tournament) and test it in a nested tournament.
0. **The model was wrong about this war early on.** In a replay seeded with only pre-2022 information, the
   headline model gave 0.80 for the war ending within two years at 2022-03-24, and 0.71 at 2022-12-01. On
   the 52 replay forecasts that have resolved, the mean Brier score is 0.46 at 2 years and 0.66 at 3 years,
   worse than a flat 0.5 forecast (0.25). There is one war, so the effective sample size is 1, and this cannot
   reject the model. It is the strongest available evidence for concern A6, and the paper and public report
   lead with it.

1. **Thin tail of the reference class.** Few interstate wars lasted more than 4-5 years: the Iran-Iraq war,
   the Vietnam war, the world wars, the Paraguayan war and a few others. The conditional forecast at the
   current age therefore extrapolates the fitted Weibull shape from shorter wars. The parametric families
   disagree in the tail (see the specification sensitivity in `ukraine_forecast.json`).
2. **Year resolution.** COW durations are interval censored to about ±1 year. This makes sub-year
   probabilities (6 months) weakly identified, and the tournament's 0.25- and 0.5-year Brier scores are
   correspondingly noisy.
3. **Tournament power.** There are 39 wars in the pooled conditional test windows and 7 in the UCDP-only
   ones. Confidence intervals on the score differences between the three best families include zero.
   Weibull, lognormal and log-logistic are statistically indistinguishable on onset forecasts.
4. **Bayesian prior predictive check.** The default competing-risk prior implies a median war duration of
   0.24 years (90%: 0.04-1.24), which is shorter than the historical median. The likelihood dominates: the
   long-war and short-war prior variants move P(end ≤ 2y) by under 4 points, and the wide prior by 6.5.
   Correctable: recentre α_k on log 6 (three causes share the hazard).
5. **Coverage.** The headline Weibull's 80% intervals covered 74% of outcomes and its 50% intervals 43%.
   Both fall short, so the intervals are mildly too narrow. Lognormal and log-logistic are closer to nominal
   coverage but lose on log score.
6. **Measurement model identification.**
   - There is no gold-standard count, so instrument biases are identified only relative to each other and
     to their priors.
   - The prewar occupied share contracts by only 0.28 (the posterior is nearly the prior).
   - The UNHCR refugee figure is the only independent refugee instrument. Its bias is therefore set by its
     prior, and the posterior refugee stock is wide: 4.9M, with a 90% interval of 1.5 to 10.7M. Dropping
     UNHCR returns the refugee estimate to its prior.
7. **Web-transcribed inputs.** All 26 Ukrainian observations were transcribed from web search results. A
   transcription error would propagate. Each record carries its URL for checking.
8. **Unvalidated structural simulator.**
   - Economy, support and cohesion dynamics, and the regime CTMC, are not fitted to data. The regime CTMC is
     not linked to the UCDP regime models.
   - Their outputs (population, output, cohesion paths) are illustrations of the stated assumptions, not
     forecasts.
   - The demographic flow rates are assumptions, chosen so their order of magnitude matches the measured
     stocks.
9. **Sequential updating has only one observation type.** The only observation the duration model can use
   is "the war is still going". News about negotiations, economics or support does not move the duration
   forecast unless an analyst turns on an assumed link. This is deliberate (no validated link exists), but
   it means the ledger revisions are mechanical ageing of the war.

## C. Correctable issues found and fixed during the build

| Issue | Effect before fix | Fix |
|---|---|---|
| UCDP multi-actor conflicts split across rows | major-power involvement wrongly False | union of sides across onset-year rows |
| UCDP dyad multiplication | 1967 counted as 3 wars, 1973 as 2 | merge simultaneous dyads sharing a state within 31 days |
| Imprecise UCDP start dates | spurious 1-day wars | precision codes converted to intervals |
| Weibull power at t=0 | NaN Hessians | safe power exp(k·log(max(z, 1e-300))) |
| Reference-class log score on a coarse grid | artefactual −7.5 | curves evaluated on a grid augmented with outcome times |
| Coverage computable for ~10 rows only | uninformative coverage | non-randomised PIT for interval outcomes |
| Only 3 conditional test cases | tournament could not compare conditional forecasts | score every 1 January in each window |
| Measurement model without conservation | implausible 30M population in government-controlled territory in 2021 | total × simplex shares |
| Student-t(2) innovations | R-hat 1.07, ESS 26 | t(3), 4 chains: R-hat 1.006, ESS 884, 0 divergences |
| HMM runtime > 600 s | not runnable | vectorised forward-backward (≈54 s) |
| Ad hoc second dedup pass | possible silent drops | explicit `instrument` field and root-source key |
| Simulator shared one RNG stream across regime, SDE, demography and termination | scenarios without a termination link moved P(end ≤ 1y) by up to 0.013 (≈2 MCSE): pure Monte Carlo artefact | separate spawned streams per component, Exp(1) cumulative-hazard thresholds for termination; test asserts identical end times when links are off |
| CLI entry point declared but missing | `alphalytica` command failed | added `cli.py` + test |

## D. Checks that passed

* Raw store: every file matches its SHA-256 (`alphalytica verify`).
* Ledger: hash chain verified; append refuses duplicate IDs and refuses to write onto a broken chain.
* SDE: Euler-Maruyama strong order 0.50 and Milstein 0.96 (theory: 0.5 and 1.0). OU stationary variance
  0.0638 for EM and 0.0626 for Milstein, against 0.0625 in theory.
* Demography: exact conservation (error 0). With constant hazard the simulated termination fraction is
  0.716, against 0.713 in theory.
* MCMC: Ukraine competing-risk fit had 0 divergences, R-hat 1.002, bulk ESS ≥ 1,470; tournament refits 0-5 divergences, R-hat ≤ 1.012. The measurement model had 0
  divergences, R-hat 1.006 and bulk ESS ≥ 884.
* Test suite: 43 tests pass.

## E. What would change the conclusions

* Evidence that pre-war covariates do predict duration out of sample in a larger or better-measured
  reference class (e.g. monthly COW dates, ICB crises).
* A historically estimated link from economic or cohesion indicators to termination hazards. This would
  replace the γ = 0 default with data.
* A Russia-Ukraine ceasefire or settlement. The ledger forecasts would then be scored, and the case would
  enter the reference class.
