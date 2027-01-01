import { describe, expect, it } from 'vitest';
import { _GlobeViewport as GlobeViewport } from '@deck.gl/core';
import {
  bboxContains,
  capBbox,
  coarseViewportBbox,
  decimatePoints,
  pointBudgetForZoom,
  visibleCapRadius,
  wrapLongitude,
} from './lod';

function makePoints(n: number): { lng: number; lat: number; mag: number }[] {
  return Array.from({ length: n }, (_, i) => ({
    lng: ((i * 37) % 360) - 180,
    lat: ((i * 17) % 180) - 90,
    mag: i % 10,
  }));
}

describe('decimatePoints', () => {
  it('returns the input unchanged when under the cap', () => {
    expect(decimatePoints(makePoints(50), 100)).toHaveLength(50);
  });

  it('reduces to at most maxPoints', () => {
    const out = decimatePoints(makePoints(5000), 200);
    expect(out.length).toBeLessThanOrEqual(200);
    expect(out.length).toBeGreaterThan(0);
  });

  it('keeps the highest-priority point per cell', () => {
    const rows = [
      { lng: 10.1, lat: 10.1, mag: 2 },
      { lng: 10.2, lat: 10.2, mag: 9 },
    ];
    const out = decimatePoints(rows, 1, { priorityField: 'mag' });
    expect(out).toEqual([{ lng: 10.2, lat: 10.2, mag: 9 }]);
  });

  it('is deterministic', () => {
    const rows = makePoints(3000);
    expect(decimatePoints(rows, 100, { priorityField: 'mag' })).toEqual(
      decimatePoints(rows, 100, { priorityField: 'mag' }),
    );
  });
});

describe('pointBudgetForZoom', () => {
  it('grows with zoom and is capped', () => {
    expect(pointBudgetForZoom(0)).toBeLessThan(pointBudgetForZoom(3));
    expect(pointBudgetForZoom(20)).toBe(50_000);
  });
});

describe('coarseViewportBbox', () => {
  const HD = { width: 1920, height: 1080 };

  it('returns null when zoomed out', () => {
    expect(coarseViewportBbox({ longitude: 0, latitude: 0, zoom: 1 })).toBeNull();
  });

  // Differential test against deck.gl's own globe projection, which is what the user
  // sees: every canvas pixel whose ray hits the globe must map inside the query bbox.
  it('contains everything deck.gl shows, over random views (poles, antimeridian, sizes)', () => {
    let seed = 7;
    const rand = () => (seed = (seed * 1103515245 + 12345) % 2 ** 31) / 2 ** 31;
    let checked = 0;
    for (let i = 0; i < 400; i++) {
      const view = {
        longitude: rand() * 360 - 180,
        latitude: rand() * 170 - 85,
        zoom: 3 + rand() * 6,
        width: Math.round(320 + rand() * 2240),
        height: Math.round(320 + rand() * 1120),
      };
      const bbox = coarseViewportBbox(view)!;
      const vp = new GlobeViewport(view);
      for (let x = 0; x <= view.width; x += view.width / 24) {
        for (let y = 0; y <= view.height; y += view.height / 16) {
          const [lng, lat] = vp.unproject([x, y]);
          const [px, py] = vp.project([lng, lat]);
          if (Math.hypot(px - x, py - y) > 0.5) continue; // ray missed the globe
          checked++;
          expect(bboxContains(bbox, lng, lat), JSON.stringify({ view, lng, lat, bbox })).toBe(true);
        }
      }
    }
    expect(checked).toBeGreaterThan(50_000);
  });

  it('crosses the antimeridian as west > east (RFC 7946) instead of cutting at 180', () => {
    const bbox = coarseViewportBbox({ longitude: 178, latitude: -17, zoom: 4, ...HD })!;
    const [w, , e] = bbox;
    expect(w).toBeGreaterThan(e);
    expect(bboxContains(bbox, -178.4, -18.1)).toBe(true); // Fiji, east of the line
    expect(bboxContains(bbox, 175, -17)).toBe(true);
    expect(bboxContains(bbox, 0, -17)).toBe(false);
  });

  it('spans every longitude when a pole is in view', () => {
    expect(coarseViewportBbox({ longitude: 20, latitude: 80, zoom: 3.5, ...HD })).toEqual([
      -180,
      expect.any(Number),
      180,
      90,
    ]);
  });

  it('widens with the screen and shrinks as you zoom in', () => {
    const base = { longitude: 0, latitude: 0, height: 800 };
    const r = (zoom: number, width: number) => visibleCapRadius({ ...base, zoom, width });
    expect(r(4, 1920)).toBeGreaterThan(r(4, 1024));
    for (let z = 3; z < 12; z += 0.5) expect(r(z + 0.5, 1280)).toBeLessThan(r(z, 1280));
    // Zoomed far in the cap tends to the flat-screen value: corner distance / pixels per
    // degree, where deck.gl's globe has 2^zoom * 512 / pi / cos(lat) pixels... per radian.
    const flat = (Math.hypot(640, 400) / ((512 * 2 ** 14) / (2 * Math.PI))) * (180 / Math.PI);
    expect(r(14, 1280) / flat).toBeCloseTo(1, 1);
  });

  it('is stable under small camera moves (cache-friendly)', () => {
    const at = (longitude: number) =>
      coarseViewportBbox({ longitude, latitude: 35.7, zoom: 6, ...HD });
    expect(at(139.2)).toEqual(at(139.3));
  });
});

describe('capBbox', () => {
  it('matches the closed-form bounding box of a spherical cap', () => {
    // radius 10 deg at 60N: half-width asin(sin 10 / cos 60) = 20.3 deg.
    const [w, s, e, n] = capBbox(0, 60, 10);
    expect(s).toBeCloseTo(50, 9);
    expect(n).toBeCloseTo(70, 9);
    expect(e).toBeCloseTo(20.322, 3);
    expect(w).toBeCloseTo(-20.322, 3);
  });

  it('handles the equator, poles and degenerate radii', () => {
    expect(capBbox(10, 0, 5)).toEqual([5, -5, 15, 5]);
    expect(capBbox(10, 0, 0)).toEqual([10, 0, 10, 0]);
    expect(capBbox(0, -85, 10)).toEqual([-180, -90, 180, -75]);
    expect(capBbox(0, 0, 90)).toEqual([-180, -90, 180, 90]);
  });
});

describe('wrapLongitude and bboxContains', () => {
  it('wraps into [-180, 180)', () => {
    expect(wrapLongitude(190)).toBe(-170);
    expect(wrapLongitude(-190)).toBe(170);
    expect(wrapLongitude(540)).toBe(-180);
    expect(wrapLongitude(0)).toBe(0);
  });

  it('treats west > east as crossing the antimeridian', () => {
    const across: [number, number, number, number] = [170, -10, -170, 10];
    expect(bboxContains(across, 180, 0)).toBe(true);
    expect(bboxContains(across, -180, 0)).toBe(true);
    expect(bboxContains(across, 175, 0)).toBe(true);
    expect(bboxContains(across, -175, 0)).toBe(true);
    expect(bboxContains(across, 0, 0)).toBe(false);
    expect(bboxContains(across, 175, 20)).toBe(false);
  });
});
