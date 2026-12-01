#!/usr/bin/env node
/**
 * The semantic pass over real models (PRD 3.2.1, 3.7): what a sketch with
 * writing in it describes, read by a small open-weight model through
 * services/gateway, and put through `propose` exactly as the canvas would.
 *
 * The 24 sketches are SYNTHETIC, written for this check, six of each kind,
 * every one drawn as a rectangle so that the writing alone decides the kind.
 * Handwriting recognition is not built (it needs an on-device model), so the
 * text is given as typed. A reading is scored right when its kind is the label;
 * a chart is also scored on whether its subject resolves to the instrument
 * meant. Calls are pinned (temperature 0, seed 1).
 *
 *   GATEWAY_URL=http://127.0.0.1:8750 SEMANTIC_MODELS=qwen2.5-1.5b,phi3-mini node packages/canvas-ink/scripts/semantic-live.mjs
 */
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../../..', import.meta.url));
const { propose, rawReading, semanticRequest } = await import(join(ROOT, 'packages/canvas-ink/dist/index.js'));
const { GatewayClient } = await import(join(ROOT, 'packages/canvas-router/dist/index.js'));
const { ROUTES } = await import(join(ROOT, 'packages/canvas-router/scripts/live-fixtures.mjs'));

const SKETCHES = [
  ['chart', 'NVDA rev growth vs GM, quarterly', 'eq:nvda:us'],
  ['chart', 'AAPL EPS last 8 quarters', 'eq:aapl:us'],
  ['chart', 'TSLA deliveries vs revenue, monthly', 'eq:tsla:us'],
  ['chart', 'MSFT free cash flow, annual', 'eq:msft:us'],
  ['chart', 'UST 10Y yield, daily', 'rate:ust10y'],
  ['chart', 'NVDA P/E over time', 'eq:nvda:us'],
  ['formula', 'GM = gross profit / revenue'],
  ['formula', 'FCF = CFO - capex'],
  ['formula', 'EV/EBITDA = (mkt cap + net debt) / EBITDA'],
  ['formula', 'ROE = net income / equity'],
  ['formula', 'PEG = PE / growth'],
  ['formula', 'spread = 10Y - 2Y'],
  ['scenario', 'rates +50bp, oil -10%'],
  ['scenario', 'recession: GDP -2%, unemployment +3pts'],
  ['scenario', 'USD +5% vs EUR'],
  ['scenario', 'NVDA -20%, semis -15%'],
  ['scenario', 'Fed cuts 25bp twice'],
  ['scenario', 'oil spike +30%, airlines -12%'],
  ['note', 'check guidance tone on the call'],
  ['note', 'ask IR about China exposure'],
  ['note', 'update the deck before Monday'],
  ['note', 'follow up with the PM on sizing'],
  ['note', 'why did capex jump?'],
  ['note', 'thesis: margins have peaked'],
];

// The reference layer, as far as these sketches need one.
const INSTRUMENTS = { NVDA: 'eq:nvda:us', AAPL: 'eq:aapl:us', TSLA: 'eq:tsla:us', MSFT: 'eq:msft:us', 'UST 10Y': 'rate:ust10y', '10Y': 'rate:ust10y' };
const resolve = (mention, kind) => {
  if (kind === 'metric') return [{ id: `metric:${mention.toLowerCase().replace(/\W+/g, '_')}`, label: mention }];
  const hit = Object.entries(INSTRUMENTS).find(([k]) => mention.toUpperCase().includes(k));
  return hit ? [{ id: hit[1], label: hit[0] }] : [];
};

const client = new GatewayClient({ baseUrl: process.env.GATEWAY_URL ?? 'http://127.0.0.1:8750', user: 'pm' });
const MODELS = (process.env.SEMANTIC_MODELS ?? 'qwen2.5-1.5b,phi3-mini').split(',').map((m) => m.trim());
const shape = { kind: 'rectangle', confidence: 0.95 };

for (const model of MODELS) {
  const route = ROUTES[model];
  if (!route) throw new Error(`no route for ${model}`);
  const byKind = {};
  let downgraded = 0;
  let chartsResolved = 0;
  const wrong = [];
  const started = performance.now();
  for (const [label, text, instrument] of SKETCHES) {
    const { system, user } = semanticRequest('rectangle', text);
    const answer = (await client.chat({ provider: route.provider, model: route.model, system, messages: [{ role: 'user', text: user }], maxTokens: 160, dataClass: 'public', purpose: 'ink.semantic', pinned: { seed: 1 } })).text;
    const p = propose({ shape, text, raw: rawReading(answer), resolve, strokeIds: ['s'], bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 } });
    byKind[label] ??= { right: 0, of: 0 };
    byKind[label].of += 1;
    if (p.downgradedFrom) downgraded += 1;
    if (p.reading.kind === label) byKind[label].right += 1;
    else wrong.push(`${label} read as ${p.reading.kind}${p.downgradedFrom ? ` (schema: ${p.downgradedFrom})` : ''}: "${text}"`);
    if (label === 'chart' && p.reading.kind === 'chart' && p.resolved.some((r) => r.id === instrument)) chartsResolved += 1;
  }
  const right = Object.values(byKind).reduce((t, k) => t + k.right, 0);
  console.log(`\n${model}: ${right} of ${SKETCHES.length} read as the kind meant, in ${((performance.now() - started) / 1000).toFixed(0)}s`);
  console.log(`  by kind: ${Object.entries(byKind).map(([k, v]) => `${k} ${v.right}/${v.of}`).join(', ')}`);
  console.log(`  answers that failed the schema (became notes): ${downgraded}; charts whose subject resolved to the instrument meant: ${chartsResolved} of 6`);
  for (const w of wrong) console.log(`    ${w}`);
}
