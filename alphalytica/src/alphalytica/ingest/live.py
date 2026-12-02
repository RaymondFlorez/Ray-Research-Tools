"""Live connectors to primary sources, and a data-availability audit.

Each connector downloads through ``provenance.store.fetch`` so the bytes land in
the immutable raw store with a hash. In the build environment of 2026-12-02 all
of these hosts were refused by the network policy; ``audit()`` records that and
the evidence registry falls back to mirrors and web-transcribed values.
"""

from __future__ import annotations

import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone

from ..provenance.store import fetch


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    probe_url: str
    fetch_url: str | None
    variables: str
    use: str


SOURCES: list[Source] = [
    Source("wb", "World Bank WDI API", "https://api.worldbank.org/v2/country/UKR/indicator/SP.POP.TOTL?format=json",
           "https://api.worldbank.org/v2/country/UKR;RUS/indicator/{ind}?format=json&per_page=200",
           "population, GDP, inflation, revenue", "economic and demographic covariates"),
    Source("unhcr", "UNHCR Refugee Data API", "https://api.unhcr.org/population/v1/population/?limit=1&coo=UKR",
           "https://api.unhcr.org/population/v1/population/?limit=1000&coo=UKR&yearFrom=2014",
           "refugees and asylum seekers by origin", "displacement compartment"),
    Source("ucdp", "UCDP API", "https://ucdpapi.pcr.uu.se/api/ucdpprioconflict/24.1?pagesize=1", None,
           "conflict-years, termination", "historical database refresh"),
    Source("cow", "Correlates of War", "https://correlatesofwar.org/", None,
           "inter-state war dates and outcomes at day precision", "replace interval-censored COW durations"),
    Source("imf", "IMF DataMapper", "https://www.imf.org/external/datamapper/api/v1/NGDP_RPCH/UKR", None,
           "real GDP growth, fiscal balance", "economic module"),
    Source("iom", "IOM DTM", "https://dtm.iom.int/", None, "IDP survey rounds", "displacement compartment"),
    Source("kiel", "Kiel Ukraine Support Tracker", "https://www.ifw-kiel.de/", None,
           "external assistance commitments", "external finance driver"),
    Source("oecd", "OECD SDMX", "https://sdmx.oecd.org/", None, "industrial production", "economic module"),
    Source("hdx", "Humanitarian Data Exchange", "https://data.humdata.org/", None, "humanitarian datasets", "displacement"),
    Source("gh_raw", "GitHub raw (mirrors)", "https://raw.githubusercontent.com/datasets/population/main/README.md", None,
           "COW/UCDP via peacesciencer; WDI via datahub", "current fallback for all historical data"),
]


def probe(url: str, timeout: int = 15) -> str:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as r:
            return f"reachable (HTTP {r.status})"
    except urllib.error.HTTPError as e:
        return f"blocked or refused (HTTP {e.code})"
    except Exception as e:  # network policy refusals surface as URLError/OSError
        return f"unreachable ({type(e).__name__})"


def audit() -> list[dict]:
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return [dict(source=s.name, key=s.key, status=probe(s.probe_url), checked_at=when,
                 variables=s.variables, use=s.use) for s in SOURCES]


def fetch_worldbank(indicator: str):
    src = next(s for s in SOURCES if s.key == "wb")
    return fetch(src.fetch_url.format(ind=indicator), f"wb_api_{indicator}.json",
                 publisher="World Bank", upstream_dataset=f"WDI {indicator}")


def fetch_unhcr():
    src = next(s for s in SOURCES if s.key == "unhcr")
    return fetch(src.fetch_url, "unhcr_api_population_ukr.json", publisher="UNHCR",
                 upstream_dataset="UNHCR Refugee Population Statistics")
