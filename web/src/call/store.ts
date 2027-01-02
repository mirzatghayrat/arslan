/**
 * The call this window is in: one at a time, with the conversation it was started in. It outlives the conversation's own
 * components, so that opening the settings does not end it. What it means is in `machine.ts`; here is what leaves the
 * page: the commands to the shell, his sentences, and the app's fixed lines.
 */
import { create } from 'zustand';
import { api, request } from '../api/client';
import { EXPIRE_GRACE_MS, expires } from '../lib/cardExpiry';
import { shellAvailable, speechServer, subscribeCall, tellCall } from '../lib/shell';
import { parseLine } from '../lib/voiceLine';
import { useArslanStore, type ArslanState } from '../stores/arslanStore';
import { begun, onLine, onTick, type Call, type Sentence, type Why } from './machine';

/** Said in this browser tab only: a page that loads again finds it and can say that the call is over. */
const MARK = 'arslan.call';
const PLACE = 'arslan.callPlace';

export interface CallStart { conversationId: string; locale: string; silenceMs: number }
/** The call fills the window, or stays in the conversation. */
export type Place = 'window' | 'chat';

interface CallState {
  call: Call | null;
  /** The last call, when something else than he ended it. */
  ended: { conversationId: string; why: Why } | null;
  place: Place;
  /** The work that a sentence of this call began: "Misheard, stop" stops this and nothing else. */
  run: number | null;
  start: (of: CallStart) => Promise<void>;
  hangUp: (why?: Why | null) => void;
  mute: (muted: boolean) => void;
  stopSpeaking: () => void;
  /** What became of "Misheard, stop" for this sentence. `dropped`: nothing had read it yet, so it is gone and the work goes on. */
  wrong: (how: 'over' | 'failed' | 'dropped', n: number) => void;
  /** Leave awaiting immediately when the active turn was explicitly stopped or aborted. */
  clearAwaiting: () => void;
  setPlace: (place: Place) => void;
  forget: () => void;
}

/** How loud he and Arslan are now. Ten times a second, so no part of the state: only the drawings read it. */
export const loud = { his: 0, its: 0 };

/** Sends one of his sentences as his message. The window sets it, since it knows which conversation is open. */
let send: (said: Sentence) => void = () => {};
export const callSends = (to: (said: Sentence) => void) => { send = to; };

const tell = (command: string, refused = () => { /* the call is over: `ended` says so */ }) => { if (shellAvailable()) void tellCall(command).catch(refused); };
/** The shell's word for a call that began behind a closed window (voice.rs, `CLOSED`). */
const CLOSED = 'the window is closed';

let listening: Promise<unknown> | null = null;
let clock: ReturnType<typeof setInterval> | undefined;
/** The newest call's number, and its helper's end once that call is over: the next one waits a moment for it, so that two do not
 *  hold the microphone. What a slower one still says has its own number, and touches no other call. */
let newest = 0;
let last: Promise<void> = Promise.resolve();
let gone = () => {};

const cards = (s: ArslanState): { callId: string; receivedAt?: number; expiresAt?: number }[] => [...s.pendingActions,
  ...s.pendingCommands, ...s.pendingSchedules, ...s.pendingWorkspaceWrites, ...s.pendingCapabilities, ...s.pendingEnrollNodes];
/** A card waits for him. */
export const waits = (s: ArslanState) => cards(s).length > 0;
/** A machine to enrol, whose time is up. The server closes every other card, and says so: its wait stands still while the Mac sleeps,
 *  and the clock here doesn't. This kind it never closes, and only the conversation's own page would take it away. */
function dropRunOut() {
  const s = useArslanStore.getState();
  for (const c of s.pendingEnrollNodes) if ((expires(c) ?? Infinity) + EXPIRE_GRACE_MS <= Date.now()) s.expireCard(c.callId);
}

/** Something is being done, or waits for him: then nobody has to speak. */
function busy(): boolean {
  const s = useArslanStore.getState();
  // Not `pending`: a message that the connection lost keeps it, and nothing would ever end the call.
  return s.thinking || s.streaming || s.queued || waits(s)
    || Object.values(s.jobs).some((j) => j.phase !== 'finished' && j.goalState?.status !== 'not_started');
}

function sayLine(conversation: string, line: 'still_there' | 'hanging_up' | 'cant_hear' | 'goodbye') {
  // Without it the call still ends, by the clock.
  void request('/voice/line', { method: 'POST', body: JSON.stringify({ conversation, line }) }).catch(() => {});
}

function read(name: string, from: () => Storage): string | null {
  try { return from().getItem(name); } catch { return null; }
}
function keep(name: string, value: string | null, to: () => Storage) {
  try { if (value === null) to().removeItem(name); else to().setItem(name, value); } catch { /* a private window */ }
}

