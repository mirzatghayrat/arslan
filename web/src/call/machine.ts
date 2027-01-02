/**
 * What a call is, from the lines of the helper, the shell and the server (docs/specs/2026-12-23-voice.md, sections 5 to
 * 6a). Pure: the store next to it owns the clock and everything that leaves the page.
 */
import type { Line } from '../lib/voiceLine';
import GOODBYES from '../locales/goodbyes.json';

/** Why a call is over, for the one line he reads afterwards; none when he hung up himself. */
export type Why = 'window' | 'page' | 'locked' | 'gone' | 'denied' | 'deniedSpeech' | 'noAnswer' | 'noDictation' | 'noMic' | 'broken'
  | 'dropped' | 'idle' | 'unheard' | 'moved';

/** A sentence of his. Its number goes out with it and says which one it is: he can say the same words twice. */
export interface Sentence { n: number; text: string }

export interface Call {
  id: number;                                        // on every line of it; a later call has a higher one
  conversationId: string;
  on: boolean;                                       // the microphone hears; until then it is being opened
  since: number;
  muted: boolean;
  deaf: boolean;                                     // the microphone went away. While it is open nothing may say that it is not
  partial: string;
  his: Sentence[];                                   // what he said, less what he took back before anything read it
  last: number;                                      // the number of the last one, taken back or not
  awaiting: number | null;                           // his sentence went out; stays set until speech starts or the turn ends silent
  awaitingIdleAt: number | null;                     // when the turn went idle while still awaiting speech (bounds silent turns)
  speaking: boolean;
  said: { n: number; text: string[] };               // the sentences of the speech he hears or last heard
  onScreen: 'code' | 'held' | null;                  // one of them says that something is only on the screen: code, or a line held back
  words: Record<string, { text: string; screen: Call['onScreen'] }>;
  note: 'google' | 'limit' | 'server' | 'voice' | 'unspoken' | null;
  wrong: 'over' | 'failed' | null;                   // his last "Misheard, stop": the work was over, or it did not go through
  failures: number;                                  // of the recogniser, in a row
  quietAt: number;                                   // since when nobody spoke
  asked: boolean;                                    // whether he is still there
  bye: 'his' | 'idle' | 'unheard' | null;            // Arslan says goodbye, and then it is over: he said it, or nobody spoke, or he is not heard
}

export const begun = (conversationId: string, now: number, id = now): Call => ({
  id, conversationId, on: false, since: now, muted: false, deaf: false, partial: '', his: [], last: id,
  awaiting: null, awaitingIdleAt: null, speaking: false,
  said: { n: 0, text: [] }, onScreen: null, words: {}, note: null, wrong: null, failures: 0, quietAt: now, asked: false, bye: null,
});

/** Why the Mac's voice speaks from here on. */
const NOTES: Record<string, Call['note']> = { voice_gone: 'voice', server_failed: 'server', google_limit: 'limit' };

const FATAL: Record<string, Why> = {
  'no-server': 'gone', 'mic-denied': 'denied', 'speech-denied': 'deniedSpeech', 'mic-auth-timeout': 'noAnswer',
  'speech-auth-timeout': 'noAnswer', 'locale-unsupported': 'noDictation', 'not-on-device': 'noDictation',
  'recognizer-unavailable': 'broken', 'no-input': 'noMic', 'engine-failed': 'broken',
};
/** So many failures of the recogniser in a row, and he is told. The microphone stays open and it tries again by itself. */
const UNCLEAR_AFTER = 3;
/** As many sentences as fit on the screen. */
const SHOWN = 3;

export type Step = { call: Call; send?: Sentence; bye?: true } | { end: Why | null };

