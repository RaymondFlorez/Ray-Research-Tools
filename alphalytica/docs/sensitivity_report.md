# Sensitivity and uncertainty report

Source: `results/sensitivity.json`, `results/ukraine_forecast.json`, `results/measurement.json`
(run of 2026-12-02, manifest `results/manifest_ukraine.json`).

## 1. Which uncertainty drives the duration forecast?

**With the termination links at their empirical default (zero), only the survival model matters.** Tornado
analysis on P(war ends within 2 years), with each input moved to its bounds and all others held at default:

| Input | P at low bound | P at high bound | Swing |
|---|---|---|---|
| Weibull shape (±2 posterior SD) | 0.341 | 0.738 | **0.397** |
| Weibull scale (±2 posterior SD) | 0.616 | 0.408 | **0.208** |
| γ de-escalation link (0 to 1.6) | 0.491 | 0.560 | 0.069 |
| γ cohesion link (0 to 2) | 0.491 | 0.443 | 0.048 |
| γ support link (−2 to 0) | 0.511 | 0.491 | 0.020 |
| Regime rates, damage, support level, migration, cohesion level | 0.491 | 0.491 | 0 |

The zeros in the last row are by design. With γ = 0 the national-conditions simulator cannot change the hazard.
(The tornado baseline is 0.491, not the scenario baseline's 0.517, because it uses 1,500 paths and a different
seed. Both are within Monte Carlo error of the analytic 0.506.)

**Once links are allowed (Sobol over the full ranges, 1,664 runs, bootstrap 95% CIs):**

| Output | Largest total-order indices (S_T ± CI) |
|---|---|
| P(end ≤ 1y) | support level μ_S 0.43 ± 0.13, Weibull shape 0.37 ± 0.11, γ_S 0.11 ± 0.04, Weibull scale 0.10 ± 0.03 |
| P(end ≤ 2y) | μ_S 0.46 ± 0.14, Weibull shape 0.35 ± 0.10, γ_S 0.10 ± 0.04, Weibull scale 0.09 ± 0.02 |

μ_S affects termination only through γ_S. Its large index therefore means this: **if you believe external
support moves the termination hazard, the assumed size of that link and the assumed path of support matter
about as much as all the historical-model uncertainty combined.** There is no historical estimate of that link
in this build (assumption A-LNK-1). This is the main reason the scenario lab reports conditional results and
the headline uses γ = 0. Morris screening gives the same ranking.

## 2. Which uncertainty drives national conditions?

| Output (3 years ahead) | Dominant inputs (Sobol S_T) |
|---|---|
| Population of government-controlled territory | refugee outflow rate 0.65, refugee return rate 0.27 |
| Output index | outflow 0.34, attrition-regime capital damage 0.25, attrition→de-escalation rate 0.19, return 0.13 |
| Cohesion index | cohesion target level 0.84, support level 0.15 |

All of these inputs are assumptions (registry A-DEM-3, A-ECO-5, A-REG-1, A-INS-*). The demographic flow rates
dominate both population and output. They are the highest-value structural parameters to estimate (roadmap
item 10).

## 3. Model and specification sensitivity of the headline

P(war ends within 2 years of 2026-11-30):

| Variant | P(≤2y) |
|---|---|
| Weibull (headline, pooled) | 0.506 |
| Weibull refit, start 2022-02-24 | 0.514 |
| Weibull, start dated 2014-03-18 (age 12.7 y) | 0.354 |
| Weibull, UCDP 1946-2024 reference class only | 0.378 |
| Lognormal | 0.387 |
| Log-logistic | 0.329 |
| Piecewise exponential | 0.563 |
| Exponential (no duration dependence) | 0.797 |
| Bayesian competing-risk Weibull + covariates | 0.559 |

The defensible range across reasonable choices is about **0.33 to 0.56**. Because the headline Weibull is
biased toward early termination on historical running wars (mean PIT 0.62; see the paper, section 4.1), the
lower half of this range deserves more weight. The headline sits in the upper half
of that range. The tournament cannot separate Weibull from lognormal or log-logistic with confidence, and
those two put the 2-year probability 12 to 18 points lower. This model uncertainty is larger than the
parameter uncertainty within the Weibull.

## 4. Prior sensitivity (Bayesian competing risks)

| Prior variant | P(≤1y) | P(≤2y) | P(≤5y) |
|---|---|---|---|
| default | 0.348 | 0.559 | 0.840 |
| wide | 0.301 | 0.494 | 0.778 |
| tight null effects | 0.364 | 0.581 | 0.859 |
| short-war prior | 0.375 | 0.594 | 0.868 |
| long-war prior | 0.350 | 0.563 | 0.844 |

Spread about 10 points at 2 years. The prior predictive median war duration under the default prior is
0.24 years (90%: 0.04 to 1.24). That is shorter than the historical median, so the default prior leans
toward short wars, and the data pull the posterior well away from it. The long-war and short-war variants move
the forecast by less than 4 points.

## 5. Leave-one-source-out (measurement model)

Government-controlled-territory population, 2026Q4 posterior median (all instruments: 28.65M):
dropping any single instrument moves it to between 28.20M (drop Forbes) and 28.90M (drop Gladun). The
refugee stock depends entirely on UNHCR. Dropping it returns the posterior to the prior (median 0.05M, which
is meaningless). The independent refugee evidence is therefore a single instrument.

## 6. Value of information

Expected reduction in posterior SD of log population of government-controlled territory from one more
report: Ptukha Institute 55%, Gladun 54%, Forbes 38%, ministerial statement 16%. For the refugee stock, the
linear preposterior formula says one more UNHCR report would cut the posterior SD of log refugees from 0.94 to
0.26 (72%). That figure is optimistic: the formula treats UNHCR's bias as known up to its posterior variance,
but that variance is the prior's, because nothing else measures refugees. A second independent instrument (e.g. host-country registers
compiled independently) is the single highest-value data acquisition for the measurement model.

For the duration forecast, the value of more Ukraine-specific information is near zero under the validated
model: it uses only the war's age. Its value comes from **historical** data that could identify the γ
links (roadmap item 6).
