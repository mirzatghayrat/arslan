/**
 * How the text in a composer came in, sent with the message (the server's `ArslanMessage.came_in`): "typed" only when
 * all of it came from the keyboard, "pasted" when any of it was pasted or dropped, none when that isn't known.
 *
 * It is read off each input event's `inputType`. Text the app put there (a quote, a suggestion, a draft, speech) fires
 * no such event: the text is then not what the last one left, and counts as not known. An emptied composer starts
 * afresh. RAM only, by the composer's draft key.
 */
export type CameIn = 'typed' | 'pasted';

const TYPED = 0, UNKNOWN = 1, PASTED = 2;
/** `now`: of the text; `ever`: of all text this composer has held, which an undo or redo can bring back. */
type Held = { text: string; now: number; ever: number };
const composers = new Map<string, Held>();

/** The keyboard, an input method's composition (`insertFromComposition` is WebKit's), autocorrection, and deleting. */
const KEYBOARD = /^(insert(Text|LineBreak|Paragraph|CompositionText|FromComposition|ReplacementText|Transpose)$|delete)/;

function held(key: string, text: string): Held {
  const { text: last, now, ever } = composers.get(key) ?? { text: '', now: TYPED, ever: TYPED };
  if (!text) return { text, now: TYPED, ever };
  return text === last ? { text, now, ever } : { text, now: Math.max(now, UNKNOWN), ever: Math.max(ever, UNKNOWN) };
}

/** An input event of the composer, which held `before`. */
export function noteInput(key: string, before: string, e: { target: { value: string }; nativeEvent: Event }): void {
  const { now, ever } = held(key, before);
  const how = (e.nativeEvent as InputEvent).inputType ?? '';
  const added = /^insertFrom(Paste|Drop)/.test(how) ? PASTED
    : /^history/.test(how) ? ever
    : KEYBOARD.test(how) ? TYPED : UNKNOWN;
  const text = e.target.value;
  composers.set(key, { text, now: text ? Math.max(now, added) : TYPED, ever: Math.max(ever, added) });
}

/** How the `text` being sent came in; the composer starts afresh. */
export function takeCameIn(key: string, text: string): CameIn | undefined {
  const { now, ever } = held(key, text);
  composers.set(key, { text: '', now: TYPED, ever });
  return now === TYPED ? 'typed' : now === PASTED ? 'pasted' : undefined;
}

/** Forget a composer (a temporary conversation's keeps nothing). */
export function forgetCameIn(key: string): void {
  composers.delete(key);
}

/** The frame's field; none when it isn't known. */
export function cameInField(cameIn?: CameIn): { came_in?: CameIn } {
  return cameIn ? { came_in: cameIn } : {};
}
