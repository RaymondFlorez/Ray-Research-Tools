"""Experiment: Russia-Ukraine conditional duration forecast, measurement model, regimes,
sequential replay into the forecast ledger, scenarios and sensitivity analysis.

Requires results/tournament_summary.csv (run experiments/run_tournament.py first): the
headline model is chosen from it, not by hand.

Reference date 2026-12-02. Information set: the historical databases (raw hashes in
data/raw/MANIFEST.json) plus the evidence registry as of the reference date. The last
verified status of the war is "no general ceasefire on 2026-11-30"
(UKR-RUS-CEASEFIRE-2026-11-30).
"""
import json
import sys
import time
from datetime import date

import numpy as np
import pandas as pd

from alphalytica.experiment import write_manifest
from alphalytica.forecast import ledger
from alphalytica.forecast.sequential import SequentialSurvival
from alphalytica.history.build import CAUSES, russia_ukraine
from alphalytica.ingest.evidence import all_observations, as_of, independent, to_frame
from alphalytica.measurement.model import MeasurementModel, prepare
from alphalytica.paths import RESULTS
from alphalytica.regimes import multistate as MS
from alphalytica.scenarios.lab import Baseline, initial_populations, run_scenarios
from alphalytica.sensitivity import gsa
from alphalytica.survival.bayes_cr import ERAS, PRIOR_VARIANTS, BayesCompetingRisk
from alphalytica.survival.design import Standardiser, to_survdata
from alphalytica.survival.models import (CoxPH, OLSLogDuration, ParametricSurvival, PiecewiseExponential,
                                         Turnbull, conditional_quantiles)
from alphalytica.validation.tournament import pooled_dataset

FAST = "--fast" in sys.argv
REF_DATE = date(2026, 12, 2)
LAST_ONGOING = date(2026, 11, 30)
START_2022 = date(2022, 2, 24)
START_2014 = date(2014, 3, 18)  # UCDP conflict 13243 start_date (Crimea)
SERIES = "russia_ukraine_2022"
HORIZONS = [0.5, 1, 2, 3, 5, 10]
t0 = time.time()
out = {"reference_date": REF_DATE.isoformat(), "last_verified_ongoing": LAST_ONGOING.isoformat()}


def years(a: date, b: date) -> float:
    return (b - a).days / 365.25


def add_years(d: date, y: float) -> str:
    return (pd.Timestamp(d) + pd.Timedelta(days=y * 365.25)).date().isoformat() if np.isfinite(y) else "beyond horizon"


AGE = years(START_2022, LAST_ONGOING)
AGE_2014 = years(START_2014, LAST_ONGOING)
out["age_years"] = AGE
log = lambda *a: print(f"[{time.time() - t0:6.0f}s]", *a, flush=True)

# ------------------------------------------------------------------ 1. evidence + measurement model
obs = as_of(all_observations(), REF_DATE)
ind = independent(obs)
to_frame(obs).to_csv(RESULTS / "evidence_registry.csv", index=False)
prep = prepare(ind)
kw = dict(num_warmup=800, num_samples=600, num_chains=2) if FAST else dict(num_warmup=2000, num_samples=1500, num_chains=4)
mm = MeasurementModel(**kw).fit(prep)
diag = mm.diagnostics()
prior = mm.prior()
latent = mm.latent_summary(prior)
meas = dict(n_reports_total=len(obs), n_independent_used=len(prep.y), instruments=prep.instruments,
            used_obs_ids=prep.obs_ids, divergences=diag["divergences"], max_rhat=diag["max_rhat"],
            min_ess_bulk=diag["min_ess_bulk"], parameter_summary=json.loads(diag["summary"].to_json(orient="index")),
            latent=latent, biases=mm.bias_summary(),
            evi_gct=gsa.information_value(mm, -1, 0), evi_refugees=gsa.information_value(mm, -1, 2))
share_post = mm.samples_["share_occupied0"]
share_prior = prior["share_occupied0"]
meas["identifiability"] = dict(
    share_occupied0=dict(prior_mean=float(share_prior.mean()), prior_sd=float(share_prior.std()),
                         post_mean=float(share_post.mean()), post_sd=float(share_post.std()),
                         contraction=float(1 - share_post.var() / share_prior.var())),
    drift_P=dict(prior_sd=float(prior["drift_P"].std()), post_mean=float(mm.samples_["drift_P"].mean()),
                 post_sd=float(mm.samples_["drift_P"].std()),
                 contraction=float(1 - mm.samples_["drift_P"].var() / prior["drift_P"].var())))
