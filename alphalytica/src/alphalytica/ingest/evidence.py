"""Evidence ingestion: turn raw files and the evidence registry into validated Observations."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import yaml

from ..paths import EVIDENCE, RAW
from ..provenance.schema import Acquisition, Observation, Reliability
from ..provenance.store import load_manifest


def load_registry(path: Path = EVIDENCE / "ukraine_observations.yaml") -> list[Observation]:
    records = yaml.safe_load(path.read_text())
    obs = [Observation(**r) for r in records]
    ids = [o.obs_id for o in obs]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate observation ids: {sorted(dupes)}")
    return obs


def worldbank_mirror(iso3: str = "UKR") -> list[Observation]:
    """Machine-read World Bank population and nominal GDP rows from the hashed mirror files."""
    man = load_manifest()
    out: list[Observation] = []
    specs = [
        ("wb_population.csv", "population_total_defacto", "persons",
         "UN WPP-based de facto population inside internationally recognised borders, mid-year."),
        ("wb_gdp_current_usd.csv", "gdp_current_usd", "USD",
         "GDP at current prices converted to USD at official exchange rates."),
    ]
    for fname, var, units, method in specs:
        art = man[fname]
        df = pd.read_csv(RAW / fname)
        df = df[df["Country Code"] == iso3]
        for _, r in df.iterrows():
            yr = int(r["Year"])
            out.append(Observation(
                obs_id=f"{iso3}-{var}-WB-{yr}", variable=var, country=iso3,
                coverage="internationally recognised borders (incl. occupied areas)",
                period_start=date(yr, 1, 1), period_end=date(yr, 12, 31),
                published=None, retrieved=art.retrieved_at.date(),
                source=art.publisher, root_source=f"World Bank WDI {var} (UN WPP for population)",
                url=art.url, method=method, units=units,
                value=float(r["Value"]) if pd.notna(r["Value"]) else None,
                limitations=("WPP figures for wartime Ukraine are modelled projections, not counts; "
                             "they include occupied territory and are not comparable to estimates for "
                             "government-controlled territory."),
                reliability=Reliability.INTERNATIONAL_AGENCY, acquisition=Acquisition.MACHINE_READ,
                notes=f"raw sha256 {art.sha256[:12]}",
            ))
    return out


def all_observations() -> list[Observation]:
    return load_registry() + worldbank_mirror()


def to_frame(obs: list[Observation]) -> pd.DataFrame:
    rows = []
    for o in obs:
        d = o.model_dump(mode="json")
        d["interval_lower"] = o.interval.lower if o.interval else None
        d["interval_upper"] = o.interval.upper if o.interval else None
        d["n_revisions"] = len(o.revisions)
        d.pop("interval"); d.pop("revisions")
        rows.append(d)
    return pd.DataFrame(rows)


def independent(obs: list[Observation]) -> list[Observation]:
    """Collapse reports sharing a root source *and* period to one (the most recently published).

    Different periods of the same root are kept: they are a time series from one
    instrument, and the measurement model gives them a shared bias term instead.
    """
    best: dict[tuple, Observation] = {}
    for o in obs:
        if o.value is None:
            continue
        key = (o.variable, o.root_source, o.period_start, o.period_end)
        cur = best.get(key)
        rank = o.published or o.retrieved
        if cur is None or rank > (cur.published or cur.retrieved):
            best[key] = o
    return sorted(best.values(), key=lambda x: (x.variable, x.period_end, x.root_source))


def as_of(obs: list[Observation], when: date) -> list[Observation]:
    return [o for o in obs if o.available_at(when)]
