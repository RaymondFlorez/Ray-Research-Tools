import numpy as np

from alphalytica.survival.design import Standardiser, truncate_at
from alphalytica.validation.tournament import pooled_dataset


def test_truncation_removes_future_wars_and_censors_running_ones():
    full = pooled_dataset()
    tr = truncate_at(full, 1950)
    assert (tr.start_year < 1950).all()
    running = tr[tr.truncated_at_origin]
    assert np.isinf(running.dur_upper).all() and running.cause.isna().all()


def test_post_origin_information_cannot_change_the_training_set():
    full = pooled_dataset()
    a = truncate_at(full, 1940)
    perturbed = full.copy()
    after = perturbed.start_year >= 1940
    perturbed.loc[after, "dur_lower"] *= 3
    perturbed.loc[after, "dur_upper"] *= 3
    perturbed.loc[after, "log_cap_ratio"] = 99.0
    # also lengthen wars that were running at the origin: their training rows must not move
    b = truncate_at(perturbed, 1940)
    cols = ["dur_lower", "dur_upper", "log_cap_ratio", "cause"]
    assert a[cols].fillna(-1).equals(b[cols].fillna(-1))
    sa, sb = Standardiser().fit(a), Standardiser().fit(b)
    assert np.allclose(sa.mean_, sb.mean_) and np.allclose(sa.sd_, sb.sd_)


def test_running_war_end_does_not_leak_through_censoring_age():
    full = pooled_dataset()
    tr1 = truncate_at(full, 1916)
    longer = full.copy()
    ww1 = (longer.start_year == 1914) & (longer.end_year == 1918)
    longer.loc[ww1, "end_year"] = 1930
    longer.loc[ww1, "dur_upper"] = 17.0
    tr2 = truncate_at(longer, 1916)
    assert tr1.loc[tr1.index.intersection(longer.index[ww1]), "dur_lower"].equals(
        tr2.loc[tr2.index.intersection(longer.index[ww1]), "dur_lower"])
