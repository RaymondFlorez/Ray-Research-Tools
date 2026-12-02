r"""Age-structured, compartmental population model (national level).

State: counts :math:`N_{c,a}` for compartments
:math:`c \in \{R_{home}, R_{idp}, O, A\}` (resident non-displaced in government-controlled
territory, internally displaced, outside government control, refugees abroad) and age groups
:math:`a \in \{0\text{-}14, 15\text{-}64, 65+\}`. Compartments are mutually exclusive and
exhaustive: every person is in exactly one cell.

One monthly step applies, in order:

1. deaths     ~ Binomial(N, m_a + excess_c)       (age- and compartment-specific)
2. ageing     ~ Binomial(N, 1/width_a) to the next age group
3. migration  multinomial over destinations with a row-stochastic matrix P_c(regime)
4. births     ~ Poisson(fertility * women of reproductive age proxy), into the mother's compartment
                (refugee births abroad stay abroad)

Conservation is exact by construction: the only changes to the total are births minus
deaths, and ``step`` returns both so tests can assert it.

Parameter values are priors, not estimates: the accessible evidence contains no
age-structured flow data. They are drawn per simulation path so their uncertainty
propagates. Every default below is recorded in docs/registry/assumptions.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

COMPARTMENTS = ("R_home", "R_idp", "O", "A")
AGES = ("0-14", "15-64", "65+")
AGE_WIDTH = np.array([15.0, 50.0, np.inf])


@dataclass
class DemographyParams:
    # Annual baseline mortality by age (prior means; assumption A-DEM-1).
    mortality: np.ndarray = field(default_factory=lambda: np.array([0.0008, 0.006, 0.055]))
    # Annual births per person aged 15-64 (crude proxy; assumption A-DEM-2). Wartime TFR is very low.
    fertility_per_working_age: float = 0.012
    # Monthly migration rates between compartments (row = origin), regime-scaled (A-DEM-3).
    out_refugee: float = 0.0015  # R_home -> A
    idp_rate: float = 0.0008  # R_home -> R_idp
    idp_return: float = 0.004  # R_idp -> R_home
    refugee_return: float = 0.002  # A -> R_home
    occupation_flow: float = 0.0002  # R_home -> O (territorial change moves people with land)
    # Relative propensity to emigrate by age (children leave with mothers; men 18-60 mostly cannot leave).
    age_emigration: np.ndarray = field(default_factory=lambda: np.array([1.4, 0.8, 0.5]))
    excess_mortality: np.ndarray = field(default_factory=lambda: np.array([0.0005, 0.0005, 0.002, 0.0]))


def sample_params(rng: np.random.Generator, base: DemographyParams | None = None, cv: float = 0.3) -> DemographyParams:
    """Lognormal perturbation of every rate with coefficient of variation ``cv`` (epistemic uncertainty)."""
    b = base or DemographyParams()
    ln = lambda x: x * np.exp(rng.normal(-0.5 * np.log1p(cv ** 2), np.sqrt(np.log1p(cv ** 2)), np.shape(x)))
    return DemographyParams(mortality=ln(b.mortality), fertility_per_working_age=ln(b.fertility_per_working_age),
                            out_refugee=ln(b.out_refugee), idp_rate=ln(b.idp_rate), idp_return=ln(b.idp_return),
                            refugee_return=ln(b.refugee_return), occupation_flow=ln(b.occupation_flow),
                            age_emigration=b.age_emigration, excess_mortality=ln(b.excess_mortality))


def _arr(x, P):
    x = np.asarray(x, float)
    return np.broadcast_to(x, (P,) + x.shape[1:] if x.ndim and x.shape[0] == P else (P,) + x.shape)


def migration_matrix(p: DemographyParams, regime_scale: dict, P: int) -> np.ndarray:
    """Row-stochastic monthly transition matrices, shape (P paths, 3 ages, 4 from, 4 to).

    Parameters may be scalars or per-path arrays; ``regime_scale`` values may be per-path arrays.
    """
    g = lambda k: np.broadcast_to(np.asarray(regime_scale.get(k, 1.0), float), (P,))
    e = np.asarray(p.age_emigration, float)  # (3,)
    out = _arr(p.out_refugee, P)[:, None] * e[None, :] * g("outflow")[:, None]
    M = np.zeros((P, 3, 4, 4))
    M[:, :, 0, 3] = out
    M[:, :, 0, 1] = (_arr(p.idp_rate, P) * g("displacement"))[:, None]
    M[:, :, 0, 2] = (_arr(p.occupation_flow, P) * g("territory"))[:, None]
    M[:, :, 1, 0] = (_arr(p.idp_return, P) * g("return"))[:, None]
    M[:, :, 1, 3] = out
    M[:, :, 3, 0] = (_arr(p.refugee_return, P) * g("return"))[:, None]
    M = np.minimum(M, 0.2)
    idx = np.arange(4)
    M[:, :, idx, idx] = 0.0
    M[:, :, idx, idx] = 1.0 - M.sum(-1)
    return M


def _multinomial_vec(n: np.ndarray, probs: np.ndarray, rng) -> np.ndarray:
    """Vectorised multinomial by sequential conditional binomials. n (...), probs (..., K) -> (..., K)."""
    out = np.zeros(probs.shape, np.int64)
    remaining = n.astype(np.int64).copy()
    rem_p = np.ones(n.shape)
    K = probs.shape[-1]
    for k in range(K - 1):
        q = np.clip(np.divide(probs[..., k], rem_p, out=np.zeros_like(rem_p), where=rem_p > 1e-15), 0, 1)
        draw = rng.binomial(remaining, q)
        out[..., k] = draw
        remaining -= draw
        rem_p = rem_p - probs[..., k]
    out[..., K - 1] = remaining
    return out


def step(N: np.ndarray, p: DemographyParams, regime_scale: dict, rng: np.random.Generator, dt_years: float = 1 / 12):
    """One stochastic step for P paths at once. N: (P, 4 compartments, 3 ages) integer persons.

    Returns (N_next, births (P,), deaths (P,)). Conservation: N_next.sum((1,2)) == N.sum((1,2)) + births - deaths.
    """
    N = np.array(N, np.int64, copy=True)
    single = N.ndim == 2
    if single:
        N = N[None]
    P = N.shape[0]
    g = lambda k: np.broadcast_to(np.asarray(regime_scale.get(k, 1.0), float), (P,))
    mort = _arr(p.mortality, P).reshape(P, 1, 3) if np.ndim(p.mortality) == 2 else np.asarray(p.mortality)[None, None, :]
    exc = _arr(p.excess_mortality, P).reshape(P, 4, 1) if np.ndim(p.excess_mortality) == 2 else np.asarray(p.excess_mortality)[None, :, None]
    q = 1 - np.exp(-(mort + exc * g("violence")[:, None, None]) * dt_years)
    deaths = rng.binomial(N, np.broadcast_to(q, N.shape))
    N -= deaths
    up = rng.binomial(N[:, :, :2], np.broadcast_to(1 - np.exp(-dt_years / AGE_WIDTH[:2]), N[:, :, :2].shape))
    N[:, :, :2] -= up
    N[:, :, 1:] += up
    M = migration_matrix(p, regime_scale, P)  # (P, 3, 4, 4)
    moved = _multinomial_vec(np.transpose(N, (0, 2, 1)), M, rng)  # (P, 3 ages, 4 from, 4 to)
    N = np.transpose(moved.sum(2), (0, 2, 1))
    fert = _arr(p.fertility_per_working_age, P)
    lam = fert[:, None] * N[:, :, 1] * dt_years * g("fertility")[:, None]
    births = rng.poisson(lam)
    N[:, :, 0] += births
    b, d = births.sum(1), deaths.sum((1, 2))
    if single:
        return N[0], int(b[0]), int(d[0])
    return N, b, d


def stack_params(params: list[DemographyParams]) -> DemographyParams:
    """Stack per-path parameter draws into one DemographyParams of arrays (leading axis = path)."""
    f = lambda name: np.stack([np.asarray(getattr(q, name), float) for q in params])
    return DemographyParams(mortality=f("mortality"), fertility_per_working_age=f("fertility_per_working_age"),
                            out_refugee=f("out_refugee"), idp_rate=f("idp_rate"), idp_return=f("idp_return"),
                            refugee_return=f("refugee_return"), occupation_flow=f("occupation_flow"),
                            age_emigration=params[0].age_emigration, excess_mortality=f("excess_mortality"))


def initial_state(R: float, O: float, A: float, idp: float, age_shares=(0.15, 0.66, 0.19),
                  refugee_age_shares=(0.28, 0.58, 0.14)) -> np.ndarray:
    """Build N from compartment totals (persons). Age shares are assumptions A-DEM-4/5."""
    a = np.asarray(age_shares)
    ra = np.asarray(refugee_age_shares)
    tot = np.array([R - idp, idp, O, A])
    shares = np.vstack([a, a, a, ra])
    return np.round(tot[:, None] * shares).astype(np.int64)


def summarise(N: np.ndarray, participation: float = 0.62) -> dict:
    gct = N[0] + N[1]
    return dict(total=int(N.sum()), gct=int(gct.sum()), idp=int(N[1].sum()), occupied=int(N[2].sum()),
                abroad=int(N[3].sum()), working_age_gct=int(gct[1]),
                economically_active_gct=float(gct[1] * participation),
                dependency_ratio_gct=float((gct[0] + gct[2]) / max(gct[1], 1)))
