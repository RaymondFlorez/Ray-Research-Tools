"""Design matrices with leakage-safe standardisation.

Means and standard deviations are computed on the *training* rows only and
then applied to test rows. A test war never influences its own scaling.
Missing capability ratios are imputed with the training mean plus a missing
indicator, so missingness is visible to the model and is not silently zero.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..history.build import CAUSES
from .models import SurvData

COVARIATES = ("log_cap_ratio", "cap_missing", "log_joint_share", "major_power_involved", "log_n_states", "post_1945")


def raw_features(df: pd.DataFrame) -> pd.DataFrame:
    f = pd.DataFrame(index=df.index)
    f["log_cap_ratio"] = df.log_cap_ratio.astype(float)
    f["cap_missing"] = df.log_cap_ratio.isna().astype(float)
    f["log_joint_share"] = np.log(df.joint_cinc_share.astype(float).clip(lower=1e-4))
    f["major_power_involved"] = df.major_power_involved.astype(float)
    f["log_n_states"] = np.log(df.n_onset_states.astype(float))
    f["post_1945"] = (df.start_year >= 1946).astype(float)
    return f


@dataclass
class Standardiser:
    mean_: pd.Series | None = None
    sd_: pd.Series | None = None
    columns: tuple = COVARIATES

    def fit(self, df: pd.DataFrame) -> "Standardiser":
        f = raw_features(df)[list(self.columns)]
        self.mean_ = f.mean()
        sd = f.std(ddof=0).replace(0, 1.0)
        self.sd_ = sd.fillna(1.0)
        return self

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        f = raw_features(df)[list(self.columns)].copy()
        f = f.fillna(self.mean_)
        return ((f - self.mean_) / self.sd_).to_numpy(float)


def to_survdata(df: pd.DataFrame, X: np.ndarray, entry=None) -> SurvData:
    cause = np.array([CAUSES.index(c) if isinstance(c, str) and c in CAUSES else -1 for c in df.cause])
    return SurvData(df.dur_lower.to_numpy(float), df.dur_upper.to_numpy(float), X, entry, cause)


def _decimal_start(row) -> float:
    d = row.start_date
    if d is not None and not pd.isna(d):
        return d.year + (d.timetuple().tm_yday - 1) / 365.25
    return np.nan


def truncate_at(df: pd.DataFrame, origin_year: int) -> pd.DataFrame:
    """Return the data as it would have been known on 1 January of ``origin_year``.

    * Wars starting on or after the origin are removed.
    * Wars that started before and ended after the origin become right-censored.
      With exact start dates (UCDP) the censoring time is the age on the origin
      date. With year-only starts (COW) it is ``origin - start_year - 1``: the
      only age we can prove the war had reached, so nothing leaks.
    * Causes of censored wars are erased.
    """
    out = df[df.start_year < origin_year].copy()
    start_dec = out.apply(_decimal_start, axis=1).to_numpy(float)
    exact_start = ~np.isnan(start_dec)
    age = np.where(exact_start, origin_year - start_dec, origin_year - out.start_year.to_numpy(float) - 1)
    age = np.maximum(age, 0.0)
    known_end = np.where(exact_start, start_dec + out.dur_upper.to_numpy(float),
                         out.end_year.to_numpy(float) + 1)
    ongoing = known_end > origin_year
    out["dur_lower"] = np.where(ongoing, age, out.dur_lower)
    out["dur_upper"] = np.where(ongoing, np.inf, out.dur_upper)
    out.loc[ongoing, "cause"] = None
    out.loc[ongoing, "event"] = 0
    out["truncated_at_origin"] = ongoing
    return out
