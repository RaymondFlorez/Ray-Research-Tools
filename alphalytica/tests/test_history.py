from alphalytica.history.build import build_cow, build_ucdp, russia_ukraine


def test_cow_has_95_wars_and_interval_bounds():
    c = build_cow()
    assert len(c) == 95
    assert (c.dur_upper > c.dur_lower).all()


def test_ucdp_merges_multi_front_wars():
    u = build_ucdp(war_level_only=True)
    six_day = u[u.start_date.astype(str) == "1967-06-05"]
    assert len(six_day) == 1 and six_day.iloc[0].n_dyadic_episodes == 3


def test_russia_ukraine_is_censored_interstate_war():
    r = russia_ukraine()
    assert r.censored == 1 and r.war_level and r.major_power_involved
