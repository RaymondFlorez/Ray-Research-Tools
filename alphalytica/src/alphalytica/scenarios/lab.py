"""Conditional scenario laboratory.

``run_scenarios`` takes the empirical baseline (posterior draws of a parametric
survival model, conditioned on the war's current age) and the measurement-model
posterior (initial population compartments), then runs the coupled simulator
once per scenario with common random numbers (same seed), so scenario
differences are not Monte Carlo noise.

Output per scenario: conditional P(end within h), median and 80% interval of
remaining duration, end-state demographic/economic summaries, MC standard
errors, and a list of the overrides and links that differ from the baseline.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import yaml

from ..paths import SCENARIO_SPECS
from ..sde.integrators import mc_summary
from ..systems import coupled as C
from ..systems import demography as D


def load_specs():
    return yaml.safe_load((SCENARIO_SPECS / "scenarios.yaml").read_text())


@dataclass
class Baseline:
    """Per-path hazard functions from posterior parameter draws of the selected survival model."""

    model: object  # ParametricSurvival
    x: np.ndarray
    age0: float
    draws: np.ndarray

    def hazard_matrix(self, n_paths: int, rng: np.random.Generator, horizon_years: float, dt: float = 1 / 12):
        """(n_paths, n_steps) monthly-average hazards, one posterior draw per path."""
        from ..survival.models import log_survival_np

        idx = rng.integers(0, len(self.draws), n_paths)
        th = self.draws[idx]
        p = np.atleast_2d(self.x).shape[1] if self.model.use_covariates else 0
        b0, beta, sh = th[:, 0], th[:, 1:1 + p], th[:, 1 + p:]
        eta = b0 + (beta @ np.atleast_2d(self.x)[0] if p else 0.0)
        shp = sh[:, 0] if sh.shape[1] else np.zeros(n_paths)
        n_steps = int(round(horizon_years / dt))
        ages = self.age0 + np.arange(n_steps + 1) * dt
        lS = log_survival_np(self.model.family, ages[None, :], eta[:, None], shp[:, None])
        return np.maximum(-(np.diff(lS, axis=1)) / dt, 0.0)

    def hazard_fn(self, n_paths: int, rng: np.random.Generator, horizon_years: float = 10.0, dt: float = 1 / 12):
        H = self.hazard_matrix(n_paths, rng, horizon_years, dt)
        return lambda t: H[:, min(int(round(t / dt)), H.shape[1] - 1)]


def initial_populations(latent_draws: dict, n: int, rng) -> list[np.ndarray]:
    """Draw initial age x compartment states from the measurement posterior (last quarter)."""
    R, O, A, phi = (latent_draws[k] for k in ("R", "O", "A", "phi"))
    idx = rng.integers(0, len(R), n)
    return [D.initial_state(R[i] * 1e6, O[i] * 1e6, A[i] * 1e6, R[i] * phi[i] * 1e6) for i in idx]


def apply_spec(spec: dict) -> C.CoupledParams:
    p = C.with_overrides(C.CoupledParams(), **(spec.get("overrides") or {}))
    return C.with_overrides(p, **(spec.get("termination_link") or {}))


def run_scenarios(baseline: Baseline, init_pops: list[np.ndarray], horizons=(0.5, 1, 2, 3, 5),
                  n_paths: int = 4000, horizon_years: float = 8.0, seed: int = 0, specs=None,
                  demog_cv: float = 0.3) -> list[dict]:
    specs = specs or load_specs()
    out = []
    for spec in specs:
        rng = np.random.default_rng(seed)  # common random numbers across scenarios
        params = apply_spec(spec)
        hz = baseline.hazard_fn(n_paths, rng, horizon_years)
        dpars = [D.sample_params(rng, cv=demog_cv) for _ in range(256)]
        r = C.simulate(params, hz, init_pops, horizon_years=horizon_years, n_paths=n_paths, seed=seed,
                       demog_params=dpars)
        et = r.end_time
        rec = dict(id=spec["id"], title=spec["title"], assumptions=spec["assumptions"].strip(),
                   evidence=spec["evidence"].strip() if isinstance(spec["evidence"], str) else spec["evidence"],
                   overrides=spec.get("overrides") or {}, termination_link=spec.get("termination_link") or {},
                   link_assumed=bool(spec.get("termination_link")), n_paths=n_paths,
                   conservation_error=r.conservation_error, cohesion_clips=r.clipped_cohesion)
        for h in horizons:
            p = float(np.mean(et <= h))
            rec[f"p_end_{h}y"] = p
            rec[f"p_end_{h}y_mcse"] = float(np.sqrt(p * (1 - p) / n_paths))
        finite = np.where(np.isinf(et), horizon_years + 1, et)
        for q in (0.1, 0.5, 0.9):
            v = float(np.quantile(finite, q))
            rec[f"remaining_q{q}"] = v if v <= horizon_years else float("inf")
        k3 = min(int(round(3 / (r.t[1] - r.t[0]))), r.pop_gct.shape[1] - 1)
        rec["pop_gct_3y"] = mc_summary(r.pop_gct[:, k3] / 1e6)
        rec["pop_abroad_3y"] = mc_summary(r.pop_abroad[:, k3] / 1e6)
        rec["working_age_gct_3y"] = mc_summary(r.working_age_gct[:, k3] / 1e6)
        rec["output_index_3y"] = mc_summary(np.exp(r.logY[:, k3]))
        rec["cohesion_3y"] = mc_summary(r.cohesion[:, k3])
        rec["regime_share_3y"] = {C.REGIMES[j]: float(np.mean(r.regime[:, k3] == j)) for j in range(3)}
        out.append(rec)
    base = next(o for o in out if o["id"] == "baseline")
    for o in out:
        o["delta_p_end_2y_vs_baseline"] = o["p_end_2y"] - base["p_end_2y"]
    return out
