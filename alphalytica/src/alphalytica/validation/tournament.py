"""Rolling-origin forecasting tournament.

Protocol
--------
For each origin year tau (1 January):

1. Training data = ``truncate_at(full, tau)``: wars that started before tau, with any
   war still running at tau right-censored at the age provably reached. Covariate
   scaling is fitted on these rows only.
2. Every model is refitted from scratch on that training set.
3. Two test sets, scored separately:
   * onset forecasts: wars starting in [tau, next tau), forecast from day 0;
   * conditional forecasts: wars running at tau, forecast given survival to their
     age at tau. This is the situation of the Russia-Ukraine forecast.
4. Outcomes are taken from the full dataset, which itself stops at its coverage
   end, so a test war still running at coverage end stays censored.

Nothing after tau enters a forecast made at tau. ``tests/test_leakage.py`` checks
this by perturbing post-origin data and confirming the forecasts do not move.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..history.build import build_cow, build_ucdp
from ..survival import metrics as M
from ..survival.bayes_cr import ERAS, BayesCompetingRisk
from ..survival.design import Standardiser, to_survdata, truncate_at
from ..survival.models import (CoxPH, MeanDuration, OLSLogDuration, ParametricSurvival, PiecewiseExponential,
                               Turnbull)

GRID = np.concatenate([np.arange(0, 2, 1 / 365.25), np.arange(2, 60, 1 / 52)])
HORIZONS = (0.25, 0.5, 1.0, 2.0, 5.0)


def model_zoo(include_bayes: bool = True, bayes_kw: dict | None = None):
    zoo = {
        "mean_duration_point": lambda: MeanDuration(),
        "reference_class": lambda: Turnbull(),
        "exponential": lambda: ParametricSurvival("exponential", use_covariates=False),
        "weibull": lambda: ParametricSurvival("weibull", use_covariates=False),
        "lognormal": lambda: ParametricSurvival("lognormal", use_covariates=False),
        "loglogistic": lambda: ParametricSurvival("loglogistic", use_covariates=False),
        "pwexp": lambda: PiecewiseExponential(use_covariates=False),
        "ols_log_duration+X": lambda: OLSLogDuration(),
        "exponential+X": lambda: ParametricSurvival("exponential"),
        "weibull+X": lambda: ParametricSurvival("weibull"),
        "lognormal+X": lambda: ParametricSurvival("lognormal"),
        "cox_ph+X": lambda: CoxPH(),
    }
    if include_bayes:
        kw = dict(num_warmup=600, num_samples=600, num_chains=2, target_accept=0.95) | (bayes_kw or {})
        zoo["bayes_cr_weibull+X"] = lambda: BayesCompetingRisk(**kw)
    return zoo


def pooled_dataset() -> pd.DataFrame:
    """COW wars 1816-2003 plus UCDP war-level interstate episodes starting 2004 or later.

    The two sources share the 1,000-death war threshold. UCDP rows are added only
    after COW coverage ends, so no war appears twice.
    """
    cow = build_cow()
    ucdp = build_ucdp(war_level_only=True)
    recent = ucdp[ucdp.start_year >= 2004]
    return pd.concat([cow, recent], ignore_index=True, sort=False)


def ucdp_dataset() -> pd.DataFrame:
    return build_ucdp(war_level_only=True).reset_index(drop=True)


def _age_at(row, origin):
    d = row.start_date
    if d is not None and not pd.isna(d):
        return origin - (d.year + (d.timetuple().tm_yday - 1) / 365.25)
    return max(origin - row.start_year - 1, 0.0)


def _predict(model, Xte, entry, era_te, grid=GRID):
    if isinstance(model, BayesCompetingRisk):
        return model.survival(grid, Xte, n_draws=300, entry=entry, era=era_te)
    if isinstance(model, ParametricSurvival):
        return model.survival(grid, Xte, n_draws=200, rng=np.random.default_rng(0), entry=entry)
    return model.survival(grid, Xte, entry=entry)


@dataclass
class TournamentResult:
    rows: pd.DataFrame
    fit_log: pd.DataFrame


def run(full: pd.DataFrame, origins: list[int], zoo: dict, min_train_events: int = 15,
        dataset_name: str = "pooled", verbose: bool = True) -> TournamentResult:
    rows, fitlog = [], []
    for oi, origin in enumerate(origins):
        nxt = origins[oi + 1] if oi + 1 < len(origins) else 10_000
        train = truncate_at(full, origin)
        n_events = int((~np.isinf(train.dur_upper)).sum())
        if n_events < min_train_events:
            continue
        onset = full[(full.start_year >= origin) & (full.start_year < nxt)].copy()
        onset["entry"], onset["as_of_year"] = 0.0, origin
        # Conditional cases: every war running on 1 January of each year in [origin, next origin),
        # scored with the model fitted at `origin` (uses less information than was available: conservative).
        conds = []
        for y in range(origin, min(nxt, int(full.start_year.max()) + 2)):
            run_y = truncate_at(full, y)
            c = full.loc[run_y.index[run_y.truncated_at_origin]].copy()
            if len(c):
                c["entry"] = [_age_at(r, y) for r in c.itertuples()]
                c["as_of_year"] = y
                conds.append(c)
        cond = pd.concat(conds) if conds else full.iloc[:0].assign(entry=[], as_of_year=[])
        test = pd.concat([onset.assign(kind="onset"), cond.assign(kind="conditional")])
        if not len(test):
            continue
        st = Standardiser().fit(train)
        dtr = to_survdata(train, st.transform(train))
        Xte = st.transform(test)
        era_tr = np.array([ERAS.index(e) for e in train.era])
        era_te = np.array([ERAS.index(e) for e in test.era])
        entry = test.entry.to_numpy(float)
        lo, up = test.dur_lower.to_numpy(float), test.dur_upper.to_numpy(float)
        wl, wu = M.outcome_window(lo, up)
        extra = np.concatenate([wl, wu[np.isfinite(wu)], np.maximum(wl, entry), entry,
                                *[entry + h for h in HORIZONS]])
        grid = np.unique(np.concatenate([GRID, extra]))  # exact evaluation at every scored time
        for name, make in zoo.items():
            t0 = time.time()
            m = make()
            try:
                m.fit(dtr, era_tr) if isinstance(m, BayesCompetingRisk) else m.fit(dtr)
                S = _predict(m, Xte, entry, era_te, grid)
                status = "ok"
            except Exception as e:  # a failed fit is a result, not a crash
                status = f"failed: {type(e).__name__}: {e}"[:200]
                S = None
            diag = {}
            if isinstance(m, BayesCompetingRisk) and status == "ok":
                dg = m.diagnostics()
                diag = dict(divergences=dg["divergences"], max_rhat=dg["max_rhat"], min_ess=dg["min_ess_bulk"])
            fitlog.append(dict(dataset=dataset_name, origin=origin, model=name, n_train=len(train),
                               n_train_events=n_events, n_test=len(test), seconds=round(time.time() - t0, 2),
                               status=status, converged=getattr(m, "converged_", None), **diag))
            if verbose:
                print(f"[{dataset_name} {origin}] {name:22s} {status} {time.time() - t0:5.1f}s", flush=True)
            if S is None:
                continue
            ls = M.log_score(grid, S, entry, lo, up)
            cov80, w80 = M.coverage(grid, S, entry, lo, up, 0.8)
            cov50, w50 = M.coverage(grid, S, entry, lo, up, 0.5)
            pl, pu = M.pit_bounds(grid, S, entry, lo, up)
            med = M.quantile_from_curve(grid, S, 0.5)
            brs = {f"brier_{h}": M.brier(grid, S, entry, lo, up, h)[0] for h in HORIZONS}
            pend = {f"p_end_{h}": 1 - M._interp_S(grid, S, entry + h) for h in HORIZONS}
            for i, r in enumerate(test.itertuples()):
                rows.append(dict(dataset=dataset_name, origin=origin, as_of_year=r.as_of_year, model=name,
                                 war_id=r.war_id, kind=r.kind, pit_lo=pl[i], pit_hi=pu[i],
                                 start_year=r.start_year, entry=entry[i], lower=lo[i], upper=up[i],
                                 log_score=ls[i], cov80=cov80[i], width80=w80[i], cov50=cov50[i], width50=w50[i],
                                 pred_median=med[i], **{k: v[i] for k, v in brs.items()},
                                 **{k: v[i] for k, v in pend.items()}))
    return TournamentResult(pd.DataFrame(rows), pd.DataFrame(fitlog))


def summarise(rows: pd.DataFrame) -> pd.DataFrame:
    out = []
    for (ds, kind, model), g in rows.groupby(["dataset", "kind", "model"]):
        bcols = [c for c in g.columns if c.startswith("brier_")]
        rec = dict(dataset=ds, kind=kind, model=model, n=len(g),
                   mean_log_score=g.log_score.mean() if model != "mean_duration_point" else np.nan,
                   ibs=np.nanmean(g[bcols].to_numpy()),
                   n_wars=g.war_id.nunique(),
                   cov80=np.nanmean(g.cov80), cov80_n=int(g.cov80.notna().sum()),
                   cov50=np.nanmean(g.cov50), width80_median=float(np.nanmedian(g.width80.replace(np.inf, np.nan))))
        for c in bcols:
            rec[c] = np.nanmean(g[c])
            rec[c + "_n"] = int(g[c].notna().sum())
        if kind == "onset":
            rec["c_index"], rec["c_pairs"] = M.c_index(g.pred_median.to_numpy(), g.lower.to_numpy(), g.upper.to_numpy())
        out.append(rec)
    return pd.DataFrame(out).sort_values(["dataset", "kind", "mean_log_score"], ascending=[True, True, False])


def paired_bootstrap(rows: pd.DataFrame, a: str, b: str, kind: str = "onset", n_boot: int = 5000, seed: int = 0):
    """Bootstrap CI for mean log-score difference a - b over the same test wars."""
    key = ["dataset", "origin", "as_of_year", "war_id"]
    ga = rows[(rows.model == a) & (rows.kind == kind)].set_index(key).log_score
    gb = rows[(rows.model == b) & (rows.kind == kind)].set_index(key).log_score
    diff = (ga - gb).dropna().reset_index()
    # Cluster bootstrap by war: conditional rows for one war in successive years are not independent.
    per_war = diff.groupby("war_id").log_score.agg(["sum", "count"])
    s_, c_ = per_war["sum"].to_numpy(), per_war["count"].to_numpy()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(s_), size=(n_boot, len(s_)))
    boots = s_[idx].sum(1) / c_[idx].sum(1)
    d = diff.log_score.to_numpy()
    return dict(a=a, b=b, kind=kind, n=len(d), n_wars=len(s_), mean_diff=float(d.mean()),
                ci95=(float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))),
                p_a_better=float((boots > 0).mean()))
