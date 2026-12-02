r"""Bayesian competing-risk Weibull model, fitted with NUTS (NumPyro).

Model
-----
For cause :math:`k \in \{\text{decisive}, \text{non\_decisive}, \text{transformed}\}`:

.. math::
    \lambda_k(t \mid x) = \frac{\kappa_k}{\sigma_k}\Big(\frac{t}{\sigma_k}\Big)^{\kappa_k-1},\quad
    \log\sigma_k = \alpha_k + x^\top\beta_k + u_{e(i)}

    \Lambda(t) = \sum_k (t/\sigma_k)^{\kappa_k},\quad S(t)=e^{-\Lambda(t)},\quad F(t)=1-S(t)

Priors (weakly informative, justified in docs/04_mathematical_specification.md):

* :math:`\alpha_k \sim N(\log 2, 1.5^2)`, which puts the prior median cause-specific scale at 2 years
  with 95% mass between about 0.1 and 38 years.
* :math:`\log\kappa_k \sim N(0, 0.5^2)`: shape near 1 (constant hazard), allowing 0.37-2.7.
* :math:`\beta_k = \mu_\beta + \tau z_k`, :math:`\mu_\beta \sim N(0,1)`, :math:`\tau\sim\text{HalfNormal}(0.5)`,
  :math:`z_k \sim N(0, I)`: covariate effects shrink toward a common effect across causes.
* Era random effect :math:`u_e \sim N(0, \sigma_u^2)`, :math:`\sigma_u \sim \text{HalfNormal}(0.5)`.

Likelihood terms
----------------
* right-censored at c:          :math:`-\Lambda(c)`
* exact, known cause k:          :math:`\log\lambda_k(t) - \Lambda(t)`
* exact, unknown cause:          :math:`\log\sum_k\lambda_k(t) - \Lambda(t)`
* interval (L,U], unknown cause: :math:`\log[S(L)-S(U)]`
* interval (L,U], known cause k: :math:`\log\int_L^U \lambda_k(s)S(s)\,ds` by 24-point Gauss-Legendre
* left truncation at a:          :math:`+\Lambda(a)`
"""

from __future__ import annotations

from dataclasses import dataclass, field

import jax
import jax.numpy as jnp
import numpy as np
import numpyro
import numpyro.distributions as dist
from numpyro.infer import MCMC, NUTS, Predictive

from .models import SurvData

jax.config.update("jax_enable_x64", True)

_GL_X, _GL_W = np.polynomial.legendre.leggauss(24)
ERAS = ("pre_1914", "1914_1945", "post_1945")


def _cumhaz(t, alpha, beta, logk, X, u):
    # t: (n,) or (n, m); returns per-cause cumulative hazard (..., K)
    log_sigma = alpha[None, :] + X @ beta.T + u[:, None]  # (n, K)
    k = jnp.exp(logk)
    if t.ndim == 2:
        log_sigma = log_sigma[:, None, :]
        tt = t[..., None]
    else:
        tt = t[:, None]
    z = jnp.exp(k * (jnp.log(jnp.maximum(tt, 1e-300)) - log_sigma))
    return z


def _loghaz(t, alpha, beta, logk, X, u):
    log_sigma = alpha[None, :] + X @ beta.T + u[:, None]
    k = jnp.exp(logk)
    if t.ndim == 2:
        log_sigma = log_sigma[:, None, :]
        tt = t[..., None]
    else:
        tt = t[:, None]
    return logk - log_sigma + (k - 1) * (jnp.log(jnp.maximum(tt, 1e-300)) - log_sigma)


DEFAULT_PRIORS = dict(alpha_mean=float(np.log(2.0)), alpha_sd=1.5, log_shape_sd=0.5, mu_beta_sd=1.0,
                      tau_beta_scale=0.5, sigma_era_scale=0.5)
PRIOR_VARIANTS = {
    "default": DEFAULT_PRIORS,
    "wide": dict(DEFAULT_PRIORS, alpha_sd=3.0, log_shape_sd=1.0, mu_beta_sd=2.5, tau_beta_scale=1.0, sigma_era_scale=1.0),
    "tight_null_effects": dict(DEFAULT_PRIORS, mu_beta_sd=0.3, tau_beta_scale=0.15),
    "short_war_prior": dict(DEFAULT_PRIORS, alpha_mean=float(np.log(0.5)), alpha_sd=0.75),
    "long_war_prior": dict(DEFAULT_PRIORS, alpha_mean=float(np.log(8.0)), alpha_sd=0.75),
}


