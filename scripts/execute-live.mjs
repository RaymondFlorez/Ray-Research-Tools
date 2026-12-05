#!/usr/bin/env node
/**
 * A plan executed for real: the data plane on Postgres serves Treasury's own
 * par yield curve, a retrieval agent reads it over HTTP at a knowledge time,
 * and a pricing agent bootstraps a curve from it in the Rust core's WASM
 * build and reprices a bond sleeve under the PRD's +50bp shock.
 *
 * The yields are real: `cmd/load treasury` fetches the year's daily par curve
 * from home.treasury.gov and appends it through the data plane like any other
 * load. The sleeve is SYNTHETIC — three bonds with round coupons, standing in
 * for positions this repo does not have — and is printed as such.
 *
 *   DATAPLANE_PG_URL=postgres://... node scripts/execute-live.mjs [year,...]
 *
 * With GATEWAY_URL set, a third step has a model write the answer through
 * services/gateway (SCRIBE_MODEL, default qwen2.5-1.5b, one of the local
 * open-weight models in canvas-router/scripts/live-fixtures.mjs, pinned at
 * seed 1), and the join reconciles every number it wrote against the cells
 * the pricer computed, handing mistakes back for at most two rewrites.
 *
 * With PLANNER_MODEL set too, the plan is not this script's: that model writes
 * it through the gateway (pinned), `readPlan` reads it, it is shown with its
 * approval reason and approved by the operator running the script, and
 * `bindPlan` matches each step to the agents here — the data plane read, the
 * curve repricer, the Scribe — refusing to run a plan with a step nothing
 * serves.
 *
 * Needs Go, network access to home.treasury.gov, `npm run build`, and the WASM
 * build (`cargo build --release --target wasm32-unknown-unknown` in
 * crates/pricing-core).
 */