export function onLine(call: Call, line: Line, now: number): Step {
  // His voice is his answer to "are you still there?", also after "I'll hang up now". After his own goodbye nothing changes, and
  // what is said in the room does not put off the end.
  const left = call.bye === 'his';
  // A word recognised late brings no lost microphone back; the helper says when it hears again.
  const heard = { failures: 0, quietAt: left ? call.quietAt : now, asked: false, bye: left ? call.bye : null };
  switch (line.t) {
    case 'ready':
      return { call: { ...call, on: true, partial: line.still ? call.partial : '', ...(call.on ? {} : { since: now, quietAt: now }) } };
    case 'partial':
      return { call: { ...call, ...(line.text.trim() ? heard : {}), partial: call.deaf ? '' : line.text } };
    case 'final': {
      const text = line.text.trim();
      if (!text || heard.bye) return { call: { ...call, partial: '' } };
      const said = { n: Math.max(now, call.last + 1), text };
      const next = { ...call, ...heard, partial: '', his: [...call.his, said], last: said.n, wrong: null, onScreen: null, said: { n: call.said.n, text: [] } };
      return isGoodbye(text) ? { call: { ...next, bye: 'his', awaiting: null, awaitingIdleAt: null }, bye: true }
        : { call: { ...next, awaiting: call.awaiting ?? now, awaitingIdleAt: null }, send: said };
    }
    case 'words': {
      const words = Object.fromEntries(Object.entries(call.words).filter(([k]) => Number(k.split(':')[0]) >= call.said.n));
      return { call: { ...call, words: { ...words, [`${line.n}:${line.s}`]: { text: line.text, screen: line.screen ?? null } } } };
    }
    case 'speaking': {
      const word = call.words[`${line.n}:${line.s}`];
      const before = line.n === call.said.n ? call.said.text : [];
      // A sentence that broke off is said once more, whole.
      const text = !word || before.at(-1) === word.text ? before : [...before, word.text].slice(-SHOWN);
      return { call: { ...call, speaking: true, awaiting: null, awaitingIdleAt: null, quietAt: now, said: { n: line.n, text }, onScreen: call.onScreen === 'held' ? 'held' : word?.screen ?? call.onScreen } };
    }
    case 'quiet':
      return call.bye ? leave(call.bye) : { call: { ...call, speaking: false, awaiting: null, awaitingIdleAt: null, quietAt: now } };
    case 'stopped':
      return { call: { ...call, speaking: false, awaiting: null, awaitingIdleAt: null, quietAt: now } };
    case 'state':
      // Only his click on mute says that he is there; what the device does holds no call open.
      return { call: { ...call,
        ...(line.muted === undefined ? {} : { quietAt: now, muted: line.muted, partial: line.muted ? '' : call.partial }),
        // Without the device what he was saying goes no further.
        ...(line.hearing === undefined ? {} : { deaf: !line.hearing, failures: 0, ...(line.hearing ? {} : { partial: '', awaiting: null, awaitingIdleAt: null }) }) } };
    case 'notice':
      return { call: { ...call, note: NOTES[line.code] ?? 'google' } };
    case 'hangup':
      if (line.why === 'him') return { end: null };                // from the strip over other apps
      return { end: line.why === 'window' || line.why === 'locked' || line.why === 'page' ? line.why : 'dropped' };
    case 'ended':
      return { end: 'dropped' };
    case 'error': {
      if (FATAL[line.code]) return { end: FATAL[line.code]! };
      if (line.code === 'recognition-failed') return { call: { ...call, failures: call.failures + 1 } };
      // Of this speech no sentence could be made: it is over, and there will be no `quiet`.
      if (line.code === 'no-voice') return call.bye ? leave(call.bye)
        : { call: { ...call, speaking: false, awaiting: null, awaitingIdleAt: null, quietAt: now, note: 'unspoken' } };
      return { call };
    }
    default:
      return { call };
  }
}

const leave = (bye: NonNullable<Call['bye']>): { end: Why | null } => ({ end: bye === 'his' ? null : bye });
/** The device that went away took the sound with it: nobody hears that speech, and no line may ever say that it is over. */
const sounds = (call: Call) => call.speaking && !call.deaf;
const unclear = (call: Call) => call.failures >= UNCLEAR_AFTER;

const IDLE_MS = 3 * 60_000, ANSWER_MS = 20_000, BYE_MS = 8_000;
/** How long after a turn finishes without audio before returning to listening (above TTS's 6 s first-chunk timeout). */
export const AWAIT_SPEECH_MS = 8_000;

/** Nobody speaks and nothing is being done: he is asked, and then it hangs up. Not while he is muted (rule 5). When he is not
 *  heard he is not asked, since his answer would not be heard either. */
