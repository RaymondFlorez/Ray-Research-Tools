import { createHash } from 'node:crypto';
import { expect, test, type Page } from '@playwright/test';

// The OIDC flow against a mocked API and identity provider. The real verification
// (JWKS, audience, PKCE on the provider side) is covered by the API's test_oidc.py
// against a live fake provider; this checks the browser half: redirect, state, PKCE,
// token exchange, storage, bearer header, sign-out.

const API = 'http://localhost:8000';
// A *.localhost name: Chromium connects to it directly (never through a proxy), so its
// speculative preconnects at navigation start stay on this machine. Every request to
// it is answered by the routes below.
const IDP = 'https://idp.localhost';

function b64url(input: string | Buffer): string {
  return Buffer.from(input).toString('base64url');
}

function fakeJwt(claims: Record<string, unknown>): string {
  return [
    b64url(JSON.stringify({ alg: 'RS256', kid: 'k' })),
    b64url(JSON.stringify(claims)),
    'sig',
  ].join('.');
}

async function mockProvider(page: Page, opts: { authRequired: boolean }) {
  const seen: {
    challenge?: string;
    authorize?: URL;
    tokenForm?: URLSearchParams;
    bearer?: string;
  } = {};

  // Nothing may reach the network for the fake provider (e.g. the favicon request a
  // navigation makes); the specific routes below take precedence over this one.
  await page.route(`${IDP}/**`, (route) => route.fulfill({ status: 404, body: '' }));
  await page.route(`${API}/auth/config`, (route) =>
    route.fulfill({
      json: {
        auth_required: opts.authRequired,
        oidc: {
          issuer: IDP,
          client_id: 'geoglobe-web',
          audience: 'geoglobe-api',
          scopes: 'openid profile',
          token: 'access',
        },
      },
      headers: { 'access-control-allow-origin': '*' },
    }),
  );
  await page.route(`${IDP}/.well-known/openid-configuration`, (route) =>
    route.fulfill({
      json: {
        issuer: IDP,
        authorization_endpoint: `${IDP}/authorize`,
        token_endpoint: `${IDP}/token`,
        end_session_endpoint: `${IDP}/logout`,
      },
      headers: { 'access-control-allow-origin': '*' },
    }),
  );
  await page.route(`${IDP}/authorize?*`, (route) => {
    const url = new URL(route.request().url());
    seen.authorize = url;
    seen.challenge = url.searchParams.get('code_challenge') ?? undefined;
    const back = new URL(url.searchParams.get('redirect_uri')!);
    back.searchParams.set('code', 'the-code');
    back.searchParams.set('state', url.searchParams.get('state')!);
    return route.fulfill({ status: 302, headers: { location: back.toString() } });
  });
  await page.route(`${IDP}/token`, (route) => {
    const form = new URLSearchParams(route.request().postData() ?? '');
    seen.tokenForm = form;
    const verifier = form.get('code_verifier') ?? '';
    if (b64url(createHash('sha256').update(verifier).digest()) !== seen.challenge) {
      return route.fulfill({
        status: 400,
        json: { error: 'invalid_grant' },
        headers: { 'access-control-allow-origin': '*' },
      });
    }
    const exp = Math.floor(Date.now() / 1000) + 300;
    const nonce = seen.authorize?.searchParams.get('nonce');
    return route.fulfill({
      json: {
        token_type: 'Bearer',
        access_token: fakeJwt({ sub: 'u1', name: 'Ada Lovelace', aud: 'geoglobe-api', exp }),
        id_token: fakeJwt({ sub: 'u1', aud: 'geoglobe-web', nonce, exp }),
      },
      headers: { 'access-control-allow-origin': '*' },
    });
  });
  await page.route(`${IDP}/logout?*`, (route) => {
    const url = new URL(route.request().url());
    return route.fulfill({
      status: 302,
      headers: { location: url.searchParams.get('post_logout_redirect_uri')! },
    });
  });
  await page.route(`${API}/query/geo`, (route) => {
    seen.bearer = route.request().headers()['authorization'];
    return route.fulfill({
      json: { dataset: 'earthquakes', count: 0, features: [], truncated: false },
      headers: { 'access-control-allow-origin': '*' },
    });
  });
  return seen;
}

