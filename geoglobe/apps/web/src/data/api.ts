import type { Layer } from '@geoglobe/scene-schema';
import { authHeaders, handleUnauthorized } from './auth';
import { API_URL } from './config';

export { API_URL };

/**
 * Headers for a request to `url`: the sign-in token when the URL is on the app's own API
 * (same origin and under its path), nothing for anyone else's tile server.
 */
export function apiRequestHeaders(url: string): Record<string, string> | undefined {
  try {
    const api = new URL(API_URL, window.location.href);
    const target = new URL(url, window.location.href);
    const base = api.pathname.endsWith('/') ? api.pathname : `${api.pathname}/`;
    if (target.origin !== api.origin || !target.pathname.startsWith(base)) return undefined;
  } catch {
    return undefined;
  }
  const headers = authHeaders();
  return Object.keys(headers).length > 0 ? headers : undefined;
}

interface GeoQueryBody {
  dataset: string;
  bbox?: [number, number, number, number];
  center?: [number, number];
  radius_km?: number;
  filters?: Record<string, { op: 'eq' | 'gt' | 'gte' | 'lt' | 'lte'; value: number }>;
  limit?: number;
}

interface GeoQueryResponse {
  dataset: string;
  count: number;
  features: Record<string, unknown>[];
  truncated: boolean;
}

/**
 * Resolve a `geo-query` layer against POST /query/geo, returning flat records ready to
 * hand to deck.gl as `resolvedData`. The layer's `source.filter` is translated into the
 * API's filter shape; an optional viewport `bbox` limits the query to what is visible.
 */
export async function fetchGeoQuery(
  layer: Layer,
  signal?: AbortSignal,
  bbox?: [number, number, number, number] | null,
): Promise<Record<string, unknown>[]> {
  if (layer.source.kind !== 'geo-query') {
    throw new Error(`fetchGeoQuery called on a non geo-query layer: ${layer.id}`);
  }
  const body: GeoQueryBody = {
    dataset: layer.source.dataset,
    filters: normalizeFilters(layer.source.filter),
    limit: 5000,
    // Viewport culling (Step 11): only when zoomed in; the bbox is snapped so small camera
    // moves reuse the same request (and hit the server-side cache).
    ...(bbox ? { bbox } : {}),
  };
  const headers = authHeaders();
  const res = await fetch(`${API_URL}/query/geo`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', ...headers },
    body: JSON.stringify(body),
    signal,
  });
  if (res.status === 401) handleUnauthorized(headers.authorization?.slice(7) ?? null);
  if (!res.ok) throw new Error(`geo query failed: ${res.status}`);
  const data = (await res.json()) as GeoQueryResponse;
  return data.features;
}

/** Translate a Scene State source filter ({ mag: { gte: 4.5 } }) into API predicates. */
function normalizeFilters(filter: Record<string, unknown> | undefined): GeoQueryBody['filters'] {
  if (!filter) return undefined;
  const out: NonNullable<GeoQueryBody['filters']> = {};
  for (const [field, pred] of Object.entries(filter)) {
    if (pred && typeof pred === 'object') {
      const [op, value] = Object.entries(pred as Record<string, number>)[0] ?? [];
      if (op && typeof value === 'number' && ['eq', 'gt', 'gte', 'lt', 'lte'].includes(op)) {
        out[field] = { op: op as 'gte', value };
      }
    }
  }
  return out;
}
