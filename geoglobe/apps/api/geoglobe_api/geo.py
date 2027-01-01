"""Geographic primitives shared by the repositories and RAG stores.

Conventions (docs/COORDINATE_SYSTEMS.md): coordinates are WGS84 longitude/latitude in
degrees (EPSG:4326, longitude first, as GeoJSON). A bbox is [west, south, east, north];
when west > east it crosses the antimeridian (RFC 7946 section 5.2), e.g.
[170, -20, -170, 0] around Fiji.
"""

from __future__ import annotations

import math

BBox = tuple[float, float, float, float]  # west, south, east, north

# IUGG mean Earth radius. Great-circle distances on this sphere differ from WGS84
# ellipsoidal geodesics by at most about 0.5 %; PostGIS `geography` uses the ellipsoid.
MEAN_EARTH_RADIUS_KM = 6371.0088
# Half the equatorial circumference: no two points on Earth are farther apart.
MAX_SURFACE_DISTANCE_KM = math.pi * 6378.137


def validate_bbox(bbox: BBox) -> BBox:
    """Check a bbox's ranges; west > east is allowed (it crosses the antimeridian)."""
    west, south, east, north = bbox
    if not all(math.isfinite(v) for v in bbox):
        raise ValueError("bbox values must be finite numbers")
    if not (-180 <= west <= 180 and -180 <= east <= 180):
        raise ValueError("bbox longitudes must be within [-180, 180]")
    if not (-90 <= south <= 90 and -90 <= north <= 90):
        raise ValueError("bbox latitudes must be within [-90, 90]")
    if south > north:
        raise ValueError("bbox south must not exceed north")
    return bbox


def validate_lnglat(point: tuple[float, float]) -> tuple[float, float]:
    lng, lat = point
    if not (math.isfinite(lng) and math.isfinite(lat)):
        raise ValueError("coordinates must be finite numbers")
    if not (-180 <= lng <= 180 and -90 <= lat <= 90):
        raise ValueError("coordinates must be [longitude in -180..180, latitude in -90..90]")
    return point


def bbox_parts(bbox: BBox) -> list[BBox]:
    """The bbox as boxes that don't cross the antimeridian (one, or two if it does)."""
    west, south, east, north = bbox
    if west <= east:
        return [bbox]
    return [(west, south, 180.0, north), (-180.0, south, east, north)]


def bbox_contains(bbox: BBox, lng: float, lat: float) -> bool:
    return any(w <= lng <= e and s <= lat <= n for w, s, e, n in bbox_parts(bbox))


def bbox_sql(geom: str, bbox: BBox, params: dict, prefix: str = "b") -> str:
    """A PostGIS predicate for `bbox` (OR of envelopes), adding its bind parameters."""
    clauses = []
    for i, (w, s, e, n) in enumerate(bbox_parts(bbox)):
        keys = [f"{prefix}{i}{k}" for k in "wsen"]
        params.update(dict(zip(keys, (w, s, e, n), strict=True)))
        clauses.append(
            f"ST_Intersects({geom}, ST_MakeEnvelope(:{keys[0]}, :{keys[1]}, :{keys[2]}, "
            f":{keys[3]}, 4326))"
        )
    return "(" + " OR ".join(clauses) + ")"


def haversine_km(lng1: float, lat1: float, lng2: float, lat2: float) -> float:
    """Great-circle distance on the mean-radius sphere. The haversine form stays
    accurate for small distances, where the spherical law of cosines loses precision;
    the asin argument is clamped so rounding near antipodal points can't exceed 1."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * MEAN_EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))
