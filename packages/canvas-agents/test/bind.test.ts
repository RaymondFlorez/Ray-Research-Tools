import { describe, expect, it } from 'vitest';
import { bindPlan, describeRoster, type Capability } from '../src/bind.js';
import { Blackboard } from '../src/blackboard.js';
import { run } from '../src/coordinator.js';
import { readPlan } from '../src/planReader.js';
import { approve, plan, scope, toPlanSteps } from '../src/query.js';
import { modelScribe } from '../src/scribe.js';

const estimate = () => ({ cents: 0, ms: 100 });

// Capabilities that record what they were asked to do, standing in for the
// real agents, which canvas-integration runs.
const made: string[] = [];
const fact = (name: string, value: number): Capability['make'] => (step) => ({ board }) => {
  made.push(`${name}:${step.id}`);
  board.assert({ id: `${step.id}:${name}`, claim: name, value: { number: value, unit: 'usd', asof: '2026-11-30' }, provenance: { kind: 'cell', nodeId: `${step.id}/n`, cacheKey: 'k', port: name }, confidence: 1, assertedBy: step.agent });
  return {};
};
const ROSTER: Capability[] = [
  { name: 'the data plane read', kinds: ['retrieval'], agents: ['retriever'], provides: ['curve'], make: fact('curve', 4.5) },
  { name: 'the sleeve repricer', kinds: ['compute'], agents: ['quant', 'simulator'], reads: ['curve'], provides: ['pnl'], make: fact('pnl', -396_655) },
  { name: 'the document reader', kinds: ['reasoning'], agents: ['extractor'], taskClasses: ['doc.extract', 'doc.deep_read'], provides: ['read'], make: fact('read', 261) },
];
const SCRIBE: Capability = { name: 'the Scribe', kinds: ['reasoning'], agents: ['scribe'], taskClasses: ['synthesis.final'], reads: 'any', make: fact('answer', 0) };

const modelPlan = (steps: unknown[]) => readPlan(JSON.stringify({ steps }), { estimate });

