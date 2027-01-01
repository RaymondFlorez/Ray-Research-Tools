# Coordinate systems and geodesy

What every coordinate in GeoGlobe means, how it is transformed, and how accurate each
calculation is. Code that handles coordinates must follow these conventions; the tests
named here check them.

## Conventions

| Thing                | Convention                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------------- |
| Geographic positions | WGS84 longitude, latitude in **degrees**, longitude first (GeoJSON order, EPSG:4326 axis-swapped). |
| Longitude range      | [-180, 180]. Renderers may receive continuous longitudes beyond it (see great-circle paths).       |
| Altitude             | Metres above the WGS84 ellipsoid surface where used (arc heights). No vertical datum otherwise.    |
| Bounding box         | `[west, south, east, north]`. **west > east means it crosses the antimeridian** (RFC 7946 §5.2).   |
| Radius queries       | Great-circle distance in kilometres, `0 < r <= pi * 6378.137` (half the equator).                  |
| Vector tiles         | XYZ Web Mercator (EPSG:3857). Latitude limited to ±85.0511° (Web Mercator cannot reach the poles). |
| Scene camera         | `viewport.longitude/latitude` in degrees, `zoom` as deck.gl's GlobeView zoom.                      |

Requests are validated against these ranges (`geoglobe_api/geo.py`, `models.py`): an
impossible bbox, centre or radius is a 422, never a silently empty result.

## Distances

- **API, in-memory repository:** haversine on a sphere of the IUGG mean radius,
  6371.0088 km (`geo.haversine_km`). The asin argument is clamped so rounding near
  antipodal points can't exceed 1.
- **API, PostGIS:** `geography` functions (`ST_DWithin`, `ST_Distance`), i.e. the WGS84
  ellipsoid.
- **Agreement:** measured on 203 pairs, including near-pole, antimeridian and 10 m cases,
  the sphere is within **0.6 %** of PostGIS's ellipsoidal distance
  (`test_haversine_agrees_with_postgis_ellipsoidal_distance`). The sphere is used only
  where that error is acceptable (the in-memory dev backend, visual arcs).
- Never compute distances as Euclidean differences of latitude/longitude.

## Antimeridian

- A bbox crossing 180° is sent as `west > east`. `geo.bbox_parts` splits it into at most
  two boxes, and PostGIS queries OR their envelopes (`geo.bbox_sql`). The in-memory
  repository and both RAG stores use `geo.bbox_contains`.
- The web client builds such boxes in `coarseViewportBbox` (below) and tests membership
  with `bboxContains`.
- Tests: `test_geo.py`, `test_crossing_bbox_and_radius_queries_match_across_the_antimeridian`
  (PostGIS), `lod.test.ts`, `e2e/viewport-query.spec.ts`.

## Globe camera and the viewport query box

deck.gl's `GlobeViewport` (9.3) places the camera `altitude = 1.5` screen heights above
the surface point at the view centre, looking at the globe's centre. There is no pitch
or bearing on the globe. In screen-height units the globe's radius is

    r = 256 * 2^zoom / (pi * cos(lat) * H)        (lat clamped to ±85.051129°)

and the camera is at distance `D = r + 1.5` from the globe's centre.

A ray leaving the camera at angle `a` from the view axis meets the sphere at angular
distance `theta(a) = asin(D sin a / r) - a` from the view centre (law of sines, near-side
intersection). If the ray misses (`sin a >= r / D`), the view reaches the horizon,
`theta = acos(r / D)`. The screen corner has the largest `a`
(`tan a = hypot(W/2, H/2) / (1.5 H)`), so the visible region fits in the spherical cap of
radius `theta_corner` around the view centre (`visibleCapRadius`).

The cap's bounding box is exact (`capBbox`): the latitude band is `lat ± theta`. If that
reaches a pole, the cap contains the pole and spans all longitudes. Otherwise the
longitude half-width is `asin(sin theta / cos lat)`. A 0.5° margin covers rounding, and
edges snap outward to 5° so small camera moves reuse the query cache.

- **Invariant:** the box contains every visible point. Checked differentially against
  deck.gl's own `unproject` over 400 random views (poles, antimeridian, 320–2560 px),
  more than 50,000 samples (`lod.test.ts`).
- **Before this model,** a fixed `180 / 2^(zoom - 1)` half-span missed up to 70 % of the
  visible samples on a 1920×1080 screen (EXPERIMENT_LOG).

## Great-circle paths (arc layers)

`greatCirclePath` (`packages/layer-adapters/src/geodesy.ts`) interpolates by slerp on
the unit sphere:

- **Angle:** the central angle is computed as `2·atan2(|a−b|, |a+b|)`, which stays
  accurate near 0 and π.
- **Segments:** at most 2° each, so a chord strays at most `R(1 − cos 1°) ≈ 0.97 km`
  from the great circle.
- **Longitudes:** kept continuous across the antimeridian, because deck.gl's PathLayer
  on the globe draws a ±360° jump the long way round.
- **Altitude:** a `heightFraction · length · sin(πt)` profile, 8 % for arc layers.
- **Edge cases:** identical endpoints give a zero-length path. Antipodal endpoints, which
  have no unique great circle, route over the pole nearer the source.
- **Tests:** `geodesy.test.ts` checks that points lie on the great-circle plane, spacing
  is equal, length converges to the haversine distance, and pole, antipodal and
  antimeridian cases behave.

## Web Mercator tiles

`tiles.tile_to_bbox` uses the standard inverse, `lat = atan(sinh(pi (1 − 2y/2^z)))`. Tile
queries cannot cover `|lat| > 85.0511°`; the geo-query path has no such limit.
