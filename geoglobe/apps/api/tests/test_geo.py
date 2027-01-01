"""Geographic primitives: bboxes across the antimeridian, validation, great-circle
distance against reference values."""

from __future__ import annotations

import json
import math

import pytest
from fastapi.testclient import TestClient

from geoglobe_api.geo import (
    MEAN_EARTH_RADIUS_KM,
    bbox_contains,
    bbox_parts,
    haversine_km,
    validate_bbox,
)
from geoglobe_api.main import create_app
from geoglobe_api.models import GeoQueryRequest
from geoglobe_api.repository import InMemoryRepository

FIJI = (170.0, -25.0, -170.0, -10.0)  # crosses the antimeridian


def test_crossing_bbox_splits_at_the_antimeridian():
    assert bbox_parts(FIJI) == [(170.0, -25.0, 180.0, -10.0), (-180.0, -25.0, -170.0, -10.0)]
    assert bbox_parts((0.0, 0.0, 10.0, 10.0)) == [(0.0, 0.0, 10.0, 10.0)]
    for lng in (170.0, 178.4, 180.0, -180.0, -178.4, -170.0):
        assert bbox_contains(FIJI, lng, -18.0)
    for lng, lat in ((0.0, -18.0), (169.9, -18.0), (-169.9, -18.0), (178.0, -9.9)):
        assert not bbox_contains(FIJI, lng, lat)


@pytest.mark.parametrize(
    "bbox",
    [(0, 10, 10, 0), (-181, 0, 0, 1), (0, 0, 181, 1), (0, -91, 1, 0), (0, 0, 1, 91),
     (math.nan, 0, 1, 1)],
)
def test_invalid_bboxes_are_rejected(bbox):
    with pytest.raises(ValueError):
        validate_bbox(bbox)


def test_reference_distances():
    # Degree of arc on the mean sphere, London-Paris (WGS84 ellipsoid: 343.9 km; the sphere
    # is within 0.5 %), antipodes, and a short hop across the antimeridian.
    assert haversine_km(0, 0, 1, 0) == pytest.approx(MEAN_EARTH_RADIUS_KM * math.pi / 180)
    assert haversine_km(-0.1278, 51.5074, 2.3522, 48.8566) == pytest.approx(343.9, rel=5e-3)
    assert haversine_km(0, 0, 180, 0) == pytest.approx(math.pi * MEAN_EARTH_RADIUS_KM)
    assert haversine_km(179.5, 0, -179.5, 0) == pytest.approx(111.2, rel=1e-3)
    assert haversine_km(0, 89.999, 180, 89.999) == pytest.approx(0.2224, rel=1e-3)  # via pole
    # Metre-scale precision where the law of cosines would lose it.
    assert haversine_km(10, 45, 10.00001, 45) * 1000 == pytest.approx(0.786, rel=1e-3)


def test_distance_is_a_metric_on_sample_points():
    pts = [(0, 0), (179.9, 10), (-179.9, -10), (45, 89), (-120, -60), (10, 45)]
    for a in pts:
        assert haversine_km(*a, *a) == 0
        for b in pts:
            assert haversine_km(*a, *b) == pytest.approx(haversine_km(*b, *a))
            for c in pts:  # triangle inequality
                assert haversine_km(*a, *c) <= haversine_km(*a, *b) + haversine_km(*b, *c) + 1e-9


def _repo(tmp_path, points):
    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": str(i),
                "geometry": {"type": "Point", "coordinates": [lng, lat]},
                "properties": {"mag": 5, "depth": 10, "place": f"p{i}", "time": 0},
            }
            for i, (lng, lat) in enumerate(points)
        ],
    }
    path = tmp_path / "pts.geojson"
    path.write_text(json.dumps(fc))
    return InMemoryRepository(path)


def test_in_memory_queries_across_the_antimeridian(tmp_path):
    repo = _repo(tmp_path, [(179.0, -18.0), (-179.0, -18.0), (0.0, -18.0)])
    got = repo.query_geo(GeoQueryRequest(dataset="earthquakes", bbox=FIJI))
    assert sorted(f["lng"] for f in got.features) == [-179.0, 179.0]
    # Each point is 1 deg of longitude from 180/-18: 111.2 km * cos(18 deg) = 105.8 km.
    def around(radius_km):
        req = GeoQueryRequest(dataset="earthquakes", center=(180.0, -18.0), radius_km=radius_km)
        return sorted(f["lng"] for f in repo.query_geo(req).features)

    assert around(110) == [-179.0, 179.0]
    assert around(100) == []


def test_the_api_rejects_impossible_coordinates():
    client = TestClient(create_app(repository=InMemoryRepository()))
    for body in (
        {"dataset": "earthquakes", "bbox": [0, 10, 10, 0]},
        {"dataset": "earthquakes", "center": [200, 0], "radius_km": 10},
        {"dataset": "earthquakes", "center": [0, 0], "radius_km": -1},
        {"dataset": "earthquakes", "center": [0, 0], "radius_km": 30000},
    ):
        assert client.post("/query/geo", json=body).status_code == 422, body
    assert client.post("/query/geo", json={"dataset": "earthquakes", "bbox": list(FIJI)}).status_code == 200
    assert client.post("/rag/search", json={"query": "x", "bbox": [0, 0, 1, 95]}).status_code == 422
