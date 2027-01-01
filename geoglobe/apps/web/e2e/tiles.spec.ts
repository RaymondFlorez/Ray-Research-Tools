import { expect, test } from '@playwright/test';

const API = 'http://localhost:8000';
// Another host's tile server (a *.localhost name, so nothing leaves the machine).
const OTHER = 'http://tiles.localhost';

function fakeJwt(claims: Record<string, unknown>): string {
  const b64 = (o: unknown) => Buffer.from(JSON.stringify(o)).toString('base64url');
  return [b64({ alg: 'HS256', typ: 'JWT' }), b64(claims), 'sig'].join('.');
}

test('tile requests carry the sign-in token to the API only', async ({ page }) => {
  const token = fakeJwt({
    sub: 'ops',
    scope: 'scene data',
    exp: Math.floor(Date.now() / 1000) + 600,
  });
  const seen: Record<string, (string | undefined)[]> = { api: [], other: [] };

  await page.route(`${API}/auth/config`, (route) =>
    route.fulfill({
      json: { auth_required: true, oidc: null },
      headers: { 'access-control-allow-origin': '*' },
    }),
  );
  const tile = (key: 'api' | 'other') => (route: import('@playwright/test').Route) => {
    seen[key].push(route.request().headers()['authorization']);
    return route.fulfill({
      status: 204,
      headers: {
        'access-control-allow-origin': '*',
        'access-control-allow-headers': 'authorization',
      },
    });
  };
  await page.route(`${API}/tiles/**`, tile('api'));
  await page.route(`${OTHER}/**`, tile('other'));

  // An operator link: the token arrives in the URL fragment.
  await page.goto(`/?test=1#token=${token}`);
  await page.evaluate(
    ([api, other]) =>
      (
        window as unknown as { __geoglobe: { applyPatch: (ops: unknown[]) => void } }
      ).__geoglobe.applyPatch(
        [
          ['own', `${api}/tiles/earthquakes/{z}/{x}/{y}.mvt`],
          ['theirs', `${other}/{z}/{x}/{y}.mvt`],
        ].map(([id, url]) => ({
          op: 'add',
          path: '/layers/-',
          value: {
            id,
            type: 'polygon',
            source: { kind: 'vector-tile', url },
            visible: true,
            opacity: 1,
          },
        })),
      ),
    [API, OTHER],
  );

  await expect.poll(() => seen.api.length).toBeGreaterThan(0);
  await expect.poll(() => seen.other.length).toBeGreaterThan(0);
  expect(new Set(seen.api)).toEqual(new Set([`Bearer ${token}`]));
  expect(seen.other.every((h) => h === undefined)).toBe(true);
});
