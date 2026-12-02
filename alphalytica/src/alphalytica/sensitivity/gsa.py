"""Global sensitivity and uncertainty analysis.

* Sobol first-order and total indices (Saltelli sampling, SALib) and Morris
  elementary effects on the coupled simulator's outputs.
* One-at-a-time tornado ranges.
* Expected information value of one additional observation per measurement
  instrument, by linear-Gaussian preposterior analysis on the log scale:
  posterior variance after one more report from instrument s is
  ``1 / (1/v + 1/(noise_s^2 + Var_post(b_s)))``. Instruments whose bias is still
  uncertain are worth less, which is the point of the bias model.

Outputs are computed with common random numbers across parameter settings so
index estimates are not dominated by Monte Carlo noise. Bootstrap confidence
intervals for Sobol indices come from SALib.
"""

from __future__ import annotations

import numpy as np
from SALib.analyze import morris as morris_an
from SALib.analyze import sobol as sobol_an
from SALib.sample import morris as morris_sp
from SALib.sample import sobol as sobol_sp

from ..systems import coupled as C
from ..systems import demography as D

# Parameter ranges for the sensitivity study. Survival parameters are expressed as
# shifts of the posterior draw (in posterior standard deviations) so the study covers
# both epistemic uncertainty in the empirical baseline and the structural assumptions.
PROBLEM = {
    "num_vars": 11,
    "names": ["surv_scale_shift_sd", "surv_shape_shift_sd", "gamma_c", "gamma_S", "gamma_deesc",
              "q_att_to_deesc", "war_damage_att", "mu_S", "out_refugee_x", "refugee_return_x", "cbar0"],
    "bounds": [[-2, 2], [-2, 2], [0, 2], [-2, 0], [0, 1.6],
               [0.05, 0.6], [0.0, 0.08], [-0.7, 0.4], [0.3, 3.0], [0.3, 3.0], [0.35, 0.75]],
}


def _params_from_row(row):
    d = dict(zip(PROBLEM["names"], row))
    Q = np.array([[-(0.30 + d["q_att_to_deesc"]), 0.30, d["q_att_to_deesc"]],
                  [0.80, -0.90, 0.10],
                  [0.50, 0.10, -0.60]])
    p = C.with_overrides(C.CoupledParams(), gamma_c=d["gamma_c"], gamma_S=d["gamma_S"],
                         gamma_regime={"de_escalation": d["gamma_deesc"]}, Q=Q,
                         war_damage={"attrition": d["war_damage_att"]}, mu_S=d["mu_S"], cbar0=d["cbar0"])
    return d, p


def simulator_outputs(rows: np.ndarray, baseline, init_pops, n_paths=300, horizon_years=3.0, seed=11):
    """Run the simulator for each parameter row; returns dict of output arrays."""
    from ..survival.models import log_survival_np

    m = baseline.model
    mean = m.params_
    sd = np.sqrt(np.diag(m.cov_))
    outs = {"p_end_1y": [], "p_end_2y": [], "pop_gct_3y": [], "output_3y": [], "cohesion_3y": []}
    for row in rows:
        d, p = _params_from_row(row)
        rng = np.random.default_rng(seed)
        th = m.param_draws(n_paths, rng)
        th[:, 0] += d["surv_scale_shift_sd"] * sd[0]
        if th.shape[1] > 1:
            th[:, -1] += d["surv_shape_shift_sd"] * sd[-1]
        dt = 1 / 12
        n_steps = int(round(horizon_years / dt))
        ages = baseline.age0 + np.arange(n_steps + 1) * dt
        sh = th[:, -1] if th.shape[1] > 1 else np.zeros(n_paths)
        lS = log_survival_np(m.family, ages[None, :], th[:, 0][:, None], sh[:, None])
        H = np.maximum(-np.diff(lS, axis=1) / dt, 0)
        base = D.DemographyParams()
        dp = D.DemographyParams(out_refugee=base.out_refugee * d["out_refugee_x"],
                                refugee_return=base.refugee_return * d["refugee_return_x"])
        r = C.simulate(p, lambda t: H[:, min(int(round(t / dt)), H.shape[1] - 1)], init_pops,
                       horizon_years=horizon_years, n_paths=n_paths, seed=seed, demog_params=[dp])
        outs["p_end_1y"].append(np.mean(r.end_time <= 1))
        outs["p_end_2y"].append(np.mean(r.end_time <= 2))
        outs["pop_gct_3y"].append(np.mean(r.pop_gct[:, -1]) / 1e6)
        outs["output_3y"].append(np.mean(np.exp(r.logY[:, -1])))
        outs["cohesion_3y"].append(np.mean(r.cohesion[:, -1]))
    return {k: np.array(v) for k, v in outs.items()}