# leave-one-instrument-out
loo = []
for inst in prep.instruments:
    p2 = prepare(ind, exclude_instruments=(inst,))
    if len(p2.y) < 3:
        continue
    m2 = MeasurementModel(num_warmup=600, num_samples=500, num_chains=2, seed=3).fit(p2)
    last = m2.latent_summary()[-1]
    loo.append(dict(excluded=inst, R_gct_median=last["R_gct_median"], R_gct_q05=last["R_gct_q05"],
                    R_gct_q95=last["R_gct_q95"], A_abroad_median=last["A_abroad_median"],
                    total_in_territory_median=last["total_in_territory_median"]))
meas["leave_one_instrument_out"] = loo
(RESULTS / "measurement.json").write_text(json.dumps(meas, indent=1, default=float))
log("measurement done", diag["divergences"], round(diag["max_rhat"], 3))

# ------------------------------------------------------------------ 2. regimes
reg = MS.evaluate()
seqs = MS.conflict_sequences()
dm = MS.DurationMarkov().fit(MS.transitions(seqs))
reg["war_exit_profile"] = MS.war_exit_profile(dm, 12).to_dict(orient="records")
reg["recurrence_profile"] = MS.recurrence_profile(dm, 15).to_dict(orient="records")
reg["russia_ukraine_years_at_war_in_ucdp"] = sum(1 for y, s in seqs[13243] if s == "W")
inter_ids = {13243}
(RESULTS / "regimes.json").write_text(json.dumps(reg, indent=1, default=float))
log("regimes done")

# ------------------------------------------------------------------ 3. survival forecasts
full = pooled_dataset()
ru_idx = full.index[full.war_id == "UCDP-13243-2022-02-24"][0]
train = full.copy()
train.loc[ru_idx, "dur_lower"] = AGE  # evidence: still ongoing on 2026-11-30
train.loc[ru_idx, "dur_upper"] = np.inf
st = Standardiser().fit(train)
X = st.transform(train)
d = to_survdata(train, X)
x_ru = X[[train.index.get_loc(ru_idx)]]
era = np.array([ERAS.index(e) for e in train.era])
summ = pd.read_csv(RESULTS / "tournament_summary.csv")
pooled_cond = summ[(summ.dataset == "pooled_cow_ucdp") & (summ.kind == "conditional")].set_index("model")
pooled_onset = summ[(summ.dataset == "pooled_cow_ucdp") & (summ.kind == "onset")].set_index("model")
parametric = ["exponential", "weibull", "lognormal", "loglogistic", "exponential+X", "weibull+X", "lognormal+X"]
ranked = pooled_cond.loc[[m for m in parametric if m in pooled_cond.index]].mean_log_score.sort_values(ascending=False)
headline_name = ranked.index[0]
overall_best = pooled_cond.mean_log_score.idxmax()
log("headline model from tournament:", headline_name, "overall best conditional:", overall_best)


def make(name):
    fam, _, xx = name.partition("+")
    return ParametricSurvival(fam, use_covariates=bool(xx))


rng = np.random.default_rng(7)
forecasts = {}
fitted = {}
for name in parametric + ["pwexp", "reference_class", "cox_ph+X", "ols_log_duration+X"]:
    if name in parametric:
        m = make(name).fit(d)
    elif name == "pwexp":
        m = PiecewiseExponential(use_covariates=False).fit(d)
    elif name == "reference_class":
        m = Turnbull().fit(d)
    elif name == "cox_ph+X":
        m = CoxPH().fit(d)
    else:
        m = OLSLogDuration().fit(d)
    fitted[name] = m
    kw = dict(n_draws=400, rng=rng) if isinstance(m, ParametricSurvival) else {}
    S = m.survival(AGE + np.array(HORIZONS), x_ru, entry=np.array([AGE]), **kw)[0]
    q = conditional_quantiles(m, x_ru[0], AGE, n_draws=200 if isinstance(m, ParametricSurvival) else 0, rng=rng)
    forecasts[name] = dict(p_end_within={str(h): float(1 - s) for h, s in zip(HORIZONS, S)},
                           remaining_years_quantiles={str(k): (v - AGE if np.isfinite(v) else None) for k, v in q.items()},
                           end_date_quantiles={str(k): add_years(START_2022, v) for k, v in q.items()},
                           tournament_conditional_log_score=float(pooled_cond.mean_log_score.get(name, np.nan)),
                           tournament_onset_log_score=float(pooled_onset.mean_log_score.get(name, np.nan)))
    if isinstance(m, ParametricSurvival):
        forecasts[name]["params"] = m.params_.tolist()
        forecasts[name]["param_sd"] = np.sqrt(np.diag(m.cov_)).tolist()
