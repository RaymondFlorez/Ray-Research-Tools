import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { Blackboard } from '../src/blackboard.js';
import { run } from '../src/coordinator.js';
import { checkReading, documentAgent, locateQuote, type DocumentText } from '../src/reader.js';
import { reconcile } from '../src/reconciler.js';
import { readCitations } from '../src/scribe.js';

// A real document: the US Treasury's release of 18 November 2026, "Treasury
// International Capital Data for September", the body as published at
// https://home.treasury.gov/news/press-releases/sb0693 and captured on
// 1 December 2026. A work of the US government, in the public domain.
const text = readFileSync(new URL('./fixtures/tic-september.txt', import.meta.url), 'utf8');
const tic: DocumentText = { docId: 'treasury:sb0693', title: 'Treasury International Capital Data for September', text, asof: '2026-09-30' };

const FIELDS = [
  { key: 'total', description: 'the net TIC inflow in September', unit: 'usd_billions' },
  { key: 'private', description: 'net foreign private inflows', unit: 'usd_billions' },
  { key: 'official', description: 'net foreign official outflows', unit: 'usd_billions' },
];

// A scripted stand-in for the model, so each refusal can be produced on purpose.
const answering = (reply: unknown) => async () => JSON.stringify(reply);

const board = () => {
  const b = new Blackboard('t', 'What drove September’s TIC inflow?', 100);
  b.setPlan([{ id: 'read', description: 'read the release', agent: 'extractor', dependsOn: [], budgetCents: 1 }]);
  return b;
};

describe('finding a quote in the document', () => {
  it('finds it exactly, or with whitespace and typography re-typed, and nothing looser', () => {
    const exact = locateQuote(text, 'a net TIC inflow of $261.0 billion');
    expect(text.slice(exact!.start, exact!.end)).toBe('a net TIC inflow of $261.0 billion');
    // The document has a curly apostrophe; a model types a straight one.
    const retyped = locateQuote(text, "Banks' own net  dollar-denominated liabilities");
    expect(text.slice(retyped!.start, retyped!.end)).toBe('Banks’ own net dollar-denominated liabilities');
    expect(locateQuote(text, 'a net TIC inflow of $216.0 billion')).toBeUndefined();
    expect(locateQuote(text, 'net TIC inflows totalled $261.0 billion')).toBeUndefined();
    expect(locateQuote(text, '   ')).toBeUndefined();
    // A quotation may open with a capital the document had in mid-sentence,
    // as Qwen2.5-7B's did; the span is the document's own words.
    const opened = locateQuote(text, 'Net purchases by foreign official institutions were $38.4 billion');
    expect(text.slice(opened!.start, opened!.end)).toBe('net purchases by foreign official institutions were $38.4 billion');
    // Only the first letter: a capital anywhere else is a different text.
    expect(locateQuote(text, 'net purchases by Foreign official institutions were $38.4 billion')).toBeUndefined();
    expect(locateQuote(text, 'NET PURCHASES by foreign official institutions were $38.4 billion')).toBeUndefined();
  });
});

describe('a model reading a document', () => {
  it('asserts each value it can find in the words it quoted, with the span as its provenance', async () => {
    const b = board();
    const agent = documentAgent({
      document: tic,
      fields: FIELDS,
      complete: answering({
        total: { value: 261.0, quote: 'was a net TIC inflow of $261.0 billion' },
        private: { value: '267.0', quote: 'net foreign private inflows were $267.0 billion' },
        official: { value: 6, quote: 'net foreign official outflows were $6.0 billion' },
      }),
    });
    const result = await run({ board: b, agents: { read: agent } });
    expect(result.completed).toEqual(['read']);
    const total = b.fact('read:total')!;
    expect(total.value).toEqual({ number: 261, unit: 'usd_billions', asof: '2026-09-30' });
    expect(total.provenance.kind).toBe('document');
    if (total.provenance.kind === 'document') {
      expect(text.slice(total.provenance.charStart, total.provenance.charEnd)).toBe('was a net TIC inflow of $261.0 billion');
      expect(total.provenance.page).toBe(1);
    }
    // The Reconciler re-reads the span at the join: a narrative citing these passes.
    const narrative = readCitations('September brought a net inflow of $261.0 [read:total] billion, $267.0 [read:private] billion of it private.');
    const checked = reconcile({ narrative, facts: b, cells: [], documents: new Map([[tic.docId, text]]) });
    expect(checked.findings).toEqual([]);
  });

  it('refuses a quote that is not in the document', async () => {
    const b = board();
    const agent = documentAgent({
      document: tic,
      fields: FIELDS.slice(0, 1),
      complete: answering({ total: { value: 261, quote: 'net TIC inflows totalled $261 billion in September' } }),
    });
    const result = await run({ board: b, agents: { read: agent } });
    expect(result.failed).toEqual(['read']);
    expect(b.step('read')?.note).toContain('total: the quote is not in the document');
    expect(b.fact('read:total')).toBeUndefined();
  });

  it('refuses a value that is not among the numbers in the quote it cites', async () => {
    const b = board();
    const agent = documentAgent({
      document: tic,
      fields: FIELDS.slice(0, 2),
      complete: answering({
        total: { value: 261.0, quote: 'a net TIC inflow of $261.0 billion' },
        // Right sentence, wrong number: a transposition the quote does not bear out.
        private: { value: 276.0, quote: 'net foreign private inflows were $267.0 billion' },
      }),
    });
    const result = await run({ board: b, agents: { read: agent } });
    expect(result.failed).toEqual(['read']);
    expect(b.step('read')?.note).toBe('read 1 of 2 from treasury:sb0693; private: 276 is not among the numbers in the quote it cites');
    // What it could read is true, and stays.
    expect(b.fact('read:total')?.value?.number).toBe(261);
  });

  it('refuses a sign the document does not write', () => {
    expect(checkReading(tic, 'official', { value: -6.0, quote: 'net foreign official outflows were $6.0 billion' }).problem).toBe(
      'official: -6 is not among the numbers in the quote it cites',
    );
  });

  it('fails the step on a value the model says is not there, and on an answer that is not JSON', async () => {
    const b = board();
    const missing = documentAgent({ document: tic, fields: FIELDS.slice(0, 1), complete: answering({ total: null }) });
    await run({ board: b, agents: { read: missing } });
    expect(b.step('read')?.note).toContain('the model says the document does not state total');

    const b2 = board();
    const prose = documentAgent({ document: tic, fields: FIELDS.slice(0, 1), complete: async () => 'The inflow was $261 billion.' });
    await run({ board: b2, agents: { read: prose } });
    expect(b2.step('read')?.note).toMatch(/not a JSON object/);
  });

  it('puts a span on the page it starts on', async () => {
    const b = board();
    const at = text.indexOf('Foreign residents increased their holdings of long-term');
    const paged = { ...tic, pageStarts: [0, at] };
    const agent = documentAgent({
      document: paged,
      fields: [{ key: 'lt', description: 'net foreign purchases of long-term U.S. securities', unit: 'usd_billions' }],
      complete: answering({ lt: { value: 186.7, quote: 'their net purchases were $186.7 billion' } }),
    });
    await run({ board: b, agents: { read: agent } });
    const p = b.fact('read:lt')!.provenance;
    expect(p.kind === 'document' && p.page).toBe(2);
  });
});

describe('a reader asked for nothing', () => {
  it('is refused when it is made, not run to an empty success', () => {
    expect(() => documentAgent({ document: tic, fields: [], complete: answering({}) })).toThrow(/asked for nothing/);
  });
});
