from datetime import date

import pytest
from pydantic import ValidationError

from alphalytica.ingest.evidence import all_observations, as_of, independent, load_registry
from alphalytica.provenance.schema import Acquisition, Observation, Reliability
from alphalytica.provenance.store import verify


def _obs(**kw):
    base = dict(obs_id="X", variable="v", country="UKR", coverage="c", period_start=date(2025, 1, 1),
                period_end=date(2025, 1, 31), retrieved=date(2026, 1, 1), source="s", root_source="r",
                url="https://example.org", method="m", units="u", value=1.0,
                reliability=Reliability.OFFICIAL_STATISTIC, acquisition=Acquisition.MACHINE_READ)
    base.update(kw)
    return Observation(**base)


def test_missing_is_not_zero():
    assert _obs(value=None).value is None
    assert _obs(value=0.0).value == 0.0


def test_value_must_be_inside_its_interval():
    with pytest.raises(ValidationError):
        _obs(value=5.0, interval={"lower": 1, "upper": 2})


def test_period_and_publication_order():
    with pytest.raises(ValidationError):
        _obs(period_start=date(2025, 2, 1), period_end=date(2025, 1, 1))
    with pytest.raises(ValidationError):
        _obs(published=date(2024, 1, 1))


def test_iso3():
    with pytest.raises(ValidationError):
        _obs(country="Ukraine")


def test_point_in_time_rule_uses_publication_then_retrieval():
    o = _obs(published=date(2025, 3, 1))
    assert not o.available_at(date(2025, 2, 28)) and o.available_at(date(2025, 3, 1))
    o2 = _obs(published=None, retrieved=date(2026, 1, 1))
    assert not o2.available_at(date(2025, 12, 31))


def test_registry_loads_and_has_unique_ids():
    obs = load_registry()
    assert len({o.obs_id for o in obs}) == len(obs)


def test_republication_is_deduplicated():
    ind = independent(all_observations())
    ids = {o.obs_id for o in ind}
    # the UNHCR portal figure republishes IOM round 22: only one of the two may survive
    assert len(ids & {"UKR-IDP-IOM-GPS-R22", "UKR-IDP-UNHCRPORTAL-2026-08"}) == 1


def test_missing_values_never_reach_models():
    ind = independent(all_observations())
    assert all(o.value is not None for o in ind)
    assert any(o.value is None for o in all_observations())  # the Kiel gap is recorded


def test_as_of_filters_future_publications():
    early = as_of(all_observations(), date(2025, 1, 1))
    assert all((o.published or o.retrieved) <= date(2025, 1, 1) for o in early)


def test_raw_store_hashes_match_manifest():
    assert verify() == []
