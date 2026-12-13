/**
 * The latency budgets (PRD 7.1), as data.
 *
 * > These are contractual, monitored per-interaction, and alerted on.
 *
 * A contractual table that exists only in a document is monitored by whoever
 * remembers it. This file is the table, the evidence behind each row, and the
 * function that says whether an observed distribution meets it — so "is Picasso
 * inside its latency budget" has an answer that can be computed rather than
 * argued.
 *
 * The evidence field is the part worth arguing about, and it is deliberately
 * unflattering. Seven of the fourteen rows have nothing behind them in this
 * repo, for reasons that are structural rather than lazy: there is no
 * ClickHouse here, no DuckDB, no market data feed and no models at all.
 * Recording that as `unmeasured` with the reason, rather than leaving the row
 * silent, is the difference between a checklist that reports 7/14 and one that
 * reports nothing and implies 14/14.
 *
 * Three rows are measured and **missed**, and they stay recorded as missed. A
 * table where every row passes is a table whose thresholds were chosen after
 * the measurements. Two of the three miss on a software rasterizer or a single
 * core against a budget the PRD writes for a GPU or a cluster, and the third
 * on its median alone, which the caveats say — and which is a reason to keep reading, not a reason to round
 * the row up to a pass.
 */

/** One row of PRD 7.1. */
export interface LatencyBudget {
  /** The interaction, in the PRD's own words. */
  interaction: string;
  p50Ms: number;
  p95Ms: number;
  /** The hard ceiling. Absent where the PRD gives a behaviour instead. */
  ceilingMs?: number;
  /** What the PRD says happens at the ceiling, when it is not a number. */
  ceilingNote?: string;
}

export type Evidence =
  | {
      kind: 'measured';
      p50Ms?: number;
      p95Ms?: number;
      /** The harness that produced it. */
      where: string;
      /** What the number does not cover. Required, because every one has one. */
      caveat: string;
    }
  | {
      kind: 'unmeasured';
      /** Why not. "Not yet" is not a reason; naming what is missing is. */
      because: string;
    };

export interface BudgetedInteraction extends LatencyBudget {
  evidence: Evidence;
}

/**
 * PRD 7.1, verbatim, in order.
 *
 * Milliseconds throughout, including where the PRD writes seconds, so the rows
 * are comparable and nothing has to remember a unit.
 */
