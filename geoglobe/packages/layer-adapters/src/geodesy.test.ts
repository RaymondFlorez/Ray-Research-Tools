import { describe, expect, it } from 'vitest';
import { centralAngle, greatCirclePath, MEAN_EARTH_RADIUS_M } from './geodesy';
import type { LngLat } from './lod';

const DEG = Math.PI / 180;
const unit = ([lng, lat]: number[]): [number, number, number] => [
  Math.cos(lat * DEG) * Math.cos(lng * DEG),
  Math.cos(lat * DEG) * Math.sin(lng * DEG),
  Math.sin(lat * DEG),
];
const cross = (a: number[], b: number[]) => [
  a[1] * b[2] - a[2] * b[1],
  a[2] * b[0] - a[0] * b[2],
  a[0] * b[1] - a[1] * b[0],
];
const dot = (a: number[], b: number[]) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
/** Haversine distance in metres: an independent reference. */
function haversine(a: LngLat, b: LngLat): number {
  const dphi = (b[1] - a[1]) * DEG;
  const dl = (b[0] - a[0]) * DEG;
  const h =
    Math.sin(dphi / 2) ** 2 + Math.cos(a[1] * DEG) * Math.cos(b[1] * DEG) * Math.sin(dl / 2) ** 2;
  return 2 * MEAN_EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
}
const pathLength = (pts: number[][]) =>
  pts.slice(1).reduce((sum, p, i) => sum + haversine(pts[i] as LngLat, p as LngLat), 0);

const TOKYO: LngLat = [139.7, 35.7];
const SF: LngLat = [-122.4, 37.8];

describe('greatCirclePath', () => {
  it('starts and ends exactly at the endpoints and stays on the great circle', () => {
    const path = greatCirclePath(TOKYO, SF);
    expect(path[0]).toEqual([139.7, 35.7, 0]);
    const end = path[path.length - 1];
    expect(end[1]).toBe(37.8);
    expect(((end[0] % 360) + 360) % 360).toBeCloseTo(360 - 122.4, 9); // same meridian
    // Every point lies in the plane through both endpoints and the centre.
    const normal = cross(unit(TOKYO), unit(SF));
    for (const p of path) expect(Math.abs(dot(unit(p), normal))).toBeLessThan(1e-9);
  });

  it('keeps longitudes continuous across the antimeridian', () => {
    const path = greatCirclePath(TOKYO, SF);
    for (let i = 1; i < path.length; i++) {
      expect(Math.abs(path[i][0] - path[i - 1][0])).toBeLessThan(180);
    }
    // The short way is over the North Pacific: it passes lng 180, not 0.
    expect(Math.max(...path.map((p) => p[0]))).toBeGreaterThan(180);
  });

  it('uses segments of at most maxSegmentDeg, equally spaced', () => {
    const path = greatCirclePath([0, 0], [90, 0], { maxSegmentDeg: 2 });
    expect(path.length).toBe(46); // 90 deg / 2 deg = 45 segments
    const steps = path.slice(1).map((p, i) => centralAngle(unit(path[i]), unit(p)) / DEG);
    for (const s of steps) expect(s).toBeCloseTo(2, 9);
  });

  it('converges to the analytic great-circle length as segments shrink', () => {
    const exact = haversine(TOKYO, SF);
    let previousError = Infinity;
    for (const deg of [20, 10, 5, 1]) {
      const error = Math.abs(
        pathLength(greatCirclePath(TOKYO, SF, { maxSegmentDeg: deg })) - exact,
      );
      expect(error).toBeLessThanOrEqual(previousError + 1e-6);
      previousError = error;
    }
    expect(previousError / exact).toBeLessThan(1e-9); // chords of a great circle add up exactly
  });

  it('puts the midpoint halfway along (differential check against haversine)', () => {
    const path = greatCirclePath([0, 0], [60, 40], { maxSegmentDeg: 1 });
    const mid = path[(path.length - 1) / 2] ?? path[Math.floor(path.length / 2)];
    const total = haversine([0, 0], [60, 40]);
    expect(haversine([0, 0], mid as unknown as LngLat) / total).toBeCloseTo(0.5, 2);
  });

  it('lifts the middle by heightFraction of the length and keeps the ends on the ground', () => {
    const path = greatCirclePath([0, 0], [90, 0], { heightFraction: 0.1 });
    const length = (Math.PI / 2) * MEAN_EARTH_RADIUS_M;
    expect(path[0][2]).toBe(0);
    expect(path[path.length - 1][2]).toBe(0);
    // 45 segments: no sample falls exactly at t = 1/2; the nearest is sin(22 pi / 45).
    const peak = Math.max(...path.map((p) => p[2]));
    expect(peak / (0.1 * length)).toBeCloseTo(Math.sin((22 * Math.PI) / 45), 9);
  });

  it('passes over a pole between opposite meridians', () => {
    const path = greatCirclePath([0, 80], [180, 80]);
    expect(Math.max(...path.map((p) => p[1]))).toBeCloseTo(90, 9); // 10 steps: one at the pole
    expect(pathLength(path)).toBeCloseTo(haversine([0, 80], [180, 80]), -1);
  });

  it('handles identical and antipodal points', () => {
    expect(greatCirclePath([10, 20], [10, 20])).toEqual([
      [10, 20, 0],
      [10, 20, 0],
    ]);
    const anti = greatCirclePath([0, 10], [180, -10]);
    expect(pathLength(anti)).toBeCloseTo(Math.PI * MEAN_EARTH_RADIUS_M, -2); // half the globe
    expect(Math.max(...anti.map((p) => p[1]))).toBeCloseTo(90, 6); // over the nearer pole
  });
});

describe('centralAngle', () => {
  it('is accurate for tiny and near-antipodal separations', () => {
    expect(centralAngle(unit([0, 0]), unit([1e-9, 0])) / DEG).toBeCloseTo(1e-9, 18);
    expect(centralAngle(unit([0, 0]), unit([180, 0]))).toBeCloseTo(Math.PI, 12);
    expect(centralAngle(unit([0, 0]), unit([179.9999999, 0])) / DEG).toBeCloseTo(179.9999999, 9);
  });
});
