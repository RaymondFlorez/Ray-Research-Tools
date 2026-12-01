import { describe, expect, it } from 'vitest';
import {
  DEFAULT_POLICY,
  DuplicateTask,
  InferenceQueue,
  NoEligibleModel,
  Preempted,
  GatewayClient,
  type Model,
  type RoutingFeatures,
  type RoutingPolicy,
  type TaskClass,
} from '../src/index.js';

function fleetWithout(...placements: Array<Model['placement']>): RoutingPolicy {
  return { ...DEFAULT_POLICY, models: DEFAULT_POLICY.models.filter((m) => !placements.includes(m.placement)) };
}

function features(taskClass: TaskClass, over: Partial<RoutingFeatures> = {}): RoutingFeatures {
  return {
    taskClass,
    inputTokens: 3_000,
    expectedOutputTokens: 600,
    modalities: ['text'],
    toolsRequired: [],
    rigorFlag: false,
    dataSensitivity: 'public',
    costCeilingCents: 100,
    latencyBudgetMs: 60_000,
    determinismRequired: false,
    priorFailures: [],
    ...over,
  };
}

// Rung 2: only the on-device model is reachable.
const saturated = fleetWithout('vendor', 'self_hosted');
const selfHostedBack = fleetWithout('vendor');

describe('InferenceQueue (PRD 7.4 rung 2, 7.3)', () => {
  it('routes what the degraded fleet can still serve, without queueing it', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    const admission = queue.submit({ id: 'c1', features: features('intent.classify'), priority: 'interactive' }, saturated);
    expect(admission.kind).toBe('routed');
    expect(admission.kind === 'routed' && admission.decision.model.id).toBe('local-3b');
    expect(queue.length).toBe(0);
  });

  it('queues heavy work with a position instead of refusing it', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    const admission = queue.submit({ id: 'g1', features: features('quant.codegen'), priority: 'interactive' }, saturated);
    expect(admission).toMatchObject({ kind: 'queued', position: 1 });
    expect(admission.kind === 'queued' && admission.reason).toMatch(/no model can serve quant.codegen/);
  });

  it('puts interactive work ahead of batch, and a waiting batch task\'s position moves back', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    queue.submit({ id: 'refresh', features: features('quant.codegen'), priority: 'batch' }, saturated);
    queue.submit({ id: 'embed', features: features('quant.codegen'), priority: 'batch' }, saturated);
    expect(queue.position('refresh')).toBe(1);
    const late = queue.submit({ id: 'ask', features: features('quant.codegen'), priority: 'interactive' }, saturated);
    expect(late).toMatchObject({ kind: 'queued', position: 1 });
    expect(queue.positions()).toEqual([
      { id: 'ask', priority: 'interactive', position: 1 },
      { id: 'refresh', priority: 'batch', position: 2 },
      { id: 'embed', priority: 'batch', position: 3 },
    ]);
  });

  it('drains in queue order once the fleet recovers, and only what it can now serve', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    queue.submit({ id: 'batch-code', features: features('quant.codegen'), priority: 'batch' }, saturated);
    queue.submit({ id: 'ask-code', features: features('quant.codegen'), priority: 'interactive' }, saturated);
    // Released as one batch, interactive first.
    const released = queue.drain(selfHostedBack);
    expect(released.map((r) => r.id)).toEqual(['ask-code', 'batch-code']);
    expect(released.every((r) => r.decision.model.placement !== 'vendor')).toBe(true);
    expect(queue.length).toBe(0);
  });

  it('refuses at once what no recovery could admit, rather than queueing it forever', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    // A request no model in the healthy fleet can take: codegen from audio,
    // a modality no codegen model accepts.
    const impossible = features('quant.codegen', { modalities: ['audio'] });
    let thrown: unknown;
    try {
      queue.submit({ id: 'x', features: impossible, priority: 'interactive' }, saturated);
    } catch (error) {
      thrown = error;
    }
    expect(thrown).toBeInstanceOf(NoEligibleModel);
    // The healthy fleet's refusal — including the self-hosted and vendor
    // models the degraded fleet never saw — so the reason is the permanent one.
    expect((thrown as Error).message).toMatch(/qwen-coder-32b/);
    expect(queue.length).toBe(0);
  });

  it('cancels, and refuses a duplicate id', () => {
    const queue = new InferenceQueue(DEFAULT_POLICY);
    queue.submit({ id: 'g', features: features('quant.codegen'), priority: 'batch' }, saturated);
    expect(() => queue.submit({ id: 'g', features: features('quant.codegen'), priority: 'batch' }, saturated)).toThrow(DuplicateTask);
    expect(queue.cancel('g')).toBe(true);
    expect(queue.position('g')).toBeUndefined();
    expect(queue.cancel('g')).toBe(false);
  });

  // PRD 7.3: "batch work ... is preempted". The queue cannot see running work
  // unless it is told; once it is, an interactive task that has to wait stops
  // the batch task started last, and that task waits where it first stood.
  describe('preempting running batch work', () => {
    const task = (id: string, priority: 'interactive' | 'batch') => ({ id, features: features('quant.codegen'), priority });

    it('aborts the batch task started last when interactive work has to wait, and requeues it in its first place', () => {
      const queue = new InferenceQueue(DEFAULT_POLICY);
      // Three batch tasks: two waited in line, then started; one arrived later and waits.
      queue.submit(task('refresh-1', 'batch'), saturated);
      queue.submit(task('refresh-2', 'batch'), saturated);
      queue.submit(task('embed', 'batch'), saturated);
      const first = new AbortController();
      const second = new AbortController();
      queue.started(task('refresh-1', 'batch'), first);
      queue.started(task('refresh-2', 'batch'), second);
      expect(queue.positions().map((p) => p.id)).toEqual(['embed']);

      const ask = queue.submit(task('ask', 'interactive'), saturated);
      expect(ask).toMatchObject({ kind: 'queued', position: 1, preempted: ['refresh-2'] });
      expect(second.signal.aborted).toBe(true);
      expect(second.signal.reason).toBeInstanceOf(Preempted);
      expect((second.signal.reason as Preempted).by).toBe('ask');
      expect(first.signal.aborted).toBe(false);
      // refresh-2 was in line before embed arrived, and is again.
      expect(queue.positions().map((p) => p.id)).toEqual(['ask', 'refresh-2', 'embed']);
      expect(queue.running()).toEqual([{ id: 'refresh-1', priority: 'batch' }]);
    });

    it('stops nothing for batch work, for interactive work that routes, or when no batch work runs', () => {
      const queue = new InferenceQueue(DEFAULT_POLICY);
      const running = new AbortController();
      queue.started(task('nightly', 'batch'), running);
      expect(queue.submit(task('more-batch', 'batch'), saturated)).toMatchObject({ preempted: [] });
      expect(queue.submit({ id: 'quick', features: features('intent.classify'), priority: 'interactive' }, saturated).kind).toBe('routed');
      expect(running.signal.aborted).toBe(false);

      const idle = new InferenceQueue(DEFAULT_POLICY);
      idle.started(task('other-ask', 'interactive'), new AbortController());
      expect(idle.submit(task('ask', 'interactive'), saturated)).toMatchObject({ preempted: [] });
    });

    it('forgets finished work, and refuses a task that is already running', () => {
      const queue = new InferenceQueue(DEFAULT_POLICY);
      const done = new AbortController();
      queue.started(task('nightly', 'batch'), done);
      expect(() => queue.submit(task('nightly', 'batch'), saturated)).toThrow(DuplicateTask);
      expect(queue.finished('nightly')).toBe(true);
      expect(queue.submit(task('ask', 'interactive'), saturated)).toMatchObject({ preempted: [] });
      expect(done.signal.aborted).toBe(false);
    });

    // The abort has to reach the model call, or preemption only stops the bookkeeping.
    it('stops the gateway call the batch work is waiting on', async () => {
      const queue = new InferenceQueue(DEFAULT_POLICY);
      const controller = new AbortController();
      let seen: AbortSignal | undefined;
      const client = new GatewayClient({
        baseUrl: 'http://gateway.invalid',
        user: 'pm',
        fetch: (async (_url: string, init: RequestInit) => {
          seen = init.signal ?? undefined;
          return new Promise<Response>((_resolve, reject) => init.signal?.addEventListener('abort', () => reject(init.signal?.reason)));
        }) as unknown as typeof fetch,
      });
      queue.started(task('nightly', 'batch'), controller);
      const call = client.chat({ provider: 'p', model: 'm', messages: [{ role: 'user', text: 'x' }], maxTokens: 1, dataClass: 'public', purpose: 'batch.refresh' }, { signal: controller.signal });
      queue.submit(task('ask', 'interactive'), saturated);
      await expect(call).rejects.toBeInstanceOf(Preempted);
      expect(seen?.aborted).toBe(true);
    });
  });
});