log("frequentist forecasts done")

# Bayesian competing risks (+ cause-specific incidence) and prior sensitivity
bkw = dict(num_warmup=600, num_samples=500, num_chains=2) if FAST else dict(num_warmup=1500, num_samples=1500, num_chains=4)
bcr = BayesCompetingRisk(target_accept=0.95, **bkw).fit(d, era)
bd = bcr.diagnostics()
S_b = bcr.survival(AGE + np.array(HORIZONS), x_ru, entry=np.array([AGE]), era=np.array([2]))[0]
cif = bcr.cumulative_incidence(AGE + np.array(HORIZONS), x_ru[0], entry=AGE)
pp = bcr.prior_predictive(d, era, n=2000)
# implied prior median total duration for a war with average covariates (x = 0), all causes
grid = np.exp(np.linspace(np.log(1 / 365), np.log(200), 400))
k = np.exp(pp["log_shape"])
Htot = ((grid[None, :, None] / np.exp(pp["alpha"])[:, None, :]) ** k[:, None, :]).sum(-1)
prior_median = grid[np.argmax(Htot >= np.log(2), axis=1)]
forecasts["bayes_cr_weibull+X"] = dict(
    p_end_within={str(h): float(1 - s) for h, s in zip(HORIZONS, S_b)},
    p_end_within_ci90={str(h): [float(np.quantile(1 - bcr.last_survival_draws_[:, 0, i], 0.05)),
                                float(np.quantile(1 - bcr.last_survival_draws_[:, 0, i], 0.95))]
                       for i, h in enumerate(HORIZONS)},
    cause_specific_incidence={c: {str(h): float(cif[:, j, i].mean()) for i, h in enumerate(HORIZONS)}
                              for j, c in enumerate(CAUSES)},
    diagnostics=dict(divergences=bd["divergences"], max_rhat=bd["max_rhat"], min_ess_bulk=bd["min_ess_bulk"],
                     summary=json.loads(bd["summary"].to_json(orient="index"))),
    prior_predictive_median_duration_years=dict(q05=float(np.quantile(prior_median, 0.05)),
                                                q50=float(np.median(prior_median)),
                                                q95=float(np.quantile(prior_median, 0.95))),
    tournament_conditional_log_score=float(pooled_cond.mean_log_score.get("bayes_cr_weibull+X", np.nan)))
prior_sens = {}
for pv, pri in PRIOR_VARIANTS.items():
    if pv == "default":
        prior_sens[pv] = forecasts["bayes_cr_weibull+X"]["p_end_within"]
        continue
    b2 = BayesCompetingRisk(target_accept=0.95, priors=pri, num_warmup=600, num_samples=500, num_chains=2, seed=5).fit(d, era)
    S2 = b2.survival(AGE + np.array(HORIZONS), x_ru, entry=np.array([AGE]), era=np.array([2]))[0]
    prior_sens[pv] = {str(h): float(1 - s) for h, s in zip(HORIZONS, S2)}
log("bayes done", bd["divergences"], round(bd["max_rhat"], 3))

# Specification sensitivity: 2014 start date; UCDP-only reference class
spec = {}
hm = make(headline_name)
for label, age in [("start_2022-02-24", AGE), ("start_2014-03-18", AGE_2014)]:
    tr = train.copy()
    tr.loc[ru_idx, "dur_lower"] = age
    s2 = Standardiser().fit(tr)
    X2 = s2.transform(tr)
    m2 = make(headline_name).fit(to_survdata(tr, X2))
    xr = X2[[tr.index.get_loc(ru_idx)]]
    S2 = m2.survival(age + np.array(HORIZONS), xr, entry=np.array([age]), n_draws=400, rng=rng)[0]
    spec[label] = {str(h): float(1 - s) for h, s in zip(HORIZONS, S2)}
from alphalytica.validation.tournament import ucdp_dataset

