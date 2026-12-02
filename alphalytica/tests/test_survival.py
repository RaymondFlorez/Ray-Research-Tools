import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from alphalytica.survival.models import (CoxPH, ParametricSurvival, PiecewiseExponential, SurvData, Turnbull,
                                         log_survival_np)
from alphalytica.survival import metrics as M


def _weibull_data(n=400, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(n, 1))
    T = np.exp(0.3 + 0.8 * X[:, 0]) * rng.weibull(0.7, n)
    C = rng.exponential(4, n)
    return SurvData(np.minimum(T, C), np.where(T <= C, T, np.inf), X), T


def test_weibull_parameter_recovery():
    d, _ = _weibull_data()
    m = ParametricSurvival("weibull").fit(d)
    se = np.sqrt(np.diag(m.cov_))
    truth = np.array([0.3, 0.8, np.log(0.7)])
    assert np.all(np.abs(m.params_ - truth) < 3 * se)


def test_interval_likelihood_approaches_exact_as_width_shrinks():
    d, _ = _weibull_data(200, 1)
    m = ParametricSurvival("weibull").fit(d)
    t = np.array([1.3])
    x = np.zeros((1, 1))
    h = 1e-5
    lS = lambda tt: m.log_survival(tt, x)
    dens_fd = (np.exp(lS(t)) - np.exp(lS(t + h))) / h
    import jax.numpy as jnp
    from alphalytica.survival.models import FAMILIES
    eta = m.params_[0]
    lf = FAMILIES["weibull"][1](jnp.asarray(t), eta, jnp.asarray(m.params_[2:]))
    assert np.allclose(dens_fd, np.exp(np.asarray(lf)), rtol=1e-3)


def test_conditional_survival_is_one_at_entry():
    d, _ = _weibull_data(200, 2)
    m = ParametricSurvival("lognormal").fit(d)
    S = m.survival([2.0, 3.0], np.zeros((1, 1)), entry=np.array([2.0]))
    assert np.isclose(S[0, 0], 1.0)


def test_turnbull_mass_sums_to_one_and_matches_km_without_censoring():
    rng = np.random.default_rng(3)
    T = rng.exponential(2, 300)
    tb = Turnbull().fit(SurvData(T, T, np.zeros((300, 0))))
    assert np.isclose(tb.mass_.sum(), 1.0)
    emp = np.mean(T > 2.0)
    assert abs(tb.survival([2.0], np.zeros((1, 0)))[0, 0] - emp) < 0.02


def test_cox_recovers_sign_and_size():
    d, _ = _weibull_data(500, 4)
    c = CoxPH().fit(d)
    assert -0.75 < c.beta_[0] < -0.35  # truth -0.56 for Weibull AFT 0.8 with shape 0.7


def test_piecewise_exponential_fits():
    d, _ = _weibull_data(300, 5)
    m = PiecewiseExponential(use_covariates=False).fit(d)
    assert m.converged_


@settings(max_examples=50, deadline=None)
@given(st.floats(-2, 3), st.floats(-1.5, 1.5), st.sampled_from(["weibull", "lognormal", "loglogistic", "exponential"]))
def test_survival_is_monotone_and_bounded(eta, sh, fam):
    t = np.linspace(0, 50, 200)
    S = np.exp(log_survival_np(fam, t, eta, sh))
    assert np.all(np.diff(S) <= 1e-12) and np.all((S >= 0) & (S <= 1))


def test_log_score_rewards_the_true_model():
    rng = np.random.default_rng(6)
    T = rng.exponential(1.0, 2000)
    grid = np.linspace(0, 30, 3001)
    good = np.exp(-grid[None, :] / 1.0).repeat(len(T), 0)
    bad = np.exp(-grid[None, :] / 3.0).repeat(len(T), 0)
    e = np.zeros(len(T))
    assert M.log_score(grid, good, e, T, T).mean() > M.log_score(grid, bad, e, T, T).mean()


def test_coverage_is_nominal_for_the_true_model():
    rng = np.random.default_rng(7)
    T = rng.exponential(1.0, 4000)
    grid = np.linspace(0, 30, 30001)
    S = np.exp(-grid[None, :]).repeat(len(T), 0)
    cov, _ = M.coverage(grid, S, np.zeros(len(T)), T, T, 0.8)
    assert abs(np.nanmean(cov) - 0.8) < 0.03
