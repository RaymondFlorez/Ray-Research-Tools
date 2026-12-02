import numpy as np

from alphalytica.sde.integrators import SDE, gbm, gbm_exact, integrate, ou, strong_convergence


def test_euler_maruyama_strong_order_half():
    r = strong_convergence(lambda: gbm(0.05, 0.4), lambda W: gbm_exact(1.0, 0.05, 0.4, 1.0, W), 1.0, 1.0,
                           n_paths=4000, method="em")
    assert 0.4 < r["order"] < 0.65


def test_milstein_strong_order_one():
    r = strong_convergence(lambda: gbm(0.05, 0.4), lambda W: gbm_exact(1.0, 0.05, 0.4, 1.0, W), 1.0, 1.0,
                           n_paths=4000, method="milstein")
    assert 0.85 < r["order"] < 1.15


def test_correlated_ou_stationary_moments():
    C = np.array([[1, 0.6], [0.6, 1]])
    p = integrate(ou(2.0, 0.0, 0.5, dim=2, corr=C), [0, 0], 5.0, 500, 8000, np.random.default_rng(0))
    x = p[:, -1]
    assert np.allclose(x.var(0), 0.0625, rtol=0.08)
    assert abs(np.corrcoef(x.T)[0, 1] - 0.6) < 0.04


def test_bounded_process_stays_in_unit_interval():
    s = SDE(drift=lambda x, t: 0.5 * (0.5 - x), diffusion=lambda x, t: 0.8 * np.sqrt(np.clip(x * (1 - x), 0, None)),
            dim=1, boundary="clip_unit")
    p = integrate(s, [0.5], 5.0, 500, 2000, np.random.default_rng(1))
    assert p.min() >= 0 and p.max() <= 1


def test_jump_diffusion_mean_matches_compound_poisson():
    s = SDE(drift=lambda x, t: np.zeros_like(x), diffusion=lambda x, t: np.zeros_like(x), dim=1,
            jump_rate=2.0, jump_sampler=lambda rng, k: rng.normal(-0.5, 0.1, (k, 1)))
    p = integrate(s, [0.0], 1.0, 200, 20000, np.random.default_rng(2))
    assert abs(p[:, -1, 0].mean() - (-1.0)) < 0.03