u = ucdp_dataset()
ui = u.index[u.war_id == "UCDP-13243-2022-02-24"][0]
u.loc[ui, "dur_lower"] = AGE
s3 = Standardiser().fit(u)
X3 = s3.transform(u)
m3 = make(headline_name).fit(to_survdata(u, X3))
S3 = m3.survival(AGE + np.array(HORIZONS), X3[[u.index.get_loc(ui)]], entry=np.array([AGE]), n_draws=400, rng=rng)[0]
spec["reference_class_ucdp_1946_2024_only"] = {str(h): float(1 - s) for h, s in zip(HORIZONS, S3)}
log("specification sensitivity done")

# Historical analogues: wars in the database that reached the current age
long_wars = full[(full.dur_lower >= AGE) | ((full.dur_upper >= AGE) & np.isinf(full.dur_upper))]
analogues = full[(full.dur_upper > AGE) & (full.war_id != "UCDP-13243-2022-02-24")]
out["reference_class_at_current_age"] = dict(
    n_wars_in_database=int(len(full)),
    n_wars_lasting_at_least_age_certain=int((full.dur_lower >= AGE).sum()),
    n_wars_possibly_lasting_age=int(len(analogues)),
    wars=analogues[["war_id", "start_year", "end_year", "dur_lower", "dur_upper", "cause"]].to_dict(orient="records"))

out["headline_model"] = headline_name
out["headline_selection_rule"] = ("Parametric family with the best mean out-of-sample log score on conditional "
                                  "forecasts (wars already running) in the pooled tournament.")
out["overall_best_conditional_model"] = overall_best
out["forecasts"] = forecasts
out["prior_sensitivity_bayes_cr"] = prior_sens
out["specification_sensitivity"] = spec
out["validation_status"] = ("Headline model family validated by rolling-origin tournament on 1880-2004 "
                            "origins; the Russia-Ukraine case itself is not yet resolved, so this forecast is unscored.")

# ------------------------------------------------------------------ 4. sequential replay into the ledger
m_head = fitted[headline_name]
pre = train[train.start_year < 2022].copy()  # information available before the war began
st_pre = Standardiser().fit(pre)
m_pre = make(headline_name).fit(to_survdata(pre, st_pre.transform(pre)))
x_pre = st_pre.transform(train.loc[[ru_idx]])
seq = SequentialSurvival(m_pre.log_survival, x_pre)
draws = m_pre.param_draws(1000 if not FAST else 300, np.random.default_rng(1))
state = seq.init(draws, 1 / 365.25)
replay = []
months = pd.date_range("2022-03-24", LAST_ONGOING.isoformat(), freq="MS")
checkpoints = [pd.Timestamp("2022-03-24")] + [m for m in months if m.month in (3, 6, 9, 12)] + [pd.Timestamp(LAST_ONGOING)]
checkpoints = sorted(set(checkpoints))
prev_rec = None
for cp in checkpoints:
    age = years(START_2022, cp.date())
    old = state
    state = seq.observe_alive(state, age, label=f"war ongoing on {cp.date()}")
    fc = seq.forecast(state, np.array([0.5, 1, 2, 3, 5]))
    rq = seq.remaining_quantiles(state)
    rec = dict(
        series=SERIES, forecast_id=f"{SERIES}:{cp.date()}:{headline_name}:v1",
        reference_date=str(cp.date()), model=headline_name, model_trained_on="wars starting before 2022 (pooled COW+UCDP)",
        replay=cp.date() < REF_DATE, information_set=dict(evidence=f"war still running on {cp.date()}",
                                                           raw_data="data/raw/MANIFEST.json"),
        war_age_years=age, p_end_within_years={str(k): v for k, v in fc.items()},
        remaining_years_quantiles={str(k): v for k, v in rq.items()},
        median_end_date=add_years(cp.date(), rq[0.5]), ess=state.ess, n_particles=len(state.theta),
        parameter_shift=seq.parameter_shift(old, state),
        parent_id=prev_rec["forecast_id"] if prev_rec else None,
        explanation=None, validation_status="unresolved")
    if prev_rec:
        dp = {k: rec["p_end_within_years"][k] - prev_rec["p_end_within_years"][k] for k in rec["p_end_within_years"]}
        w_old = prev_rec["remaining_years_quantiles"]["0.9"] - prev_rec["remaining_years_quantiles"]["0.1"]
        w_new = rq[0.9] - rq[0.1]
        rec["explanation"] = dict(
            new_information=f"The war was observed still running at age {age:.2f} years (previously {prev_rec['war_age_years']:.2f}).",
            latent_variables_changed="none (the duration model has no national latent state; see docs/04 section 8)",
            parameters_changed=rec["parameter_shift"],
            forecast_change=dp,
            uncertainty=("increased" if w_new > w_old else "decreased") + f" (80% remaining-duration interval width {w_old:.2f} -> {w_new:.2f} years)",
            main_contributor="survival beyond the previous checkpoint; it is the only observation that enters this model")
    replay.append(rec)
    prev_rec = rec
