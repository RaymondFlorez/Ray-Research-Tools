/**
 * A model's plan, bound to the agents that will run it (PRD 5.7).
 *
 * A plan's steps say what kind of work they are, which role does it and, for a
 * model call, which task class — the vocabularies `readPlan` holds a plan to.
 * They do not say which keys to read, which book to price or which document to
 * open, and a model writing a plan cannot know those: they are the canvas's,
 * the things the analyst's question was scoped to. So the agents here are
 * *capabilities* the canvas has already configured — "read these keys from the
 * data plane", "reprice this sleeve", "read this release" — each declaring the
 * kinds, roles and task classes it serves, and binding is matching a step to
 * the one capability that serves it.
 *
 * Exactly one, or the step is not bound:
 *
 *   - no capability serves it: the step is named, with what it asked for, and
 *     the plan cannot run until the analyst edits the step or adds an agent;
 *   - more than one does: that is a choice between two different pieces of
 *     work, and making it silently is the guess the PRD refuses
 *     ("ambiguity produces a disambiguation chip, not a guess").
 *
 * Nothing about a step is rewritten to make it fit. A step that says
 * `retrieval` done by the `quant` is not the data plane read, however close.
 *
 * A step that fits is still not bound if the steps it depends on do not
 * supply what its agent reads. The agents find their inputs among what their
 * own dependencies asserted, so a repricer with no curve read before it binds,
 * is approved, and fails the moment it runs — Qwen2.5-7B's one-step plan did
 * exactly that. A capability that declares what it `reads` and what it
 * `provides` lets binding refuse that plan before anyone is asked to approve it.
 */

import type { AgentRole } from './blackboard.js';
import type { AgentFn } from './coordinator.js';
import type { PlannedStep, StepKind } from './query.js';
import type { TaskClass } from '@picasso/canvas-router';

export interface Capability {
  /** What it does, in the analyst's terms: shown when a step binds to it. */
  name: string;
  kinds: readonly StepKind[];
  agents: readonly AgentRole[];
  /** The task classes it serves. Omitted, it serves only steps that name none. */
  taskClasses?: readonly TaskClass[];
  /** The keys of the facts it asserts, which a step after it reads as `<this step's id>:<key>`. */
  provides?: readonly string[];
  /**
   * What it reads from the steps it depends on: keys that some direct
   * dependency must provide, or `'any'` for an agent that answers from whatever
   * they asserted (the Scribe). Omitted, it reads nothing of theirs.
   */
  reads?: readonly string[] | 'any';
  /** The agent for one step. Called once per step bound to it. */
  make: (step: PlannedStep) => AgentFn;
}

export interface Binding {
  /** One agent per bound step, keyed by step id, for `run`. */
  agents: Record<string, AgentFn>;
  /** Which capability each bound step got. */
  bound: Array<{ stepId: string; capability: string }>;
  /** Steps nothing serves, or more than one thing does, and why. */
  unbound: Array<{ stepId: string; reason: string }>;
}

const serves = (c: Capability, s: PlannedStep): boolean =>
  c.kinds.includes(s.kind) &&
  c.agents.includes(s.agent) &&
  (s.taskClass === undefined ? c.taskClasses === undefined || c.taskClasses.length === 0 : (c.taskClasses ?? []).includes(s.taskClass));

const asked = (s: PlannedStep): string => `${s.kind} by ${s.agent}${s.taskClass ? ` (${s.taskClass})` : ''}`;

const few = (keys: readonly string[]): string => (keys.length > 3 ? `${keys.slice(0, 3).join(', ')} and ${keys.length - 3} more` : keys.join(', '));

/**
 * Who could supply `keys`, by name: the capabilities that provide all of them
 * (any one will do), or failing that those that provide some (all are needed).
 */
function sources(roster: readonly Capability[], keys: readonly string[] | 'any'): string | undefined {
  const providing = roster.filter((c) => (c.provides ?? []).length > 0);
  if (keys === 'any') return providing.length > 0 ? providing.map((c) => c.name).join(' or ') : undefined;
  const all = providing.filter((c) => keys.every((k) => c.provides?.includes(k)));
  if (all.length > 0) return all.map((c) => c.name).join(' or ');
  const some = providing.filter((c) => keys.some((k) => c.provides?.includes(k)));
  return some.length > 0 ? some.map((c) => c.name).join(' and ') : undefined;
}

