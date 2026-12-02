# How long do interstate wars last once they have lasted a while? A validated forecasting framework with an application to Russia-Ukraine

*Working paper, 2026-12-02. Code, data hashes, manifests and the forecast ledger are in this repository.*

## Abstract

We build a forecasting system for the remaining duration of ongoing interstate wars and test it before use.
Thirteen models compete in a rolling-origin tournament on 95 Correlates of War interstate wars (1823-2003)
and post-2004 UCDP wars. The models range from a reference-class base rate to a hierarchical Bayesian
competing-risk model with pre-war covariates. Forecasts are scored out of sample with proper scoring rules,
censoring respected and leakage prevented by construction.

The winner on conditional forecasts (wars already under way) is the simplest model with duration
dependence: a covariate-free Weibull, mean log score −1.384. The reference-class base rate scores −4.40 and
the exponential −1.54. Adding pre-war capability, major-power and era covariates makes forecasts
significantly *worse* (−0.246 log score, 95% CI −0.391 to −0.096). The fitted hazard declines with age
(shape ≈ 0.60).

Applied to Russia-Ukraine at 4.76 years (2026-11-30), the selected model gives
- P(ends within 1 year) = 0.31
- P(ends within 2 years) = 0.51
- P(ends within 5 years) = 0.80
- median remaining duration 2.0 years (80% interval 0.3 to 8.0)

Reasonable alternative specifications span 0.33-0.56 for the 2-year probability. The headline model is
biased toward early termination on historical running wars (mean PIT 0.62), so we regard the lower part
of that range as more credible.

A replay of the model's forecasts since March 2022 shows it would have badly over-predicted early
termination of this war: 80% on ending within two years of the invasion. Its resolved 2- and 3-year Brier
scores are worse than an uninformative forecast. We treat this as evidence that Russia-Ukraine sits in the
tail of the historical reference class, and the current forecast should be read with that in mind.

A Bayesian measurement model reconciles conflicting population estimates. It puts the resident population
of government-controlled territory at 28.6M (90%: 24.0-32.4M) in 2026Q4. A coupled stochastic simulator
of demography, economy, external support and cohesion produces scenario-conditional projections. We do not
attach probabilities to scenarios.

## 1. Introduction

Most quantitative work on war duration explains which wars last longer in sample (Bennett & Stam 1996;
Slantchev 2004). Forecasting asks a different question: given what is known at a date, what is the
distribution of the remaining duration, and how good have such forecasts been historically? Ward, Greenhill &
Bakke (2010) showed that significant predictors of civil conflict often add nothing out of sample. We ask
the same of interstate war duration and find the same answer.

Scope: aggregate national conditions and strategic-level duration only. No battlefield, targeting or
operational data are used.

## 2. Data

* **COW interstate wars v4.0** (95 wars; peacesciencer mirror, SHA-256 verified). Durations are
  interval censored at year resolution. Termination causes: decisive 74, non-decisive 10, transformed 8,
  unknown 3.
* **UCDP/PRIO ACD** interstate episodes. Dyads are merged into wars, date precision is turned into
  intervals, and episodes active in 2024 are right censored. This gives 72 episodes, 27 at war level.
* **Pre-onset covariates** from COW NMC (capabilities in the year before onset) and COW major-power lists.
* **Ukraine evidence**: 26 observations transcribed from cited web sources (UNHCR, IOM, Ptukha Institute,
  NBU, World Bank/EU/UN RDNA, and others) with full provenance, plus World Bank series from a GitHub
  mirror. Primary statistical APIs were blocked in the build environment (docs/01).

## 3. Methods

Full specification in docs/04.

* **Models**: exponential, Weibull, lognormal and log-logistic AFT, each with and without covariates;
  piecewise exponential; Cox PH with Breslow baseline; OLS on log duration; Turnbull reference class; mean
  duration point forecast; Bayesian competing-risk Weibull. The Bayesian model has hierarchical covariate
  shrinkage and an era random effect, and marginalises unknown causes (NUTS, 4 chains).
* **Tournament**: origins every 10 years from 1880 to 2000 on the pooled data, plus a UCDP-only check.
  Training spells are censored at the origin. Covariates are measured before onset and standardised on
  training rows only.
  - *Onset* forecasts cover wars starting in the window.
  - *Conditional* forecasts cover wars alive on each 1 January in the window, conditional on their age.
  - Scores: log score of the observed interval, Brier at five horizons, IBS, PIT-based coverage, C-index.
    War-clustered bootstrap for paired differences.
* **Selection rule** (fixed in advance): best mean conditional log score in the pooled tournament.
* **Sequential updating**: particle filter seeded from the pre-2022 posterior, updated with "still ongoing"
  at quarterly checkpoints, with Liu-West resample-move. Each step goes into a hash-chained ledger with an
  explanation of the revision.