def model(lower, upper, entry, cause, X, era, n_causes=3, n_eras=3, priors=None):
    pr = DEFAULT_PRIORS if priors is None else priors
    n, p = X.shape
    alpha = numpyro.sample("alpha", dist.Normal(pr["alpha_mean"], pr["alpha_sd"]).expand([n_causes]).to_event(1))
    logk = numpyro.sample("log_shape", dist.Normal(0.0, pr["log_shape_sd"]).expand([n_causes]).to_event(1))
    mu_b = numpyro.sample("mu_beta", dist.Normal(0.0, pr["mu_beta_sd"]).expand([p]).to_event(1))
    tau = numpyro.sample("tau_beta", dist.HalfNormal(pr["tau_beta_scale"]))
    z = numpyro.sample("z_beta", dist.Normal(0.0, 1.0).expand([n_causes, p]).to_event(2))
    beta = numpyro.deterministic("beta", mu_b[None, :] + tau * z)
    sig_u = numpyro.sample("sigma_era", dist.HalfNormal(pr["sigma_era_scale"]))
    u_raw = numpyro.sample("u_era_raw", dist.Normal(0.0, 1.0).expand([n_eras]).to_event(1))
    u = sig_u * u_raw[era]

    exact = jnp.isclose(lower, upper)
    right = jnp.isinf(upper)
    up = jnp.where(right | exact, lower + 1.0, upper)

    H_L = _cumhaz(lower, alpha, beta, logk, X, u).sum(-1)
    H_U = _cumhaz(up, alpha, beta, logk, X, u).sum(-1)
    H_a = _cumhaz(entry, alpha, beta, logk, X, u).sum(-1)
    lh_L = _loghaz(lower, alpha, beta, logk, X, u)  # (n, K)

    known = cause >= 0
    ci = jnp.clip(cause, 0, n_causes - 1)
    ll_exact = jnp.where(known, jnp.take_along_axis(lh_L, ci[:, None], 1)[:, 0],
                         jax.scipy.special.logsumexp(lh_L, axis=1)) - H_L
    ll_right = -H_L
    ll_int_unknown = -H_L + jnp.log1p(-jnp.exp(jnp.minimum(H_L - H_U, -1e-12)))
    # known cause on an interval: integrate lambda_k * S over (L, U]
    nodes = 0.5 * (up - lower)[:, None] * _GL_X[None, :] + 0.5 * (up + lower)[:, None]
    w = 0.5 * (up - lower)[:, None] * _GL_W[None, :]
    lh_nodes = _loghaz(nodes, alpha, beta, logk, X, u)  # (n, m, K)
    H_nodes = _cumhaz(nodes, alpha, beta, logk, X, u).sum(-1)  # (n, m)
    lh_k = jnp.take_along_axis(lh_nodes, ci[:, None, None] * jnp.ones_like(lh_nodes[..., :1], dtype=int), 2)[..., 0]
    ll_int_known = jax.scipy.special.logsumexp(lh_k - H_nodes + jnp.log(w), axis=1)
    ll_int = jnp.where(known, ll_int_known, ll_int_unknown)
    ll = jnp.where(exact, ll_exact, jnp.where(right, ll_right, ll_int)) + H_a
    numpyro.factor("loglik", ll.sum())