export function onTick(call: Call, busy: boolean, now: number): { call: Call; say?: 'still_there' | 'hanging_up' | 'cant_hear' } | { end: Why | null } {
  const speaking = sounds(call);
  if (call.bye) return now - call.quietAt > BYE_MS && !speaking ? leave(call.bye) : { call };
  if (!call.on || busy || speaking) {
    // While he is being asked it speaks: that question stands.
    const next = call.on ? { ...call, quietAt: now, asked: call.asked && speaking, ...(busy && call.awaitingIdleAt !== null ? { awaitingIdleAt: null } : {}) } : call;
    return { call: next };
  }
  if (call.awaiting !== null) {
    if (call.awaitingIdleAt === null) {
      const next = { ...call, awaitingIdleAt: now };
      return { call: call.muted ? { ...next, quietAt: now, asked: false } : next };
    }
    if (now - call.awaitingIdleAt < AWAIT_SPEECH_MS) {
      return { call: call.muted ? { ...call, quietAt: now, asked: false } : call };
    }
    call = { ...call, awaiting: null, awaitingIdleAt: null };
  }
  if (call.muted) return { call: { ...call, quietAt: now, asked: false } };
  const quiet = now - call.quietAt;
  if (quiet > (call.asked ? ANSWER_MS : IDLE_MS) && (call.deaf || unclear(call))) return { call: { ...call, bye: 'unheard', quietAt: now }, say: 'cant_hear' };
  if (call.asked && quiet > ANSWER_MS) return { call: { ...call, bye: 'idle', quietAt: now }, say: 'hanging_up' };
  if (!call.asked && quiet > IDLE_MS) return { call: { ...call, asked: true, quietAt: now }, say: 'still_there' };
  return { call };
}

export type Mode = 'connect' | 'say' | 'hear' | 'wait' | 'work' | 'think' | 'deaf' | 'mute' | 'unclear' | 'listen' | 'quiet';

/** The one thing the window says the call is doing. */
export function modeOf(call: Call, turn: { working: boolean; waiting: boolean; stepping?: boolean }): Mode {
  if (!call.on) return 'connect';
  if (sounds(call)) return 'say';
  if (call.partial.trim()) return 'hear';
  if (turn.waiting) return 'wait';
  if (turn.working) return turn.stepping === false ? 'think' : 'work';
  if (call.deaf) return 'deaf';
  if (call.awaiting !== null) return 'think';
  if (call.muted) return 'mute';
  if (unclear(call)) return 'unclear';
  return call.asked ? 'quiet' : 'listen';
}

/** Whether all he said is a goodbye. Anything beside it ("the server hung up") goes to Arslan as every sentence does, and so
 *  does a question. */
export function isGoodbye(text: string): boolean {
  if (/[?\uff1f]/.test(text)) return false;
  let rest = text.toLowerCase().replace(/[\p{P}\p{S}]+/gu, ' ').replace(/\s+/g, ' ').trim();
  const longest = (words: string[]) => [...words].sort((a, b) => b.length - a.length);
  const latin = /[a-zà-ÿ]/;
  const cut = (words: string[], end: boolean): boolean => {
    for (const w of longest(words)) {
      if (end ? !rest.endsWith(w) : !rest.startsWith(w)) continue;
      const left = end ? rest.slice(0, -w.length) : rest.slice(w.length);
      if (latin.test(w) && left && (end ? !left.endsWith(' ') : !left.startsWith(' '))) continue;   // no part of a word
      rest = left.trim();
      return true;
    }
    return false;
  };
  if ([...rest].length > 30) return false;
  let found = false;
  while (rest && (cut(GOODBYES.bye, false) ? (found = true) : cut(GOODBYES.before, false) || (found && cut(GOODBYES.after, false))));
  return found && !rest;
}

/** What a reply holds that is not spoken: its code blocks and tables; all of it when a line was held back, whatever else it holds. */
export function unspoken(reply: string, held = false): string {
  if (held) return reply;
  const code = reply.match(/^(```|~~~)[^\n]*\n[\s\S]*?^\1\s*$/gm) ?? [];
  const tables = reply.replace(/^(```|~~~)[^\n]*\n[\s\S]*?^\1\s*$/gm, '').match(/(?:^\|.*\|[ \t]*(?:\n|$)){2,}/gm) ?? [];
  return [...code, ...tables].join('\n\n') || reply;
}
