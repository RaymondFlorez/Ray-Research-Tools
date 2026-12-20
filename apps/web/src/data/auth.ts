/**
 * Sign-in and the bearer token for the API (when it runs with GEOGLOBE_AUTH_REQUIRED).
 *
 * Two ways to get a token:
 *
 * 1. **OIDC** (the normal way). The API publishes its identity provider at
 *    `/auth/config`. The app signs in with Authorization Code + PKCE as a public client
 *    (no secret in the browser), then exchanges the code at the provider's token endpoint.
 *    Any standards-compliant provider works (Keycloak, Auth0, Okta, Entra ID, Google, ...).
 * 2. **Operator links.** `…/#token=<jwt>` from `python -m geoglobe_api.issue_token`. A
 *    fragment is used because fragments never reach servers, proxies or access logs.
 *
 * Tokens live in sessionStorage: they survive reloads but not the tab. An expired token
 * is dropped, and the user signs in again (there are no refresh tokens in the browser).
 */
import { create } from 'zustand';
import { API_URL } from './config';

const TOKEN_KEY = 'geoglobe.token';
const ID_TOKEN_KEY = 'geoglobe.id_token';
const PENDING_KEY = 'geoglobe.oidc.pending';

export interface OidcConfig {
  issuer: string;
  client_id: string;
  audience: string | null;
  scopes: string;
  token: 'access' | 'id';
}

interface AuthConfig {
  auth_required: boolean;
  oidc: OidcConfig | null;
}

interface ProviderMetadata {
  authorization_endpoint: string;
  token_endpoint: string;
  end_session_endpoint?: string;
}

interface PendingSignIn {
  state: string;
  verifier: string;
  nonce: string;
  tokenEndpoint: string;
  redirectUri: string;
  returnTo: string;
}

/**
 * - `loading`: reading /auth/config or finishing a sign-in
 * - `open`: the API doesn't require sign-in
 * - `signed-in`: holding a valid token
 * - `signed-out`: sign-in required and no token
 * - `error`: sign-in failed (message in `error`)
 */
export type AuthStatus = 'loading' | 'open' | 'signed-in' | 'signed-out' | 'error';

interface AuthStore {
  status: AuthStatus;
  user: string | null;
  error: string | null;
  oidc: OidcConfig | null;
  authRequired: boolean;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
}

// --- storage (sessionStorage, falling back to memory when it's blocked) -------------

const memory = new Map<string, string>();

function store(key: string, value: string | null): void {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, value);
    return;
  } catch {
    // Storage blocked: keep it for this page load only.
  }
  if (value === null) memory.delete(key);
  else memory.set(key, value);
}

function load(key: string): string | null {
  try {
    return sessionStorage.getItem(key) ?? memory.get(key) ?? null;
  } catch {
    return memory.get(key) ?? null;
  }
}

// --- encoding helpers ----------------------------------------------------------------

function b64url(bytes: Uint8Array): string {
  let bin = '';
  bytes.forEach((b) => (bin += String.fromCharCode(b)));
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomString(bytes = 32): string {
  return b64url(crypto.getRandomValues(new Uint8Array(bytes)));
}

async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  return b64url(new Uint8Array(digest));
}

