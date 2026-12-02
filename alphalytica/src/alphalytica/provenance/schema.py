"""Evidence schema.

One ``Observation`` is one reported number from one publication. The schema
encodes the project's provenance rules directly:

* ``value`` is ``None`` for "not reported". Zero is a real number. They never
  collapse into each other (principle 3: never fabricate missing data).
* ``root_source`` names the original measurement. Two observations with the same
  root are not independent evidence, and the measurement model treats them as
  one draw (principle 5, Phase 3 "prevent double counting").
* ``acquisition`` records *how* the number reached this repository. A value
  machine-read from a source file is different from a value transcribed from a
  search-engine summary of a news story, and the reliability prior differs.
* ``quantity`` is the exact estimand. "Population of Ukraine" is not one
  quantity: total de facto population, population of government-controlled
  territory and registered residents are different estimands and the
  measurement model maps each to a different function of the latent state.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class Acquisition(str, Enum):
    MACHINE_READ = "machine_read"  # parsed from a downloaded source file, hash recorded
    API = "api"  # pulled from a live API by a connector
    WEB_TRANSCRIBED = "web_transcribed"  # number read from a web page or search summary, URL recorded
    LITERATURE = "literature"  # taken from a peer-reviewed paper or book


class Reliability(str, Enum):
    """Coarse prior on source quality. Mapped to error-scale priors in the measurement model."""

    OFFICIAL_STATISTIC = "official_statistic"
    INTERNATIONAL_AGENCY = "international_agency"
    ACADEMIC_ESTIMATE = "academic_estimate"
    GOVERNMENT_CLAIM = "government_claim"  # politician or ministry statement, method undisclosed
    MEDIA_ANALYSIS = "media_analysis"
    UNVERIFIED = "unverified"


class Interval(BaseModel):
    lower: float
    upper: float
    level: Optional[float] = Field(None, description="Coverage probability if the source states one")

    @model_validator(mode="after")
    def _ordered(self) -> "Interval":
        if self.lower > self.upper:
            raise ValueError("interval lower bound exceeds upper bound")
        return self


class Revision(BaseModel):
    revised_on: date
    previous_value: Optional[float]
    note: str


class Observation(BaseModel):
    obs_id: str = Field(..., description="Stable unique identifier")
    variable: str = Field(..., description="Exact estimand, e.g. population_gct_resident")
    country: str = Field(..., description="ISO3 code")
    coverage: str = Field(..., description="Geographic coverage in words, e.g. 'government-controlled territory'")
    period_start: date
    period_end: date
    published: Optional[date] = Field(None, description="Publication date; None if unknown")
    retrieved: date
    source: str = Field(..., description="Publisher of this specific report")
    root_source: str = Field(..., description="Original measurement this report derives from")
    instrument: Optional[str] = Field(
        None, description="Measurement instrument shared across rounds (e.g. one survey programme); "
        "observations from one instrument share a bias term. Defaults to root_source.")
    url: str
    method: str = Field(..., description="Measurement methodology in one or two sentences")
    units: str
    value: Optional[float] = Field(..., description="None means not reported. Never use 0 for missing.")
    interval: Optional[Interval] = None
    revisions: list[Revision] = Field(default_factory=list)
    limitations: str = ""
    reliability: Reliability
    acquisition: Acquisition
    notes: str = ""

    @field_validator("country")
    @classmethod
    def _iso3(cls, v: str) -> str:
        if len(v) != 3 or not v.isupper():
            raise ValueError("country must be an upper-case ISO3 code")
        return v

    @model_validator(mode="after")
    def _period(self) -> "Observation":
        if self.period_end < self.period_start:
            raise ValueError("period_end precedes period_start")
        if self.published and self.published < self.period_start:
            raise ValueError("an observation cannot be published before its period starts")
        if self.interval and self.value is not None and not (
            self.interval.lower <= self.value <= self.interval.upper
        ):
            raise ValueError("reported value lies outside its own uncertainty interval")
        return self

    def available_at(self, as_of: date) -> bool:
        """Point-in-time rule: an observation is usable on ``as_of`` only once published.

        Observations with an unknown publication date are treated as available
        from ``retrieved``, the latest date we can prove they existed. This is
        conservative: it can only delay, never leak, information.
        """
        known = self.published or self.retrieved
        return known <= as_of

    @property
    def instrument_key(self) -> str:
        return self.instrument or self.root_source

    def content_hash(self) -> str:
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True).encode()
        return hashlib.sha256(payload).hexdigest()


class RawArtifact(BaseModel):
    """A downloaded file. Raw files are immutable; the manifest records their hash."""

    name: str
    sha256: str
    url: str
    retrieved_at: datetime
    publisher: str
    upstream_dataset: str
    upstream_version: Optional[str] = None
    licence_note: str = ""
    notes: str = ""
