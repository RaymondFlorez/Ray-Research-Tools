# 04. Mathematical specification

The full derivations live in the module docstrings; this document collects them in one place and states
what is estimated versus assumed. Notation: t = years since war onset, x = pre-onset covariates
(standardised on training rows only).

## 1. Duration models (`survival/models.py`)

Accelerated-failure-time families with η = β₀ + xᵀβ and shape k = exp(s):

| Family | log S(t) |
|---|---|
| exponential | −t e^{−η} |
| Weibull | −(t e^{−η})^k |
| log-logistic | −log(1 + (t e^{−η})^k) |
| lognormal | log Φ̄((log t − η)/k) |

Also: piecewise-exponential (knots 0.5, 1, 2, 4, 8 years), Cox PH with Breslow baseline, Turnbull NPMLE
(reference class), OLS on log duration (Gaussian predictive), and the mean-duration point forecast.

**Likelihood** for row i with interval (Lᵢ, Uᵢ], exact time, or censoring at cᵢ, left-truncated at aᵢ:
ℓᵢ = log[S(Lᵢ) − S(Uᵢ)] (interval), log f(tᵢ) (exact), log S(cᵢ) (censored), minus log S(aᵢ).

**Estimation**: MAP with N(0, 2.5²) priors on all coefficients, Laplace approximation (JAX Hessian, x64);
predictive survival averages S over 400 parameter draws.

**Conditional (remaining-duration) forecast** for a war alive at age a:
S(a + h | T > a) = S(a + h)/S(a), averaged over the posterior.

## 2. Bayesian competing risks (`survival/bayes_cr.py`)

Cause-specific Weibull hazards λ_k(t|x) = (κ_k/σ_k)(t/σ_k)^{κ_k−1}, log σ_k = α_k + xᵀβ_k + u_era,
with hierarchical shrinkage β_k = μ_β + τ z_k. Unknown causes are marginalised. Known-cause interval rows use
24-point Gauss-Legendre quadrature of ∫ λ_k S. Cumulative incidence F_k(t) = ∫₀ᵗ λ_k(s) S(s) ds.

Priors: α_k ~ N(log 2, 1.5²); log κ_k ~ N(0, 0.5²); μ_β ~ N(0,1); τ ~ HalfNormal(0.5); σ_u ~ HalfNormal(0.5).
Prior variants (`PRIOR_VARIANTS`): wide, tight-null effects, short-war prior, long-war prior.

Sampler: NUTS, 4 chains, target acceptance 0.9; reported: divergences, max R-hat (rank-normalised), min bulk
ESS, prior predictive distribution of duration.

## 3. Regime models (`regimes/multistate.py`)

State per UCDP conflict-year ∈ {none/dormant, minor (25-999), war (1,000+)}. Models: first-order Markov; a
duration-dependent chain where transition probabilities depend on time in state (capped); categorical HMMs with
K = 2, 3, 4 hidden states (Baum-Welch, vectorised forward-backward). Compared by held-out one-step log
likelihood (fit to 1946-2004, evaluate 2005-2024).

## 4. Measurement model (`measurement/model.py`)

Quarterly latent state 2021Q3-2026Q4 (22 quarters). Conservation: total population P_t (in territory plus
registered refugees) follows a slow Gaussian random walk on log P (prior drift −0.3%/quarter); residents of
government-controlled territory R, residents outside government control O and refugees abroad A are P times a
softmax simplex of shares, so P = R + O + A exactly. Share logits and the IDP-share logit φ follow random walks
with Student-t(3) innovations, which allow 2022-scale flight in one quarter. Prewar occupied share prior:
Beta(2, 12) (a stated subjective prior).

Observation j from instrument s:  log Y_j = log h_j(X_t) + b_s + ε_j, ε_j ~ Student-t(4, 0, σ_class),
h ∈ {R, R+O, A, φR}. Instrument bias b_s ~ N(0, τ_class²) (WPP override 0.15). Reports sharing an instrument
share b_s (correlated error); reports sharing a root measurement are collapsed before fitting.

