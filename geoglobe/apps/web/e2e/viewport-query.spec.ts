import { expect, test } from '@playwright/test';

const API = 'http://localhost:8000';
type Body = { bbox?: [number, number, number, number] };

function contains([w, s, e, n]: [number, number, number, number], lng: number, lat: number) {
  const inLng = w <= e ? lng >= w && lng <= e : lng >= w || lng <= e;
  return inLng && lat >= s && lat <= n;
}

// Zoomed in near the antimeridian on a wide screen, the geo query's bbox must cover both
// sides of the line (RFC 7946: west > east) and the whole visible width.
test.use({ viewport: { width: 1600, height: 900 } });

test('viewport queries cross the antimeridian and cover the visible area', async ({ page }) => {
  const bodies: Body[] = [];
  await page.route(`${API}/query/geo`, (route) => {
    bodies.push(route.request().postDataJSON() as Body);
    return route.fulfill({
      json: { dataset: 'earthquakes', count: 0, features: [], truncated: false },
      headers: { 'access-control-allow-origin': '*' },
    });
  });

  await page.goto('/?test=1');
  await page.evaluate(() =>
    (
      window as unknown as { __geoglobe: { applyPatch: (ops: unknown[]) => void } }
    ).__geoglobe.applyPatch([
      {
        op: 'replace',
        path: '/viewport',
        value: { longitude: 178, latitude: -17, zoom: 4, pitch: 0, bearing: 0 },
      },
    ]),
  );

  await expect.poll(() => bodies.some((b) => b.bbox)).toBe(true);
  const bbox = bodies.filter((b) => b.bbox).at(-1)!.bbox!;
  expect(bbox[0]).toBeGreaterThan(bbox[2]); // crosses the antimeridian
  expect(contains(bbox, -178.4, -18.1)).toBe(true); // Fiji, east of the line
  expect(contains(bbox, 160, -17)).toBe(true); // visible at the left of a 1600 px canvas
  expect(contains(bbox, 0, -17)).toBe(false); // the far side of the globe is not fetched
});
