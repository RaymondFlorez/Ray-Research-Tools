/**
 * Reading a document with a model, and believing only what the text says
 * (PRD 4.5's Extractor; `doc.extract`).
 *
 * The model is asked for each value with the words it came from, copied out of
 * the document. Nothing the model says is asserted on that basis: the agent
 * finds the quote in the document itself, and finds the value among the
 * numerals inside it. Only then does the value go on the board, with
 * `document` provenance — the document, the page and the character span of
 * the quote — which is what the Reconciler checks a narrative against at the
 * join (`checkDocument` re-reads the span).
 *
 * Three ways a model's answer is refused, each named:
 *
 *   - the quote is not in the document: invented, or paraphrased, which for a
 *     citation is the same thing;
 *   - the quote is there and the value is not among its numerals: the number
 *     came from somewhere other than the words cited;
 *   - the model says the document does not state it.
 *
 * Like the retriever, a step that could not read every value it was asked for
 * fails, so nothing downstream runs on part of its inputs; what it could read
 * stays on the board. A quote is matched exactly, or failing that with
 * whitespace collapsed and typographic quotes and dashes made plain, since
 * models re-type those, and with its first letter in either case, since a
 * quotation may open a sentence the document had in mid-flow ("Net purchases"
 * for "...and net purchases"; Qwen2.5-7B quoted the TIC release so). Nothing
 * looser: the span asserted is the document's own text either way.
 */

import type { Fact } from './blackboard.js';
import type { AgentFn, AgentOutcome } from './coordinator.js';
import { firstJson } from '@picasso/canvas-core';
import { displayTolerance, findNumerals } from './numeric.js';
import type { Complete } from './scribe.js';

export interface DocumentText {
  docId: string;
  /** What the analyst would call it. */
  title: string;
  text: string;
  /** Character offset at which each page starts; the whole text is page 1 without it. */
  pageStarts?: readonly number[];
  /** The date the document speaks for, carried onto every value read from it. */
  asof: string;
}

export interface DocumentField {
  key: string;
  /** What to look for, in the analyst's words. */
  description: string;
  /** The unit the document states it in, e.g. `usd_billions`. */
  unit: string;
}

export interface DocumentReaderOptions {
  complete: Complete;
  document: DocumentText;
  fields: readonly DocumentField[];
}

const SYSTEM = [
  'You read a document and report the values asked for. Reply with JSON only, one entry per key:',
  '{"<key>": {"value": <the number as the document writes it>, "quote": "<the words from the document that state it, copied exactly>"}}',
  'The quote must be copied character for character from the document and contain the number.',
  'If the document does not state a value, give null for that key. Do not compute or convert anything.',
].join('\n');

const PLAIN: Record<string, string> = { '‘': "'", '’': "'", '“': '"', '”': '"', '–': '-', '—': '-', ' ': ' ' };

/** The text with whitespace collapsed and typography made plain, and where each character came from. */
function normalize(text: string): { text: string; from: number[] } {
  let out = '';
  const from: number[] = [];
  let space = false;
  for (let i = 0; i < text.length; i += 1) {
    const c = PLAIN[text[i] as string] ?? (text[i] as string);
    if (/\s/.test(c)) {
      if (!space && out.length > 0) {
        out += ' ';
        from.push(i);
      }
      space = true;
      continue;
    }
    space = false;
    out += c;
    from.push(i);
  }
  return { text: out, from };
}

/** Where `quote` is in `text`: exactly, or with whitespace and typography made plain. */
export function locateQuote(text: string, quote: string): { start: number; end: number } | undefined {
  const exact = text.indexOf(quote);
  if (quote.trim() !== '' && exact >= 0) return { start: exact, end: exact + quote.length };
  const doc = normalize(text);
  const q = normalize(quote).text.trim();
  if (q === '') return undefined;
  const head = q[0] as string;
  const other = head === head.toLowerCase() ? head.toUpperCase() : head.toLowerCase();
  let at = doc.text.indexOf(q);
  if (at < 0 && other !== head) at = doc.text.indexOf(other + q.slice(1));
  if (at < 0) return undefined;
  return { start: doc.from[at] as number, end: (doc.from[at + q.length - 1] as number) + 1 };
}