def sobol(baseline, init_pops, N=128, n_paths=300, seed=0):
    X = sobol_sp.sample(PROBLEM, N, calc_second_order=False, seed=seed)
    Y = simulator_outputs(X, baseline, init_pops, n_paths=n_paths)
    res = {}
    for k, y in Y.items():
        if np.std(y) == 0:
            continue
        si = sobol_an.analyze(PROBLEM, y, calc_second_order=False, seed=seed)
        res[k] = [dict(param=n, S1=float(si["S1"][i]), S1_conf=float(si["S1_conf"][i]),
                       ST=float(si["ST"][i]), ST_conf=float(si["ST_conf"][i]))
                  for i, n in enumerate(PROBLEM["names"])]
    return dict(n_runs=len(X), N=N, n_paths=n_paths, indices=res)


def morris(baseline, init_pops, r=20, n_paths=300, seed=0):
    X = morris_sp.sample(PROBLEM, r, num_levels=4, seed=seed)
    Y = simulator_outputs(X, baseline, init_pops, n_paths=n_paths)
    res = {}
    for k, y in Y.items():
        mi = morris_an.analyze(PROBLEM, X, y, num_levels=4, seed=seed)
        res[k] = [dict(param=n, mu_star=float(mi["mu_star"][i]), sigma=float(mi["sigma"][i]),
                       mu_star_conf=float(mi["mu_star_conf"][i])) for i, n in enumerate(PROBLEM["names"])]
    return dict(n_runs=len(X), trajectories=r, indices=res)


def tornado(baseline, init_pops, output="p_end_2y", n_paths=1500):
    """One-at-a-time: each parameter at its lower and upper bound, others at the default point."""
    names = PROBLEM["names"]
    default = np.array([0, 0, 0, 0, 0, 0.15, 0.03, 0.0, 1.0, 1.0, 0.6])
    base_y = simulator_outputs(default[None], baseline, init_pops, n_paths=n_paths)[output][0]
    rows = []
    for i, (lo, hi) in enumerate(PROBLEM["bounds"]):
        a, b = default.copy(), default.copy()
        a[i], b[i] = lo, hi
        y = simulator_outputs(np.stack([a, b]), baseline, init_pops, n_paths=n_paths)[output]
        rows.append(dict(param=names[i], low_value=lo, high_value=hi, output_at_low=float(y[0]),
                         output_at_high=float(y[1]), swing=float(abs(y[1] - y[0]))))
    rows.sort(key=lambda r: -r["swing"])
    return dict(output=output, baseline=float(base_y), rows=rows)


def information_value(mm, quarter: int = -1, variable_kind: int = 0) -> list[dict]:
    """Expected reduction in posterior sd of log(latent) from one more report per instrument."""
    s = mm.samples_
    keys = {0: "log_R", 2: "log_A"}
    v = float(np.var(s[keys.get(variable_kind, "log_R")][:, quarter]))
    b = s["bias_scaled"]
    out = []
    for i, name in enumerate(mm.p_.instruments):
        rows = (mm.p_.inst == i) & (mm.p_.kind == variable_kind)
        if not rows.any():  # instrument does not measure this quantity directly
            continue
        noise = float(mm.p_.noise_sd[rows].max())
        eff = noise ** 2 + float(np.var(b[:, i]))
        v_new = 1 / (1 / v + 1 / eff)
        out.append(dict(instrument=name, measures=int(mm.p_.kind[rows][0]), posterior_sd_now=float(np.sqrt(v)),
                        posterior_sd_after=float(np.sqrt(v_new)),
                        sd_reduction_pct=float(100 * (1 - np.sqrt(v_new / v)))))
    out.sort(key=lambda r: -r["sd_reduction_pct"])
    return out