Identification check: contraction = 1 − Var_post/Var_prior per latent quantity. Leave-one-instrument-out refits
show how much each instrument moves the latent estimates.

## 5. SDE engine (`sde/integrators.py`)

dX = μ(X,t)dt + σ(X,t)dW + J dN. Euler-Maruyama (strong order 0.5) and Milstein (order 1.0, diagonal noise);
correlated Brownian increments via Cholesky; compound Poisson jumps; boundary handling (clip, reflect).
Verified against exact GBM and OU solutions (strong convergence slopes, stationary variance) and Monte Carlo
standard errors reported for every expectation.

## 6. Demography (`systems/demography.py`)

State N ∈ ℕ^{4×3}: compartments (home residents, IDPs, outside government control, abroad) × ages
(0-14, 15-64, 65+). Monthly step: deaths Binomial(N, 1 − e^{−m/12}); births Poisson; ageing by fractional
cohort shift; migration Multinomial(N, row of a row-stochastic matrix M(regime)) sampled through conditional
binomials. Population is conserved exactly up to births, deaths and recorded flows (tested).

## 7. Coupled national-conditions simulator (`systems/coupled.py`)

d log K = (ι S^η − δ − d_Z) dt + σ_K dW_K + J_K dN_K
d log A = θ_A(μ_{A,Z} − log A) dt + σ_A dW_A + J_A dN_A
d log S = θ_S(μ_S − log S) dt + σ_S dW_S + J_S dN_S
dc = κ(c̄(ΔY, S) − c) dt + σ_c √(c(1−c)) dW_c   (Jacobi diffusion)
log Y = log A + α log K + (1−α) log(L/L₀)
Z: continuous-time Markov chain with generator Q (A-REG-1).

Termination hazard per path: h(t) = h₀(a₀ + t | θ) × exp{γ_Z + γ_c(0.5 − c) + γ_Y Δ₁₂ log Y + γ_S log(S/S₀)},
with h₀ from posterior draws of the headline survival model. **All γ default to 0** (assumption A-LNK-1):
without them the simulator's war-end distribution equals the empirical model's.

## 8. Scenarios (`scenarios/`)

A scenario is a set of parameter overrides with stated assumptions and evidence. Outputs are conditional:
"if these assumptions hold, then ...". All scenarios share random numbers (common random numbers) so
differences are not Monte Carlo noise. **No probability is attached to any scenario.**

## 9. Sensitivity and value of information (`sensitivity/gsa.py`)

Sobol first-order and total indices (Saltelli sampling), Morris elementary effects, one-at-a-time tornado
over 11 parameters (survival posterior shifts, γ links, regime rates, damage, support, migration, cohesion).
Information value: for instrument s with noise σ_s and posterior bias variance V_s, one more report reduces
the posterior variance v of the target log quantity to 1/(1/v + 1/(σ_s² + V_s)).

## 10. Sequential updating (`forecast/sequential.py`, `forecast/ledger.py`)

Particles θ⁽ⁱ⁾ from the historical posterior; the observation "still ongoing at a_new" multiplies weights by
S(a_new|θ)/S(a_old|θ). Resample-move (Liu-West, h = 0.1) when ESS < N/2. Optional gamma frailty
S_i = S₀^ω (variance v, default 0). Each forecast is appended to an append-only JSONL ledger. Each record
holds the SHA-256 of the previous record, the data hash, the model and code version, and an explanation of the
revision (the evidence added and the change in parameter means).

## 11. Evaluation (`survival/metrics.py`, `validation/tournament.py`)

Rolling origins every 10 years (pooled) or 5 years (UCDP). Each model is fit only on wars that started before
the origin, with durations censored at the origin (`truncate_at`). Two test types: *onset* (wars starting
in the window) and *conditional* (wars alive on each 1 January in the window, forecast given their age).
Metrics: log score of the observed interval or censoring, Brier score at 0.25/0.5/1/2/5 years, integrated
Brier score, 50/80% coverage from the non-randomised PIT, median 80% interval width, Harrell's C (onset
only). Paired differences use a cluster bootstrap by war.
