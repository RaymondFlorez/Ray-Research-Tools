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

export function bindPlan(steps: readonly PlannedStep[], roster: readonly Capability[]): Binding {
  const binding: Binding = { agents: {}, bound: [], unbound: [] };
  for (const step of steps) {
    const fits = roster.filter((c) => serves(c, step));
    if (fits.length === 0) {
      binding.unbound.push({ stepId: step.id, reason: `nothing here does ${asked(step)}: "${step.description}"` });
      continue;
    }
    if (fits.length > 1) {
      binding.unbound.push({ stepId: step.id, reason: `${asked(step)} could be ${fits.map((c) => c.name).join(' or ')}; the analyst chooses` });
      continue;
    }
    const capability = fits[0] as Capability;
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
  return roster
    .map((c) => `- ${c.name}: kind ${c.kinds.join(' or ')}, agent ${c.agents.join(' or ')}, ${c.taskClasses && c.taskClasses.length > 0 ? `taskClass ${c.taskClasses.join(' or ')}` : 'no taskClass key'}`)
    .join('\n');
}
