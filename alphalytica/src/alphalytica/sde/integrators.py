r"""Vectorised stochastic integrators for

.. math::  dX_t = f(X_t, t)\,dt + G(X_t, t)\,dW_t + J\,dN_t

with correlated Brownian motion (:math:`dW = L\,dB`, :math:`LL^\top = \Sigma`) and a compound
Poisson jump process. Paths are simulated as arrays of shape (n_paths, n_steps+1, d).

* Euler-Maruyama: strong order 0.5, weak order 1.
* Milstein (diagonal noise, user-supplied :math:`\partial g_i/\partial x_i`): strong order 1.
  With correlated noise the Milstein correction also needs Levy areas; we apply it
  only to the diagonal-noise case and fall back to Euler-Maruyama otherwise
  (``integrate`` raises if asked for Milstein with off-diagonal correlation).
* Jumps: arrivals ~ Poisson(rate * dt) per step, sizes drawn by a user sampler,
  added after the diffusion step (exact for state-independent jump sizes).
* Boundaries: ``"none"``, ``"absorb_zero"`` (stays at 0 once reached),
  ``"reflect_zero"`` and ``"clip_unit"`` (for [0,1]-bounded indices). Prefer
  transformed coordinates (log, logit) when they exist: boundaries are a
  numerical guard, not a model.

Randomness comes from one ``numpy.random.Generator`` so a seed fixes a run. A JAX
version of Euler-Maruyama (``em_jax``) is provided for large ensembles and GPUs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

Drift = Callable[[np.ndarray, float], np.ndarray]  # (n, d), t -> (n, d)
Diffusion = Callable[[np.ndarray, float], np.ndarray]  # (n, d), t -> (n, d) diagonal scale


@dataclass
class SDE:
    drift: Drift
    diffusion: Diffusion  # diagonal scales g_i(x); correlation enters via `corr`
    dim: int
    corr: Optional[np.ndarray] = None
    diffusion_dx: Optional[Diffusion] = None  # d g_i / d x_i, needed for Milstein
    jump_rate: float = 0.0  # Poisson intensity per unit time
    jump_sampler: Optional[Callable[[np.random.Generator, int], np.ndarray]] = None  # -> (k, d)
    boundary: str = "none"

    def chol(self):
        if self.corr is None:
            return None
        return np.linalg.cholesky(self.corr)


def _apply_boundary(x, kind):
    if kind == "none":
        return x
    if kind == "absorb_zero":
        return np.maximum(x, 0.0)
    if kind == "reflect_zero":
        return np.abs(x)
    if kind == "clip_unit":
        return np.clip(x, 0.0, 1.0)
    raise ValueError(kind)


def integrate(sde: SDE, x0, T: float, n_steps: int, n_paths: int, rng: np.random.Generator,
              method: str = "em", dB: np.ndarray | None = None, record_every: int = 1) -> np.ndarray:
    """Simulate paths; returns array (n_paths, n_recorded, dim). ``dB`` lets tests reuse the same noise."""
    dt = T / n_steps
    d = sde.dim
    x = np.broadcast_to(np.asarray(x0, float), (n_paths, d)).copy()
    L = sde.chol()
    if method == "milstein" and L is not None and not np.allclose(L, np.diag(np.diag(L))):
        raise ValueError("Milstein here supports diagonal noise only (Levy areas not implemented)")
    if method == "milstein" and sde.diffusion_dx is None:
        raise ValueError("Milstein needs diffusion_dx")
    out = [x.copy()]
    absorbed = np.zeros_like(x, bool)
    for k in range(n_steps):
        t = k * dt
        z = dB[:, k, :] if dB is not None else rng.standard_normal((n_paths, d)) * np.sqrt(dt)
        if L is not None:
            z = z @ L.T
        g = sde.diffusion(x, t)
        xn = x + sde.drift(x, t) * dt + g * z
        if method == "milstein":
            xn += 0.5 * g * sde.diffusion_dx(x, t) * (z ** 2 - dt)
        if sde.jump_rate > 0:
            nj = rng.poisson(sde.jump_rate * dt, n_paths)
            hit = np.nonzero(nj)[0]
            for i in hit:
                xn[i] += sde.jump_sampler(rng, nj[i]).sum(0)
        if sde.boundary == "absorb_zero":
            absorbed |= xn <= 0
            xn = np.where(absorbed, 0.0, xn)
        else:
            xn = _apply_boundary(xn, sde.boundary)
        x = xn
        if (k + 1) % record_every == 0:
            out.append(x.copy())
    return np.stack(out, axis=1)


def em_jax(drift, diffusion, x0, T, n_steps, n_paths, key, chol=None):
    """Euler-Maruyama in JAX via lax.scan. drift/diffusion must be jax-traceable: (n,d), t -> (n,d)."""
    import jax
    import jax.numpy as jnp

    dt = T / n_steps
    x0 = jnp.broadcast_to(jnp.asarray(x0, dtype=jnp.float64), (n_paths, len(np.atleast_1d(x0))))
    keys = jax.random.split(key, n_steps)

    def step(x, inp):
        k, i = inp
        z = jax.random.normal(k, x.shape) * jnp.sqrt(dt)
        if chol is not None:
            z = z @ jnp.asarray(chol).T
        t = i * dt
        xn = x + drift(x, t) * dt + diffusion(x, t) * z
        return xn, xn

    _, path = jax.lax.scan(step, x0, (keys, jnp.arange(n_steps)))
    return jnp.concatenate([x0[None], path], 0).transpose(1, 0, 2)


# ---------------------------------------------------------------- reference processes with exact solutions
def gbm(mu, sigma):
    return SDE(drift=lambda x, t: mu * x, diffusion=lambda x, t: sigma * x, dim=1,
               diffusion_dx=lambda x, t: sigma * np.ones_like(x))


def gbm_exact(x0, mu, sigma, T, W_T):
    return x0 * np.exp((mu - 0.5 * sigma ** 2) * T + sigma * W_T)


def ou(theta, mean, sigma, dim=1, corr=None):
    return SDE(drift=lambda x, t: theta * (mean - x), diffusion=lambda x, t: sigma * np.ones_like(x), dim=dim,
               corr=corr, diffusion_dx=lambda x, t: np.zeros_like(x))


def strong_convergence(sde_factory, exact, x0, T, levels=(2 ** 4, 2 ** 5, 2 ** 6, 2 ** 7, 2 ** 8, 2 ** 9),
                       n_paths=20000, seed=0, method="em"):
    """Estimate strong order p in E|X_T - X_T^exact| ~ C dt^p by sharing Brownian increments across levels."""
    rng = np.random.default_rng(seed)
    nmax = max(levels)
    dB_fine = rng.standard_normal((n_paths, nmax, 1)) * np.sqrt(T / nmax)
    W_T = dB_fine.sum(1)[:, 0]
    errs = []
    for n in levels:
        agg = dB_fine.reshape(n_paths, n, nmax // n, 1).sum(2)
        path = integrate(sde_factory(), x0, T, n, n_paths, rng, method=method, dB=agg)
        errs.append(np.mean(np.abs(path[:, -1, 0] - exact(W_T))))
    dts = T / np.array(levels)
    slope = np.polyfit(np.log(dts), np.log(errs), 1)[0]
    return dict(dt=dts.tolist(), error=list(map(float, errs)), order=float(slope))


def mc_summary(samples: np.ndarray, qs=(0.05, 0.5, 0.95)) -> dict:
    """Mean with Monte Carlo standard error, plus quantiles with bootstrap-free MCSE via the
    asymptotic formula sqrt(q(1-q)/n)/f(q), using a kernel density estimate of f."""
    from scipy.stats import gaussian_kde

    s = np.asarray(samples, float)
    s = s[np.isfinite(s)]
    n = len(s)
    out = dict(n=n, mean=float(s.mean()), mean_mcse=float(s.std(ddof=1) / np.sqrt(n)))
    kde = gaussian_kde(s) if n > 10 and s.std() > 0 else None
    for q in qs:
        v = float(np.quantile(s, q))
        out[f"q{q}"] = v
        if kde is not None:
            f = float(kde(v)[0])
            out[f"q{q}_mcse"] = float(np.sqrt(q * (1 - q) / n) / f) if f > 0 else float("nan")
    return out
