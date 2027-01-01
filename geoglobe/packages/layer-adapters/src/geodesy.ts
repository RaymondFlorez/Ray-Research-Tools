/**
 * Great-circle paths on the sphere (see docs/COORDINATE_SYSTEMS.md).
 *
 * Positions are WGS84 [lng, lat] degrees, treated as points on a sphere: the flows this
 * draws are visual, and the sphere's great circle stays within ~0.5 % of the
 * ellipsoidal geodesic.
 */

import type { LngLat } from './lod';

export type LngLatAlt = [number, number, number];
type Vec3 = [number, number, number];

const DEG = Math.PI / 180;
/** IUGG mean Earth radius, metres. */
export const MEAN_EARTH_RADIUS_M = 6_371_008.8;

function toUnit([lng, lat]: LngLat): Vec3 {
  const l = lng * DEG;
  const p = lat * DEG;
  return [Math.cos(p) * Math.cos(l), Math.cos(p) * Math.sin(l), Math.sin(p)];
}

function norm(v: Vec3): number {
  return Math.hypot(v[0], v[1], v[2]);
}

/**
 * Central angle between two unit vectors, in radians. 2*atan2(|a-b|, |a+b|) stays
 * accurate near 0 and pi, where acos(a.b) loses precision.
 */
export function centralAngle(a: Vec3, b: Vec3): number {
  const d: Vec3 = [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const s: Vec3 = [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  return 2 * Math.atan2(norm(d), norm(s));
}

/** Spherical linear interpolation between unit vectors separated by `omega`. */
function slerp(a: Vec3, b: Vec3, omega: number, t: number): Vec3 {
  const s = Math.sin(omega);
  const k1 = Math.sin((1 - t) * omega) / s;
  const k2 = Math.sin(t * omega) / s;
  return [k1 * a[0] + k2 * b[0], k1 * a[1] + k2 * b[1], k1 * a[2] + k2 * b[2]];
}

/**
 * The great-circle path from `source` to `target`, as [lng, lat, altitude m] points no
 * more than `maxSegmentDeg` apart, with an arc lifted by `heightFraction` of its length
 * at the middle (sin(pi t) profile; 0 keeps it on the surface).
 *
 * - Longitudes are continuous (they may pass 180 or -180) so a renderer never draws a
 *   segment the long way round at the antimeridian.
 * - Identical points give a zero-length path. Antipodal points have no unique great
 *   circle: the path then runs along the source's meridian, over the nearer pole.
 * - With segments of at most D degrees, a chord strays at most R(1 - cos(D/2)) from the
 *   great circle: 0.97 km for the default 2 degrees.
 */
export function greatCirclePath(
  source: LngLat,
  target: LngLat,
  options: { maxSegmentDeg?: number; heightFraction?: number } = {},
): LngLatAlt[] {
  const { maxSegmentDeg = 2, heightFraction = 0 } = options;
  const a = toUnit(source);
  const b = toUnit(target);
  const omega = centralAngle(a, b);
  if (omega < 1e-12)
    return [
      [source[0], source[1], 0],
      [source[0], source[1], 0],
    ];

  // Sample unit vectors along the path.
  const unit: Vec3[] = [];
  // The small epsilon keeps floating-point noise (20.0000000001 deg) from adding a segment.
  const steps = Math.max(2, Math.ceil(omega / DEG / maxSegmentDeg - 1e-9));
  if (Math.PI - omega < 1e-9) {
    // Antipodal: go through the pole nearer the source, along its meridian.
    const pole: Vec3 = [0, 0, source[1] >= 0 ? 1 : -1];
    const half = Math.ceil(steps / 2);
    const toPole = centralAngle(a, pole);
    const fromPole = centralAngle(pole, b);
    for (let i = 0; i <= half; i++)
      unit.push(toPole < 1e-12 ? pole : slerp(a, pole, toPole, i / half));
    for (let i = 1; i <= half; i++)
      unit.push(fromPole < 1e-12 ? b : slerp(pole, b, fromPole, i / half));
  } else {
    for (let i = 0; i <= steps; i++) unit.push(slerp(a, b, omega, i / steps));
  }

  const lengthM = omega * MEAN_EARTH_RADIUS_M;
  const points: LngLatAlt[] = [];
  let prevLng = source[0];
  unit.forEach((v, i) => {
    const t = i / (unit.length - 1);
    const lat = Math.asin(Math.max(-1, Math.min(1, v[2] / norm(v)))) / DEG;
    // At a pole longitude is undefined: keep the previous one so the path stays smooth.
    let lng = Math.hypot(v[0], v[1]) < 1e-12 ? prevLng : Math.atan2(v[1], v[0]) / DEG;
    while (lng - prevLng > 180) lng -= 360;
    while (lng - prevLng < -180) lng += 360;
    prevLng = lng;
    points.push([lng, lat, heightFraction * lengthM * Math.sin(Math.PI * t)]);
  });
  // Exact endpoints (up to the continuous-longitude shift of the target).
  points[0] = [source[0], source[1], 0];
  const last = points[points.length - 1];
  const shift = Math.round((last[0] - target[0]) / 360) * 360;
  points[points.length - 1] = [target[0] + shift, target[1], 0];
  return points;
}