test('signs in with OIDC (code + PKCE) and sends the token to the API', async ({ page }) => {
  const seen = await mockProvider(page, { authRequired: true });
  await page.goto('/?test=1');

  await page.getByTestId('sign-in').click();
  await expect(page.getByTestId('sign-out')).toContainText('Ada Lovelace');

  // The authorize request was a proper public-client PKCE request.
  const q = seen.authorize!.searchParams;
  expect(q.get('response_type')).toBe('code');
  expect(q.get('client_id')).toBe('geoglobe-web');
  expect(q.get('code_challenge_method')).toBe('S256');
  expect(q.get('audience')).toBe('geoglobe-api');
  expect(seen.tokenForm?.get('grant_type')).toBe('authorization_code');
  expect(seen.tokenForm?.get('code')).toBe('the-code');

  // The code and state are scrubbed from the address bar; the test flag is kept.
  const url = new URL(page.url());
  expect(url.searchParams.has('code')).toBe(false);
  expect(url.searchParams.has('state')).toBe(false);
  expect(url.searchParams.has('test')).toBe(true);

  // Survives a reload (sessionStorage). The reload also re-enters test mode: the
  // provider redirects to the bare path, so `?test=1` only returns via replaceState.
  await page.reload();
  await expect(page.getByTestId('sign-out')).toBeVisible();
  // API requests carry the access token.
  await page.evaluate(() =>
    (
      window as unknown as { __geoglobe: { applyPatch: (ops: unknown[]) => void } }
    ).__geoglobe.applyPatch([
      {
        op: 'add',
        path: '/layers/-',
        value: {
          id: 'q',
          type: 'scatterplot',
          source: { kind: 'geo-query', dataset: 'earthquakes' },
          visible: true,
          opacity: 1,
        },
      },
    ]),
  );
  await expect.poll(() => seen.bearer).toMatch(/^Bearer ey/);

  // Sign out through the provider's end-session endpoint.
  const logout = page.waitForRequest(`${IDP}/logout?*`);
  await page.getByTestId('sign-out').click();
  const logoutUrl = new URL((await logout).url());
  expect(logoutUrl.searchParams.get('client_id')).toBe('geoglobe-web');
  expect(logoutUrl.searchParams.get('id_token_hint')).toMatch(/^ey/);
  // Back from the provider: signed out, nothing left in storage.
  await page.waitForURL((u) => u.hostname === '127.0.0.1');
  await expect(page.getByTestId('sign-in')).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem('geoglobe.token'))).toBeNull();
});

test('a forged redirect (wrong state) is rejected', async ({ page }) => {
  await mockProvider(page, { authRequired: true });
  await page.goto('/?test=1');
  await expect(page.getByTestId('sign-in')).toBeVisible();
  await page.evaluate(
    (idp) =>
      sessionStorage.setItem(
        'geoglobe.oidc.pending',
        JSON.stringify({
          state: 'expected',
          verifier: 'v',
          nonce: 'n',
          tokenEndpoint: `${idp}/token`,
          redirectUri: location.origin + '/',
          returnTo: '/?test=1',
        }),
      ),
    IDP,
  );
  await page.goto('/?test=1&code=stolen&state=attacker');
  await expect(page.getByTestId('auth-error')).toContainText('did not match');
  expect(await page.evaluate(() => sessionStorage.getItem('geoglobe.token'))).toBeNull();
});

test('no sign-in button when the API does not require auth and has no provider', async ({
  page,
}) => {
  await page.route(`${API}/auth/config`, (route) =>
    route.fulfill({
      json: { auth_required: false, oidc: null },
      headers: { 'access-control-allow-origin': '*' },
    }),
  );
  await page.goto('/?test=1');
  await expect(page.getByTestId('toggle-theme')).toBeVisible();
  await expect(page.getByTestId('sign-in')).toHaveCount(0);
});
