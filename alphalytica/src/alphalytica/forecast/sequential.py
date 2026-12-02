r"""Sequential Bayesian forecasting of one ongoing war's duration.

Posterior over parameters is represented by weighted particles :math:`\{\theta^{(i)}, w^{(i)}\}`,
initialised from the historical-model posterior (Laplace or MCMC draws) fitted on wars
that started *before* the war being forecast. Each new piece of evidence "the war was
still running at age :math:`a_{new}`" multiplies the weights by its likelihood

.. math:: w^{(i)} \leftarrow w^{(i)}\,\frac{S(a_{new}\mid\theta^{(i)})}{S(a_{old}\mid\theta^{(i)})}

which is the recursion :math:`p(\theta \mid Y_{1:t}) \propto p(Y_t\mid\theta)\,p(\theta\mid Y_{1:t-1})`.
When the effective sample size falls below half the particle count, particles are
resampled (systematic) and jittered with a Gaussian move whose covariance is the
weighted particle covariance shrunk by h^2 (Liu-West, h = 0.1), keeping the
posterior mean and variance.

A war-specific gamma frailty :math:`\omega \sim \text{Gamma}(1/v, 1/v)` can be switched
on: :math:`S_i(t) = S_0(t)^{\omega}`, marginally :math:`(1 + v H_0(t))^{-1/v}`. It
encodes "this war may be unusually durable" and updates the same way. Its variance
``v`` is an assumption (default 0: off); the audit discusses why it is not identified
from single-spell data without stronger structure.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class ParticleState:
    theta: np.ndarray  # (n, d)
    logw: np.ndarray  # (n,)
    age: float  # last age at which the war was known to be ongoing (years)
    history: list = field(default_factory=list)

    @property
    def w(self):
        w = np.exp(self.logw - self.logw.max())
        return w / w.sum()

    @property
    def ess(self):
        w = self.w
        return float(1.0 / np.sum(w ** 2))


class SequentialSurvival:
    def __init__(self, log_survival, x: np.ndarray, frailty_var: float = 0.0, seed: int = 0):
        """``log_survival(t_array, X, theta) -> log S`` for one parametric family (models.ParametricSurvival)."""
        self.logS = log_survival
        self.x = np.atleast_2d(x)
        self.v = frailty_var
        self.rng = np.random.default_rng(seed)

    def _lS(self, t, theta):
        base = float(self.logS(np.array([t]), self.x, theta)[0])
        if self.v <= 0:
            return base
        H = -base
        return -np.log1p(self.v * H) / self.v

    def init(self, draws: np.ndarray, age: float) -> ParticleState:
        st = ParticleState(theta=np.array(draws, float), logw=np.zeros(len(draws)), age=0.0)
        return self.observe_alive(st, age, label="initial conditioning on survival to start age")

    def observe_alive(self, st: ParticleState, new_age: float, label: str = "") -> ParticleState:
        if new_age < st.age:
            raise ValueError("evidence must move forward in time")
        inc = np.array([self._lS(new_age, th) - self._lS(st.age, th) for th in st.theta])
        ess_before = st.ess
        logw = st.logw + inc
        st = ParticleState(st.theta, logw, new_age, st.history + [dict(age=new_age, label=label,
                                                                        ess_before=ess_before)])
        st.history[-1]["ess_after"] = st.ess
        if st.ess < 0.5 * len(st.theta):
            st = self._resample_move(st)
            st.history[-1]["resampled"] = True
        return st

    def _resample_move(self, st: ParticleState, h: float = 0.1) -> ParticleState:
        n = len(st.theta)
        w = st.w
        pos = (self.rng.random() + np.arange(n)) / n
        idx = np.minimum(np.searchsorted(np.cumsum(w), pos), n - 1)
        mean = w @ st.theta
        cov = np.cov(st.theta.T, aweights=w) if st.theta.shape[1] > 1 else np.atleast_2d(np.var(st.theta[:, 0]))
        a = np.sqrt(1 - h ** 2)
        shrunk = a * st.theta[idx] + (1 - a) * mean
        jitter = self.rng.multivariate_normal(np.zeros(len(mean)), h ** 2 * np.atleast_2d(cov), n)
        return ParticleState(shrunk + jitter, np.zeros(n), st.age, st.history)

    def forecast(self, st: ParticleState, horizons_years: np.ndarray) -> dict:
        """P(end within h years of the current age), averaged over the weighted particles."""
        w = st.w
        out = {}
        for h in horizons_years:
            ps = np.array([1 - np.exp(self._lS(st.age + h, th) - self._lS(st.age, th)) for th in st.theta])
            out[float(h)] = float(w @ ps)
        return out

    def remaining_quantiles(self, st: ParticleState, qs=(0.1, 0.25, 0.5, 0.75, 0.9), max_years=80.0, step=1 / 52):
        grid = np.arange(step, max_years, step)
        w = st.w
        S = np.zeros_like(grid)
        for wi, th in zip(w, st.theta):
            if wi < 1e-12:
                continue
            ls = np.asarray(self.logS(st.age + grid, np.repeat(self.x, len(grid), 0), th)).ravel()
            ls0 = self._lS(st.age, th)
            if self.v > 0:
                ls = -np.log1p(self.v * -ls) / self.v
            S += wi * np.exp(ls - ls0)
        F = 1 - S
        res = {}
        for q in qs:
            hit = np.where(F >= q)[0]
            res[q] = float(grid[hit[0]]) if len(hit) else float("inf")
        return res

    def parameter_shift(self, st_old: ParticleState, st_new: ParticleState) -> dict:
        m0, m1 = st_old.w @ st_old.theta, st_new.w @ st_new.theta
        s0 = np.sqrt(st_old.w @ (st_old.theta - m0) ** 2)
        s1 = np.sqrt(st_new.w @ (st_new.theta - m1) ** 2)
        return dict(mean_before=m0.tolist(), mean_after=m1.tolist(), sd_before=s0.tolist(), sd_after=s1.tolist(),
                    shift_in_sd=((m1 - m0) / np.where(s0 > 0, s0, 1)).tolist())