export const LATENCY_BUDGETS: readonly BudgetedInteraction[] = [
  {
    interaction: 'Pan / zoom frame',
    p50Ms: 8,
    p95Ms: 16,
    ceilingMs: 33,
    ceilingNote: 'drop to LOD0 rather than exceed',
    evidence: {
      kind: 'measured',
      p50Ms: 7.1,
      p95Ms: 18.8,
      where: 'canvas-gl, apps/canvas-demo/scripts/gl-shots.mjs, 5,000 nodes on screen',
      caveat:
        'headless Chromium on SwiftShader, a CPU rasterizer. The p50 is inside the budget and the p95 is not; on a real GPU the fill-rate half should improve by a wide margin, but that is an inference and this row is recorded as missed until somebody measures it on hardware.',
    },
  },
  {
    interaction: 'Node drag with 20 downstream nodes',
    p50Ms: 16,
    p95Ms: 40,
    ceilingNote: 'recompute deferred to drag-end',
    evidence: {
      kind: 'measured',
      p50Ms: 0.104,
      p95Ms: 0.306,
      where: 'canvas-integration, test/drag.test.ts, 400 frames dragging a node with 20 downstream',
      caveat:
        'the CPU path this code owns — spatial index update, invalidation, scheduling and scene assembly — under Node, not painting, which the browser does. A floor on the real number. The ceiling column of this row is a behaviour rather than a time, and it is the measurement that matters: the same twenty downstream nodes evaluated for real cost 6.55ms each, so 131ms a frame against a 40ms p95, which is why the PRD defers them rather than optimising them.',
    },
  },
  {
    interaction: 'Live tick to tile repaint',
    p50Ms: 90,
    p95Ms: 220,
    ceilingMs: 500,
    evidence: {
      kind: 'unmeasured',
      because: 'no market data feed and no tile service in this repo; there is no tick to time from.',
    },
  },
  {
    interaction: 'Chart interaction (crosshair, range select)',
    p50Ms: 12,
    p95Ms: 30,
    ceilingMs: 60,
    evidence: {
      kind: 'measured',
      p50Ms: 0.0042,
      p95Ms: 0.0288,
      where: 'canvas-render, test/chart.test.ts, 2,000 pointer moves over a 5,000,000-point series',
      caveat:
        'the resolution, not the painting: binary search to the bracketing points, one readout per series, screen coordinates for the marker. Sized at five million points because that is what the PRD sizes a local query at. The figure is flat across the series — 0.00121ms with the pointer at the left edge against 0.00122ms at the right — which is the property the budget rests on and the one a linear scan would not have. Decimating the same series to the pixel width costs 23.3ms, inside the 60ms ceiling; it runs when the window changes rather than on every pointer move.',
    },
  },
  {
    interaction: 'Local DuckDB query, 5M rows',
    p50Ms: 60,
    p95Ms: 180,
    ceilingMs: 1_000,
    evidence: {
      kind: 'unmeasured',
      because: 'DuckDB-WASM is not wired up; canvas-data holds the bitemporal semantics, not the engine.',
    },
  },
  {
    interaction: 'Server table query, ClickHouse',
    p50Ms: 120,
    p95Ms: 400,
    ceilingMs: 2_000,
    evidence: {
      kind: 'unmeasured',
      because:
        'there is no ClickHouse and no server; canvas-data models point-in-time reads and entitlements, not the store underneath them.',
    },
  },
  {
    interaction: 'Options book reprice, 40 legs x 375 grid cells',
    p50Ms: 40,
    p95Ms: 90,
    ceilingMs: 300,
    evidence: {
      kind: 'measured',
      p50Ms: 54.3,
      p95Ms: 58.0,
      where: 'scripts/bench-grid-wasm.mjs: 40 American legs across a 25x15 grid at `standard` in headless Chromium, 41 runs',
      caveat:
        'the hardest book there is, every leg American, at the quality the canvas settles at: inside the 90ms p95 and the 300ms ceiling, outside the 40ms p50. The figure recorded is the one that misses. At `draft` the same book reprices in 22.6ms p50; the demo\'s mixed-exercise book (half its legs American) reprices at `standard` in 27.3 to 28.0ms p50 across runs (apps/canvas-demo/scripts/payoff-shots.mjs), inside both. A spot tick, where only the underlier moved and the module keeps every boundary from the last reprice, takes the all-American book to 9.2 to 9.7ms p50 — inside the target, and not the figure recorded, because it is not a full reprice. 40 European legs reprice in 2.3ms. On a second machine, whose CPU ran the native benchmark 1.36 times faster (22.2ms against 30.2ms p50), the same book reprices in Chromium at 37.5ms p50 and 37.9ms p95, inside the target: whether it is met depends on the CPU, and the slower machine\'s figure is the one recorded.',
    },
  },
  {
    interaction: 'Ink stroke to screen',
    p50Ms: 6,
    p95Ms: 12,
    ceilingMs: 20,
    ceilingNote: 'this is the one users feel most',
    evidence: {
      kind: 'measured',
      p50Ms: 0.1,
      p95Ms: 0.2,
      where: 'canvas-ink + canvas-gl, apps/canvas-demo/scripts/inkgl-shots.mjs, 600 pointer events',
      caveat:
        'covers tessellation, upload, the draw call and gl.finish(); does not cover the browser delivering the pointer event or the compositor presenting the frame, neither of which is reachable from script. A floor on ink-to-screen and a ceiling on the part this code wrote. SwiftShader again, which makes the rasterization half pessimistic.',
    },
  },
  {
    interaction: 'Ink recognition (shape)',
    p50Ms: 40,
    p95Ms: 90,
    ceilingMs: 200,
    evidence: {
      kind: 'measured',
      p95Ms: 1,
      where: 'canvas-ink, the recognizer over the synthetic stroke set',
      caveat:
        'well under 1ms per stroke, measured under Node rather than in a browser. The budget exists for a model-based recognizer; this one is geometric and offline by design (Appendix C.1), which is why it is two orders of magnitude inside it.',
    },
  },
  {
    interaction: 'Local model intent classify',
    p50Ms: 45,
    p95Ms: 120,
    ceilingMs: 300,
    evidence: {
      kind: 'unmeasured',
      because:
        'no on-device model. The intent classifier is the one place the PRD puts a model on the critical path of a keystroke, and every agent in this repo is a supplied function.',
    },
  },
  {
    interaction: 'Open-weight 32B completion',
    p50Ms: 700,
    p95Ms: 2_400,
    ceilingMs: 8_000,
    evidence: {
      kind: 'unmeasured',
      because:
        'no weights and no inference server. canvas-router chooses a model and enforces the budget it was given; nothing in this repo runs one, so there is no completion to time.',
    },
  },
  {
    interaction: 'Frontier deep read',
    p50Ms: 8_000,
    p95Ms: 25_000,
    ceilingMs: 60_000,
    ceilingNote: 'stream partial',
    evidence: {
      kind: 'unmeasured',
      because:
        'no vendor endpoint is called from here, and the streaming behaviour the ceiling refers to is a transport concern that does not exist yet.',
    },
  },
  {
    interaction: 'Monte Carlo 100k x 252 x 40',
    p50Ms: 4_500,
    p95Ms: 9_000,
    ceilingMs: 30_000,
    evidence: {
      kind: 'measured',
      p95Ms: 30_000,
      where: 'pricing-core, `cargo run --release --example portfolio_bench`, native, one core',
      caveat:
        'single-threaded, against a budget the PRD explicitly puts on a cluster ("runs on Ray across the cluster"). 30.00s is 3.3x the 9s p95 and lands exactly on the 30s hard ceiling, which is the useful reading of it: the budget assumes roughly four cores for this shape. Throughput is flat at 3.3e7 asset-steps per second from 10k paths to 100k, so the figure scales linearly and the estimate does not rest on extrapolating a curve.',
    },
  },
  {
    interaction: 'Full Deep Inquiry, high rigor',
    p50Ms: 35_000,
    p95Ms: 70_000,
    ceilingMs: 180_000,
    evidence: {
      kind: 'unmeasured',
      because:
        'the plan is assembled, routed and executed end to end in canvas-integration, but every step is a supplied function returning instantly, so the elapsed time measures the plumbing rather than the inquiry.',
    },
  },
];