* **Measurement model**: latent quarterly population with exact conservation (total × simplex shares),
  instrument-specific bias, Student-t errors and root-source deduplication.
* **Simulator**: age-structured demography (4 compartments × 3 age groups, binomial/multinomial flows),
  capital and TFP jump-diffusions, OU external support, a Jacobi-diffusion cohesion index and a 3-state
  regime CTMC. The termination hazard is the empirical model's, optionally scaled by assumed links (γ). Links
  default to 0.

## 4. Results

### 4.1 Tournament (pooled COW + UCDP)

| Model | Conditional log score | 80% coverage | Brier 1y | Onset log score |
|---|---|---|---|---|
| **Weibull** | **−1.384** | 0.74 | 0.300 | −0.855 |
| Lognormal | −1.441 | 0.78 | 0.282 | **−0.853** |
| Log-logistic | −1.495 | 0.79 | 0.277 | −0.862 |
| Lognormal + X | −1.525 | 0.77 | 0.343 | −0.925 |
| Exponential | −1.537 | 0.62 | 0.347 | −0.918 |
| Piecewise exponential | −1.551 | 0.65 | 0.352 | −0.931 |
| OLS log duration + X | −1.625 | 0.65 | 0.392 | −1.004 |
| Weibull + X | −1.631 | 0.67 | 0.456 | −0.937 |
| Bayesian CR Weibull + X | −1.717 | 0.64 | 0.524 | −0.930 |
| Exponential + X | −1.940 | 0.56 | 0.565 | −0.998 |
| Cox PH + X | −3.758 | 0.69 | 0.285 | −1.138 |
| Reference class | −4.396 | 0.62 | 0.397 | −1.513 |
| Mean-duration point | n/a | 0.42 | 0.677 | n/a |

86 conditional forecasts on 39 wars, 73 onset forecasts. Findings:

1. **Duration dependence matters.** Every model with a non-constant hazard beats the exponential on
   conditional forecasts.
2. **Covariates hurt.** Every "+X" model is worse than its covariate-free version. Onset C-indices for
   covariate models are about 0.43, below the 0.5 of a coin flip.
3. **Weibull, lognormal and log-logistic are close.** On onset forecasts lognormal and Weibull differ by
   0.002 (CI −0.023 to 0.026). The conditional ranking is clearer but rests on 39 wars.
4. **Calibration, and the important caveat.** Weibull's 80% intervals cover 74% and its 50% intervals
   43%. The PIT histogram shows the miss is one-sided. On conditional forecasts, 36% of outcomes fall in
   the top fifth of the predictive distribution (nominal 20%), and the mean PIT is 0.62 (nominal 0.50).
   **Running wars lasted longer than the Weibull said.** Lognormal (mean PIT 0.58) and log-logistic (0.56)
   are less biased. Onset forecasts are close to uniform. The log score rewards the Weibull's sharpness
   enough to win overall, but it is biased short in exactly the situation we care about.

The UCDP-only tournament (7 conditional wars) gives the same winner with little power.

### 4.2 Regimes

On UCDP conflict-years, the held-out 2005-2024 one-step log likelihoods are:

| Model | Held-out log-likelihood |
|---|---|
| Duration-dependent Markov chain | −1094 |
| HMM K=4 | −1137 |
| HMM K=3 | −1171 |
| First-order Markov | −1268 |
| HMM K=2 | −1365 |

The duration-dependent chain wins. The probability that a war-intensity conflict stays at war intensity the
next year rises from 0.53 after 1 year to 0.81 after 8 years. That is the same declining hazard the survival
models find, seen through a different data structure.

### 4.3 Russia-Ukraine forecast (as of 2026-11-30, age 4.76 years)

| Horizon | Weibull (headline) | Lognormal | Log-logistic | PW-exp | Bayes CR + X |
|---|---|---|---|---|---|
| 6 months | 0.17 | 0.13 | 0.11 | 0.19 | 0.20 |
| 1 year | 0.31 | 0.23 | 0.20 | 0.35 | 0.35 |
| 2 years | 0.51 | 0.39 | 0.33 | 0.56 | 0.56 |
| 5 years | 0.80 | 0.65 | 0.56 | 0.86 | 0.84 |

Headline remaining-duration quantiles: 10% 0.29 y, 25% 0.79 y, median 1.98 y (≈ 2028-11), 75% 4.3 y,
90% 8.0 y.

Bayesian cumulative incidence by cause within 5 years:
- decisive: 0.43
- non-decisive (compromise or stalemate): 0.29
- transformed: 0.12

These cause splits come from the COW coding and should not be read as a forecast of who wins. COW's
"decisive" includes wars that end with one side clearly prevailing on the main issue.