existing = {r["forecast_id"] for r in ledger.read()}
appended = 0
for rec in replay:
    if rec["forecast_id"] not in existing:
        ledger.append(rec)
        appended += 1
# score replay forecasts whose horizons have resolved (all resolved as 'not ended' so far)
scored = []
for rec in replay:
    for h, p in rec["p_end_within_years"].items():
        resolve = pd.Timestamp(rec["reference_date"]) + pd.Timedelta(days=float(h) * 365.25)
        if resolve.date() <= LAST_ONGOING:
            scored.append(dict(forecast_date=rec["reference_date"], horizon=float(h), p_end=p, outcome=0,
                               brier=p ** 2, log_score=float(np.log(max(1 - p, 1e-9)))))
out["sequential_replay"] = dict(n_checkpoints=len(replay), appended_to_ledger=appended,
                                ledger_problems=ledger.verify(),
                                trajectory=[dict(date=r["reference_date"], age=r["war_age_years"],
                                                 p_end_1y=r["p_end_within_years"]["1.0"],
                                                 p_end_2y=r["p_end_within_years"]["2.0"],
                                                 median_remaining=r["remaining_years_quantiles"]["0.5"],
                                                 q10=r["remaining_years_quantiles"]["0.1"],
                                                 q90=r["remaining_years_quantiles"]["0.9"],
                                                 median_end_date=r["median_end_date"]) for r in replay],
                                resolved_scores=scored,
                                resolved_mean_brier=float(np.mean([s["brier"] for s in scored])) if scored else None)
log("sequential replay done; appended", appended)

# ------------------------------------------------------------------ 5. scenarios
s = mm.samples_
latent_draws = dict(R=np.exp(s["log_R"][:, -1]), O=np.exp(s["log_O"][:, -1]), A=np.exp(s["log_A"][:, -1]),
                    phi=1 / (1 + np.exp(-s["logit_phi"][:, -1])))
pops = initial_populations(latent_draws, 400, np.random.default_rng(2))
base = Baseline(model=m_head, x=x_ru, age0=AGE, draws=m_head.param_draws(4000, np.random.default_rng(3)))
scen = run_scenarios(base, pops, horizons=(0.5, 1, 2, 3, 5), n_paths=1000 if FAST else 4000)
(RESULTS / "scenarios.json").write_text(json.dumps(scen, indent=1, default=float))
log("scenarios done")

# ------------------------------------------------------------------ 6. sensitivity
sens = dict(problem=gsa.PROBLEM)
sens["sobol"] = gsa.sobol(base, pops, N=32 if FAST else 128, n_paths=200 if FAST else 300)
log("sobol done", sens["sobol"]["n_runs"])
sens["morris"] = gsa.morris(base, pops, r=8 if FAST else 20, n_paths=200 if FAST else 300)
sens["tornado"] = gsa.tornado(base, pops, n_paths=500 if FAST else 1500)
# share of variance in P(end<=2y) explained by the empirical baseline vs assumed links
(RESULTS / "sensitivity.json").write_text(json.dumps(sens, indent=1, default=float))
log("sensitivity done")

(RESULTS / "ukraine_forecast.json").write_text(json.dumps(out, indent=1, default=float))
write_manifest("ukraine", inputs=["cow_war_inter.rda", "ucdp_acd.rda", "cow_nmc.rda", "cow_majors.rda", "wb_population.csv"],
               config=dict(reference_date=REF_DATE, last_ongoing=LAST_ONGOING, fast=FAST, headline=headline_name),
               outputs=["ukraine_forecast.json", "measurement.json", "regimes.json", "scenarios.json",
                        "sensitivity.json", "evidence_registry.csv"], seconds=time.time() - t0,
               evidence_registry_hashes={o.obs_id: o.content_hash() for o in obs})
log("done")
