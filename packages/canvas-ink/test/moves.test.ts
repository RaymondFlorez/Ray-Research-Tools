import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { readMoves } from '../src/moves.js';
import type { Recognition } from '../src/recognize.js';
import { propose } from '../src/semantic.js';

type Sketch = [string, string, string?];
const { set24, heldOut } = JSON.parse(readFileSync(new URL('../scripts/sketches.json', import.meta.url), 'utf8')) as { set24: Sketch[]; heldOut: Sketch[] };

describe('a scenario written as moves, read without a model', () => {
  it('reads every scenario in the 24 written as moves, and nothing else in them', () => {
    const read = set24.filter(([, text]) => readMoves(text) !== undefined);
    expect(read.map(([kind]) => kind)).toEqual(['scenario', 'scenario', 'scenario', 'scenario', 'scenario', 'scenario']);
  });

  // Seen before the grammar was written, so not held out from it; recorded for
  // what it reads. The "what if" sentence is prose, and goes to the model.
  it('reads two of the three held-out scenarios, and none of the other nine', () => {
    const read = heldOut.filter(([, text]) => readMoves(text) !== undefined).map(([, text]) => text);
    expect(read).toEqual(['credit spreads widen 100bp', 'CPI surprise +0.3pt, 10Y +20bp']);
  });

  it('keeps the writing: a label names it, and each magnitude is as written', () => {
    expect(readMoves('recession: GDP -2%, unemployment +3pts')).toEqual({
      kind: 'scenario',
      name: 'recession',
      shocks: [{ factor: 'GDP', magnitude: '-2%' }, { factor: 'unemployment', magnitude: '+3pts' }],
    });
    expect(readMoves('Fed cuts 25bp twice')?.shocks).toEqual([{ factor: 'Fed', magnitude: 'cuts 25bp twice' }]);
    expect(readMoves('USD +5% vs EUR')?.shocks).toEqual([{ factor: 'USD', magnitude: '+5% vs EUR' }]);
    expect(readMoves('oil spike +30%; airlines -12%')?.shocks.map((s) => s.factor)).toEqual(['oil spike', 'airlines']);
  });

  // Written to break it, after the grammar: notes, orders and formulas with
  // numbers and signs in them. Each goes to the model, which may read it right.
  it('reads none of the writing that only looks like moves', () => {
    for (const text of [
      'check if rates rise 50bp',
      'why did margins fall 3%?',
      'hedge if VIX +5pts',
      'stop at -2%',
      'buy -5% dips',
      'trim to +3%',
      'EPS grew 12% y/y',
      'target weight 5%',
      'margin of safety 20%',
      'buy 100 shares',
      'rates +50bp, check the deck',
      'spread = 10Y - 2Y',
      'GM = gross profit / revenue',
      'UST 10Y yield, daily',
      'AAPL EPS last 8 quarters',
      '+50bp',
      '',
    ]) expect(readMoves(text), text).toBeUndefined();
  });

  // Read without a model, it still passes the schema the model's answer does.
  it('becomes a proposal through the same validation as a model answer', () => {
    const text = 'rates +50bp, oil -10%';
    const shape: Recognition = { kind: 'rectangle', confidence: 0.95, scores: { line: 0, rectangle: 0.95, ellipse: 0, arrow: 0, bracket: 0 } };
    const p = propose({ shape, text, raw: { ...readMoves(text) }, resolve: () => [], strokeIds: ['s'], bounds: { minX: 0, minY: 0, maxX: 1, maxY: 1 } });
    expect(p.downgradedFrom).toBeUndefined();
    expect(p.reading).toEqual(readMoves(text));
  });
});
