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
 * Each sketch is scored two ways from the same answer: the model alone, and
 * the canvas's order, where `readMoves` reads a sketch written wholly as moves
 * and only the rest go to the model. The model is asked about every sketch so
 * that both come from one run; the canvas would not ask about the ones
 * `readMoves` read.
 *
 *   GATEWAY_URL=http://127.0.0.1:8750 SEMANTIC_MODELS=qwen2.5-1.5b,phi3-mini node packages/canvas-ink/scripts/semantic-live.mjs
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../../..', import.meta.url));
const { propose, rawReading, readMoves, semanticRequest } = await import(join(ROOT, 'packages/canvas-ink/dist/index.js'));
const { GatewayClient } = await import(join(ROOT, 'packages/canvas-router/dist/index.js'));
const { ROUTES } = await import(join(ROOT, 'packages/canvas-router/scripts/live-fixtures.mjs'));

// The sketch sets, shared with test/moves.test.ts: the 24, and twelve held out.
const { set24: SKETCHES, heldOut: HELD_OUT } = JSON.parse(readFileSync(new URL('./sketches.json', import.meta.url), 'utf8'));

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

const SETS = { '24': SKETCHES, 'held-out 12': HELD_OUT };
for (const model of MODELS) {
  const route = ROUTES[model];
  if (!route) throw new Error(`no route for ${model}`);
  for (const [set, sketches] of Object.entries(SETS)) await measure(model, route, set, sketches);
}

async function measure(model, route, set, sketches) {
  const ways = { 'the model alone': score(), 'moves first, then the model': score() };
  let local = 0;
  const started = performance.now();
  for (const [label, text, instrument] of sketches) {
    const { system, user } = semanticRequest('rectangle', text);
    const answer = (await client.chat({ provider: route.provider, model: route.model, system, messages: [{ role: 'user', text: user }], maxTokens: 160, dataClass: 'public', purpose: 'ink.semantic', pinned: { seed: 1 } })).text;
    const moves = readMoves(text);
    if (moves) local += 1;
    ways['the model alone'].add(label, text, instrument, rawReading(answer));
    ways['moves first, then the model'].add(label, text, instrument, moves ? { ...moves } : rawReading(answer));
  }
  console.log(`\n${model}, ${set} (${((performance.now() - started) / 1000).toFixed(0)}s; ${local} read as moves without the model)`);
  for (const [way, sc] of Object.entries(ways)) sc.print(way, sketches);
}

function score() {
  const byKind = {};
  let downgraded = 0;
  let chartsResolved = 0;
  const wrong = [];
  return {
    add(label, text, instrument, raw) {
      const p = propose({ shape, text, raw, resolve, strokeIds: ['s'], bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 } });
      byKind[label] ??= { right: 0, of: 0 };
      byKind[label].of += 1;
      if (p.downgradedFrom) downgraded += 1;
      if (p.reading.kind === label) byKind[label].right += 1;
      else wrong.push(`${label} read as ${p.reading.kind}${p.downgradedFrom ? ` (schema: ${p.downgradedFrom})` : ''}: "${text}"`);
      if (label === 'chart' && p.reading.kind === 'chart' && p.resolved.some((r) => r.id === instrument)) chartsResolved += 1;
    },
    print(way, sketches) {
      const right = Object.values(byKind).reduce((t, k) => t + k.right, 0);
      const charts = sketches.filter(([k]) => k === 'chart').length;
      console.log(`  ${way}: ${right} of ${sketches.length} read as the kind meant`);
      console.log(`    by kind: ${Object.entries(byKind).map(([k, v]) => `${k} ${v.right}/${v.of}`).join(', ')}; failed the schema: ${downgraded}; charts resolved: ${chartsResolved} of ${charts}`);
      for (const w of wrong) console.log(`      ${w}`);
    },
  };
}