const firstObject = (text: string): Record<string, unknown> | undefined => {
  const parsed = firstJson(text, '{');
  return parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : undefined;
};

export interface ReadingCheck {
  key: string;
  /** Set when the value was found in the quote and the quote in the document. */
  span?: { start: number; end: number };
  value?: number;
  problem?: string;
}

/** Checks one model answer against the document. Exported so a reading can be audited without a run. */
export function checkReading(document: DocumentText, key: string, answer: unknown): ReadingCheck {
  if (answer === null || answer === undefined) return { key, problem: `the model says the document does not state ${key}` };
  const a = answer as { value?: unknown; quote?: unknown };
  const quote = typeof a.quote === 'string' ? a.quote : '';
  const value = typeof a.value === 'number' ? a.value : typeof a.value === 'string' ? Number.parseFloat(a.value.replace(/[,$]/g, '')) : Number.NaN;
  if (!Number.isFinite(value)) return { key, problem: `${key}: no number given` };
  const span = locateQuote(document.text, quote);
  if (!span) return { key, problem: `${key}: the quote is not in the document (${JSON.stringify(quote.slice(0, 80))})` };
  const numerals = findNumerals(document.text.slice(span.start, span.end));
  // Signed: a model that writes -6.0 for "outflows were $6.0 billion" has
  // converted, which it was told not to, and the document does not say -6.0.
  const match = numerals.find((n) => Math.abs(n.value - value) <= displayTolerance(n.literal));
  if (!match) return { key, problem: `${key}: ${value} is not among the numbers in the quote it cites` };
  // The document's own rendering of the number is what is asserted, not the model's.
  return { key, span, value: match.value };
}

const pageOf = (document: DocumentText, offset: number): number => {
  const starts = document.pageStarts ?? [0];
  let page = 1;
  starts.forEach((s, i) => {
    if (s <= offset) page = i + 1;
  });
  return page;
};

/**
 * Reads `fields` out of `document` with a model and asserts each value whose
 * quote and number the document bears out.
 */
export function documentAgent(options: DocumentReaderOptions): AgentFn {
  if (options.fields.length === 0) throw new Error('a reader asked for nothing would read nothing and call it done');
  return async ({ board, step }): Promise<AgentOutcome> => {
    const { document } = options;
    const asked = options.fields.map((f) => `${f.key}: ${f.description} (in ${f.unit})`).join('\n');
    const reply = await options.complete(SYSTEM, `Document "${document.title}":\n\n${document.text}\n\nValues to report:\n${asked}`);
    const parsed = firstObject(reply);
    if (!parsed) throw new Error(`the model's answer is not a JSON object: ${JSON.stringify(reply.slice(0, 120))}`);
    const problems: string[] = [];
    let read = 0;
    for (const field of options.fields) {
      const check = checkReading(document, field.key, parsed[field.key]);
      if (!check.span || check.value === undefined) {
        problems.push(check.problem as string);
        continue;
      }
      board.assert({
        id: `${step.id}:${field.key}`,
        claim: `${field.description}, per ${document.title}`,
        value: { number: check.value, unit: field.unit, asof: document.asof },
        provenance: { kind: 'document', docId: document.docId, page: pageOf(document, check.span.start), charStart: check.span.start, charEnd: check.span.end },
        confidence: 1,
        assertedBy: step.agent,
      } satisfies Omit<Fact, 'contested' | 'at'>);
      read += 1;
    }
    if (problems.length > 0) throw new Error(`read ${read} of ${options.fields.length} from ${document.docId}; ${problems.join('; ')}`);
    return { note: `read ${read} value(s) from ${document.docId}, each found in the text it was quoted from`, artifacts: [{ nodeId: `${step.id}/${document.docId}`, kind: 'DocumentNode' }] };
  };
}
