/**
 * A Scribe that is a model (PRD 4.5's join, with a real writer behind it).
 *
 * The join's contract is that every numeral in the narrative lies inside a
 * handle naming the fact it renders (`reconciler.ts`). A model cannot emit
 * character offsets, so the Scribe asks for the next best thing: each number
 * written out, followed at once by the fact it comes from in square brackets —
 * `a loss of $396,629 [sleeve:pnl]`. `readCitations` turns each marker into a
 * handle over the numeral just before it and takes the marker out.
 *
 * The model writes the digits itself. That is the point: rendering the facts
 * into placeholders would make every number right by construction and the
 * reconciler would be checking the template, not the writer. Here a digit the
 * model mistyped is a `transcription` finding with a correction, a number it
 * wrote with no citation is `unsourced`, and a citation of a fact that is not on
 * the board is `dangling` — the PRD's walkthrough failure, caught the way the
 * PRD says it is caught, on a real model's prose.
 *
 * A rerun hands the corrections back to the model, which rewrites; the join
 * bounds the rounds and keeps every round's findings.
 */

import type { Blackboard, Fact, PlanStep } from './blackboard.js';
import type { AgentFn, JoinSpec } from './coordinator.js';
import { agrees, findNumerals } from './numeric.js';
import type { CellReading, Correction, Finding, Handle, Narrative } from './reconciler.js';

/** One model call: a system prompt and a user message in, text out. */
export type Complete = (system: string, user: string) => Promise<string>;

const MARKER = /\s?\[([^\][\s]{1,80})\]/g;

/**
 * A draft with `[fact-id]` markers, as text and handles.
 *
 * Each marker becomes a handle over the last numeral between it and the
 * previous marker; a marker with no numeral before it becomes a handle that
 * covers nothing, which the reconciler reports rather than this dropping it.
 */
export function readCitations(draft: string): Narrative {
  let text = '';
  const handles: Handle[] = [];
  let from = 0;
  let segmentStart = 0;
  MARKER.lastIndex = 0;
  for (let m = MARKER.exec(draft); m !== null; m = MARKER.exec(draft)) {
    text += draft.slice(from, m.index);
    from = m.index + m[0].length;
    const segment = text.slice(segmentStart);
    const last = findNumerals(segment).at(-1);
    const factId = m[1] as string;
    if (last) handles.push({ factId, start: segmentStart + last.start, end: segmentStart + last.end });
    else handles.push({ factId, start: text.length, end: text.length });
    segmentStart = text.length;
  }
  text += draft.slice(from);
  return { text, handles };
}

export interface ModelScribeOptions {
  complete: Complete;
  /**
   * The facts the answer may use; everything else on the board is left out of
   * the prompt. `'from-dependencies'` takes every fact the step's own
   * dependencies asserted, which is what a plan a model wrote needs: its step
   * ids, and so its facts' ids, are not known until it is written.
   */
  factIds: readonly string[] | 'from-dependencies';
  /** The live cell readings the join checks against: the canvas's, not the board's. */
  cells: () => readonly CellReading[];
  /** The texts behind any `document` facts, so the join can re-read the cited spans. */
  documents?: ReadonlyMap<string, string>;
  maxAttempts?: number;
}

// The example is the run's own first fact, number and id, so that an example
// copied is a citation that holds. A fixed example ("[sleeve:pnl]") was
// copied: Phi-3-mini cited a release's figures as "[total:pnl]", an id that
// exists nowhere. A placeholder was copied too: Qwen2.5-7B's first draft was
// "a loss of N [sleeve:pnl]".
const system = (example: Fact | undefined): string => [
  'You write the answer to an analyst\'s question from the facts you are given, in two or three sentences.',
  'Every number you write must be one of the facts. Write it, then immediately its id in square brackets,',
  `for example: ... ${example?.value?.number ?? 0} [${example?.id ?? 'id'}] ..., with the number and the id copied exactly from the list.`,
  'A loss or a fall may be written with a minus sign or in words ("a loss of"), not both.',
  'Write each number once, with its id, even one the question already states.',
  'Write no other numbers: no dates, no tenors, no counts.',
].join('\n');

// No as-of in the prompt: a date handed to a model comes back as three unsourced numbers.
const describe = (f: Fact): string => `[${f.id}] ${f.claim}: ${f.value?.number} ${f.value?.unit}`;

/**
 * The Scribe as an agent for its plan step, and the join that checks it.
 *
 * The agent writes the first draft from the board when its step runs; the
 * join's `rerunScribe` asks the model again with the corrections.
 */