Only 9 of the 96 wars in the database possibly lasted at least 4.76 years, and only 4 certainly did:
COW-49 (1864-1870), COW-139 (1939-1945), COW-163 (1965-1975) and COW-199 (1980-1988). To our knowledge,
these are the Lopez/Paraguayan war, World War II, the Vietnam war and Iran-Iraq; the mirror carries no war
names, so check the IDs against the COW codebook. These few wars are what the conditional forecast leans on.

### 4.4 The replay

Seeded with the pre-2022 posterior, the model gave these probabilities of the war ending within two years:
- 0.80 at 2022-03-24
- 0.71 at 2022-12-01
- 0.60 at 2024-06-01

Fifty-two replay forecasts have since resolved (all "not ended"). Mean Brier score by horizon:

| Horizon | Mean Brier |
|---|---|
| 0.5 years | 0.07 |
| 1 year | 0.20 |
| 2 years | 0.46 |
| 3 years | 0.66 |

The forecasts overlap and all concern one war, so the effective sample size is one. Still, the model was
confidently wrong at the 2- and 3-year horizons. That is what one would expect if this war belongs to the
long tail that the historical class barely samples. The forecast has adapted as the war aged: the 2-year
probability fell from 0.80 to 0.51. Whether it has adapted enough cannot be known from this case alone.

### 4.5 National conditions (conditional on stated assumptions)

**Measurement model** (2026Q4 posterior medians, 90% intervals):

| Quantity | Median | 90% interval |
|---|---|---|
| Residents of government-controlled territory | 28.6M | 24.0–32.4M |
| Of which IDPs | 3.8M | 2.0–6.4M |
| Refugees abroad | 4.9M | 1.5–10.7M |
| Residents outside government control | 4.2M | 0.8–11.6M (weakly identified) |

Diagnostics: 0 divergences, R-hat 1.006. Instrument biases are small for the population estimators
(±4%). The ministerial range implies a −14% bias, but its interval includes zero.

**Scenarios** (4,000 paths, common random numbers; probabilities of termination are *conditional on the
assumed links*):

| Scenario | Assumed link? | P(end ≤ 2y) | GCT pop. in 3y (M) | Output index in 3y |
|---|---|---|---|---|
| Baseline | no | 0.52 | 27.2 | 0.86 |
| Aid falls | no | 0.52 | 27.2 | 0.85 |
| Aid falls + support→termination link | yes | 0.69 | 27.4 | 0.85 |
| Diplomatic breakthrough | yes | 0.63 | 27.4 | 0.89 |
| Return migration | no | 0.52 | 28.2 | 0.88 |
| Severe contraction | yes | 0.53 | 27.1 | 0.73 |
| Industrial recovery | no | 0.52 | 27.2 | 0.93 |

Scenario population and output paths are driven by assumed demographic flow rates and damage parameters
(Sobol total indices 0.65 and 0.25). They are not forecasts.

## 5. Sensitivity

See docs/sensitivity_report.md.
- With links off, the Weibull shape and scale posteriors are the only inputs that move the duration forecast.
- With links on, the assumed support path and link size matter as much as all historical-model uncertainty
  (Sobol S_T for μ_S 0.46).
- Across model families and reasonable specifications, P(end within 2 years) ranges from 0.33 to 0.56.
- Prior variants move it by about 10 points.

## 6. Discussion

The main empirical result is negative and robust. Pre-war material capabilities, major-power involvement and
era do not help predict how long interstate wars last, while age does. This matches findings in civil-war
forecasting and argues against reading in-sample duration models as forecasting tools.

The main limitation is also clear. The forecast for Russia-Ukraine relies on a handful of historical wars
that lasted five years or more. The replay shows the model was too optimistic about early termination
in 2022-2023. The declining hazard captures some of this. The Weibull's shape may still understate how
durable wars like this one are, and the lognormal and log-logistic models give lower termination
probabilities. The tournament's own calibration check points the same way: conditional Weibull forecasts were biased
toward early termination (mean PIT 0.62). We kept the pre-registered selection rule, but we read the
evidence as favouring a 2-year probability below the headline. The best-calibrated conditional models put
it at 0.33-0.39, and a reasonable all-things-considered range is 0.35-0.50.

What would improve this: day-resolution historical dates, UCDP termination types, historically estimated links
from economic and political indicators to termination, and a nested tournament (docs/roadmap.md).

## 7. Reproducibility

`pytest` (43 tests), `alphalytica tournament`, `alphalytica ukraine`. Every output has a manifest with input
hashes, git commit and package versions. The forecast ledger is append-only and hash chained
(`alphalytica verify`).

## References

See `data/literature/literature.yaml` (60 entries; bibliographic details compiled from model knowledge and
flagged `verified: false`).
