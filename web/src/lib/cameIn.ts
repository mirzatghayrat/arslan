/**
 * How the text in a composer came in, sent with the message (the server's `ArslanMessage.came_in` and `pasted_at`):
 * - "typed": all of it from the keyboard; "spoken": from the speech button, corrected by keyboard or not;
 * - "mixed": his words around text that came in otherwise, with the places of that text;
 * - "pasted": some was pasted or dropped, and none of his words is left or it isn't clear which are his;
 * - none: not known.
 * `sentence`: the number of what he said on a call (`call/machine.ts`).
 *
 * Only a way proven to be his keyboard counts as typed (tried in Safari on 2026-12-24: keys, a Chinese input method, an
 * emoji it offers). What may hold words he did not write and wasn't tried counts as not his: a drop, letters that come
 * several at once (dictation, a tool that types the clipboard), a replacement of more than a word (a writing tool), any
 * kind of input not known here. What comes one letter at a time, or as an input method's phrase, looks like the keyboard.
 *
 * An event is believed only when what it says it put in explains the whole change: WebKit puts several lines in at once
 * and tells them one by one, and React passes on the first event only.
 *
 * What came in otherwise is kept as a piece, taken from the event or by comparing the text before and after, and
 * looked for again in the text as sent. Back at the text before a piece (an undo), it is forgotten. The app's own texts
 * (a quote, a path, a suggestion, a draft) fire no input event: the text is then not what the last event left. A
 * composer emptied, or all replaced, starts afresh. RAM only, by the draft key.
 */
export type CameIn = { came_in: 'typed' | 'spoken' | 'pasted' | 'mixed'; pasted_at?: number[][]; sentence?: number };

/** `last`: as it was before the newest piece. */
type Held = { text: string; spoken: boolean; pieces: { text: string; pasted: boolean }[]; last?: Held };
const FRESH: Held = { text: '', spoken: false, pieces: [] };
const composers = new Map<string, Held>();

/** The most places a message may have (the server's `protocol.MOST_PLACES`). */
const MOST_PLACES = 200;
/** The most characters a send goes over to find the pieces: a page of one line again and again takes seconds. */
const MOST_READ = 50_000_000;
/** An input method's composition (`insertFromComposition` is WebKit's, a whole phrase in one event), and new lines. */
const KEYBOARD = /^insert(LineBreak|Paragraph|CompositionText|FromComposition)$/;
/** One word, as a spelling correction puts it in. None of a script that writes no spaces: it can't be told from a
 * sentence. */
