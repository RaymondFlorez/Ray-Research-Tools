r"""Parametric and semi-parametric survival models for conflict duration.

Every model consumes the same ``SurvData`` and supports, in one likelihood:

* exact event times             :math:`\log f(t)`
* right censoring at :math:`c`  :math:`\log S(c)`
* interval censoring on (L, U]  :math:`\log[S(L) - S(U)]`
* left truncation (entry at a)  :math:`-\log S(a)`

Parametric fits are MAP estimates under weak Gaussian priors (sd 2.5 on
standardised coefficients, which is close to MLE but keeps tiny-sample fits
finite) with a Laplace approximation for parameter uncertainty. Predictions
integrate over that approximate posterior by sampling, so forecasts carry
epistemic as well as aleatoric uncertainty.

All times are in years.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import jax
import jax.numpy as jnp
import numpy as np
from jax.scipy.special import logsumexp
from jax.scipy.stats import norm
from scipy.optimize import minimize

jax.config.update("jax_enable_x64", True)

EPS = 1e-12


def _pow(z, k):
    """z**k with finite gradients at z = 0 (needed for entry time 0)."""
    return jnp.exp(k * jnp.log(jnp.maximum(z, 1e-300)))


@dataclass
class SurvData:
    lower: np.ndarray  # L: last time known alive (== U for exact events)
    upper: np.ndarray  # U: first time known dead; inf for right-censored
    X: np.ndarray  # covariates, no intercept, already standardised
    entry: np.ndarray | None = None  # left-truncation age, default 0
    cause: np.ndarray | None = None  # int cause index, -1 unknown; ignored for censored

    def __post_init__(self):
        self.lower = np.asarray(self.lower, float)
        self.upper = np.asarray(self.upper, float)
        self.X = np.atleast_2d(np.asarray(self.X, float)).reshape(len(self.lower), -1)
        self.entry = np.zeros_like(self.lower) if self.entry is None else np.asarray(self.entry, float)
        if np.any(self.upper < self.lower):
            raise ValueError("upper < lower")

    @property
    def exact(self):
        return np.isclose(self.lower, self.upper)

    @property
    def right(self):
        return np.isinf(self.upper)

    @property
    def interval(self):
        return ~self.exact & ~self.right

    def __len__(self):
        return len(self.lower)

    def subset(self, idx):
        return SurvData(self.lower[idx], self.upper[idx], self.X[idx], self.entry[idx],
                        None if self.cause is None else self.cause[idx])


# --------------------------------------------------------------------------- families
# Each family defines log S(t | eta, shape) and log f(t | eta, shape) where eta = X @ beta + b0.

def _ls_exp(t, eta, sh):
    return -t * jnp.exp(-eta)


def _lf_exp(t, eta, sh):
    return -eta - t * jnp.exp(-eta)


def _ls_weib(t, eta, sh):
    k = jnp.exp(sh[0])
    return -_pow(t * jnp.exp(-eta), k)


def _lf_weib(t, eta, sh):
    k = jnp.exp(sh[0])
    z = t * jnp.exp(-eta)
    return jnp.log(k) - eta + (k - 1) * jnp.log(jnp.maximum(z, 1e-300)) - _pow(z, k)


def _ls_lnorm(t, eta, sh):
    s = jnp.exp(sh[0])
    return norm.logsf((jnp.log(t + EPS) - eta) / s)


def _lf_lnorm(t, eta, sh):
    s = jnp.exp(sh[0])
    z = (jnp.log(t + EPS) - eta) / s
    return norm.logpdf(z) - jnp.log(s) - jnp.log(t + EPS)


def _ls_llog(t, eta, sh):
    k = jnp.exp(sh[0])
    return -jnp.log1p(_pow(t * jnp.exp(-eta), k))


def _lf_llog(t, eta, sh):
    k = jnp.exp(sh[0])
    z = t * jnp.exp(-eta)
    return jnp.log(k) - eta + (k - 1) * jnp.log(jnp.maximum(z, 1e-300)) - 2 * jnp.log1p(_pow(z, k))


FAMILIES = {
    "exponential": (_ls_exp, _lf_exp, 0),
    "weibull": (_ls_weib, _lf_weib, 1),
    "lognormal": (_ls_lnorm, _lf_lnorm, 1),
    "loglogistic": (_ls_llog, _lf_llog, 1),
}


def _log_diff_exp(a, b):
    """log(exp(a) - exp(b)) for a > b, stable."""
    return a + jnp.log1p(-jnp.exp(jnp.minimum(b - a, -1e-15)))


def interval_loglik(logS, logf, lower, upper, entry, exact, right):
    """Shared likelihood assembly. ``logS``/``logf`` are callables of time."""
    up = jnp.where(right | exact, lower + 1.0, upper)  # placeholder where unused
    ll_exact = logf(lower)
    ll_right = logS(lower)
    ll_int = _log_diff_exp(logS(lower), logS(up))
    ll = jnp.where(exact, ll_exact, jnp.where(right, ll_right, ll_int))
    return ll - logS(entry)


def log_survival_np(family: str, t: np.ndarray, eta: np.ndarray, sh: np.ndarray) -> np.ndarray:
    """NumPy log S for many parameter draws at once (eta, sh broadcast against t)."""
    from scipy.stats import norm as snorm

    t = np.maximum(np.asarray(t, float), 1e-300)
    if family == "exponential":
        return -t * np.exp(-eta)
    k = np.exp(sh)
    z = t * np.exp(-eta)
    if family == "weibull":
        return -(z ** k)
    if family == "loglogistic":
        return -np.log1p(z ** k)
    if family == "lognormal":
        return snorm.logsf((np.log(t) - eta) / k)
    raise ValueError(family)


# --------------------------------------------------------------------------- base class
@dataclass
class ParametricSurvival:
    family: str = "weibull"
    use_covariates: bool = True
    prior_sd: float = 2.5
    name: str | None = None
    params_: np.ndarray | None = field(default=None, init=False)
    cov_: np.ndarray | None = field(default=None, init=False)

    def __post_init__(self):
        self.name = self.name or f"{self.family}{'+X' if self.use_covariates else ''}"

    def _unpack(self, theta, p):
        ns = FAMILIES[self.family][2]
        b0, beta, sh = theta[0], theta[1:1 + p], theta[1 + p:1 + p + ns]
        return b0, beta, sh

    def _n_params(self, p):
        return 1 + p + FAMILIES[self.family][2]

    def _X(self, d: SurvData):
        return d.X if self.use_covariates else np.zeros((len(d), 0))

    def neg_log_post(self, theta, d: SurvData):
        X = jnp.asarray(self._X(d))
        p = X.shape[1]
        b0, beta, sh = self._unpack(theta, p)
        eta = b0 + X @ beta
        lS, lf, _ = FAMILIES[self.family]
        ll = interval_loglik(lambda t: lS(t, eta, sh), lambda t: lf(t, eta, sh),
                             jnp.asarray(d.lower), jnp.asarray(d.upper), jnp.asarray(d.entry),
                             jnp.asarray(d.exact), jnp.asarray(d.right))
        prior = -0.5 * jnp.sum(beta ** 2) / self.prior_sd ** 2 - 0.5 * jnp.sum(sh ** 2) / 1.5 ** 2 \
            - 0.5 * (b0 / 5.0) ** 2
        return -(jnp.sum(ll) + prior)

    def fit(self, d: SurvData) -> "ParametricSurvival":
        p = self._X(d).shape[1]
        theta0 = np.zeros(self._n_params(p))
        mid = np.where(d.right, d.lower * 1.5 + 0.1, 0.5 * (d.lower + d.upper))
        theta0[0] = np.log(np.mean(mid) + 1e-3)
        f = jax.jit(lambda th: self.neg_log_post(th, d))
        g = jax.jit(jax.grad(lambda th: self.neg_log_post(th, d)))
        res = minimize(lambda th: float(f(th)), theta0, jac=lambda th: np.asarray(g(th)), method="L-BFGS-B")
        self.params_ = res.x
        H = np.asarray(jax.hessian(lambda th: self.neg_log_post(th, d))(jnp.asarray(res.x)))
        try:
            cov = np.linalg.inv(H)
            if not np.all(np.isfinite(cov)) or np.any(np.linalg.eigvalsh((cov + cov.T) / 2) <= 0):
                raise np.linalg.LinAlgError
        except np.linalg.LinAlgError:
            cov = np.linalg.pinv(H + 1e-6 * np.eye(len(H)))
        self.cov_ = (cov + cov.T) / 2
        self.converged_ = bool(res.success)
        self.nlp_ = float(res.fun)
        return self

    def param_draws(self, n: int, rng: np.random.Generator) -> np.ndarray:
        try:
            return rng.multivariate_normal(self.params_, self.cov_, size=n, method="cholesky")
        except np.linalg.LinAlgError:
            return rng.multivariate_normal(self.params_, self.cov_, size=n, method="eigh")

    def log_survival(self, t: np.ndarray, X: np.ndarray, theta=None) -> np.ndarray:
        """log S(t | x) for each row of X (shape n) at times t (shape n or (n, m))."""
        theta = self.params_ if theta is None else theta
        X = X if self.use_covariates else np.zeros((len(X), 0))
        b0, beta, sh = self._unpack(jnp.asarray(theta), X.shape[1])
        eta = b0 + jnp.asarray(X) @ beta
        t = jnp.asarray(t, dtype=float)
        if t.ndim == 2:
            eta = eta[:, None]
        return np.asarray(FAMILIES[self.family][0](t, eta, sh))

    def survival(self, t, X, n_draws: int = 0, rng=None, entry=None) -> np.ndarray:
        """Posterior-predictive S(t | T > entry, x), averaging over parameter uncertainty if n_draws > 0."""
        t = np.atleast_1d(np.asarray(t, float))
        X = np.atleast_2d(X)
        tt = np.broadcast_to(t, (len(X), len(t)))
        e = np.zeros(len(X)) if entry is None else np.asarray(entry, float)
        thetas = [self.params_] if n_draws == 0 else self.param_draws(n_draws, rng or np.random.default_rng(0))
        acc = np.zeros((len(X), len(t)))
        for th in thetas:
            ls = self.log_survival(tt, X, th) - self.log_survival(e[:, None] * np.ones_like(tt), X, th)
            acc += np.exp(np.minimum(ls, 0.0))
        return acc / len(thetas)


# --------------------------------------------------------------------------- piecewise exponential
@dataclass
class PiecewiseExponential(ParametricSurvival):
    cuts: tuple = (0.25, 1.0, 3.0)
    family: str = "pwexp"

    def __post_init__(self):
        self.name = self.name or f"pwexp{'+X' if self.use_covariates else ''}"
        self._edges = np.array((0.0,) + tuple(self.cuts) + (np.inf,))

    def _n_params(self, p):
        return len(self._edges) - 1 + p

    def _cumhaz(self, t, logr, lin):
        lo, hi = jnp.asarray(self._edges[:-1]), jnp.asarray(self._edges[1:])
        expo = jnp.clip(t[..., None] - lo, 0.0, None)
        expo = jnp.minimum(expo, hi - lo)
        return jnp.sum(expo * jnp.exp(logr), axis=-1) * jnp.exp(lin)

    def _haz(self, t, logr, lin):
        idx = jnp.searchsorted(jnp.asarray(self._edges[1:]), t, side="right")
        return jnp.exp(logr[jnp.clip(idx, 0, len(self._edges) - 2)] + lin)

    def neg_log_post(self, theta, d):
        X = jnp.asarray(self._X(d))
        J = len(self._edges) - 1
        logr, beta = theta[:J], theta[J:]
        lin = X @ beta
        lS = lambda t: -self._cumhaz(t, logr, lin)
        lf = lambda t: jnp.log(self._haz(t, logr, lin) + EPS) + lS(t)
        ll = interval_loglik(lS, lf, jnp.asarray(d.lower), jnp.asarray(d.upper), jnp.asarray(d.entry),
                             jnp.asarray(d.exact), jnp.asarray(d.right))
        prior = -0.5 * jnp.sum(beta ** 2) / self.prior_sd ** 2 - 0.5 * jnp.sum((logr + 0.5) ** 2) / 3.0 ** 2
        return -(jnp.sum(ll) + prior)

    def fit(self, d):
        p = self._X(d).shape[1]
        self.params_ = None
        theta0 = np.zeros(self._n_params(p))
        f = jax.jit(lambda th: self.neg_log_post(th, d))
        g = jax.jit(jax.grad(lambda th: self.neg_log_post(th, d)))
        res = minimize(lambda th: float(f(th)), theta0, jac=lambda th: np.asarray(g(th)), method="L-BFGS-B")
        self.params_ = res.x
        H = np.asarray(jax.hessian(lambda th: self.neg_log_post(th, d))(jnp.asarray(res.x)))
        cov = np.linalg.pinv(H)
        self.cov_ = (cov + cov.T) / 2 + 1e-9 * np.eye(len(H))
        self.converged_ = bool(res.success)
        return self

    def log_survival(self, t, X, theta=None):
        theta = self.params_ if theta is None else theta
        X = X if self.use_covariates else np.zeros((len(X), 0))
        J = len(self._edges) - 1
        logr, beta = jnp.asarray(theta[:J]), jnp.asarray(theta[J:])
        lin = jnp.asarray(X) @ beta
        t = jnp.asarray(t, dtype=float)
        if t.ndim == 2:
            lin = lin[:, None]
        return np.asarray(-self._cumhaz(t, logr, lin))


# --------------------------------------------------------------------------- nonparametric reference class
@dataclass
class Turnbull:
    """Turnbull NPMLE for interval- and right-censored data: the 'historical reference class' baseline.

    It has no covariates and no shape assumption. Beyond the largest observed
    time it has nothing to say, so survival is extended with the exponential
    tail implied by the last 5 years of mass (documented, otherwise the log
    score of any long war is -inf).
    """

    name: str = "reference_class"
    max_iter: int = 2000

    def fit(self, d: SurvData):
        L = d.lower.copy()
        U = np.where(d.right, np.inf, d.upper)
        ex = d.exact
        L[ex] = np.maximum(L[ex] - 1 / 24, 0)
        U[ex] = d.upper[ex] + 1 / 24
        pts = np.unique(np.concatenate([L, U[np.isfinite(U)], [0.0]]))
        grid = np.append(pts, np.inf)
        a = np.array([[(gr > l) & (gr <= u) for gr in grid[1:]] for l, u in zip(L, U)], float)
        p = np.full(a.shape[1], 1 / a.shape[1])
        for _ in range(self.max_iter):
            den = a @ p
            den[den == 0] = EPS
            newp = p * (a / den[:, None]).mean(0)
            if np.max(np.abs(newp - p)) < 1e-9:
                p = newp
                break
            p = newp
        self.support_ = grid[1:]
        self.mass_ = p
        finite = np.isfinite(self.support_)
        tail_mass = p[~finite].sum()
        last = self.support_[finite].max()
        self.t_last_ = last
        # Tail: exponential with mean = max(5 years, last observed time / 2).
        self.tail_rate_ = 1.0 / max(5.0, last / 2)
        self.tail_mass_ = tail_mass
        return self

    def _S(self, t):
        t = np.asarray(t, float)
        fin = np.isfinite(self.support_)
        cdf_fin = (self.mass_[fin][None, :] * (self.support_[fin][None, :] <= t.reshape(-1)[:, None])).sum(1)
        S = 1 - cdf_fin
        beyond = t.reshape(-1) > self.t_last_
        S = np.where(beyond, np.maximum(S, 0) * np.exp(-self.tail_rate_ * (t.reshape(-1) - self.t_last_)), S)
        return np.clip(S.reshape(t.shape), 0, 1)

    def survival(self, t, X, n_draws=0, rng=None, entry=None):
        t = np.atleast_1d(np.asarray(t, float))
        n = len(np.atleast_2d(X))
        e = np.zeros(n) if entry is None else np.asarray(entry, float)
        S = np.vstack([self._S(t) for _ in range(n)])
        Se = self._S(e)[:, None]
        return np.clip(S / np.maximum(Se, EPS), 0, 1)


@dataclass
class MeanDuration:
    """The naive baseline: every war ends exactly at the historical mean duration (a point forecast)."""

    name: str = "mean_duration_point"

    def fit(self, d: SurvData):
        mid = np.where(d.right, d.lower, 0.5 * (d.lower + d.upper))
        self.mean_ = float(np.mean(mid))
        return self

    def survival(self, t, X, n_draws=0, rng=None, entry=None):
        t = np.atleast_1d(np.asarray(t, float))
        n = len(np.atleast_2d(X))
        e = np.zeros(n) if entry is None else np.asarray(entry, float)
        end = np.maximum(self.mean_, e + 1e-6)  # if already older than the mean, predict immediate end
        return (t[None, :] < end[:, None]).astype(float)


@dataclass
class OLSLogDuration:
    """'Simple regression': OLS of log(duration midpoint) on covariates, Gaussian residual.

    Deliberately ignores censoring (censored times are treated as event
    times), as a naive analyst would. It shows what the censoring-aware
    models buy.
    """

    name: str = "ols_log_duration"

    def fit(self, d: SurvData):
        mid = np.where(d.right, d.lower, 0.5 * (d.lower + d.upper))
        y = np.log(np.maximum(mid, 1 / 365))
        Xd = np.column_stack([np.ones(len(d)), d.X])
        self.beta_, *_ = np.linalg.lstsq(Xd, y, rcond=None)
        resid = y - Xd @ self.beta_
        self.sigma_ = float(np.sqrt(np.sum(resid ** 2) / max(len(y) - Xd.shape[1], 1)))
        return self

    def survival(self, t, X, n_draws=0, rng=None, entry=None):
        from scipy.stats import norm as snorm

        t = np.atleast_1d(np.asarray(t, float))
        X = np.atleast_2d(X)
        mu = np.column_stack([np.ones(len(X)), X]) @ self.beta_
        S = snorm.sf((np.log(np.maximum(t[None, :], 1e-9)) - mu[:, None]) / self.sigma_)
        if entry is not None:
            Se = snorm.sf((np.log(np.maximum(np.asarray(entry), 1e-9)) - mu) / self.sigma_)
            S = np.clip(S / np.maximum(Se[:, None], EPS), 0, 1)
        return S


@dataclass
class CoxPH:
    """Cox proportional hazards with Breslow baseline and ridge penalty.

    Needs ordered event times, so interval-censored durations are replaced by
    their midpoints (a known approximation, flagged in the tournament output).
    Beyond the last event the baseline hazard is flat, so S(t) is constant
    there: Cox can say nothing about the far tail.
    """

    name: str = "cox_ph"
    ridge: float = 0.16  # = 1 / 2.5^2, matches the parametric prior

    def fit(self, d: SurvData):
        t = np.where(d.right, d.lower, 0.5 * (d.lower + d.upper))
        ev = (~d.right).astype(float)
        X = d.X
        order = np.argsort(t)
        t, ev, X, entry = t[order], ev[order], X[order], d.entry[order]

        def nll(beta):
            eta = X @ beta
            ll = 0.0
            for i in np.where(ev == 1)[0]:
                risk = (t >= t[i]) & (entry < t[i])
                ll += eta[i] - np.log(np.sum(np.exp(eta[risk])))
            return -ll + 0.5 * self.ridge * beta @ beta

        res = minimize(nll, np.zeros(X.shape[1]), method="BFGS")
        self.beta_ = res.x
        eta = X @ self.beta_
        ts = np.unique(t[ev == 1])
        dH = []
        for s in ts:
            risk = (t >= s) & (entry < s)
            dH.append(np.sum((t == s) & (ev == 1)) / np.sum(np.exp(eta[risk])))
        self.times_, self.cumhaz_ = ts, np.cumsum(dH)
        return self

    def _H0(self, t):
        idx = np.searchsorted(self.times_, t, side="right") - 1
        return np.where(idx >= 0, self.cumhaz_[np.clip(idx, 0, None)], 0.0)

    def survival(self, t, X, n_draws=0, rng=None, entry=None):
        t = np.atleast_1d(np.asarray(t, float))
        X = np.atleast_2d(X)
        r = np.exp(X @ self.beta_)
        S = np.exp(-self._H0(t)[None, :] * r[:, None])
        if entry is not None:
            Se = np.exp(-self._H0(np.asarray(entry, float)) * r)
            S = np.clip(S / np.maximum(Se[:, None], EPS), 0, 1)
        return S


def conditional_quantiles(model, X, entry, qs=(0.1, 0.25, 0.5, 0.75, 0.9), horizon=60.0,
                          n_draws=200, rng=None, grid_step=1 / 52):
    """Quantiles of total duration T given T > entry, by inverting the posterior-predictive survival on a grid."""
    grid = np.arange(entry, entry + horizon, grid_step)
    kw = dict(n_draws=n_draws, rng=rng) if isinstance(model, ParametricSurvival) else {}
    S = model.survival(grid, np.atleast_2d(X), entry=np.array([entry]), **kw)[0]
    F = 1 - S
    out = {}
    for q in qs:
        hit = np.where(F >= q)[0]
        out[q] = float(grid[hit[0]]) if len(hit) else float("inf")
    return out
