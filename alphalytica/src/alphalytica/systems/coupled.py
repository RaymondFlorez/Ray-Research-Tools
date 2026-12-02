r"""Coupled stochastic national-state simulator (Phases 6-8).

Latent state per path (monthly steps):

* demography  :math:`N_{c,a}`: ``systems.demography`` (age x compartment counts)
* capital     :math:`\log K`: productive capital index (prewar = 0)
* TFP / disruption :math:`\log A_t`: energy and logistics disruption, mean-reverting
* external support :math:`\log S`: external financing index, OU around a regime- and scenario-dependent mean
* cohesion    :math:`c \in (0,1)`: institutional/political cohesion index, Jacobi diffusion
* regime      :math:`Z \in \{\text{attrition}, \text{escalation}, \text{de-escalation}\}`: CTMC

.. math::
    d\log K &= (\iota S^{\eta} - \delta - d_Z)\,dt + \sigma_K dW_K + J_K dN_K \\
    d\log A &= \theta_A(\mu_{A,Z} - \log A)\,dt + \sigma_A dW_A + J_A dN_A \\
    d\log S &= \theta_S(\mu_{S} - \log S)\,dt + \sigma_S dW_S + J_S dN_S \\
    dc &= \kappa(\bar c(Y, S) - c)\,dt + \sigma_c\sqrt{c(1-c)}\,dW_c \\
    \log Y &= \log A + \alpha\log K + (1-\alpha)\log(L / L_0)

The Brownian motions are correlated through a fixed correlation matrix. Jumps are
negative capital/TFP shocks (strike campaigns on energy infrastructure) and
policy shocks to support.

The Jacobi diffusion keeps cohesion inside (0, 1) for the exact process when
:math:`2\kappa\bar c \ge \sigma_c^2` and :math:`2\kappa(1-\bar c) \ge \sigma_c^2`
(Feller-type conditions); the discretised scheme additionally clips to
[1e-6, 1 - 1e-6] and counts how often clipping occurs.

Termination link (ASSUMPTION, NOT ESTIMATED)
--------------------------------------------
Each path's termination hazard is the empirical survival model's conditional
hazard, multiplied by

.. math:: \exp\{\gamma_Z + \gamma_c (0.5 - c) + \gamma_Y\,\Delta\log Y_{12m} + \gamma_S (\log S - \log S_0)\}

The gammas are *not identified by any data in this repository*. Their defaults are
zero (the structural state does not change the hazard), and scenarios that set them
say so. Results that depend on them are conditional on those assumptions and are
labelled so in every output.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from . import demography as D

REGIMES = ("attrition", "escalation", "de_escalation")


@dataclass
class CoupledParams:
    # economy
    alpha: float = 0.35  # capital share (A-ECO-1)
    depreciation: float = 0.05  # per year (A-ECO-2)
    invest_rate: float = 0.06  # gross investment / capital at S = 1 (A-ECO-3)
    support_elasticity: float = 0.3  # eta (A-ECO-4)
    war_damage: dict = field(default_factory=lambda: {"attrition": 0.03, "escalation": 0.08, "de_escalation": 0.0})
    sigma_K: float = 0.02
    jump_rate_K: float = 1.5  # strike-campaign shocks per year (A-ECO-5)
    jump_mean_K: float = -0.01
    theta_A: float = 1.0
    mu_A: dict = field(default_factory=lambda: {"attrition": -0.05, "escalation": -0.12, "de_escalation": 0.0})
    sigma_A: float = 0.03
    jump_rate_A: float = 1.0
    jump_mean_A: float = -0.02
    # external support
    theta_S: float = 0.8
    mu_S: float = 0.0
    sigma_S: float = 0.10
    jump_rate_S: float = 0.3
    jump_sd_S: float = 0.25
    # cohesion
    kappa_c: float = 0.5
    cbar0: float = 0.6
    cbar_dY: float = 0.8  # sensitivity of target cohesion to 12m output growth (A-INS-1)
    cbar_dS: float = 0.2  # sensitivity to support (A-INS-2)
    sigma_c: float = 0.15
    # regime CTMC generator, per year (A-REG-1); rows: from attrition, escalation, de-escalation
    Q: np.ndarray = field(default_factory=lambda: np.array([[-0.45, 0.30, 0.15],
                                                            [0.80, -0.90, 0.10],
                                                            [0.50, 0.10, -0.60]]))
    regime_demography: dict = field(default_factory=lambda: {
        "attrition": {"outflow": 1.0, "return": 1.0, "violence": 1.0, "displacement": 1.0, "territory": 1.0},
        "escalation": {"outflow": 3.0, "return": 0.3, "violence": 3.0, "displacement": 3.0, "territory": 4.0},
        "de_escalation": {"outflow": 0.5, "return": 2.5, "violence": 0.2, "displacement": 0.3, "territory": 0.0},
    })
    corr: np.ndarray = field(default_factory=lambda: np.array([[1.0, 0.5, 0.0, 0.3],
                                                               [0.5, 1.0, 0.0, 0.3],
                                                               [0.0, 0.0, 1.0, 0.2],
                                                               [0.3, 0.3, 0.2, 1.0]]))
    # termination link (assumed, default off)
    gamma_regime: dict = field(default_factory=lambda: {"attrition": 0.0, "escalation": 0.0, "de_escalation": 0.0})
    gamma_c: float = 0.0
    gamma_Y: float = 0.0
    gamma_S: float = 0.0


@dataclass
class SimResult:
    t: np.ndarray
    ended: np.ndarray  # (paths,) bool
    end_time: np.ndarray  # (paths,) years from start of sim, inf if not ended
    regime: np.ndarray  # (paths, steps)
    logY: np.ndarray
    logK: np.ndarray
    logS: np.ndarray
    cohesion: np.ndarray
    pop_gct: np.ndarray
    pop_abroad: np.ndarray
    working_age_gct: np.ndarray
    clipped_cohesion: int
    conservation_error: int


def simulate(params: CoupledParams, base_hazard, init_pop: list[np.ndarray], horizon_years: float = 6.0,
             n_paths: int = 2000, seed: int = 0, demog_params: list | None = None, init_regime: str = "attrition",
             record_every: int = 3) -> SimResult:
    """Simulate ``n_paths`` monthly paths.

    ``base_hazard(t_years) -> array (n_paths,)`` of hazards per year supplies the empirical
    baseline (e.g. one posterior draw of the conditional Weibull hazard per path).
    ``init_pop`` is a list of initial N arrays (one is drawn per path) so measurement
    uncertainty propagates. ``demog_params`` likewise.
    """
    # Separate streams per component so scenarios that change one component (regime rates,
    # migration) do not shift the random numbers of the others: common random numbers hold
    # component by component. Termination uses one Exp(1) threshold per path on the
    # cumulative hazard, which is exact and keeps the end-time draw fixed across scenarios.
    ss = np.random.SeedSequence(seed)
    rng_init, rng_reg, rng_sde, rng_dem, rng_end = (np.random.default_rng(s) for s in ss.spawn(5))
    dt = 1 / 12
    n_steps = int(round(horizon_years / dt))
    L = np.linalg.cholesky(params.corr)
    p = params
    reg = np.full(n_paths, REGIMES.index(init_regime))
    logK, logA, logS = np.zeros(n_paths), np.full(n_paths, p.mu_A[init_regime]), np.full(n_paths, p.mu_S)
    c = np.full(n_paths, p.cbar0)
    pick = rng_init.integers(0, len(init_pop), n_paths)
    N = np.stack([init_pop[i] for i in pick]).astype(np.int64)  # (P, 4, 3)
    dlist = [demog_params[i % len(demog_params)] for i in range(n_paths)] if demog_params else [D.DemographyParams()] * n_paths
    dpar = D.stack_params(dlist)
    L0 = np.maximum((N[:, 0, 1] + N[:, 1, 1]).astype(float), 1.0)
    ended = np.zeros(n_paths, bool)
    end_time = np.full(n_paths, np.inf)
    threshold = rng_end.exponential(1.0, n_paths)
    cumH = np.zeros(n_paths)
    rec = {k: [] for k in ("regime", "logY", "logK", "logS", "c", "gct", "abroad", "wa")}
    Y_hist = []
    clipped = 0
    cons_err = 0
    for k in range(n_steps):
        t = k * dt
        # regime switching (CTMC, first-order in dt)
        rates = p.Q[reg]
        jump_p = -rates[np.arange(n_paths), reg] * dt
        u = rng_reg.random((n_paths, 2))  # fixed number of draws per step
        sw = u[:, 0] < jump_p
        if sw.any():
            probs = np.clip(rates[sw], 0, None)
            probs[np.arange(sw.sum()), reg[sw]] = 0
            cum = np.cumsum(probs / probs.sum(1, keepdims=True), axis=1)
            reg[sw] = np.minimum((u[sw, 1][:, None] > cum).sum(1), 2)
        names = [REGIMES[r] for r in reg]
        z = rng_sde.standard_normal((n_paths, 4)) @ L.T * np.sqrt(dt)
        S_lvl = np.exp(logS)
        dmg = np.array([p.war_damage[nm] for nm in names])
        logK += (p.invest_rate * S_lvl ** p.support_elasticity - p.depreciation - dmg) * dt + p.sigma_K * z[:, 0]
        nK = rng_sde.poisson(p.jump_rate_K * dt, n_paths)
        logK += nK * p.jump_mean_K * np.exp(rng_sde.normal(0, 0.5, n_paths))
        muA = np.array([p.mu_A[nm] for nm in names])
        logA += p.theta_A * (muA - logA) * dt + p.sigma_A * z[:, 1]
        logA += rng_sde.poisson(p.jump_rate_A * dt, n_paths) * p.jump_mean_A
        logS += p.theta_S * (p.mu_S - logS) * dt + p.sigma_S * z[:, 2]
        jS = rng_sde.poisson(p.jump_rate_S * dt, n_paths)
        logS += jS * rng_sde.normal(0, p.jump_sd_S, n_paths)
        # demography (only for paths not yet terminated: after termination the regime is de-escalation)
        eff = np.where(ended, REGIMES.index("de_escalation"), reg)
        keys = ("outflow", "return", "violence", "displacement", "territory")
        scale = {k: np.array([p.regime_demography[REGIMES[r]].get(k, 1.0) for r in range(3)])[eff] for k in keys}
        before = N.sum((1, 2))
        N, b, d = D.step(N, dpar, scale, rng_dem, dt)
        cons_err += int(np.abs(N.sum((1, 2)) - (before + b - d)).sum())
        wa = (N[:, 0, 1] + N[:, 1, 1]).astype(float)
        logY = logA + p.alpha * logK + (1 - p.alpha) * np.log(wa / L0)
        Y_hist.append(logY.copy())
        dY = logY - Y_hist[max(0, len(Y_hist) - 13)]
        cbar = np.clip(p.cbar0 + p.cbar_dY * dY + p.cbar_dS * logS, 0.05, 0.95)
        c += p.kappa_c * (cbar - c) * dt + p.sigma_c * np.sqrt(np.clip(c * (1 - c), 0, None)) * z[:, 3]
        lo, hi = 1e-6, 1 - 1e-6
        clipped += int(((c < lo) | (c > hi)).sum())
        c = np.clip(c, lo, hi)
        # termination
        g = np.array([p.gamma_regime[nm] for nm in names]) + p.gamma_c * (0.5 - c) + p.gamma_Y * dY + p.gamma_S * logS
        h = np.asarray(base_hazard(t), float) * np.exp(g)
        cumH += np.where(ended, 0.0, h * dt)
        newly = (~ended) & (cumH >= threshold)
        end_time[newly] = t + dt
        ended |= newly
        if k % record_every == 0:
            rec["regime"].append(reg.copy()); rec["logY"].append(logY.copy()); rec["logK"].append(logK.copy())
            rec["logS"].append(logS.copy()); rec["c"].append(c.copy())
            rec["gct"].append(N[:, :2].sum((1, 2)))
            rec["abroad"].append(N[:, 3].sum(1))
            rec["wa"].append(wa.copy())
    arr = {k: np.stack(v, 1) for k, v in rec.items()}
    return SimResult(t=np.arange(0, n_steps, record_every) * dt, ended=ended, end_time=end_time,
                     regime=arr["regime"], logY=arr["logY"], logK=arr["logK"], logS=arr["logS"],
                     cohesion=arr["c"], pop_gct=arr["gct"], pop_abroad=arr["abroad"],
                     working_age_gct=arr["wa"], clipped_cohesion=clipped, conservation_error=int(cons_err))


def with_overrides(p: CoupledParams, **kw) -> CoupledParams:
    """Return a copy with dotted/dict overrides, e.g. war_damage={'attrition': 0.05}."""
    out = replace(p)
    for k, v in kw.items():
        cur = getattr(out, k)
        if isinstance(cur, dict) and isinstance(v, dict):
            merged = dict(cur)
            for kk, vv in v.items():
                merged[kk] = {**merged[kk], **vv} if isinstance(merged.get(kk), dict) and isinstance(vv, dict) else vv
            setattr(out, k, merged)
        else:
            setattr(out, k, np.array(v) if isinstance(cur, np.ndarray) else v)
    return out
