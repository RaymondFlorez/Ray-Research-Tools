"""Historical interstate conflict database.

Definitions (used everywhere in the package; see docs/03_historical_database.md)
--------------------------------------------------------------------------------
war
    COW: sustained combat between two or more states with at least 1,000
    battle deaths in a 12-month period. UCDP "war-level": an interstate
    conflict-episode that reaches intensity 2 (1,000+ battle deaths in a
    calendar year) at least once. UCDP "armed conflict": 25+ deaths.
termination
    The end of the war *spell* as coded by the source: COW war end date,
    UCDP episode end (a calendar year with fewer than 25 battle deaths
    follows). It is not the end of the political dispute.
decisive
    COW outcome codes 1/2 (a winner and a loser).
non_decisive
    COW codes 3 (compromise) and 6 (stalemate). Pooled because compromise
    has only 2 cases in COW v4.0.
transformed
    COW code 4: the war became another type of war (e.g. intra-state).
    Treated as a competing cause, not as censoring: the interstate spell did end.
unknown cause
    No final-year outcome recorded. The spell ended; the cause is missing.
    Bayesian competing-risk models marginalise over the cause.
ceasefire / armistice / negotiated settlement
    Not separately coded by the accessible data. Recorded as a data gap.
    Where the war ended by armistice (Korea 1953) COW codes it by battlefield
    outcome, so 'non_decisive' is the closest available proxy.
transition to lower-intensity conflict
    UCDP: an episode ends but the conflict recurs later. Captured by the
    multi-state model on UCDP conflict-years (regimes.multistate), not here.
right censoring
    UCDP episodes active in the final coverage year (2024) without an end
    date are censored at 2024-12-31, including Russia-Ukraine.
interval censoring
    COW durations come from dyad-year rows, so a war seen in years s..e has
    duration in (max(e-s-1, 0), e-s+1] years.

Covariates are measured *before onset* (capabilities in year s-1, onset-year
participants only) so nothing that happens during the war leaks into them.
Battle deaths are recorded for description but must never be used as a
predictor of duration: they are an outcome of duration.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pyreadr

from ..paths import RAW

UCDP_COVERAGE_END = date(2024, 12, 31)
PRECISION_WIDTH_YEARS = {1: 0.0, 2: 6 / 365.25, 3: 7 / 365.25, 4: 31 / 365.25, 5: 0.5, 6: 1.0, 7: 1.0}
CAUSES = ("decisive", "non_decisive", "transformed")
OUTCOME_MAP = {1: "decisive", 2: "decisive", 3: "non_decisive", 6: "non_decisive", 4: "transformed"}


def _read(name: str) -> pd.DataFrame:
    return pyreadr.read_r(RAW / f"{name}.rda")[name]


def _cinc_lookup() -> pd.Series:
    nmc = _read("cow_nmc")
    return nmc.set_index(["ccode", "year"])["cinc"]


def _majors() -> pd.DataFrame:
    return _read("cow_majors")


MAJORS_LIST_END = 2016


def _is_major(ccode: float, year: int, majors: pd.DataFrame) -> bool:
    # The COW majors list (2016 version) stops in 2016. Status after 2016 is
    # carried forward from 2016: an assumption, flagged in the source registry.
    year = min(year, MAJORS_LIST_END)
    m = majors[(majors.ccode == ccode) & (majors.styear <= year) & (majors.endyear >= year)]
    return len(m) > 0


def _side_cinc(states_a: set, states_b: set, year: int, cinc: pd.Series) -> tuple[float, float, int]:
    """Sum CINC by side in ``year``; returns (side_a, side_b, n_missing). Missing is not zero: it is counted."""
    miss = 0
    tot = []
    for side in (states_a, states_b):
        s = 0.0
        for c in side:
            v = cinc.get((c, year), np.nan)
            if np.isnan(v):
                miss += 1
            else:
                s += v
        tot.append(s)
    return tot[0], tot[1], miss


def _covariates(a: set, b: set, onset_year: int, cinc: pd.Series, majors: pd.DataFrame) -> dict:
    yr = min(onset_year - 1, 2022)
    ca, cb, miss = _side_cinc(a, b, yr, cinc)
    strong, weak = max(ca, cb), min(ca, cb)
    return dict(
        cinc_side_a=ca, cinc_side_b=cb, cinc_missing_states=miss,
        log_cap_ratio=float(np.log(strong / weak)) if weak > 0 else np.nan,
        joint_cinc_share=ca + cb,
        major_power_involved=any(_is_major(c, onset_year, majors) for c in a | b),
        n_onset_states=len(a | b),
        era=("pre_1914" if onset_year < 1914 else "1914_1945" if onset_year <= 1945 else "post_1945"),
    )


def build_cow() -> pd.DataFrame:
    w = _read("cow_war_inter")
    cinc, majors = _cinc_lookup(), _majors()
    rows = []
    for wn, g in w.groupby("warnum"):
        s, e = int(g.year.min()), int(g.year.max())
        onset = g[g.year == s]
        a = set(onset.loc[onset.sidea1 == 1, "ccode1"]) | set(onset.loc[onset.sidea2 == 1, "ccode2"])
        b = set(onset.loc[onset.sidea1 == 2, "ccode1"]) | set(onset.loc[onset.sidea2 == 2, "ccode2"])
        codes = set(g.loc[g.year == e, "outcome1"].dropna().astype(int))
        causes = {OUTCOME_MAP[c] for c in codes if c in OUTCOME_MAP}
        cause = ("decisive" if "decisive" in causes else
                 "non_decisive" if "non_decisive" in causes else
                 "transformed" if "transformed" in causes else None)
        deaths = g.drop_duplicates(["ccode1"]).batdeath1.sum(min_count=1)
        rows.append(dict(
            source="COW", war_id=f"COW-{int(wn)}", name=None, start_year=s, end_year=e,
            start_date=None, end_date=None,
            dur_lower=max(e - s - 1, 0) + (1e-3 if e == s else 0.0), dur_upper=float(e - s + 1),
            dur_exact=np.nan, event=1, censored=0, cause=cause, resumed=bool(g.resume.max() == 1),
            battle_deaths_total=deaths, war_level=True,
            **_covariates(a, b, s, cinc, majors),
        ))
    return pd.DataFrame(rows)


def build_ucdp(war_level_only: bool = False) -> pd.DataFrame:
    acd = _read("ucdp_acd")
    inter = acd[acd.type_of_conflict == "interstate"].copy()
    cinc, majors = _cinc_lookup(), _majors()
    rows = []
    for (cid, st2), g in inter.groupby(["conflict_id", "start_date2"]):
        g = g.sort_values("year")
        start = pd.to_datetime(st2).date()
        ended = g.ep_end.max() == 1
        end = pd.to_datetime(g.loc[g.ep_end == 1, "ep_end_date"].iloc[0]).date() if ended else UCDP_COVERAGE_END
        dur = max((end - start).days, 1) / 365.25
        # UCDP start-date precision codes: 1 day, 2 within 2-6 days, 3 week, 4 month,
        # 5 2-6 months, 6 year, 7 unknown. Imprecise starts become interval censoring.
        width = PRECISION_WIDTH_YEARS.get(int(g.iloc[0].start_prec2), 1.0)
        lo_d, up_d = (max(dur - width, 1 / 365.25), dur + width) if ended else (max(dur - width, 0.0), np.inf)
        first = g.iloc[0]
        onset_rows = g[g.year == g.year.min()]
        a = set(onset_rows.gwno_a) | set(onset_rows.gwno_a_2nd)
        b = set(onset_rows.gwno_b) | set(onset_rows.gwno_b_2nd)
        a = {x for x in a if pd.notna(x)}
        b = {x for x in b if pd.notna(x)}
        rows.append(dict(
            source="UCDP", war_id=f"UCDP-{int(cid)}-{start.isoformat()}", name=None,
            conflict_id=int(cid), start_year=start.year, end_year=end.year,
            start_date=start, end_date=end if ended else None, start_precision=int(first.start_prec2),
            dur_lower=lo_d if width > 0 else dur, dur_upper=(up_d if width > 0 else (dur if ended else np.inf)),
            dur_exact=dur, event=int(ended), censored=int(not ended),
            cause=None, resumed=False, battle_deaths_total=np.nan,
            war_level=bool(g.intensity_level.max() == 2), incompatibility=first.incompatibility,
            states=sorted(int(x) for x in a | b),
            conflict_start_date=pd.to_datetime(first.start_date).date(),
            **_covariates(a, b, start.year, cinc, majors),
        ))
    df = pd.DataFrame(rows)
    df = merge_simultaneous_dyads(df)
    return df[df.war_level] if war_level_only else df


def merge_simultaneous_dyads(df: pd.DataFrame, window_days: int = 31) -> pd.DataFrame:
    """UCDP codes one conflict per state pair, so a multi-front war (1967, 1973) appears as
    several episodes. Episodes that start within ``window_days`` of each other and share a
    state are one war: keeping them separate would count one war's duration several times.
    The merged war keeps the longest duration, the union of states, and records the ids it absorbed.
    """
    df = df.sort_values("start_date").reset_index(drop=True)
    group = list(range(len(df)))
    for i in range(len(df)):
        for j in range(i):
            if abs((df.start_date[i] - df.start_date[j]).days) <= window_days and set(df.states[i]) & set(df.states[j]):
                gi, gj = group[i], group[j]
                group = [gj if g == gi else g for g in group]
    df["war_group"] = group
    out = []
    for _, g in df.groupby("war_group"):
        keep = g.sort_values(["event", "dur_exact"], ascending=[True, False]).iloc[0].copy()
        keep["war_level"] = bool(g.war_level.any())
        keep["merged_ids"] = ";".join(g.war_id)
        keep["n_dyadic_episodes"] = len(g)
        keep["states"] = sorted(set().union(*map(set, g.states)))
        out.append(keep)
    return pd.DataFrame(out).drop(columns="war_group").reset_index(drop=True)


def russia_ukraine(ucdp: pd.DataFrame | None = None) -> pd.Series:
    u = build_ucdp() if ucdp is None else ucdp
    return u[(u.conflict_id == 13243) & (u.start_date == date(2022, 2, 24))].iloc[0]


def build_all() -> dict[str, pd.DataFrame]:
    return {"cow_wars": build_cow(), "ucdp_interstate_episodes": build_ucdp()}