describe('binding a model\'s plan to the agents that run it', () => {
  it('gives each step the one capability that serves its kind, role and task class', () => {
    const read = modelPlan([
      { id: '1', kind: 'retrieval', agent: 'retriever', description: 'get the curve', dependsOn: [] },
      { id: '2', kind: 'compute', agent: 'simulator', description: 'shock the sleeve', dependsOn: ['1'] },
      { id: '3', kind: 'reasoning', agent: 'extractor', taskClass: 'doc.extract', description: 'read the release', dependsOn: [] },
    ]);
    const b = bindPlan(read.steps, ROSTER);
    expect(b.unbound).toEqual([]);
    expect(b.bound).toEqual([
      { stepId: '1', capability: 'the data plane read' },
      { stepId: '2', capability: 'the sleeve repricer' },
      { stepId: '3', capability: 'the document reader' },
    ]);
    expect(Object.keys(b.agents)).toEqual(['1', '2', '3']);
  });

  it('names a step nothing serves, and does not bend it to fit', () => {
    const read = modelPlan([
      // A retrieval the quant does is not the data plane read, however close.
      { id: 'fetch', kind: 'retrieval', agent: 'quant', description: 'pull the curve', dependsOn: [] },
      // The reader serves doc.extract; a summary is a different model call.
      { id: 'sum', kind: 'reasoning', agent: 'extractor', taskClass: 'summarize.bulk', description: 'summarize', dependsOn: [] },
    ]);
    const b = bindPlan(read.steps, ROSTER);
    expect(b.bound).toEqual([]);
    expect(b.unbound).toEqual([
      { stepId: 'fetch', reason: 'nothing here does retrieval by quant: "pull the curve"' },
      { stepId: 'sum', reason: 'nothing here does reasoning by extractor (summarize.bulk): "summarize"' },
    ]);
  });

  // Qwen2.5-7B's plan for the bond question, 5 December: one compute step. It
  // bound, was approved, and failed at once for want of the curve.
  it('refuses a step whose dependencies do not supply what its agent reads, before anyone approves it', () => {
    made.length = 0;
    const read = modelPlan([{ id: 'reprice_bond_sleeve', kind: 'compute', agent: 'quant', description: 'Reprice the bond sleeve under a 50bp rate increase.', dependsOn: [] }]);
    const b = bindPlan(read.steps, ROSTER);
    expect(b.bound).toEqual([]);
    expect(b.unbound).toEqual([{
      stepId: 'reprice_bond_sleeve',
      reason: 'the sleeve repricer reads curve from the steps it depends on, and it depends on no step (the data plane read would): "Reprice the bond sleeve under a 50bp rate increase."',
    }]);
    // Nothing was made for a step that cannot run.
    expect(Object.keys(b.agents)).toEqual([]);

    // Depending on a step that supplies something else is no better.
    const wrong = modelPlan([
      { id: 'doc', kind: 'reasoning', agent: 'extractor', taskClass: 'doc.extract', description: 'read the release', dependsOn: [] },
      { id: 'px', kind: 'compute', agent: 'quant', description: 'reprice', dependsOn: ['doc'] },
    ]);
    expect(bindPlan(wrong.steps, ROSTER).unbound).toEqual([
      { stepId: 'px', reason: 'the sleeve repricer reads curve from the steps it depends on, and doc does not provide it (the data plane read would): "reprice"' },
    ]);
  });

  it('refuses a Scribe whose dependencies put nothing on the board, and does not report a step twice', () => {
    const read = modelPlan([
      { id: 'write', kind: 'reasoning', agent: 'scribe', taskClass: 'synthesis.final', description: 'answer', dependsOn: [] },
      { id: 'fetch', kind: 'retrieval', agent: 'quant', description: 'pull the curve', dependsOn: [] },
      { id: 'px', kind: 'compute', agent: 'quant', description: 'reprice', dependsOn: ['fetch'] },
    ]);
    const b = bindPlan(read.steps, [...ROSTER, SCRIBE]);
    expect(b.unbound).toEqual([
      { stepId: 'write', reason: 'the Scribe answers from what the steps it depends on put on the board, and it depends on no step (the data plane read or the sleeve repricer or the document reader would): "answer"' },
      // fetch is named for what it is; px is not blamed for fetch.
      { stepId: 'fetch', reason: 'nothing here does retrieval by quant: "pull the curve"' },
    ]);
    expect(b.bound).toEqual([{ stepId: 'px', capability: 'the sleeve repricer' }]);
  });

  it('tells a planner which step each agent must depend on', () => {
    expect(describeRoster([...ROSTER, SCRIBE]).split('\n')).toEqual([
      '- the data plane read: kind retrieval, agent retriever, no taskClass key',
      '- the sleeve repricer: kind compute, agent quant or simulator, no taskClass key; it must depend on a step run by the data plane read',
      '- the document reader: kind reasoning, agent extractor, taskClass doc.extract or doc.deep_read',
      '- the Scribe: kind reasoning, agent scribe, taskClass synthesis.final; it must depend on a step run by the data plane read or the sleeve repricer or the document reader',
    ]);
  });

  it('refuses to choose between two capabilities that both serve a step', () => {
    const read = modelPlan([{ id: 'r', kind: 'retrieval', agent: 'retriever', description: 'get prices', dependsOn: [] }]);
    const twice = [...ROSTER, { name: 'the vendor feed', kinds: ['retrieval'], agents: ['retriever'], make: fact('x', 1) } satisfies Capability];
    expect(bindPlan(read.steps, twice).unbound).toEqual([
      { stepId: 'r', reason: 'retrieval by retriever could be the data plane read or the vendor feed; the analyst chooses' },
    ]);
  });

  it('runs once approved, and the Scribe answers from what its own dependencies asserted', async () => {
    made.length = 0;
    const read = modelPlan([
      { id: 'curve', kind: 'retrieval', agent: 'retriever', description: 'get the curve', dependsOn: [] },
      { id: 'shock', kind: 'compute', agent: 'quant', description: 'reprice under +50bp', dependsOn: ['curve'] },
      { id: 'write', kind: 'reasoning', agent: 'scribe', taskClass: 'synthesis.final', description: 'answer', dependsOn: ['shock'] },
    ]);
    const prompts: string[] = [];
    const scribe = modelScribe({
      complete: async (_s, user) => {
        prompts.push(user);
        return 'The sleeve moves -$396,655 [shock:pnl].';
      },
      factIds: 'from-dependencies',
      cells: () => [{ nodeId: 'shock/n', cacheKey: 'k', port: 'pnl', label: 'pnl', value: -396_655, unit: 'usd', asof: '2026-11-30' }],
    });
    const roster: Capability[] = [...ROSTER, { ...SCRIBE, make: () => scribe.agent }];
    const b = bindPlan(read.steps, roster);
    expect(b.unbound).toEqual([]);

    const shown = plan({ scope: scope({ question: 'What does +50bp do to the sleeve?', resolve: () => [] }), author: { kind: 'model', model: 'a model' }, steps: read.steps });
    const board = new Blackboard('t', shown.question, 10);
    board.setPlan(toPlanSteps(approve(shown, { user: 'pm', at: '2026-12-01T09:00:00Z' })));
    const result = await run({ board, agents: b.agents, join: scribe.join });
    expect(result.completed).toEqual(['curve', 'shock', 'write']);
    expect(made).toEqual(['curve:curve', 'pnl:shock']);
    // Only the dependency's fact reached the prompt; the curve is two steps back.
    expect(prompts[0]).toContain('[shock:pnl]');
    expect(prompts[0]).not.toContain('curve:curve');
    expect(result.join?.ok).toBe(true);
  });
});
