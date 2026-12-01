/**
 * The JSON a model put in its answer.
 *
 * Models wrap JSON in prose and code fences, and sometimes trail off into
 * prose after it. This takes the widest bracketed span from the first opener
 * that parses, trying shorter ones until one does. It does not repair JSON: a
 * span that parses is returned as parsed, and an answer with none is
 * `undefined`, for the caller to refuse.
 *
 * `openers` says what the JSON may start with: `'{'` for an object only, the
 * default for an object or a list.
 */
export function firstJson(text: string, openers: '{' | '[{' = '[{'): unknown {
  const start = openers === '{' ? text.indexOf('{') : text.search(/[[{]/);
  if (start < 0) return undefined;
  const closers = openers === '{' ? '}' : '}]';
  for (let end = text.length; end > start; end -= 1) {
    if (!closers.includes(text[end - 1] as string)) continue;
    try {
      return JSON.parse(text.slice(start, end)) as unknown;
    } catch {
      // a shorter span
    }
  }
  return undefined;
}
