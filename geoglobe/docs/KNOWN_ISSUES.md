# Known issues and limitations

Measured or reproduced limitations that are not fixed yet. Each says how it shows up and
where the evidence is. Fixed items move to the CHANGELOG.

## Geospatial and rendering

- **deck.gl ArcLayer draws almost nothing on GlobeView.** Reproduced with deck.gl 9.3.6
  in headless Chromium: the same arc draws 1,703 px on a MapView and 0–8 px on a
  GlobeView, independent of `greatCircle`, height, depth test, far plane and antimeridian
  (EXPERIMENT_LOG, 2027-01-01). Arc layers are therefore drawn as `greatCirclePath` +
  PathLayer, which has no source/target colour gradient. Re-test ArcLayer on a real GPU
  and newer deck.gl before switching back.
- **Lines crossing the antimeridian in user GeoJSON loop around the globe.** deck.gl's
  PathLayer on GlobeView interpolates segments in longitude, so a segment from 179° to
  −179° is drawn the long way round (reproduced in the arc experiments). The bundled
  countries file is split at ±180°; arbitrary GeoJSON lines are not normalised yet.
- **HeatmapLayer on the globe is unverified.** It aggregates into a screen-space texture
  bounded by the viewport's corners, which is designed for flat maps. The agent can add
  heatmap layers. Verify visually on GlobeView; if it does not render correctly, map
  heatmap requests to a globe-safe aggregation.
- **The viewport query box is conservative, not tight.** It is a cap around the screen
  corner, so it overestimates latitude on wide screens. Measured efficiency (visible area
  ÷ box area) is 0.36 at zoom 5 and 0.16 at zoom 8, where the 5° snapping dominates.
  It only costs extra rows, never missing data.
- **Point decimation uses equal-angle cells.** `decimatePoints` buckets points in a
  longitude/latitude grid, whose cells shrink toward the poles (area ∝ cos lat), so
  high-latitude points are kept more densely than equatorial ones.
- **Vector tiles stop at ±85.0511°** (Web Mercator).
- **The in-memory backend uses a sphere:** distances are within 0.6 % of the WGS84
  ellipsoid that PostGIS uses (COORDINATE_SYSTEMS).

## Security and operations

- **web_fetch DNS re-resolution.** The private-address check resolves the host separately
  from the connection, so a host can change its DNS answer in between. An egress proxy
  or network policy closes this.
- **Tags cannot be pushed from Claude Code sessions.** The session's git proxy refuses
  tag refs (HTTP 403), including through the API. Releases are tagged by a maintainer
  (DEPLOYMENT.md, Releasing).
