/** Pure level-of-detail helpers: point decimation + viewport bboxes (Step 11). */

export type LngLat = [number, number];
export type BBox = [number, number, number, number]; // west, south, east, north

type Datum = Record<string, unknown>;

/**
 * Grid-based decimation: bucket points into a lng/lat grid and keep the highest-
 * priority point per cell (by `priorityField`, descending; first-seen otherwise).
 * Deterministic and O(n). Use when a point dataset exceeds what a zoom level can show.
 */
export function decimatePoints<T extends Datum>(
  rows: readonly T[],
  maxPoints: number,
  options: {
    getPosition?: (d: T) => LngLat;
    priorityField?: string;
  } = {},
): T[] {
  if (rows.length <= maxPoints) return [...rows];
  const getPosition = options.getPosition ?? ((d: T) => [Number(d.lng), Number(d.lat)] as LngLat);
  const priority = options.priorityField;

  // ~sqrt(maxPoints) cells per axis lands near maxPoints occupied cells.
  const cellsPerAxis = Math.max(1, Math.floor(Math.sqrt(maxPoints)));
  const cellW = 360 / cellsPerAxis;
  const cellH = 180 / cellsPerAxis;

  const best = new Map<string, T>();
  for (const row of rows) {
    const [lng, lat] = getPosition(row);
    if (!Number.isFinite(lng) || !Number.isFinite(lat)) continue;
    const key = `${Math.floor((lng + 180) / cellW)}:${Math.floor((lat + 90) / cellH)}`;
    const current = best.get(key);
    if (current === undefined) {
      best.set(key, row);
    } else if (priority && Number(row[priority]) > Number(current[priority])) {
      best.set(key, row);
    }
  }

  const kept = [...best.values()];
  if (kept.length <= maxPoints) return kept;
  if (priority) kept.sort((a, b) => Number(b[priority]) - Number(a[priority]));
  return kept.slice(0, maxPoints);
}

/** Point budget for a zoom level: sparse when zoomed out, full detail when zoomed in. */
export function pointBudgetForZoom(zoom: number, base = 1500, max = 50_000): number {
  return Math.min(max, Math.round(base * 2 ** Math.max(0, zoom)));
}

// deck.gl GlobeViewport camera model (see docs/COORDINATE_SYSTEMS.md): the camera sits
// `ALTITUDE` screen-heights above the surface point at the view centre, looking at the
// globe's centre (no pitch or bearing on the globe). The globe's radius, in screen
// heights, is 256 * 2^zoom / (pi * cos(lat) * height), with lat clamped to Web Mercator's
// limit.
const ALTITUDE = 1.5;
const GLOBE_RADIUS_UNITS = 256;
const MAX_VIEW_LATITUDE = 85.051129;
const DEG = Math.PI / 180;

export interface GlobeView {
  longitude: number;
  latitude: number;
  zoom: number;
  /** Canvas size in CSS pixels. */
  width: number;
  height: number;
}

/**
 * Angular radius (degrees) of the smallest spherical cap, centred on the view centre,
 * that contains every point of the globe visible in the canvas.
 *
 * A ray leaving the camera at angle a from the view axis meets the sphere (radius r,
 * centre at distance D = r + ALTITUDE) at angular distance asin(D sin a / r) - a from
 * the view centre (law of sines, near-side intersection). The screen corner has the
 * largest a, so it bounds the whole canvas. If the corner ray misses the globe
 * (sin a >= r / D), the canvas reaches the horizon, acos(r / D).
 */
export function visibleCapRadius(view: Omit<GlobeView, 'longitude'>): number {
  const lat = Math.max(-MAX_VIEW_LATITUDE, Math.min(MAX_VIEW_LATITUDE, view.latitude));
  const height = Math.max(1, view.height);
  const r = (GLOBE_RADIUS_UNITS * 2 ** view.zoom) / (Math.PI * Math.cos(lat * DEG) * height);
  const d = r + ALTITUDE;
  const cornerOffset = Math.hypot(view.width / 2, height / 2) / height; // in screen heights
  const a = Math.atan(cornerOffset / ALTITUDE);
  // Past the tangent ray (sin a >= r / D) the corner looks beyond the globe: everything
  // up to the horizon is in view.
  const theta = Math.sin(a) >= r / d ? Math.acos(r / d) : Math.asin((d * Math.sin(a)) / r) - a;
  return theta / DEG;
}

/** Longitude wrapped into [-180, 180). */
export function wrapLongitude(lng: number): number {
  return ((((lng + 180) % 360) + 360) % 360) - 180;
}

/**
 * Bounding box of the spherical cap of angular radius `radiusDeg` around (lng, lat),
 * snapped outward to `snapDeg`. Exact for a cap: the latitude band is lat +- radius; if
 * that reaches a pole, the cap contains it and spans every longitude; otherwise the
 * longitude half-width is asin(sin(radius) / cos(lat)). A box crossing the antimeridian
 * follows RFC 7946 section 5.2: west > east.
 */
export function capBbox(lng: number, lat: number, radiusDeg: number, snapDeg = 0): BBox {
  const down = (v: number) => (snapDeg > 0 ? Math.floor(v / snapDeg) * snapDeg : v);
  const up = (v: number) => (snapDeg > 0 ? Math.ceil(v / snapDeg) * snapDeg : v);
  const radius = Math.max(0, Math.min(180, radiusDeg));
  const south = lat - radius;
  const north = lat + radius;
  const s = Math.max(-90, down(south));
  const n = Math.min(90, up(north));
  if (north >= 90 || south <= -90 || radius >= 90) return [-180, s, 180, n];

  const halfLng = Math.asin(Math.sin(radius * DEG) / Math.cos(lat * DEG)) / DEG;
  const west = down(lng - halfLng);
  const east = up(lng + halfLng);
  if (east - west >= 360) return [-180, s, 180, n];
  let w = wrapLongitude(west);
  let e = wrapLongitude(east);
  if (e === -180) e = 180;
  if (w === 180) w = -180;
  return [w, s, e, n];
}

/** True if (lng, lat) lies in `bbox`, including boxes that cross the antimeridian. */
export function bboxContains(bbox: BBox, lng: number, lat: number): boolean {
  const [west, south, east, north] = bbox;
  if (lat < south || lat > north) return false;
  const x = lng === 180 ? 180 : wrapLongitude(lng);
  return west <= east ? x >= west && x <= east : x >= west || x <= east;
}

/**
 * A coarse bbox around what the canvas shows, for viewport-bounded queries. It always
 * contains every visible point (the cap of `visibleCapRadius`, plus `marginDeg` for
 * rounding), crosses the antimeridian as RFC 7946 describes, and spans all longitudes
 * when a pole is in view. Edges snap outward to `snapDeg`, so small camera moves reuse
 * the same bbox (and query-cache entry). Returns null below `minZoom` (whole globe).
 */
export function coarseViewportBbox(
  viewport: { longitude: number; latitude: number; zoom: number; width?: number; height?: number },
  options: { minZoom?: number; snapDeg?: number; marginDeg?: number } = {},
): BBox | null {
  const { minZoom = 3, snapDeg = 5, marginDeg = 0.5 } = options;
  if (viewport.zoom < minZoom) return null;
  const view = { width: 1024, height: 768, ...viewport };
  const radius = visibleCapRadius(view) + marginDeg;
  const lat = Math.max(-MAX_VIEW_LATITUDE, Math.min(MAX_VIEW_LATITUDE, view.latitude));
  return capBbox(view.longitude, lat, radius, snapDeg);
}
