/**
 * How the text in a composer came in, sent with the message (the server's `ArslanMessage.came_in` and `pasted_at`):
 * - "typed": all of it from the keyboard; "spoken": from the speech button, corrected by keyboard or not;
 * - "mixed": his words around text that came in otherwise, with the places of that text;
 * - "pasted": some was pasted or dropped, and none of his words is left or it isn't clear which are his;
 * - none: not known.
 *
 * Only a way proven to be his keyboard counts as typed (tried in Safari on 2026-12-24: keys, a Chinese input method, an
 * emoji it offers). What may hold words he did not write and wasn't tried counts as not his: a drop, letters that come
 * several at once (dictation, a tool that types the clipboard), a replacement of more than a word (a writing tool), any
 * kind of input not known here. What comes one letter at a time, or as an input method's phrase, looks like the keyboard.
 *
 * What came in otherwise is kept as a piece, taken from the event or by comparing the text before and after, and
 * looked for again in the text as sent. The app's own texts (a quote, a path, a suggestion, a draft) fire no input
 * event: the text is then not what the last event left. An emptied composer starts afresh. RAM only, by the draft key.
 */
export type CameIn = { came_in: 'typed' | 'spoken' | 'pasted' | 'mixed'; pasted_at?: number[][] };

type Held = { text: string; spoken: boolean; pieces: { text: string; pasted: boolean }[] };
const FRESH: Held = { text: '', spoken: false, pieces: [] };
const composers = new Map<string, Held>();

/** The most places a message may have (the server's `protocol.MOST_PLACES`). */
const MOST_PLACES = 200;
/** An input method's composition (`insertFromComposition` is WebKit's, a whole phrase in one event), and new lines. */
const KEYBOARD = /^insert(LineBreak|Paragraph|CompositionText|FromComposition)$/;
/** One word, as a spelling correction puts it in. None of a script that writes no spaces: it can't be told from a
 * sentence. */
const WORD = /^(?!.*[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}])[\p{L}\p{M}'\u2019-]+$/u;

/** Whether this event is the keyboard's: a composition, a character, signs without a letter (an emoji, a dash), or a
 * word in another's place. */
function typed({ inputType, data }: InputEvent): boolean {
  if (KEYBOARD.test(inputType)) return true;
  if (!/^insert(Text|ReplacementText)$/.test(inputType) || typeof data !== 'string') return false;
  return [...data].length === 1 || !/[\p{L}\p{N}]/u.test(data) || (inputType !== 'insertText' && WORD.test(data.trim()));
}

/** `from` with `text` in its place. What that has between the start and the end both share is a piece, compared by whole
 * characters, never half of one; or all that the event says it `put` there, which may share letters with the text it
 * replaced. */
function withPiece(from: Held, text: string, pasted: boolean, put = ''): Held {
  const a = [...from.text], b = [...text], shared = Math.min(a.length, b.length);
  let start = 0, end = 0;
  while (start < shared && a[start] === b[start]) start++;
  while (end < shared - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;
  const differs = b.slice(start, b.length - end).join('').trim(), all = put.replace(/\r\n?/g, '\n').trim();
  const piece = all.length > differs.length && text.includes(all) ? all : differs;
  return { ...from, text, pieces: piece ? [...from.pieces, { text: piece, pasted }] : from.pieces };
}

function held(key: string, text: string): Held {
  const last = composers.get(key) ?? FRESH;
  if (!text) return FRESH;
  return text === last.text ? last : withPiece(last, text, false);
}

/** An input event of the composer, which held `before`. */
export function noteInput(key: string, before: string, e: { target: { value: string }; nativeEvent: Event }): void {
  const from = held(key, before), text = e.target.value;
  const event = e.nativeEvent as InputEvent;
  composers.set(key, !text ? FRESH : typed(event) ? { ...from, text }
    : withPiece(from, text, /^insertFrom(Paste|Drop)/.test(event.inputType), event.data ?? ''));
}

/** The speech button put `text` in place of all the composer held. */
export function noteSpoken(key: string, text: string): void {
  composers.set(key, { text, spoken: true, pieces: [] });
}

/** How the `text` being sent came in; the composer starts afresh. */
export function takeCameIn(key: string, text: string): CameIn | undefined {
  const { spoken, pieces } = held(key, text);
  composers.delete(key);
  if (!pieces.length) return { came_in: spoken ? 'spoken' : 'typed' };
  const unclear: CameIn | undefined = pieces.some((piece) => piece.pasted) ? { came_in: 'pasted' } : undefined;
  const sent = text.trim(), marked = new Uint8Array(sent.length);
  // Each piece a place of its own, the longest first: one he edited is not found in another that holds the same words.
  const found = pieces.map((piece) => piece.text).sort((a, b) => b.length - a.length);
  for (const piece of found) {
    let at = sent.indexOf(piece);
    while (at >= 0 && marked.subarray(at, at + piece.length).includes(1)) at = sent.indexOf(piece, at + 1);
    if (at < 0) return unclear;
    marked.fill(1, at, at + piece.length);
  }
  for (const piece of found) for (let at = sent.indexOf(piece); at >= 0; at = sent.indexOf(piece, at + 1)) marked.fill(1, at, at + piece.length);
  const places: number[][] = [];
  let unit = 0, point = 0, his = false;          // the places count whole characters, as the server does
  for (const char of sent) {
    if (!marked[unit]) his ||= !!char.trim();
    else if (places.at(-1)?.[1] === point) places.at(-1)![1]++;
    else places.push([point, point + 1]);
    unit += char.length;
    point++;
  }
  return his && places.length <= MOST_PLACES ? { came_in: 'mixed', pasted_at: places } : unclear;
}

/** Forget a composer (a temporary conversation's keeps nothing). */
export function forgetCameIn(key: string): void {
  composers.delete(key);
}
