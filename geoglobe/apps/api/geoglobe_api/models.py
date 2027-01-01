"""Request/response models for the Data Service API (ARCHITECTURE §4)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .geo import MAX_SURFACE_DISTANCE_KM, validate_bbox, validate_lnglat

FilterOp = Literal["eq", "gt", "gte", "lt", "lte"]


class AttributeFilter(BaseModel):
    """A single attribute predicate, e.g. {"op": "gte", "value": 4.5}."""

    op: FilterOp
    value: float


class GeoQueryRequest(BaseModel):
    dataset: str
    # Spatial predicate: an optional bbox [west, south, east, north] in WGS84 degrees;
    # west > east crosses the antimeridian (RFC 7946) ...
    bbox: tuple[float, float, float, float] | None = None
    # ... or a center [lng, lat] + great-circle radius (km).
    center: tuple[float, float] | None = None
    radius_km: float | None = Field(default=None, gt=0, le=MAX_SURFACE_DISTANCE_KM)

    @field_validator("bbox")
    @classmethod
    def _check_bbox(cls, v: tuple[float, float, float, float] | None):
        return None if v is None else validate_bbox(v)

    @field_validator("center")
    @classmethod
    def _check_center(cls, v: tuple[float, float] | None):
        return None if v is None else validate_lnglat(v)
    # Attribute predicates keyed by field name.
    filters: dict[str, AttributeFilter] = Field(default_factory=dict)
    limit: int = 5000


class GeoQueryResponse(BaseModel):
    dataset: str
    count: int
    # Flat records ({id, lng, lat, ...properties}) — ready for a deck.gl json source.
    features: list[dict[str, Any]]
    # True when the row cap truncated the result.
    truncated: bool = False


class SqlQueryRequest(BaseModel):
    sql: str
    limit: int = 5000


class SqlQueryResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False


class RagSearchRequest(BaseModel):
    query: str
    bbox: tuple[float, float, float, float] | None = None  # as GeoQueryRequest.bbox
    k: int = 4

    @field_validator("bbox")
    @classmethod
    def _check_bbox(cls, v: tuple[float, float, float, float] | None):
        return None if v is None else validate_bbox(v)


class RagHitModel(BaseModel):
    doc_id: str
    title: str
    text: str
    longitude: float
    latitude: float
    score: float


class RagSearchResponse(BaseModel):
    hits: list[RagHitModel]


class CatalogEntry(BaseModel):
    id: str
    title: str
    geometry_type: str
    fields: dict[str, str]  # field name -> type
    count: int | None = None


class Catalog(BaseModel):
    datasets: list[CatalogEntry]
