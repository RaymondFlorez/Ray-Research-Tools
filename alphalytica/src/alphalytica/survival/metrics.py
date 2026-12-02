"""Censoring-aware forecast evaluation.

All scores work on a predicted conditional survival curve S(t | T > a, x) on a
time grid and an outcome known only as an interval (L, U] (U = inf for
right-censored). Exact outcomes are widened to a one-month window so every
model, including step-function baselines, is scored on the same footing.

Scores
------
log_score         log P(L < T <= U | T > a). Proper for interval outcomes. Higher is better.
brier(h)          (F(a+h) - 1{T <= a+h})^2, only where the indicator is known.
                  Rows whose outcome is ambiguous at h (interval straddles a+h, or
                  censored before a+h) are excluded and counted, not imputed.
ibs               Brier averaged over a horizon grid.
c_index           Harrell's concordance using predicted median remaining time,
                  over pairs whose order is certain.
coverage(level)   Whether the central predictive interval contains the outcome
                  interval; partial overlaps are ambiguous and excluded.
sharpness(level)  Mean width (years) of the central predictive interval.
"""

from __future__ import annotations

import numpy as np

MONTH = 1 / 24  # half-width of the exact-outcome window, in years


def _interp_S(grid, S, t):
    """Evaluate a survival curve (rows) at times t (per row) by step interpolation."""
    t = np.asarray(t, float)
    idx = np.searchsorted(grid, t, side="right") - 1
    out = np.where(idx < 0, 1.0, S[np.arange(len(S)), np.clip(idx, 0, len(grid) - 1)])
    out = np.where(np.isinf(t), 0.0, out)
    return out


def outcome_window(lower, upper):
    lower, upper = np.asarray(lower, float), np.asarray(upper, float)
    exact = np.isclose(lower, upper)
    return np.where(exact, np.maximum(lower - MONTH, 0), lower), np.where(exact, upper + MONTH, upper)


def log_score(grid, S, entry, lower, upper, floor=1e-6):
    """grid holds absolute durations; S[i] already conditional on T > entry[i]."""
    L, U = outcome_window(lower, upper)
    L = np.maximum(L, entry)
    SL, SU = _interp_S(grid, S, L), _interp_S(grid, S, U)
    p = np.clip(SL - SU, floor, 1.0)
    return np.log(p)


def brier(grid, S, entry, lower, upper, h):
    t = entry + h
    Ft = 1 - _interp_S(grid, S, t)
    yes = upper <= t
    no = lower > t
    known = yes | no
    y = yes.astype(float)
    return np.where(known, (Ft - y) ** 2, np.nan), known


def ibs(grid, S, entry, lower, upper, horizons):
    vals = np.column_stack([brier(grid, S, entry, lower, upper, h)[0] for h in horizons])
    return np.nanmean(vals, axis=1)


def quantile_from_curve(grid, S, q):
    F = 1 - S
    out = np.full(len(S), np.inf)
    for i in range(len(S)):
        hit = np.where(F[i] >= q)[0]
        if len(hit):
            out[i] = grid[hit[0]]
    return out


def pit_bounds(grid, S, entry, lower, upper):
    """Non-randomised PIT for interval outcomes (Czado, Gneiting & Held 2009):
    the outcome's PIT lies in [F(L), F(U)] where F is the conditional predictive CDF.
    Right-censored rows have U = inf, so their PIT is only bounded below."""
    L, U = outcome_window(lower, upper)
    L = np.maximum(L, entry)
    return 1 - _interp_S(grid, S, L), 1 - _interp_S(grid, S, U)


def coverage(grid, S, entry, lower, upper, level):
    """Expected coverage of the central ``level`` interval, assuming the PIT is uniform
    within [F(L), F(U)]. Equals the usual 0/1 coverage for exact outcomes."""
    a = (1 - level) / 2
    pl, pu = pit_bounds(grid, S, entry, lower, upper)
    width = np.maximum(pu - pl, 1e-12)
    overlap = np.clip(np.minimum(pu, 1 - a) - np.maximum(pl, a), 0, None)
    cov = np.where(pu - pl < 1e-9, ((pl >= a) & (pl <= 1 - a)).astype(float), overlap / width)
    lo, hi = quantile_from_curve(grid, S, a), quantile_from_curve(grid, S, 1 - a)
    return cov, hi - lo


def pit_histogram(pl, pu, bins=10):
    """Expected PIT histogram counts, spreading each row's PIT uniformly over [pl, pu]."""
    edges = np.linspace(0, 1, bins + 1)
    out = np.zeros(bins)
    for a, b in zip(pl, pu):
        if b - a < 1e-9:
            out[min(int(a * bins), bins - 1)] += 1
        else:
            out += np.clip(np.minimum(edges[1:], b) - np.maximum(edges[:-1], a), 0, None) / (b - a)
    return out


def c_index(pred_time, lower, upper):
    """Harrell's C on pairs with certain order: i ended (finite U_i) before j could have (U_i < L_j)."""
    n = len(pred_time)
    conc = disc = ties = 0
    for i in range(n):
        if not np.isfinite(upper[i]):
            continue
        for j in range(n):
            if i != j and upper[i] < lower[j]:
                if pred_time[i] < pred_time[j]:
                    conc += 1
                elif pred_time[i] > pred_time[j]:
                    disc += 1
                else:
                    ties += 1
    tot = conc + disc + ties
    return (conc + 0.5 * ties) / tot if tot else np.nan, tot


def calibration_table(pred, outcome, bins=(0, 0.2, 0.4, 0.6, 0.8, 1.0001)):
    pred, outcome = np.asarray(pred), np.asarray(outcome)
    ok = ~np.isnan(outcome)
    rows = []
    for lo, hi in zip(bins[:-1], bins[1:]):
        m = ok & (pred >= lo) & (pred < hi)
        if m.sum():
            rows.append(dict(bin_lo=lo, bin_hi=min(hi, 1.0), n=int(m.sum()), mean_pred=float(pred[m].mean()),
                             obs_freq=float(outcome[m].mean())))
    return rows