export type BudgetStatus = 'met' | 'missed' | 'unmeasured';

export interface BudgetRow {
  interaction: string;
  p50Ms: number;
  p95Ms: number;
  ceilingMs?: number;
  status: BudgetStatus;
  observedP50Ms?: number;
  observedP95Ms?: number;
  /** The harness, or the reason there is none. */
  note: string;
}

export interface LatencyReport {
  rows: BudgetRow[];
  budgets: number;
  measured: number;
  met: number;
  missed: number;
  unmeasured: number;
}

/**
 * The table with its status resolved.
 *
 * A row is `met` only when it was measured *and* both its targets hold: the p95
 * inside the budget, and the p50 inside its own target where a p50 was
 * recorded. `checkLatency` breaches on either, so a table that passed a row on
 * its p95 alone would call met what the monitor alerts on. An unmeasured row is
 * never `met`: the whole reason for the third state is
 * that a missing measurement and a passing one are different, and collapsing
 * them is how a coverage number becomes a ceiling on what anyone will look at.
 */
export function latencyReport(
  budgets: readonly BudgetedInteraction[] = LATENCY_BUDGETS,
): LatencyReport {
  const rows = budgets.map((budget): BudgetRow => {
    if (budget.evidence.kind === 'unmeasured') {
      return {
        interaction: budget.interaction,
        p50Ms: budget.p50Ms,
        p95Ms: budget.p95Ms,
        ...(budget.ceilingMs !== undefined ? { ceilingMs: budget.ceilingMs } : {}),
        status: 'unmeasured',
        note: budget.evidence.because,
      };
    }
    const observed = budget.evidence.p95Ms;
    const median = budget.evidence.p50Ms;
    const status: BudgetStatus =
      (observed === undefined || observed <= budget.p95Ms) && (median === undefined || median <= budget.p50Ms) ? 'met' : 'missed';
    return {
      interaction: budget.interaction,
      p50Ms: budget.p50Ms,
      p95Ms: budget.p95Ms,
      ...(budget.ceilingMs !== undefined ? { ceilingMs: budget.ceilingMs } : {}),
      status,
      ...(budget.evidence.p50Ms !== undefined ? { observedP50Ms: budget.evidence.p50Ms } : {}),
      ...(observed !== undefined ? { observedP95Ms: observed } : {}),
      note: budget.evidence.where,
    };
  });

  return {
    rows,
    budgets: rows.length,
    measured: rows.filter((r) => r.status !== 'unmeasured').length,
    met: rows.filter((r) => r.status === 'met').length,
    missed: rows.filter((r) => r.status === 'missed').length,
    unmeasured: rows.filter((r) => r.status === 'unmeasured').length,
  };
}

export interface ObservedLatency {
  p50Ms: number;
  p95Ms: number;
  /** The single worst sample, when the caller has it. */
  maxMs?: number;
}

export interface BudgetVerdict {
  interaction: string;
  p50: 'met' | 'missed';
  p95: 'met' | 'missed';
  /** Absent when the row has no numeric ceiling, or the caller reported no maximum. */
  ceiling?: 'met' | 'exceeded';
  /** True when anything is outside budget. */
  breached: boolean;
}

export class UnknownInteraction extends Error {
  constructor(interaction: string) {
    super(`${interaction} is not a row in PRD 7.1`);
    this.name = 'UnknownInteraction';
  }
}

/**
 * Check an observed distribution against its row.
 *
 * Throws on an interaction that is not in the table rather than passing it.
 * A monitor that silently accepts an interaction name nobody budgeted reports
 * green for something that was never checked, which is worse than reporting
 * nothing — and a typo in a metric name is how that happens in practice.
 */
export function checkLatency(
  interaction: string,
  observed: ObservedLatency,
  budgets: readonly LatencyBudget[] = LATENCY_BUDGETS,
): BudgetVerdict {
  const budget = budgets.find((b) => b.interaction === interaction);
  if (!budget) throw new UnknownInteraction(interaction);

  const p50 = observed.p50Ms <= budget.p50Ms ? 'met' : 'missed';
  const p95 = observed.p95Ms <= budget.p95Ms ? 'met' : 'missed';
  const ceiling =
    budget.ceilingMs === undefined || observed.maxMs === undefined
      ? undefined
      : observed.maxMs <= budget.ceilingMs
        ? 'met'
        : 'exceeded';

  return {
    interaction,
    p50,
    p95,
    ...(ceiling ? { ceiling } : {}),
    breached: p50 === 'missed' || p95 === 'missed' || ceiling === 'exceeded',
  };
}