export function modelScribe(options: ModelScribeOptions): { agent: AgentFn; join: JoinSpec; drafts: string[] } {
  let current: Narrative = { text: '', handles: [] };
  // Set when the step failed: the join then checks the draft as it stands and
  // asks for no rewrite of an answer the plan already counted as failed.
  let failed = false;
  let question = '';
  let given = '';
  const drafts: string[] = [];
  let ids: readonly string[] = options.factIds === 'from-dependencies' ? [] : options.factIds;
  let shown: readonly Fact[] = [];
  const facts = (board: Blackboard, step: PlanStep): Fact[] => {
    if (options.factIds === 'from-dependencies') {
      const mine = board
        .facts()
        .filter((f) => !f.retracted && f.value !== undefined && step.dependsOn.some((d) => f.id.startsWith(`${d}:`)));
      if (mine.length === 0) throw new Error(`none of ${step.dependsOn.join(', ') || 'its (no) dependencies'} put a value on the board to answer from`);
      ids = mine.map((f) => f.id);
      return mine;
    }
    const out: Fact[] = [];
    for (const id of ids) {
      const f = board.fact(id);
      if (!f || f.retracted || !f.value) throw new Error(`the answer needs ${id}, which is not on the board`);
      out.push(f);
    }
    return out;
  };
  const write = async (prompt: string): Promise<Narrative> => {
    const draft = (await options.complete(system(shown[0]), prompt)).trim();
    drafts.push(draft);
    return readCitations(draft);
  };
  // A draft that cites none of the facts it was given has claimed nothing, and
  // the reconciler would pass it for that reason: an empty answer is not a
  // checked one.
  const answers = (n: Narrative): boolean => n.handles.some((h) => ids.includes(h.factId));
  // A number with no citation that is the value of exactly one fact given may
  // be that fact: the question's own "50" restated is the shock on the board.
  // Every model measured restated it uncited and was told only to drop it or
  // cite "the fact it is". Naming the one candidate is a hint, not a citation:
  // the rewrite must still write it, and the join still checks it.
  const uncited = (f: Finding): string => {
    const numeral = f.span ? findNumerals(f.span.text)[0] : undefined;
    const same = numeral ? shown.filter((x) => x.value !== undefined && agrees(numeral, x.value.number)) : [];
    const only = same.length === 1 ? same[0] : undefined;
    return only
      ? `you wrote ${f.span?.text} with no citation; if it is [${only.id}] (${only.claim}), cite it, otherwise leave it out`
      : `you wrote ${f.span?.text} with no fact behind it; leave it out, or cite the fact it is`;
  };
  const agent: AgentFn = async ({ board, step }) => {
    // One instance holds one answer and the join that checks it. A second step
    // bound to the same instance would overwrite the first's answer under the
    // first's join, so it is refused: make one Scribe per answer.
    if (drafts.length > 0) throw new Error('this Scribe has already written an answer; each answer needs its own modelScribe');
    question = board.snapshot().question;
    shown = facts(board, step);
    given = shown.map(describe).join('\n');
    current = await write(`Question: ${question}\n\nFacts:\n${given}`);
    if (!answers(current)) failed = true;
    if (failed) throw new Error(`the draft cites none of ${ids.join(', ')}: ${JSON.stringify(drafts.at(-1))}`);
    return { note: `drafted ${current.text.length} characters citing ${current.handles.length} fact(s)` };
  };
  const join: JoinSpec = {
    narrative: () => current,
    // Only a draft the step completed is an answer; a skipped or failed step left none.
    ready: () => drafts.length > 0 && !failed,
    cells: options.cells,
    ...(options.documents ? { documents: options.documents } : {}),
    maxAttempts: options.maxAttempts ?? 3,
    rerunScribe: async (corrections: readonly Correction[], previous: Narrative, findings: readonly Finding[]) => {
      if (failed) return previous;
      const fixes = [
        ...corrections.map((c) => `you wrote ${c.wrote} for [${c.factId}]; it is ${c.shouldBe}`),
        // Digits alone cannot say a sign was wrong when the words carried it.
        ...findings
          .filter((f) => f.kind === 'transcription' && f.expected !== undefined && f.found !== undefined && Math.sign(f.expected) !== Math.sign(f.found))
          .map((f) => `[${f.factId}] is ${(f.expected as number) > 0 ? 'a gain, not a loss' : 'a loss, not a gain'}`),
        ...findings.filter((f) => f.kind === 'unsourced').map(uncited),
        ...findings
          .filter((f) => f.kind !== 'unsourced' && f.kind !== 'transcription')
          .map((f) => f.message),
      ].join('\n');
      const rewrite = await write(
        `Question: ${question}\n\nFacts:\n${given}\n\nYour previous answer:\n${previous.text}\n\nIt had these problems:\n${fixes}\n\nWrite the answer again, citing every number the same way.`,
      );
      // A rewrite that answers nothing leaves the previous draft standing, so
      // the join fails on its findings rather than passing on silence.
      if (!answers(rewrite)) return previous;
      current = rewrite;
      return current;
    },
  };
  return { agent, join, drafts };
}
