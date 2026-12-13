/**
 * A scenario written as moves, read without a model (PRD 3.7).
 *
 * "rates +50bp, oil -10%" is a scenario, and every model the semantic pass was
 * measured on read it as a note: Phi-3-mini four of six such sketches,
 * Qwen2.5-1.5B and -7B all six, and a prompt that defined a scenario changed
 * nothing (canvas-ink's README). The syntax is regular enough not to need a
 * model, the way a shape is recognized without one: a list of moves, each a
 * factor, an optional direction word, and a magnitude with its unit.
 *
 * `readMoves` is strict on purpose. It reads a sketch only if the whole of it
 * is moves, and returns nothing otherwise, so the caller asks the model as
 * before. A move needs a unit (%, bp, pts), and a sign — written, or given by
 * a direction word ("widen 100bp"); a bare "8 quarters" or "10Y" is not a move.
 * Anything with "=" is a formula's, and a factor may not contain a question or
 * instruction word ("check if rates rise 50bp" is a note about a scenario, not
 * one). What it reads is still a proposal: `propose` and `accept` apply as to
 * any model's reading.
 */

import type { ScenarioReading } from './semantic.js';

const UNIT = '(?:%|bps?|pts?|ppts?|pp)';
const MAGNITUDE = `[+\\-\\u2212]?\\d+(?:\\.\\d+)?\\s?${UNIT}`;
const VERBS = [
  'up', 'down', 'rise', 'rises', 'fall', 'falls', 'drop', 'drops', 'widen', 'widens', 'tighten', 'tightens',
  'cut', 'cuts', 'hike', 'hikes', 'gain', 'gains', 'lose', 'loses', 'jump', 'jumps', 'rally', 'rallies',
  'climb', 'climbs', 'slide', 'slides',
];
const TOKEN = "[A-Za-z0-9][\\w&/.'-]*";
// After the magnitude: what it is measured against, or how often it happens.
const TAIL = '(?:(?:vs\\.?|versus|against)\\s+[A-Za-z][\\w.]*|twice|thrice)';
const MOVE = new RegExp(
  `^(?<factor>${TOKEN}(?:\\s+${TOKEN}){0,3}?)\\s+(?:(?<verb>${VERBS.join('|')})\\s+)?(?:by\\s+)?(?<magnitude>${MAGNITUDE})(?:\\s+(?<tail>${TAIL}))?$`,
  'i',
);
// Words that make a line a question or an instruction about a move, not a move.
const NOT_A_FACTOR = new Set([
  'what', 'why', 'how', 'if', 'whether', 'when', 'ask', 'check', 'see', 'did', 'does', 'do', 'should', 'could',
  'would', 'will', 'can', 'is', 'are', 'was', 'were', 'not',
]);
// An order opens with one of these ("buy 5%", "stop -2%"), and a level with a
// preposition before its number ("stop at -2%", "trim to +3%"): neither is a move.
const ORDERS = new Set(['buy', 'sell', 'stop', 'trim', 'add', 'set', 'target', 'hedge', 'short', 'cover']);
const BEFORE_A_LEVEL = new Set(['at', 'to', 'below', 'above', 'from', 'of', 'near', 'under', 'over', 'for', 'in', 'on']);
const LABEL = /^(?<name>[A-Za-z][A-Za-z '&-]{0,40}):\s*(?<rest>\S.*)$/;

/** The scenario `text` writes as moves, or undefined if any of it is not a move. */
export function readMoves(text: string): ScenarioReading | undefined {
  const trimmed = text.trim();
  if (trimmed === '' || trimmed.includes('=')) return undefined;
  const labelled = LABEL.exec(trimmed);
  const name = (labelled?.groups?.name ?? trimmed).trim();
  const body = labelled?.groups?.rest ?? trimmed;
  const shocks: ScenarioReading['shocks'] = [];
  for (const part of body.split(/\s*(?:,|;|\band\b)\s*/i)) {
    if (part === '') return undefined;
    const m = MOVE.exec(part);
    if (!m?.groups) return undefined;
    const { factor, verb, magnitude } = m.groups as { factor: string; verb?: string; magnitude: string };
    if (!/[A-Za-z]/.test(factor)) return undefined;
    const words = factor.toLowerCase().split(/\s+/);
    if (words.some((w) => NOT_A_FACTOR.has(w))) return undefined;
    if (ORDERS.has(words[0] as string) || BEFORE_A_LEVEL.has(words.at(-1) as string)) return undefined;
    // A move has a direction: a sign written, or a word that gives one.
    if (!/^[+\-−]/.test(magnitude) && verb === undefined) return undefined;
    shocks.push({ factor, magnitude: part.slice(factor.length).trim() });
  }
  return shocks.length > 0 ? { kind: 'scenario', name, shocks } : undefined;
}