/** Read a JWT's claims without verifying it (the API verifies; this is for display/exp). */
export function decodeJwt(token: string): Record<string, unknown> | null {
  try {
    const part = token.split('.')[1] ?? '';
    const json = atob(part.replace(/-/g, '+').replace(/_/g, '/'));
    const bytes = Uint8Array.from(json, (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown>;
  } catch {
    return null;
  }
}

function isExpired(token: string, skewS = 30): boolean {
  const exp = decodeJwt(token)?.exp;
  return typeof exp === 'number' && Date.now() / 1000 > exp - skewS;
}

function displayName(token: string): string | null {
  const c = decodeJwt(token);
  if (!c) return null;
  for (const key of ['name', 'preferred_username', 'email', 'sub']) {
    if (typeof c[key] === 'string' && c[key]) return c[key] as string;
  }
  return null;
}

// --- token access (used by the API and agent clients) --------------------------------

function captureFromFragment(): void {
  if (typeof window === 'undefined') return;
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get('token');
  if (!token) return;
  store(TOKEN_KEY, token);
  params.delete('token');
  const rest = params.toString();
  const url = window.location.pathname + window.location.search + (rest ? `#${rest}` : '');
  window.history.replaceState(null, '', url);
}

captureFromFragment();

export function getAuthToken(): string | null {
  const token = load(TOKEN_KEY);
  if (token && isExpired(token)) {
    store(TOKEN_KEY, null);
    if (useAuthStore.getState().status === 'signed-in') {
      useAuthStore.setState({ status: 'signed-out', user: null });
    }
    return null;
  }
  return token;
}

export function authHeaders(): Record<string, string> {
  const token = getAuthToken();
  return token ? { authorization: `Bearer ${token}` } : {};
}

/**
 * The API answered 401 to a request sent with `sentToken`. Drop that token and ask the
 * user to sign in. A request sent before sign-in finished (no token, or an older one)
 * must not wipe the token that has arrived since.
 */
export function handleUnauthorized(sentToken: string | null): void {
  const current = load(TOKEN_KEY);
  if (current && current !== sentToken) return;
  store(TOKEN_KEY, null);
  const { authRequired, status } = useAuthStore.getState();
  if (status === 'loading' || status === 'error') return;
  useAuthStore.setState({ status: authRequired ? 'signed-out' : 'open', user: null });
}

// --- OIDC flow -----------------------------------------------------------------------

const metadataCache = new Map<string, Promise<ProviderMetadata>>();

function discover(issuer: string): Promise<ProviderMetadata> {
  const base = issuer.replace(/\/+$/, '');
  let doc = metadataCache.get(base);
  if (!doc) {
    doc = fetch(`${base}/.well-known/openid-configuration`).then(async (res) => {
      if (!res.ok) throw new Error(`identity provider discovery failed (${res.status})`);
      return (await res.json()) as ProviderMetadata;
    });
    doc.catch(() => metadataCache.delete(base));
    metadataCache.set(base, doc);
  }
  return doc;
}

function redirectUri(): string {
  return window.location.origin + window.location.pathname;
}

async function startSignIn(oidc: OidcConfig): Promise<void> {
  const meta = await discover(oidc.issuer);
  const pending: PendingSignIn = {
    state: randomString(16),
    verifier: randomString(32),
    nonce: randomString(16),
    tokenEndpoint: meta.token_endpoint,
    redirectUri: redirectUri(),
    returnTo: window.location.pathname + window.location.search + window.location.hash,
  };
  store(PENDING_KEY, JSON.stringify(pending));
  const url = new URL(meta.authorization_endpoint);
  const params: Record<string, string> = {
    response_type: 'code',
    client_id: oidc.client_id,
    redirect_uri: pending.redirectUri,
    scope: oidc.scopes,
    state: pending.state,
    nonce: pending.nonce,
    code_challenge: await pkceChallenge(pending.verifier),
    code_challenge_method: 'S256',
  };
  // Providers that mint API-specific access tokens (e.g. Auth0) need the API identifier.
  if (oidc.token === 'access' && oidc.audience && oidc.audience !== oidc.client_id) {
    params.audience = oidc.audience;
  }
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  window.location.assign(url.toString());
}

/** Finish a sign-in if this page load is the provider redirecting back to us. */
async function completeSignIn(oidc: OidcConfig): Promise<void> {
  const params = new URLSearchParams(window.location.search);
  if (!params.has('code') && !params.has('error')) return;
  const raw = load(PENDING_KEY);
  if (!raw) return; // not our redirect (or a reload after finishing)
  const pending = JSON.parse(raw) as PendingSignIn;
  store(PENDING_KEY, null);
  window.history.replaceState(null, '', pending.returnTo);

  if (params.get('state') !== pending.state) throw new Error('sign-in response did not match');
  const providerError = params.get('error');
  if (providerError) {
    throw new Error(params.get('error_description') ?? `sign-in failed: ${providerError}`);
  }
  const res = await fetch(pending.tokenEndpoint, {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      grant_type: 'authorization_code',
      code: params.get('code') ?? '',
      client_id: oidc.client_id,
      redirect_uri: pending.redirectUri,
      code_verifier: pending.verifier,
    }),
  });
  if (!res.ok) throw new Error(`token exchange failed (${res.status})`);
  const tokens = (await res.json()) as { access_token?: string; id_token?: string };
  if (tokens.id_token && decodeJwt(tokens.id_token)?.nonce !== pending.nonce) {
    throw new Error('sign-in response failed the nonce check');
  }
  const token = oidc.token === 'id' ? tokens.id_token : tokens.access_token;
  if (!token) throw new Error(`the provider returned no ${oidc.token} token`);
  store(TOKEN_KEY, token);
  store(ID_TOKEN_KEY, tokens.id_token ?? null);
}

// --- store ---------------------------------------------------------------------------

export const useAuthStore = create<AuthStore>((set, get) => ({
  status: 'loading',
  user: null,
  error: null,
  oidc: null,
  authRequired: false,
  signIn: async () => {
    const { oidc } = get();
    if (!oidc) return;
    try {
      await startSignIn(oidc);
    } catch (err) {
      set({ status: 'error', error: (err as Error).message });
    }
  },
  signOut: async () => {
    const idToken = load(ID_TOKEN_KEY);
    store(TOKEN_KEY, null);
    store(ID_TOKEN_KEY, null);
    const { oidc, authRequired } = get();
    set({ status: authRequired ? 'signed-out' : 'open', user: null, error: null });
    if (!oidc) return;
    // End the provider session too when it supports RP-initiated logout; otherwise the
    // next "Sign in" would silently reuse it.
    try {
      const meta = await discover(oidc.issuer);
      if (!meta.end_session_endpoint) return;
      const url = new URL(meta.end_session_endpoint);
      url.searchParams.set('client_id', oidc.client_id);
      url.searchParams.set('post_logout_redirect_uri', redirectUri());
      if (idToken) url.searchParams.set('id_token_hint', idToken);
      window.location.assign(url.toString());
    } catch {
      // Local sign-out already happened.
    }
  },
}));

/** Read the API's sign-in settings and finish a pending sign-in. Call once at startup. */
export async function initAuth(): Promise<void> {
  let config: AuthConfig | null = null;
  try {
    const res = await fetch(`${API_URL}/auth/config`);
    if (res.ok) config = (await res.json()) as AuthConfig;
  } catch {
    // API unreachable: keep any operator token and let requests report errors.
  }
  const oidc = config?.oidc ?? null;
  const authRequired = config?.auth_required ?? false;
  useAuthStore.setState({ oidc, authRequired });

  if (oidc) {
    try {
      await completeSignIn(oidc);
    } catch (err) {
      useAuthStore.setState({ status: 'error', error: (err as Error).message, user: null });
      return;
    }
  }
  const token = getAuthToken();
  useAuthStore.setState(
    token
      ? { status: 'signed-in', user: displayName(token), error: null }
      : { status: authRequired ? 'signed-out' : 'open', user: null, error: null },
  );
}