const WORD = /^(?!.*[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Thai}\p{Script=Lao}\p{Script=Khmer}\p{Script=Myanmar}])[\p{L}\p{M}'\u2019-]+$/u;

/** What one key puts in: a character with its accents, or an Arabic keyboard's two letters lam and alef. */
const KEY = /^(.\p{M}*|\u0644[\u0622\u0623\u0625\u0627])$/su;

/** Whether this event is the keyboard's: a composition, a key, signs without a letter (an emoji, a dash), or a word in
 * another's place. */
function typed({ inputType, data }: InputEvent): boolean {
  if (KEYBOARD.test(inputType)) return true;
  if (!/^insert(Text|ReplacementText)$/.test(inputType) || typeof data !== 'string') return false;
  return KEY.test(data) || !/[\p{L}\p{N}]/u.test(data) || (inputType !== 'insertText' && WORD.test(data.trim()));
}

/** What `text` has between the start and the end it shares with `before`, by whole characters, never half of one. */
function change(before: string, text: string): string {
  const shared = Math.min(before.length, text.length);
  let start = 0, end = 0;
  while (start < shared && before[start] === text[start]) start++;
  if (start && /[\uD800-\uDBFF]/.test(text[start - 1]!)) start--;
  while (end < shared - start && before[before.length - 1 - end] === text[text.length - 1 - end]) end++;
  if (end && /[\uDC00-\uDFFF]/.test(text[text.length - end]!)) end--;
  return text.slice(start, text.length - end);
}

/** Whether `put` is all that came in: `text` is `before` with it somewhere, in place of what stood there or of nothing. */
function isAll(before: string, text: string, put: string): boolean {
  const kept = text.length - put.length;
  if (kept < 0 || kept > before.length) return false;
  let start = 0, end = 0;
  while (start < kept && before[start] === text[start]) start++;
  while (end < kept && before[before.length - 1 - end] === text[text.length - 1 - end]) end++;
  return start + end >= kept && text.slice(kept - end, start + put.length).includes(put);
}

/** `from` with `text` in its place. What differs is a piece; or all that the event says it `put` there, which may share
 * letters with what stood there and beside it. */
function withPiece(from: Held, text: string, pasted: boolean, put = ''): Held {
  const differs = change(from.text, text);
  const piece = (put && isAll(from.text, text, put) ? put : differs).trim();
  return piece ? { ...from, text, pieces: [...from.pieces, { text: piece, pasted }], last: from } : { ...from, text };
}

/** Line ends as a text box holds them. */
const lines = (text: string) => text.replace(/\r\n?/g, '\n');

function held(key: string, text: string): Held {
  const last = composers.get(key) ?? FRESH;
  if (!text) return FRESH;
  return text === last.text ? last : withPiece(last, text, false);
}

/** An input event of the composer, which held `before`. */
export function noteInput(key: string, before: string, e: { target: { value: string }; nativeEvent: Event }): void {
  let from = held(key, before);
  const text = e.target.value, event = e.nativeEvent as InputEvent, differs = change(from.text, text);
  for (let was = from.last; was; was = was.last) if (was.text === text) return void composers.set(key, was);
  if (differs === text) from = FRESH;
  const put = lines(event.data ?? '');
  // A new line's event has no data; a correction may set a space behind the word.
  const believed = typed(event) && [put || '\n', `${put} `].some((all) => isAll(from.text, text, all));
  composers.set(key, !text ? FRESH : believed ? { ...from, text } : withPiece(from, text, /^insertFrom(Paste|Drop)/.test(event.inputType), put));
}

/** The speech button put `text` in place of all the composer held. */
export function noteSpoken(key: string, text: string): void {
  composers.set(key, { text, spoken: true, pieces: [] });
}

/** A message of the conversation was put back in the composer to be sent again. The window doesn't know how it came in the
 * first time, so all of it counts as pasted; the `draft` it stands before stays as it was. */
export function notePutBack(key: string, text: string, draft = ''): void {
  composers.set(key, withPiece(held(key, draft), putBefore(text, draft), true, draft ? `${text}\n\n` : text));
}

/** The composer's text with a message put back in it. */
export const putBefore = (text: string, draft: string) => (draft ? `${text}\n\n${draft}` : text);

/** How the `text` being sent came in; the composer starts afresh. */
export function takeCameIn(key: string, text: string): CameIn | undefined {
  const { spoken, pieces } = held(key, text);
  composers.delete(key);
  if (!pieces.length) return { came_in: spoken ? 'spoken' : 'typed' };
  const unclear: CameIn | undefined = pieces.some((piece) => piece.pasted) ? { came_in: 'pasted' } : undefined;
  const sent = text.trim(), marked = new Uint8Array(sent.length);
  // Each piece a place of its own, the longest first: one he edited is not found in another that holds the same words.
  const found = pieces.map((piece) => piece.text).sort((a, b) => b.length - a.length);
  let read = 0;
  const next = (piece: string, from = 0) => {
    const at = read > MOST_READ ? -1 : sent.indexOf(piece, from);
    read += piece.length + (at < 0 ? sent.length : at) - from;
    return at;
  };
  for (const piece of found) {
    let at = next(piece);
    while (at >= 0 && marked.subarray(at, at + piece.length).includes(1)) at = next(piece, at + 1);
    if (at < 0) return unclear;
    marked.fill(1, at, at + piece.length);
  }
  for (const piece of found) for (let at = next(piece); at >= 0; at = next(piece, at + 1)) marked.fill(1, at, at + piece.length);
  if (read > MOST_READ) return unclear;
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