export const useCall = create<CallState>((set, get) => {
  const over = (why: Why | null) => {
    const call = get().call;
    if (!call) return;
    clearInterval(clock);
    loud.his = loud.its = 0;
    keep(MARK, null, () => sessionStorage);
    set({ call: null, ended: why && { conversationId: call.conversationId, why } });
    last = new Promise((resolve) => { gone = resolve; setTimeout(resolve, 1500); });
    tell('voice_conversation_stop');
  };

  const hear = (payload: string) => {
    const line = parseLine(payload);
    if (!line) return;
    const call = get().call;
    if (line.t === 'ended' && (!call || line.call !== call.id)) gone();
    if (!call || line.call !== call.id) return;
    if (line.t === 'level') {
      loud.his = Math.min(1, (line.peak ?? 0) * 3);              // left out while he is not listened to
      loud.its = Math.min(1, (line.out ?? 0) * 3);
      return;
    }
    const step = onLine(call, line, Date.now());
    if ('end' in step) return over(step.end);
    set({ call: step.call });
    if (step.send) send(step.send);
    if (step.bye) sayLine(call.conversationId, 'goodbye');
  };

  const tick = () => {
    const call = get().call;
    if (!call) return;
    dropRunOut();
    const step = onTick(call, busy(), Date.now());
    if ('end' in step) return over(step.end);
    if (step.call !== call) set({ call: step.call });
    if (step.say) sayLine(call.conversationId, step.say);
  };

  // Whose work it is says the server, by the number of the sentence that began it. A sentence that joined running work begins none.
  // Also leave `awaiting` immediately when a turn is cancelled or fails with an error (no audio will follow).
  useArslanStore.subscribe((s, before) => {
    const call = get().call;
    if (!call) return;
    if (call.awaiting !== null && (s.turnAbortedSeq !== before.turnAbortedSeq || (Boolean(s.error) && s.error !== before.error))) {
      set({ call: { ...call, awaiting: null, awaitingIdleAt: null } });
    }
    const run = s.activeRunId;
    if (run == null || run === before.activeRunId || run === get().run) return;
    void api.getRun(run).then((of) => {
      const now = get().call;
      if (now?.id !== call.id || useArslanStore.getState().activeRunId !== run) return;
      if (now.his.some(({ n }) => n === of.run.sentence)) set({ run });          // the window compares it with the run that works
    }).catch(() => { /* not known: no button. The conversation's own stop is there */ });
  });

  const cut = read(MARK, () => sessionStorage);
  keep(MARK, null, () => sessionStorage);
  return {
    call: null,
    ended: cut ? { conversationId: cut, why: 'page' } : null,
    place: read(PLACE, () => localStorage) === 'chat' ? 'chat' : 'window',
    run: null,

    start: async ({ conversationId, locale, silenceMs }) => {
      if (get().call) return;
      newest = Math.max(newest + 1, Date.now());
      const call = begun(conversationId, Date.now(), newest);
      set({ call, ended: null, run: null });
      const mine = () => get().call?.id === call.id;
      try {
        await last;
        if (!shellAvailable()) throw new Error('not in the app');
        await (listening ??= subscribeCall(hear).catch((e) => { listening = null; throw e; }));
        // Before the call has its voice macOS may ask him about a speech server of his own, if that could speak in this call.
        // Without an answer the call has another.
        await api.defaultVoiceSpeaks(locale).then((could) => (could ? speechServer('call') : null))
          .catch(() => { /* the server doesn't say, or his answer was not kept */ });
        if (!mine()) return;                                       // he hung up meanwhile
        keep(MARK, conversationId, () => sessionStorage);
        clock = setInterval(tick, 1000);
        await tellCall('voice_conversation_start', { locale, silenceMs, conversation: conversationId, call: call.id });
        if (!get().call) tell('voice_conversation_stop');          // he hung up before there was anything to stop
      } catch (e) {
        console.error('[call] it did not start', e);
        if (mine()) over(e === CLOSED ? 'window' : 'broken');
      }
    },
    hangUp: (why = null) => over(why),
    mute: (muted) => {
      const call = get().call;
      if (!call?.on) return;
      set({ call: { ...call, muted, partial: '' } });
      tell(muted ? 'voice_mute' : 'voice_unmute', () => {             // refused, during an update check say: then it is as it was
        const now = get().call;
        if (now?.id === call.id) set({ call: { ...now, muted: !muted } });
      });
    },
    stopSpeaking: () => { if (get().call?.speaking) tell('voice_stop_speaking'); },
    wrong: (how, n) => {
      const call = get().call;
      if (!call) return;
      if (how !== 'dropped') {
        return set({ call: { ...call, wrong: how, ...(how === 'over' && !busy() ? { awaiting: null, awaitingIdleAt: null } : {}) } });
      }
      set({ call: { ...call, his: call.his.filter((said) => said.n !== n), wrong: null, ...(busy() ? {} : { awaiting: null, awaitingIdleAt: null }) } });
    },
    clearAwaiting: () => {
      const call = get().call;
      if (call && call.awaiting !== null) set({ call: { ...call, awaiting: null, awaitingIdleAt: null } });
    },
    setPlace: (place) => { keep(PLACE, place, () => localStorage); set({ place }); },
    forget: () => { if (get().ended) set({ ended: null }); },
  };
});