@dataclass
class BayesCompetingRisk:
    num_warmup: int = 1000
    num_samples: int = 1000
    num_chains: int = 4
    seed: int = 0
    target_accept: float = 0.9
    priors: dict | None = None
    name: str = "bayes_cr_weibull+X"
    samples_: dict | None = field(default=None, init=False)

    def _args(self, d: SurvData, era):
        cause = d.cause if d.cause is not None else -np.ones(len(d), int)
        cause = np.where(np.isinf(d.upper), -1, cause)
        return (jnp.asarray(d.lower), jnp.asarray(d.upper), jnp.asarray(d.entry), jnp.asarray(cause),
                jnp.asarray(d.X), jnp.asarray(era))

    def fit(self, d: SurvData, era: np.ndarray, progress: bool = False) -> "BayesCompetingRisk":
        kernel = NUTS(model, target_accept_prob=self.target_accept)
        self.mcmc_ = MCMC(kernel, num_warmup=self.num_warmup, num_samples=self.num_samples,
                          num_chains=self.num_chains, chain_method="sequential", progress_bar=progress)
        self.mcmc_.run(jax.random.PRNGKey(self.seed), *self._args(d, era), priors=self.priors)
        self.samples_ = {k: np.asarray(v) for k, v in self.mcmc_.get_samples().items()}
        return self

    def prior_predictive(self, d: SurvData, era, n=1000, seed=1):
        pred = Predictive(model, num_samples=n)
        return {k: np.asarray(v) for k, v in pred(jax.random.PRNGKey(seed), *self._args(d, era),
                                                  priors=self.priors).items()}

    def diagnostics(self) -> dict:
        import arviz as az

        idata = az.from_numpyro(self.mcmc_)
        summ = az.summary(idata, var_names=["alpha", "log_shape", "mu_beta", "tau_beta", "sigma_era"])
        div = int(np.asarray(self.mcmc_.get_extra_fields()["diverging"]).sum())
        return dict(summary=summ, divergences=div, max_rhat=float(summ["r_hat"].max()),
                    min_ess_bulk=float(summ["ess_bulk"].min()))

    def _draw_params(self, max_draws):
        s = self.samples_
        n = len(s["alpha"])
        idx = np.linspace(0, n - 1, min(max_draws, n)).astype(int)
        u = s["sigma_era"][idx, None] * s["u_era_raw"][idx]
        return s["alpha"][idx], s["beta"][idx], s["log_shape"][idx], u

    def survival(self, t, X, n_draws=400, rng=None, entry=None, era=None):
        """Posterior predictive S(t | T > entry, x), averaged over posterior draws."""
        t = np.atleast_1d(np.asarray(t, float))
        X = np.atleast_2d(X)
        era = np.full(len(X), ERAS.index("post_1945")) if era is None else np.asarray(era)
        e = np.zeros(len(X)) if entry is None else np.asarray(entry, float)
        A, B, LK, U = self._draw_params(n_draws)
        tt = jnp.asarray(np.broadcast_to(t, (len(X), len(t))))

        def one(a, b, lk, u):
            Ht = _cumhaz(tt, a, b, lk, jnp.asarray(X), u[era]).sum(-1)
            He = _cumhaz(jnp.asarray(e), a, b, lk, jnp.asarray(X), u[era]).sum(-1)
            return jnp.exp(jnp.minimum(-(Ht - He[:, None]), 0.0))

        S = jax.vmap(one)(jnp.asarray(A), jnp.asarray(B), jnp.asarray(LK), jnp.asarray(U))
        self.last_survival_draws_ = np.asarray(S)
        return np.asarray(S.mean(0))

    def cumulative_incidence(self, t_grid, x, entry=0.0, era="post_1945", n_draws=400):
        """Cause-specific cumulative incidence F_k(t | T > entry, x), posterior draws (draws, K, len(t))."""
        A, B, LK, U = self._draw_params(n_draws)
        grid = np.concatenate([[entry], np.asarray(t_grid, float)])
        fine = np.linspace(entry, grid.max(), 2000)
        X = jnp.asarray(np.atleast_2d(x))
        ei = ERAS.index(era)

        def one(a, b, lk, u):
            uu = jnp.array([u[ei]])
            lh = _loghaz(jnp.asarray(fine)[None, :], a, b, lk, X, uu)[0]  # (m, K)
            H = _cumhaz(jnp.asarray(fine)[None, :], a, b, lk, X, uu)[0].sum(-1)
            He = H[0]
            dens = jnp.exp(lh - (H - He)[:, None])
            dt = jnp.diff(jnp.asarray(fine))
            cif = jnp.concatenate([jnp.zeros((1, dens.shape[1])),
                                   jnp.cumsum(0.5 * (dens[1:] + dens[:-1]) * dt[:, None], axis=0)])
            return cif

        C = np.asarray(jax.vmap(one)(jnp.asarray(A), jnp.asarray(B), jnp.asarray(LK), jnp.asarray(U)))
        idx = np.searchsorted(fine, np.asarray(t_grid, float)).clip(0, len(fine) - 1)
        return np.transpose(C[:, idx, :], (0, 2, 1))
