import { expect, test } from '@playwright/test';

// An arc layer (valid per the Scene schema) used to throw while building deck layers,
// which unmounted the whole globe. It must draw, and any layer that can't be built must
// be reported in the Layer panel instead of taking the globe down.
test('arc layers draw on the globe without breaking it', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.route('**/flows.json', (route) =>
    route.fulfill({
      json: [
        { source: [139.7, 35.7], target: [-122.4, 37.8] }, // Tokyo -> San Francisco
        { source: [-0.13, 51.5], target: [151.2, -33.9] }, // London -> Sydney
      ],
    }),
  );

  await page.goto('/?test=1');
  const canvas = page.locator('.globe canvas').first();
  await expect(canvas).toBeVisible();
  await page.evaluate(() =>
    (
      window as unknown as { __geoglobe: { applyPatch: (ops: unknown[]) => void } }
    ).__geoglobe.applyPatch([
      {
        op: 'add',
        path: '/layers/-',
        value: {
          id: 'flows',
          type: 'arc',
          source: { kind: 'json', url: '/flows.json' },
          encoding: { fill: [0, 255, 0, 255], lineWidthMinPixels: 4 }, // a colour nothing else uses
          visible: true,
          opacity: 1,
        },
      },
    ]),
  );
  await page.evaluate(() =>
    (
      window as unknown as { __geoglobe: { applyPatch: (ops: unknown[]) => void } }
    ).__geoglobe.applyPatch([
      {
        op: 'replace',
        path: '/viewport',
        value: { longitude: -170, latitude: 40, zoom: 1.2, pitch: 0, bearing: 0 },
      },
    ]),
  );
  await expect(canvas).toBeVisible();
  await expect(page.getByTestId('status-flows')).toHaveCount(0); // no error badge
  // Building without an error isn't enough: count the arcs' pixels on the canvas.
  const arcPixels = () =>
    page.evaluate(async () => {
      const c = document.querySelector('.globe canvas') as HTMLCanvasElement;
      const img = await createImageBitmap(c);
      const off = new OffscreenCanvas(img.width, img.height);
      const ctx = off.getContext('2d')!;
      ctx.drawImage(img, 0, 0);
      const d = ctx.getImageData(0, 0, img.width, img.height).data;
      let n = 0;
      for (let i = 0; i < d.length; i += 4) if (d[i] < 40 && d[i + 1] > 200 && d[i + 2] < 40) n++;
      return n;
    });
  await expect.poll(arcPixels, { timeout: 10_000 }).toBeGreaterThan(300);
  expect(errors).toEqual([]);
});
