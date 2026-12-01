#!/usr/bin/env node
/**
 * A real document read by a real model, and nothing believed that the text
 * does not bear out.
 *
 * Fetches the US Treasury's release "Treasury International Capital Data for
 * September" (18 November 2026) from home.treasury.gov, a work of the US
 * government. A local open-weight model reads six figures out of it through
 * services/gateway (`documentAgent`), each with the words it came from; the
 * agent keeps only those whose quote is in the release and whose number is in
 * the quote. A model then writes the answer from them (`modelScribe`), and the
 * join re-reads every cited span of the release.
 *
 * Independently of the model, the release states its own arithmetic: private
 * inflows less official outflows are the total, and private plus official
 * long-term purchases are the long-term total. The figures read are held to it.
 *
 *   GATEWAY_URL=http://127.0.0.1:8750 READER_MODEL=phi3-mini node scripts/read-live.mjs
 *
 * READ_FIELDS=total,private,official asks for a subset of the six figures.
 * READER_MODEL is one of the local models in canvas-router/scripts/live-fixtures.mjs.
 * Calls are pinned (temperature 0, seed 1). Needs `npm run build`.
 */
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const dist = (p) => import(join(ROOT, `packages/${p}/dist/index.js`));
const { Blackboard, documentAgent, modelScribe, plan, run, scope, toPlanSteps } = await dist('canvas-agents');
const { GatewayClient } = await dist('canvas-router');
const { ROUTES } = await import(join(ROOT, 'packages/canvas-router/scripts/live-fixtures.mjs'));

const URL_ = 'https://home.treasury.gov/news/press-releases/sb0693';
const MODEL = process.env.READER_MODEL ?? 'phi3-mini';
const route = ROUTES[MODEL];
if (!route) throw new Error(`no route for ${MODEL}`);

// The release's paragraphs, from its first figure to the end of its body, as text.
const res = await fetch(URL_);
if (!res.ok) throw new Error(`home.treasury.gov answered ${res.status}`);
const html = await res.text();
const unescape = (s) => s.replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&').replace(/&#039;|&#39;/g, "'").replace(/&quot;/g, '"').replace(/&rsquo;/g, '’').replace(/&lsquo;/g, '‘').replace(/&ldquo;/g, '“').replace(/&rdquo;/g, '”');
const paras = [...html.matchAll(/<p[^>]*>([\s\S]*?)<\/p>/g)].map((m) => unescape(m[1].replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ').trim()).filter(Boolean);
const first = paras.findIndex((p) => p.startsWith('The sum total'));
const last = paras.findIndex((p) => p === '###');
if (first < 0 || last < first) throw new Error('the release does not have the shape this script reads; it may have changed');
const text = paras.slice(first, last - 1).join('\n\n');
const document = { docId: 'treasury:sb0693', title: 'Treasury International Capital Data for September', text, asof: '2026-09-30' };

const FIELDS = [
  { key: 'total', description: 'the net TIC inflow in September', unit: 'usd_billions' },
  { key: 'private', description: 'net foreign private inflows', unit: 'usd_billions' },
  { key: 'official', description: 'net foreign official outflows', unit: 'usd_billions' },
  { key: 'lt_total', description: 'net purchases of long-term U.S. securities by foreign residents', unit: 'usd_billions' },
  { key: 'lt_private', description: 'net purchases of long-term U.S. securities by private foreign investors', unit: 'usd_billions' },
  { key: 'lt_official', description: 'net purchases of long-term U.S. securities by foreign official institutions', unit: 'usd_billions' },
];

// READ_FIELDS=total,private,official asks for those only.
const ONLY = process.env.READ_FIELDS ? process.env.READ_FIELDS.split(',').map((k) => k.trim()) : undefined;
if (ONLY) for (let i = FIELDS.length - 1; i >= 0; i -= 1) if (!ONLY.includes(FIELDS[i].key)) FIELDS.splice(i, 1);

const client = new GatewayClient({ baseUrl: process.env.GATEWAY_URL ?? 'http://127.0.0.1:8750', user: 'pm' });
const complete = async (system, user) =>
  (await client.chat({ provider: route.provider, model: route.model, system, messages: [{ role: 'user', text: user }], maxTokens: 400, dataClass: 'public', purpose: 'doc.extract', pinned: { seed: 1 } })).text;

const question = 'How much foreign capital flowed into the US in September, and how much of it was private?';
const scribe = modelScribe({ complete, factIds: ['read:total', 'read:private'], cells: () => [], documents: new Map([[document.docId, text]]) });
const compiled = plan({
  scope: scope({ question, resolve: () => [] }),
  author: { kind: 'analyst', user: 'pm' },
  steps: [
    { id: 'read', kind: 'reasoning', agent: 'extractor', taskClass: 'doc.extract', description: 'read the TIC release', dependsOn: [], estimatedCents: 0, estimatedMs: 30_000 },
    { id: 'answer', kind: 'reasoning', agent: 'scribe', taskClass: 'synthesis.final', description: 'write the answer', dependsOn: ['read'], estimatedCents: 0, estimatedMs: 10_000 },
  ],
});
const board = new Blackboard('read-live', question, 10);
board.setPlan(toPlanSteps(compiled));
const started = performance.now();
const result = await run({ board, agents: { read: documentAgent({ complete, document, fields: FIELDS }), answer: scribe.agent }, join: scribe.join });

console.log(`${document.title}, fetched from ${URL_}: ${text.length} characters`);
console.log(`read by ${MODEL} through the gateway (pinned), ${result.waves} waves in ${((performance.now() - started) / 1000).toFixed(1)}s`);
for (const s of board.steps()) console.log(`  ${s.id.padEnd(7)} ${s.status.padEnd(7)} ${s.note ?? ''}`);
console.log('\nwhat went on the board, each with the words it was read from:');
const got = {};
for (const f of FIELDS) {
  const fact = board.fact(`read:${f.key}`);
  if (!fact) continue;
  got[f.key] = fact.value.number;
  const p = fact.provenance;
  console.log(`  ${f.key.padEnd(11)} ${String(fact.value.number).padStart(6)}  "${text.slice(p.charStart, p.charEnd)}"`);
}
const holds = (a, b) => (!Number.isFinite(a) || !Number.isFinite(b) ? 'not checkable: a figure was not read' : Math.abs(a - b) < 0.05 ? 'holds' : `DOES NOT HOLD (${a.toFixed(1)} vs ${b.toFixed(1)})`);
console.log('\nthe release\'s own arithmetic, which the model was not asked about:');
console.log(`  private - official = total:             ${holds(got.private - got.official, got.total)}`);
console.log(`  lt_private + lt_official = lt_total:    ${holds(got.lt_private + got.lt_official, got.lt_total)}`);
console.log('\nthe answer:');
scribe.drafts.forEach((d, i) => console.log(`  draft ${i + 1}: ${d}`));
for (const [i, round] of (result.join?.rounds ?? []).entries()) {
  console.log(`  join round ${i + 1}: ${round.length === 0 ? 'every number traces to the release' : round.map((f) => `${f.kind}: ${f.message}`).join('; ')}`);
}
console.log(result.join?.attempts === 0 ? '  join not attempted: no answer was written' : `  join ${result.join?.ok ? 'passed' : 'FAILED'} after ${result.join?.attempts ?? 0} attempt(s)`);
if (!result.join?.ok || result.failed.length > 0) process.exitCode = 1;
