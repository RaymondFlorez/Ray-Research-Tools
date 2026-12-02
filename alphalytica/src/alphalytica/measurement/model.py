r"""Bayesian measurement model for Ukraine's population compartments.

Latent state on a quarterly grid :math:`t = 2021Q4, \dots, 2026Q4` (millions of people):

* :math:`R_t` residents of government-controlled territory (GCT)
* :math:`O_t` residents of territory outside government control
* :math:`A_t` refugees abroad (recorded registrations)
* :math:`\phi_t` share of :math:`R_t` that is internally displaced

Dynamics: Gaussian random walks on :math:`\log R, \log O, \log A, \text{logit}\,\phi`.

Observation model, for report :math:`j` of instrument :math:`s(j)`:

.. math::
    \log Y_j = \log h_j(X_{t(j)}) + b_{s(j)} + \epsilon_j,\qquad
    \epsilon_j \sim t_4(0, \sigma_{c(j)})

with :math:`h` = :math:`R` (GCT estimates), :math:`R+O` (WPP total de facto),
:math:`A` (refugee registrations), :math:`\phi R` (IDP surveys). Instrument
biases :math:`b_s \sim N(0, \tau_{c(s)}^2)` with :math:`\tau` set by the
reliability class. Reports that share an instrument share :math:`b_s`, which is
how correlated errors between dependent sources enter. Reports that share a
root measurement were already collapsed to one by ``ingest.evidence.independent``.

What this model can and cannot identify
---------------------------------------
Biases are identified only *relative to each other and to their priors*: there
is no gold-standard count of Ukraine's population. :math:`O_t` appears only
inside the WPP total, whose own bias prior is wide, so :math:`O_t` is weakly
identified. ``contraction`` reports 1 - var(posterior)/var(prior) for each
quantity so weakly identified quantities are flagged rather than reported as
estimates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import jax
import jax.numpy as jnp
import numpy as np
import numpyro
import numpyro.distributions as dist
from numpyro.infer import MCMC, NUTS, Predictive

from ..provenance.schema import Observation, Reliability

jax.config.update("jax_enable_x64", True)

T0 = date(2021, 7, 1)
N_Q = 22  # 2021Q3 .. 2026Q4
INNOV_DF = 3.0  # heavy-tailed share innovations: allow abrupt flight without a funnel as severe as df=2
VARIABLES = {
    "population_gct_resident": 0,
    "population_total_defacto": 1,
    "refugees_abroad_recorded": 2,
    "idps": 3,
}
# Prior scale of instrument bias on the log scale, and of report-level noise, by reliability class.
# These are subjective and stated as such; docs/04 justifies the ordering, not the exact values.
BIAS_SD = {
    Reliability.OFFICIAL_STATISTIC: 0.05, Reliability.INTERNATIONAL_AGENCY: 0.07,
    Reliability.ACADEMIC_ESTIMATE: 0.07, Reliability.MEDIA_ANALYSIS: 0.12,
    Reliability.GOVERNMENT_CLAIM: 0.25, Reliability.UNVERIFIED: 0.3,
}
NOISE_SD = {k: v / 2 for k, v in BIAS_SD.items()}


def quarter_index(d: date) -> int:
    return int(round(((d.year - T0.year) * 12 + (d.month - T0.month) + d.day / 30.0) / 3.0))


@dataclass
class Prepared:
    y: np.ndarray  # log millions
    kind: np.ndarray
    q: np.ndarray
    inst: np.ndarray
    bias_sd: np.ndarray
    noise_sd: np.ndarray
    instruments: list[str]
    obs_ids: list[str]


def prepare(obs: list[Observation], start_year: int = 2021, exclude_instruments: tuple = ()) -> Prepared:
    rows = []
    for o in obs:
        if o.variable not in VARIABLES or o.value is None or o.instrument_key in exclude_instruments:
            continue
        mid = o.period_start + (o.period_end - o.period_start) / 2
        if mid.year < start_year:
            continue
        qi = quarter_index(mid)
        if not 0 <= qi < N_Q:
            continue
        rows.append((o, qi))
    instruments = sorted({o.instrument_key for o, _ in rows})
    return Prepared(
        y=np.log(np.array([o.value for o, _ in rows]) / 1e6),
        kind=np.array([VARIABLES[o.variable] for o, _ in rows]),
        q=np.array([qi for _, qi in rows]),
        inst=np.array([instruments.index(o.instrument_key) for o, _ in rows]),
        bias_sd=np.array([BIAS_SD[o.reliability] for o, _ in rows]),
        noise_sd=np.array([NOISE_SD[o.reliability] for o, _ in rows]),
        instruments=instruments, obs_ids=[o.obs_id for o, _ in rows],
    )


# Instrument-specific overrides of the class-based bias prior, each with a reason.
BIAS_SD_OVERRIDE = {
    "World Bank WDI population_total_defacto (UN WPP for population)":
        (0.15, "WPP wartime values are demographic projections, not counts; WPP 2024 shows a rise in 2025 that no count supports."),
}


def _inst_bias_sd(p: Prepared):
    sd = np.zeros(len(p.instruments))
    for i, name in enumerate(p.instruments):
        sd[i] = BIAS_SD_OVERRIDE.get(name, (p.bias_sd[p.inst == i].max(), ""))[0]
    return sd


def model(y, kind, q, inst, noise_sd, inst_bias_sd, nu=4.0):
    """Population conservation: P_t = R_t + O_t + A_t exactly. The split moves freely
    (heavy-tailed innovations allow 2022-scale flight in one quarter); the total
    moves slowly (natural decrease, unregistered emigration)."""
    # Total Ukrainian population (in territory + registered refugees), 2021Q3, millions.
    log_P0 = numpyro.sample("log_P0", dist.Normal(jnp.log(40.0), 0.15))
    drift = numpyro.sample("drift_P", dist.Normal(-0.003, 0.003))  # per quarter; ~ -1.2%/yr prior mean
    s_P = numpyro.sample("sigma_P", dist.HalfNormal(0.01))
    eP = numpyro.sample("eps_P", dist.Normal(0, 1).expand([N_Q - 1]).to_event(1))
    log_P = numpyro.deterministic("log_P", jnp.concatenate([log_P0[None], log_P0 + jnp.cumsum(drift + s_P * eP)]))

    # Shares on the simplex via logits relative to R. Prewar: occupied share Beta(2, 12)
    # (a stated subjective prior), registered refugees ~0.25% (logit -6).
    share_o0 = numpyro.sample("share_occupied0", dist.Beta(2.0, 12.0))
    zO0 = jnp.log(share_o0) - jnp.log1p(-share_o0)
    zA0 = numpyro.sample("zA0", dist.Normal(-6.0, 1.0))
    s_zO = numpyro.sample("sigma_zO", dist.HalfNormal(0.1))
    s_zA = numpyro.sample("sigma_zA", dist.HalfNormal(0.5))
    eO = numpyro.sample("eps_zO", dist.StudentT(INNOV_DF, 0, 1).expand([N_Q - 1]).to_event(1))
    eA = numpyro.sample("eps_zA", dist.StudentT(INNOV_DF, 0, 1).expand([N_Q - 1]).to_event(1))
    zO = jnp.concatenate([zO0[None], zO0 + jnp.cumsum(s_zO * eO)])
    zA = jnp.concatenate([zA0[None], zA0 + jnp.cumsum(s_zA * eA)])
    logits = jnp.stack([jnp.zeros(N_Q), zO, zA])
    log_shares = logits - jax.scipy.special.logsumexp(logits, axis=0)
    logR = numpyro.deterministic("log_R", log_P + log_shares[0])
    logO = numpyro.deterministic("log_O", log_P + log_shares[1])
    logA = numpyro.deterministic("log_A", log_P + log_shares[2])

    logit_phi0 = numpyro.sample("logit_phi0", dist.Normal(-4.0, 1.0))
    s_phi = numpyro.sample("sigma_phi", dist.HalfNormal(0.5))
    ep = numpyro.sample("eps_phi", dist.StudentT(INNOV_DF, 0, 1).expand([N_Q - 1]).to_event(1))
    lphi = numpyro.deterministic("logit_phi", jnp.concatenate([logit_phi0[None], logit_phi0 + jnp.cumsum(s_phi * ep)]))

    b = numpyro.sample("bias", dist.Normal(0.0, 1.0).expand([len(inst_bias_sd)]).to_event(1)) * inst_bias_sd
    numpyro.deterministic("bias_scaled", b)
    logTot = jnp.logaddexp(logR, logO)
    logIDP = logR + jax.nn.log_sigmoid(lphi)
    h = jnp.stack([logR, logTot, logA, logIDP])  # (4, N_Q)
    mu = h[kind, q] + b[inst]
    numpyro.sample("y", dist.StudentT(nu, mu, noise_sd), obs=y)


@dataclass
class MeasurementModel:
    num_warmup: int = 1500
    num_samples: int = 1500
    num_chains: int = 4
    seed: int = 0

    def _args(self, p: Prepared):
        return (jnp.asarray(p.y), jnp.asarray(p.kind), jnp.asarray(p.q), jnp.asarray(p.inst),
                jnp.asarray(p.noise_sd), jnp.asarray(_inst_bias_sd(p)))

    def fit(self, p: Prepared):
        self.p_ = p
        mcmc = MCMC(NUTS(model, target_accept_prob=0.95), num_warmup=self.num_warmup, num_samples=self.num_samples,
                    num_chains=self.num_chains, chain_method="sequential", progress_bar=False)
        mcmc.run(jax.random.PRNGKey(self.seed), *self._args(p))
        self.mcmc_ = mcmc
        self.samples_ = {k: np.asarray(v) for k, v in mcmc.get_samples().items()}
        return self

    def prior(self, n=4000, seed=1):
        args = list(self._args(self.p_))
        args[0] = None
        pr = Predictive(model, num_samples=n)(jax.random.PRNGKey(seed), *args)
        pr["y_prior"] = pr.pop("y")
        return {k: np.asarray(v) for k, v in pr.items()}

    def diagnostics(self):
        import arviz as az

        idata = az.from_numpyro(self.mcmc_)
        summ = az.summary(idata, var_names=["log_P0", "drift_P", "sigma_P", "share_occupied0", "zA0", "sigma_zO",
                                            "sigma_zA", "sigma_phi", "bias"])
        return dict(divergences=int(np.asarray(self.mcmc_.get_extra_fields()["diverging"]).sum()),
                    max_rhat=float(summ.r_hat.max()), min_ess_bulk=float(summ.ess_bulk.min()), summary=summ)

    def latent_summary(self, prior: dict | None = None) -> list[dict]:
        s = self.samples_
        R, O, A = np.exp(s["log_R"]), np.exp(s["log_O"]), np.exp(s["log_A"])
        I = R / (1 + np.exp(-s["logit_phi"]))
        pr = prior
        out = []
        for qi in range(N_Q):
            y = T0.year + (T0.month - 1 + 3 * qi) // 12
            m = (T0.month - 1 + 3 * qi) % 12 + 1
            rec = dict(quarter=f"{y}-{m:02d}")
            for name, arr, parr in [("R_gct", R, None if pr is None else np.exp(pr["log_R"])),
                                    ("O_occupied", O, None if pr is None else np.exp(pr["log_O"])),
                                    ("A_abroad", A, None if pr is None else np.exp(pr["log_A"])),
                                    ("IDP", I, None if pr is None else np.exp(pr["log_R"]) / (1 + np.exp(-pr["logit_phi"]))),
                                    ("total_in_territory", R + O, None if pr is None else np.exp(pr["log_R"]) + np.exp(pr["log_O"]))]:
                v = arr[:, qi]
                rec[f"{name}_median"] = float(np.median(v))
                rec[f"{name}_q05"] = float(np.quantile(v, 0.05))
                rec[f"{name}_q95"] = float(np.quantile(v, 0.95))
                if parr is not None:
                    pv = np.log(parr[:, qi])
                    rec[f"{name}_contraction"] = float(1 - np.var(np.log(v)) / np.var(pv))
            out.append(rec)
        return out

    def bias_summary(self) -> list[dict]:
        b = self.samples_["bias_scaled"]
        return [dict(instrument=n, bias_median=float(np.median(b[:, i])), q05=float(np.quantile(b[:, i], 0.05)),
                     q95=float(np.quantile(b[:, i], 0.95)), multiplicative_median=float(np.exp(np.median(b[:, i]))))
                for i, n in enumerate(self.p_.instruments)]
