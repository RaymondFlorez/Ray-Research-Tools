import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from alphalytica.systems import coupled as C
from alphalytica.systems import demography as D


@settings(max_examples=30, deadline=None)
@given(st.lists(st.integers(0, 2_000_000), min_size=12, max_size=12), st.integers(0, 10_000),
       st.sampled_from(C.REGIMES))
def test_population_is_conserved_exactly(counts, seed, regime):
    N = np.array(counts, np.int64).reshape(4, 3)
    scale = C.CoupledParams().regime_demography[regime]
    N2, b, d = D.step(N, D.DemographyParams(), scale, np.random.default_rng(seed))
    assert N2.sum() == N.sum() + b - d
    assert (N2 >= 0).all()


def test_migration_matrices_are_row_stochastic():
    M = D.migration_matrix(D.DemographyParams(), {"outflow": 3.0}, 5)
    assert np.allclose(M.sum(-1), 1.0) and (M >= 0).all()


def test_constant_hazard_termination_matches_theory():
    N0 = D.initial_state(28e6, 4e6, 5e6, 3.8e6)
    n = 4000
    r = C.simulate(C.CoupledParams(), lambda t: np.full(n, 0.3), [N0], horizon_years=3, n_paths=n, seed=3)
    p, theory = r.ended.mean(), 1 - np.exp(-0.9)
    assert abs(p - theory) < 4 * np.sqrt(theory * (1 - theory) / n)
    assert r.conservation_error == 0
    assert (r.cohesion > 0).all() and (r.cohesion < 1).all()


def test_zero_links_mean_structure_cannot_move_termination():
    N0 = D.initial_state(28e6, 4e6, 5e6, 3.8e6)
    hz = lambda t: np.full(2000, 0.2)
    a = C.simulate(C.CoupledParams(), hz, [N0], horizon_years=2, n_paths=2000, seed=9)
    b = C.simulate(C.with_overrides(C.CoupledParams(), mu_S=-0.5, war_damage={"attrition": 0.08}), hz, [N0],
                   horizon_years=2, n_paths=2000, seed=9)
    assert np.array_equal(a.ended, b.ended)


def test_common_random_numbers_without_links():
    """With termination links off, changing support, regime rates or migration must not move end times."""
    import numpy as np

    from alphalytica.systems import coupled as C
    from alphalytica.systems import demography as D

    pop = [D.initial_state(28e6, 4e6, 5e6, 3.7e6) // 1000]
    hz = lambda t: np.full(500, 0.4)
    base = C.simulate(C.CoupledParams(), hz, pop, horizon_years=3, n_paths=500, seed=7)
    Q = np.array([[-0.9, 0.6, 0.3], [0.8, -0.9, 0.1], [0.5, 0.1, -0.6]])
    alt = C.simulate(C.with_overrides(C.CoupledParams(), mu_S=-0.5, Q=Q), hz, pop, horizon_years=3,
                     n_paths=500, seed=7, demog_params=[D.DemographyParams(out_refugee=0.004)])
    assert np.array_equal(base.end_time, alt.end_time)
    linked = C.simulate(C.with_overrides(C.CoupledParams(), gamma_S=-2.0, mu_S=-0.5), hz, pop,
                        horizon_years=3, n_paths=500, seed=7)
    assert not np.array_equal(base.end_time, linked.end_time)