/** Why the steps `step` depends on do not supply what `capability` reads, or undefined if they do. */
function missingInputs(step: PlannedStep, capability: Capability, chosen: ReadonlyMap<string, Capability | undefined>, roster: readonly Capability[]): string | undefined {
  const reads = capability.reads;
  if (reads === undefined) return undefined;
  // A dependency nothing serves is reported on its own account; what it would
  // have supplied is unknowable, so it is not reported twice.
  if (step.dependsOn.some((d) => chosen.get(d) === undefined)) return undefined;
  const deps = step.dependsOn.map((d) => chosen.get(d) as Capability);
  const on = step.dependsOn.length === 0 ? 'it depends on no step' : `${step.dependsOn.join(', ')} ${step.dependsOn.length === 1 ? 'does' : 'do'} not`;
  const from = sources(roster, reads);
  const hint = from ? ` (${from} would)` : '';
  if (reads === 'any') {
    if (deps.some((d) => (d.provides ?? []).length > 0)) return undefined;
    return `${capability.name} answers from what the steps it depends on put on the board, and ${step.dependsOn.length === 0 ? 'it depends on no step' : `${on} put anything there`}${hint}: "${step.description}"`;
  }
  const missing = reads.filter((k) => !deps.some((d) => d.provides?.includes(k)));
  if (missing.length === 0) return undefined;
  return `${capability.name} reads ${few(missing)} from the steps it depends on, and ${step.dependsOn.length === 0 ? 'it depends on no step' : `${on} provide ${missing.length === 1 ? 'it' : 'them'}`}${hint}: "${step.description}"`;
}

export function bindPlan(steps: readonly PlannedStep[], roster: readonly Capability[]): Binding {
  const binding: Binding = { agents: {}, bound: [], unbound: [] };
  // First what each step is, then whether what it depends on supplies it.
  const chosen = new Map<string, Capability | undefined>();
  const refused = new Map<string, string>();
  for (const step of steps) {
    const fits = roster.filter((c) => serves(c, step));
    if (fits.length === 0) refused.set(step.id, `nothing here does ${asked(step)}: "${step.description}"`);
    else if (fits.length > 1) refused.set(step.id, `${asked(step)} could be ${fits.map((c) => c.name).join(' or ')}; the analyst chooses`);
    chosen.set(step.id, fits.length === 1 ? fits[0] : undefined);
  }
  for (const step of steps) {
    const capability = chosen.get(step.id);
    const reason = refused.get(step.id) ?? (capability ? missingInputs(step, capability, chosen, roster) : undefined);
    if (reason !== undefined || !capability) {
      binding.unbound.push({ stepId: step.id, reason: reason as string });
      continue;
    }
    binding.agents[step.id] = capability.make(step);
    binding.bound.push({ stepId: step.id, capability: capability.name });
  }
  return binding;
}

/**
 * The roster as a planner reads it: one line per capability, with the kind,
 * role and task class a step needs to be bound to it. A model asked to plan
 * against the whole vocabulary plans work nothing here can do — Phi-3-mini
 * gave a retrieval step a model task class and a compute step to the Scribe —
 * so the plan is asked for in terms of what the canvas can run. Binding is no
 * looser for it: a step still has to match exactly.
 */
export function describeRoster(roster: readonly Capability[]): string {
  const needs = (c: Capability): string => {
    if (c.reads === undefined) return '';
    const from = sources(roster, c.reads);
    return from ? `; it must depend on a step run by ${from}` : '';
  };
  return roster
    .map((c) => `- ${c.name}: kind ${c.kinds.join(' or ')}, agent ${c.agents.join(' or ')}, ${c.taskClasses && c.taskClasses.length > 0 ? `taskClass ${c.taskClasses.join(' or ')}` : 'no taskClass key'}${needs(c)}`)
    .join('\n');
}
