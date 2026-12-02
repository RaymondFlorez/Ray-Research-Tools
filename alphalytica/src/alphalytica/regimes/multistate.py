"""Conflict regimes from UCDP conflict-years.

Observable states per conflict and calendar year (all UCDP conflict types, 1946-2024):

* ``W`` war-intensity year (1,000+ battle deaths)
* ``M`` minor-intensity year (25-999)
* ``D`` dormant: no UCDP record that year, after the conflict's first active year

Three model classes are compared on transitions in held-out years (temporal split,
no leakage):

1. ``MarkovChain``: first-order homogeneous chain with a Dirichlet(1) posterior.
2. ``DurationMarkov``: transition probabilities depend on time already spent in
   the current state (a discrete-time semi-Markov model) through a multinomial
   logit in log-duration, per origin state.
3. ``CategoricalHMM``: K latent regimes emitting the observed state; fitted by
   Baum-Welch with restarts. The latent regimes are unlabelled; any name we
   give them (e.g. "frozen conflict") is interpretation, not estimation.

The regimes named in the project brief (economic deterioration, institutional
stress, ...) are not identifiable from these data: no monthly, cross-national,
leak-free series for them exists in the accessible sources. That gap is
recorded in the audit rather than papered over with invented labels.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyreadr
from scipy.optimize import minimize
from scipy.special import logsumexp

from ..paths import RAW

STATES = ("W", "M", "D")
S2I = {s: i for i, s in enumerate(STATES)}


def conflict_sequences(last_year: int = 2024) -> dict[int, list[tuple[int, str]]]:
    acd = pyreadr.read_r(RAW / "ucdp_acd.rda")["ucdp_acd"]
    yr = acd.groupby(["conflict_id", "year"]).intensity_level.max().reset_index()
    seqs = {}
    for cid, g in yr.groupby("conflict_id"):
        first = int(g.year.min())
        active = dict(zip(g.year.astype(int), g.intensity_level.astype(int)))
        seqs[int(cid)] = [(y, ("W" if active.get(y) == 2 else "M" if active.get(y) == 1 else "D"))
                          for y in range(first, last_year + 1)]
    return seqs


def transitions(seqs, year_from=None, year_to=None) -> pd.DataFrame:
    """One row per (conflict, year t -> t+1) with time-in-state before the transition."""
    rows = []
    for cid, seq in seqs.items():
        dur = 1
        for (y0, s0), (y1, s1) in zip(seq[:-1], seq[1:]):
            if (year_from is None or y1 >= year_from) and (year_to is None or y1 <= year_to):
                rows.append((cid, y1, s0, s1, dur))
            dur = dur + 1 if s1 == s0 else 1
    return pd.DataFrame(rows, columns=["conflict_id", "year", "from", "to", "dur"])


@dataclass
class MarkovChain:
    prior: float = 1.0

    def fit(self, tr: pd.DataFrame):
        C = np.full((3, 3), self.prior)
        for a, b in zip(tr["from"], tr["to"]):
            C[S2I[a], S2I[b]] += 1
        self.counts_ = C
        self.P_ = C / C.sum(1, keepdims=True)
        return self

    def logp(self, tr):
        return np.log(self.P_[[S2I[a] for a in tr["from"]], [S2I[b] for b in tr["to"]]])

    def posterior_draws(self, n, rng):
        return np.stack([np.stack([rng.dirichlet(self.counts_[i]) for i in range(3)]) for _ in range(n)])


@dataclass
class DurationMarkov:
    """P(to = j | from = i, d) = softmax_j(a_ij + b_ij * log d), with a N(0, 2^2) prior on (a, b)."""

    prior_sd: float = 2.0

    def fit(self, tr: pd.DataFrame):
        self.params_ = {}
        for i, s in enumerate(STATES):
            g = tr[tr["from"] == s]
            y = np.array([S2I[t] for t in g["to"]])
            ld = np.log(g["dur"].to_numpy(float))

            def nll(th):
                a, b = th[:3], th[3:]
                eta = a[None, :] + b[None, :] * ld[:, None]
                ll = eta[np.arange(len(y)), y] - logsumexp(eta, axis=1)
                return -(ll.sum() - 0.5 * np.sum(th ** 2) / self.prior_sd ** 2)

            th0 = np.zeros(6)
            # identify by fixing the self-transition logit's slope/intercept to 0
            mask = np.ones(6, bool)
            mask[[i, 3 + i]] = False

            def nll_free(free):
                th = np.zeros(6)
                th[mask] = free
                return nll(th)

            res = minimize(nll_free, th0[mask], method="BFGS")
            th = np.zeros(6)
            th[mask] = res.x
            self.params_[s] = th
        return self

    def probs(self, s, d):
        th = self.params_[s]
        eta = th[:3] + th[3:] * np.log(np.asarray(d, float))[..., None]
        return np.exp(eta - logsumexp(eta, axis=-1, keepdims=True))

    def logp(self, tr):
        out = np.empty(len(tr))
        for k, (a, b, d) in enumerate(zip(tr["from"], tr["to"], tr["dur"])):
            out[k] = np.log(self.probs(a, d)[S2I[b]])
        return out


def _pad(seqs: list[np.ndarray]):
    T = max(len(o) for o in seqs)
    O = np.zeros((len(seqs), T), int)
    mask = np.zeros((len(seqs), T), bool)
    for i, o in enumerate(seqs):
        O[i, :len(o)] = o
        mask[i, :len(o)] = True
    return O, mask


@dataclass
class CategoricalHMM:
    """K-state HMM with categorical emissions, Baum-Welch vectorised over sequences (log space)."""

    K: int = 3
    n_restarts: int = 6
    n_iter: int = 200
    seed: int = 0

    def _forward(self, O, mask, lpi, lA, lB):
        n, T = O.shape
        la = np.full((n, T, self.K), -np.inf)
        la[:, 0] = lpi[None] + lB[:, O[:, 0]].T
        for t in range(1, T):
            nxt = logsumexp(la[:, t - 1, :, None] + lA[None], axis=1) + lB[:, O[:, t]].T
            la[:, t] = np.where(mask[:, t, None], nxt, la[:, t - 1])
        return la

    def _backward(self, O, mask, lA, lB):
        n, T = O.shape
        lb = np.zeros((n, T, self.K))
        for t in range(T - 2, -1, -1):
            nxt = logsumexp(lA[None] + (lB[:, O[:, t + 1]].T + lb[:, t + 1])[:, None, :], axis=2)
            lb[:, t] = np.where(mask[:, t + 1, None], nxt, 0.0)
        return lb

    def fit(self, seqs: list[np.ndarray]):
        O, mask = _pad(seqs)
        last = mask.sum(1) - 1
        rng = np.random.default_rng(self.seed)
        best = None
        for _ in range(self.n_restarts):
            pi = rng.dirichlet(np.ones(self.K))
            A = rng.dirichlet(np.ones(self.K), size=self.K) + 2 * np.eye(self.K)
            A /= A.sum(1, keepdims=True)
            B = rng.dirichlet(np.ones(3), size=self.K)
            prev = -np.inf
            for _ in range(self.n_iter):
                lpi, lA, lB = np.log(pi), np.log(A), np.log(B)
                la = self._forward(O, mask, lpi, lA, lB)
                lb = self._backward(O, mask, lA, lB)
                ll_seq = logsumexp(la[np.arange(len(O)), last], axis=1)
                tot = ll_seq.sum()
                g = np.exp(la + lb - ll_seq[:, None, None]) * mask[..., None]
                xi = (la[:, :-1, :, None] + lA[None, None] + (lB[:, O[:, 1:]].transpose(1, 2, 0) + lb[:, 1:])[:, :, None, :]
                      - ll_seq[:, None, None, None])
                xi = np.exp(xi) * mask[:, 1:, None, None]
                pi = g[:, 0].sum(0) + 1e-3
                A = xi.sum((0, 1)) + 1e-3
                B = np.stack([(g * (O[..., None] == j)[..., 0:1]).sum((0, 1)) for j in range(3)], 1) + 1e-3
                pi, A, B = pi / pi.sum(), A / A.sum(1, keepdims=True), B / B.sum(1, keepdims=True)
                if tot - prev < 1e-5:
                    break
                prev = tot
            if best is None or tot > best[0]:
                best = (tot, pi, A, B)
        self.loglik_, self.pi_, self.A_, self.B_ = best
        order = np.argsort(-self.B_[:, 0])  # regimes sorted by probability of emitting a war year
        self.pi_, self.A_, self.B_ = self.pi_[order], self.A_[np.ix_(order, order)], self.B_[order]
        return self

    def one_step_logp(self, seqs: list[np.ndarray]) -> list[np.ndarray]:
        """log P(o_t | o_1..t-1) for every t >= 1 in every sequence, from one forward pass."""
        O, mask = _pad(seqs)
        la = self._forward(O, mask, np.log(self.pi_), np.log(self.A_), np.log(self.B_))
        filt = np.exp(la - logsumexp(la, axis=2, keepdims=True))
        pred_state = filt[:, :-1] @ self.A_  # (n, T-1, K)
        pred_obs = pred_state @ self.B_  # (n, T-1, 3)
        lp = np.log(np.take_along_axis(pred_obs, O[:, 1:, None], 2)[..., 0])
        return [lp[i, :len(s) - 1] for i, s in enumerate(seqs)]

    def n_params(self):
        return (self.K - 1) + self.K * (self.K - 1) + self.K * 2


def evaluate(split_year: int = 2005, hmm_K=(2, 3, 4)) -> dict:
    """Fit on transitions into years < split_year, score one-step predictions for years >= split_year."""
    seqs = conflict_sequences()
    tr_train = transitions(seqs, year_to=split_year - 1)
    tr_test = transitions(seqs, year_from=split_year)
    res = {"n_train": len(tr_train), "n_test": len(tr_test), "split_year": split_year, "models": {}}
    mc = MarkovChain().fit(tr_train)
    res["models"]["markov"] = dict(test_logp=float(mc.logp(tr_test).sum()), n_params=6)
    dm = DurationMarkov().fit(tr_train)
    res["models"]["duration_markov"] = dict(test_logp=float(dm.logp(tr_test).sum()), n_params=12)
    train_obs = [np.array([S2I[s] for y, s in seq if y < split_year]) for seq in seqs.values()]
    train_obs = [o for o in train_obs if len(o) >= 2]
    full = [(np.array([S2I[s] for _, s in seq]), np.array([y for y, _ in seq])) for seq in seqs.values()]
    full = [(o, y) for o, y in full if len(o) >= 2]
    for K in hmm_K:
        h = CategoricalHMM(K=K).fit(train_obs)
        lps = h.one_step_logp([o for o, _ in full])
        lp = float(sum(l[(y[1:] >= split_year)].sum() for l, (_, y) in zip(lps, full)))
        res["models"][f"hmm_K{K}"] = dict(test_logp=float(lp), n_params=h.n_params(), train_loglik=float(h.loglik_),
                                          A=h.A_.round(3).tolist(), B=h.B_.round(3).tolist())
    res["markov_P"] = mc.P_.round(4).tolist()
    res["markov_counts"] = mc.counts_.tolist()
    return res


def war_exit_profile(dm: DurationMarkov, max_d: int = 12) -> pd.DataFrame:
    """P(leave war intensity next year | d years at war), split into -> minor and -> dormant."""
    rows = []
    for d in range(1, max_d + 1):
        p = dm.probs("W", d)
        rows.append(dict(years_at_war=d, p_stay_war=p[0], p_to_minor=p[1], p_to_dormant=p[2]))
    return pd.DataFrame(rows)


def recurrence_profile(dm: DurationMarkov, max_d: int = 15) -> pd.DataFrame:
    """P(reactivation next year | d years dormant): the hazard of a 'terminated' conflict restarting."""
    rows = []
    for d in range(1, max_d + 1):
        p = dm.probs("D", d)
        rows.append(dict(years_dormant=d, p_to_war=p[0], p_to_minor=p[1], p_stay_dormant=p[2]))
    return pd.DataFrame(rows)
