import { describe, expect, it } from 'vitest';
import { firstJson } from '../src/json.js';

describe('the JSON in a model\'s answer', () => {
  it('finds it inside prose and fences, and ignores prose after it', () => {
    expect(firstJson('Here:\n```json\n{"a": [1, 2]}\n```\nHope that helps {really}.')).toEqual({ a: [1, 2] });
    expect(firstJson('[{"id": 1}] and then an article about bonds.')).toEqual([{ id: 1 }]);
  });

  it('takes an object only when asked to, and repairs nothing', () => {
    expect(firstJson('[1, {"a": 1}]', '{')).toEqual({ a: 1 });
    expect(firstJson('{"a": 1,}')).toBeUndefined();
    expect(firstJson('no json here')).toBeUndefined();
  });
});