import { execFileSync, spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const dist = (p) => import(join(ROOT, `packages/${p}/dist/index.js`));
const { AGENT_ROLES, approve, bindPlan, Blackboard, describeRoster, curveShockAgent, modelScribe, parInstruments, plan, readPlan, retrievalAgent, run, scope, STEP_KINDS, TASK_CLASSES, toPlanSteps } = await dist('canvas-agents');
const { RemotePointInTime, remoteSource } = await dist('canvas-data');
const { BondAnalytics, CurveEngine, instantiatePricing } = await dist('canvas-pricing');

const PG = process.env.DATAPLANE_PG_URL;
if (!PG) {
  console.error('DATAPLANE_PG_URL is required: the data plane serves the curve from Postgres');
  process.exit(1);
}
const YEARS = process.argv[2] ?? String(new Date().getUTCFullYear());
const PORT = Number(process.env.DP_PORT ?? 8744);
const BASE = `http://127.0.0.1:${PORT}`;

// The tenors the curve is built from; Treasury publishes more.
const POINTS = [['3M', 0.25], ['6M', 0.5], ['1Y', 1], ['2Y', 2], ['3Y', 3], ['5Y', 5], ['7Y', 7], ['10Y', 10], ['20Y', 20], ['30Y', 30]].map(([t, years]) => ({ key: `UST.par.${t}`, years }));
const bond = (id, years, coupon, face) => ({
  id,
  quantity: face / 100,
  flows: Array.from({ length: years * 2 }, (_, i) => [(i + 1) / 2, coupon / 2 + (i + 1 === years * 2 ? 100 : 0)]),
});
// SYNTHETIC positions: $10mm of a 2y 4%, $5mm of a 5y 4.25%, $5mm of a 10y 4.5%.
const SLEEVE = [bond('2y-4', 2, 4, 10_000_000), bond('5y-4.25', 5, 4.25, 5_000_000), bond('10y-4.5', 10, 4.5, 5_000_000)];

/** Ends the run early, having said why. */
class Stop extends Error {}
// A fact by what it is, whatever step the plan named: a model's plan picks its own ids.
const find = (board, suffix) => board.facts().find((f) => f.id.endsWith(`:${suffix}`));

const work = await mkdtemp(join(tmpdir(), 'execute-'));
const go = (pkg, out) => execFileSync('go', ['build', '-o', join(work, out), pkg], { cwd: join(ROOT, 'services/dataplane'), stdio: 'inherit' });
go('./cmd/dataplane', 'dataplane');
go('./cmd/load', 'load');
const schema = `execute_${Date.now().toString(36)}`;
const config = join(ROOT, 'services/dataplane/config');
const dataplane = spawn(join(work, 'dataplane'), ['-addr', `127.0.0.1:${PORT}`, '-dev-identity', '-users', `${config}/users.json`, '-symbology', `${config}/symbology.json`, '-pg', PG, '-schema', schema, '-audit-schema', `${schema}_audit`, '-migrate'], { stdio: ['ignore', 'ignore', 'inherit'] });

try {
  const deadline = Date.now() + 20_000;
  for (;;) {
    try {
      if ((await fetch(`${BASE}/healthz`)).ok) break;
    } catch {
      // not up yet
    }
    if (Date.now() > deadline) throw new Error('the data plane never came up');
    await new Promise((r) => setTimeout(r, 100));
  }
  execFileSync(join(work, 'load'), ['-to', BASE, '-as', 'loader', 'treasury', '-years', YEARS], { stdio: 'inherit' });

  const knowledgeTime = new Date().toISOString();
  const exportsReady = await instantiatePricing(readFileSync(join(ROOT, 'crates/pricing-core/target/wasm32-unknown-unknown/release/pricing_core.wasm')));
  const curves = new CurveEngine(exportsReady);
  const source = remoteSource(new RemotePointInTime({ baseUrl: BASE, user: 'pm', purpose: 'agents.execute' }), 'data plane (Postgres)');

  const GATEWAY = process.env.GATEWAY_URL;
  const cells = [];
  let scribe;
  if (GATEWAY) {
    const { GatewayClient } = await dist('canvas-router');
    const { ROUTES } = await import(join(ROOT, 'packages/canvas-router/scripts/live-fixtures.mjs'));
    const route = ROUTES[process.env.SCRIBE_MODEL ?? 'qwen2.5-1.5b'];
    if (!route) throw new Error(`no route for ${process.env.SCRIBE_MODEL}`);
    const client = new GatewayClient({ baseUrl: GATEWAY, user: 'pm' });
    // The sleeve is positions, so only a self-hosted model may read it; the gateway enforces that too.
    const complete = async (system, user) =>
      (await client.chat({ provider: route.provider, model: route.model, system, messages: [{ role: 'user', text: user }], maxTokens: 200, dataClass: 'positions', purpose: 'synthesis.final', pinned: { seed: 1 } })).text;
    scribe = modelScribe({ complete, factIds: process.env.PLANNER_MODEL ? 'from-dependencies' : ['sleeve:pnl', 'sleeve:shock', 'sleeve:base'], cells: () => cells });
  }

  const question = 'What does a 50bp rise in rates do to the bond sleeve?';
  const PLANNER = process.env.PLANNER_MODEL;
  let compiled;
  let agents;
  if (PLANNER) {
    if (!GATEWAY) throw new Error('PLANNER_MODEL needs GATEWAY_URL');
    const { GatewayClient } = await dist('canvas-router');
    const { ROUTES } = await import(join(ROOT, 'packages/canvas-router/scripts/live-fixtures.mjs'));
    const route = ROUTES[PLANNER];
    if (!route) throw new Error(`no route for ${PLANNER}`);
    const roster = [
      { name: 'the data plane read of the Treasury curve', kinds: ['retrieval'], agents: ['retriever'], provides: POINTS.map((p) => p.key), make: () => retrievalAgent({ source, knowledgeTime, keys: POINTS.map((p) => ({ key: p.key, unit: 'pct' })) }) },
      { name: 'the bond sleeve repriced under +50bp', kinds: ['compute'], agents: ['quant', 'simulator'], reads: POINTS.map((p) => p.key), provides: ['shock', 'base', 'shocked', 'pnl'], make: () => curveShockAgent({ curves, points: POINTS, book: SLEEVE, shock: { shape: 'parallel', bps: 50 }, cells }) },
      ...(scribe ? [{ name: 'the Scribe', kinds: ['reasoning'], agents: ['scribe'], taskClasses: ['synthesis.final'], reads: 'any', make: () => scribe.agent }] : []),
    ];
    // plan-live.mjs's instructions, with taskClass shown only where it belongs
    // (a template with it on every step had models fill it in with "none", null
    // or ""), and the agents this canvas can run, so the plan is asked for in
    // terms of them; PLAN_WITHOUT_ROSTER=1 leaves the agents out.
    const PLAN_SYSTEM = [
      'You plan research for a financial analyst. Break the question into steps and reply with JSON only:',
      '{"steps": [{"id": "...", "kind": "...", "agent": "...", "description": "...", "dependsOn": ["..."]}]}',
      `kind is one of: ${STEP_KINDS.join(', ')}.`,
      `agent is one of: ${AGENT_ROLES.join(', ')}.`,
      `A reasoning step also has "taskClass", one of: ${TASK_CLASSES.join(', ')}. Other steps have no taskClass key.`,
      'id is short, lower case. dependsOn lists the ids of earlier steps whose output this step needs.',
      ...(process.env.PLAN_WITHOUT_ROSTER ? [] : ['These are the only agents that can run a step; plan with them, each step matching one exactly:', describeRoster(roster)]),
    ].join('\n');
    const client = new GatewayClient({ baseUrl: GATEWAY, user: 'pm' });
    const reply = await client.chat({ provider: route.provider, model: route.model, system: PLAN_SYSTEM, messages: [{ role: 'user', text: question }], maxTokens: 900, dataClass: 'positions', purpose: 'plan.decompose', pinned: { seed: 1 } });
    const read = readPlan(reply.text, { estimate: () => ({ cents: 0, ms: 100 }) });
    console.log(`\nthe plan, by ${PLANNER} through the gateway (pinned):`);
    if (read.problems.length > 0) {
      console.log(`  not runnable: ${read.problems.join('; ')}\n  ${JSON.stringify(reply.text.slice(0, 300))}`);
      process.exitCode = 1;
      throw new Stop();
    }
    for (const st of read.steps) console.log(`  ${st.id} [${st.kind}/${st.agent}${st.taskClass ? `/${st.taskClass}` : ''}] <- ${st.dependsOn.join(',') || '-'}  ${st.description}`);
    // Bound before it is shown: a plan that cannot run is not put to the analyst to approve.
    const binding = bindPlan(read.steps, roster);
    for (const b of binding.bound) console.log(`  bound ${b.stepId} -> ${b.capability}`);
    for (const u of binding.unbound) console.log(`  UNBOUND ${u.stepId}: ${u.reason}`);
    if (binding.unbound.length > 0) {
      console.log('  the plan cannot run until each step has an agent and its inputs; it is not shown for approval');
      process.exitCode = 1;
      throw new Stop();
    }
    const shown = plan({ scope: scope({ question, resolve: () => [] }), author: { kind: 'model', model: PLANNER }, steps: read.steps });
    console.log(`  shown before it runs: ${shown.approvalReason}`);
    compiled = approve(shown, { user: 'pm (the operator running this script)', at: new Date().toISOString() });
    agents = binding.agents;
  } else {
    compiled = plan({
      scope: scope({ question, resolve: () => [] }),
      author: { kind: 'analyst', user: 'pm' },
      steps: [
        { id: 'rates', kind: 'retrieval', agent: 'retriever', description: 'read the Treasury par curve as of now', dependsOn: [], estimatedCents: 0, estimatedMs: 100 },
        { id: 'sleeve', kind: 'compute', agent: 'simulator', description: 'bootstrap the curve and reprice the sleeve under +50bp', dependsOn: ['rates'], estimatedCents: 0, estimatedMs: 100 },
        ...(scribe ? [{ id: 'answer', kind: 'reasoning', agent: 'scribe', taskClass: 'synthesis.final', description: 'write the answer', dependsOn: ['sleeve'], estimatedCents: 0, estimatedMs: 5_000 }] : []),
      ],
    });
    agents = {
      rates: retrievalAgent({ source, knowledgeTime, keys: POINTS.map((p) => ({ key: p.key, unit: 'pct' })) }),
      sleeve: curveShockAgent({ curves, points: POINTS, book: SLEEVE, shock: { shape: 'parallel', bps: 50 }, cells }),
      ...(scribe ? { answer: scribe.agent } : {}),
    };
  }
  const board = new Blackboard('execute-live', question, 10);
  board.setPlan(toPlanSteps(compiled));
  const started = performance.now();
  const result = await run({ board, agents, ...(scribe ? { join: scribe.join } : {}) });
  const ms = performance.now() - started;

  console.log(`\n${question}\nplan by ${compiled.author.kind === 'model' ? compiled.author.model : compiled.author.user}, ${compiled.steps.length} steps; ran in ${result.waves} waves, ${ms.toFixed(0)}ms`);
  for (const s of board.steps()) console.log(`  ${s.id.padEnd(7)} ${s.status.padEnd(7)} ${s.note ?? ''}`);
  if (result.failed.length > 0 || result.skipped.length > 0) process.exitCode = 1;
  if (scribe) {
    console.log(`\nthe answer, by ${process.env.SCRIBE_MODEL ?? 'qwen2.5-1.5b'} through the gateway (pinned):`);
    scribe.drafts.forEach((d, i) => console.log(`  draft ${i + 1}: ${d}`));
    for (const [i, round] of (result.join?.rounds ?? []).entries()) {
      console.log(`  join round ${i + 1}: ${round.length === 0 ? 'every number traces to its cell' : round.map((f) => `${f.kind}: ${f.message}`).join('; ')}`);
    }
    console.log(result.join?.attempts === 0 ? '  join not attempted: no answer was written (the plan had no Scribe step, or it failed)' : `  join ${result.join?.ok ? 'passed' : 'FAILED'} after ${result.join?.attempts ?? 0} attempt(s)`);
    if (result.join && !result.join.ok) process.exitCode = 1;
  }
  console.log('\nread from the data plane (real, US Treasury daily par yield curve):');
  for (const p of POINTS) {
    const f = find(board, p.key);
    if (f) console.log(`  ${p.key.padEnd(12)} ${f.value.number.toFixed(2)}%  for ${f.value.asof}`);
  }
  const usd = (n) => n.toLocaleString('en-US', { maximumFractionDigits: 0 });
  const base = find(board, 'base');
  const pnl = find(board, 'pnl');
  if (base && pnl) {
    console.log('\nthe SYNTHETIC sleeve: $10mm 2y 4%, $5mm 5y 4.25%, $5mm 10y 4.5%');
    console.log(`  on the curve     $${usd(base.value.number)}`);
    console.log(`  under +50bp      $${usd(find(board, 'shocked').value.number)}`);
    console.log(`  P&L              $${usd(pnl.value.number)}  (derived: ${pnl.derivation.operands.join(' - ')})`);
    const bonds = new BondAnalytics(exportsReady, curves);
    const curve = curves.bootstrap(parInstruments(POINTS.map((p) => ({ years: p.years, pct: find(board, p.key).value.number }))));
    const dv01 = SLEEVE.reduce((t, b) => {
      const price = b.flows.reduce((v, [time, cf]) => v + cf * curve.discount(time), 0);
      return t + b.quantity * bonds.yieldMetrics(b.flows, price).dv01;
    }, 0);
    console.log(`  against -DV01 x 50, from yield: ${(pnl.value.number / (-dv01 * 50)).toFixed(4)} of it`);
  }
} catch (e) {
  if (!(e instanceof Stop)) throw e;
} finally {
  dataplane.kill();
}
