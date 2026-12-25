import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";

/** 0.1.61 §A4: how long after the card on top of an AskQueue changes — the one before it was answered, resolved elsewhere, ran out
 *  or was paged away, or none was there — nothing can answer the one that comes up. A double-click, or a second ⌘⏎, aimed at the card
 *  that just left must never land, unread, on the one that moved up under the pointer (a double-click confirmed `echo harmless` and
 *  `rm -rf ~/Documents`), nor on one that comes up a moment later in the slot it left empty (the next command of a turn is proposed as
 *  soon as the first ran). And a card that comes up where NONE was is not for a click aimed at what was there (final review, I3): the
 *  chat's slot opens over the message list whenever a job or a turn asks, not because of the person's click, so a click on a link, a
 *  copy button or a job's card in the last messages must never land on Run. */
export const ANSWER_GUARD_MS = 500;

/** What remembers which card is on top, and that a card has just left it. */
export interface AnswerGuardState {
  /** The card now on top (its key), or null when there is none. A change of it — a card left, or one came up where none was — holds answers.
   *  `place`: which list of cards says so. Each has its own top, so an empty list beside a card says nothing about that card. */
  shown(key: string | null, place?: object): void;
  /** Hold answers for the guard time from now: a card that first comes up where something else was showing (the island's overview) is not for the click aimed at it. */
  hold(): void;
  /** Whether an answer must be ignored right now. */
  held(): boolean;
  /** Told when the hold starts and when it ends, so the cards can show it. Returns the way to stop being told. */
  subscribe(listener: () => void): () => void;
}

/** A clock that never goes back. The wall clock can (the system corrects it, the Mac wakes), and a guard that went by it would hold every
 *  answer until the wall clock had caught up. */
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());

/** The one list of a guard that is told of no other. */
const ONLY = {};

export function makeAnswerGuard(): AnswerGuardState & { /** For tests only: no card and no hold, as in a window just opened. */ reset(): void } {
  const tops = new Map<object, string>();
  let until = 0;
  let ends: ReturnType<typeof setTimeout> | undefined;
  const listeners = new Set<() => void>();
  const tell = () => listeners.forEach((listener) => listener());
  // The end of the hold. A timer may fire a hair before the clock says the time is up: then it waits the hair out, so a card is never left looking held.
  const finish = () => {
    const left = until - now();
    if (left > 0) ends = setTimeout(finish, left + 1);
    else tell();
  };
  const arm = () => {
    until = now() + ANSWER_GUARD_MS;
    clearTimeout(ends);
    ends = setTimeout(finish, ANSWER_GUARD_MS);
    tell();
  };
  return {
    hold: arm,
    reset() { tops.clear(); until = 0; clearTimeout(ends); },
    shown(key, place = ONLY) {
      // The card on top changed — one left, or one came up where none was (a card that appears under the pointer of a click aimed at
      // what was there is not for that click either: the slot opens over the message list whenever a job or a turn asks): the one on
      // top now, or in a moment, is held. The same card again is no change.
      if (key !== (tops.get(place) ?? null)) arm();
      if (key === null) tops.delete(place); else tops.set(place, key);
    },
    // Never longer than one hold: the window's guard outlives whatever set its clock (a test's own clock starts again at nought).
    held: () => { const left = until - now(); return left > 0 && left <= ANSWER_GUARD_MS; },
    subscribe(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
}

const GuardContext = createContext<AnswerGuardState | null>(null);

/**
 * The window's one guard. ⌘⏎ and Esc belong to one card of the whole window (kit/layers.ts), and pass to another the moment that
 * card leaves, wherever the other one is: a side chat's card answered, and the second press said yes to the main chat's (the review
 * of #1547). So every place in the window that draws a waiting card (ConversationStage, a side chat's SideCards) takes this one, and
 * none makes a guard of its own.
 */
export const windowGuard = makeAnswerGuard();

/** Provides a guard to the queues and cards below it. The owner of a slot that is empty between cards (AskSlot, the Inbox) provides one
 *  above its queue, which is not on screen while nothing waits and so could not remember that a card has just left. */
export const AnswerGuardScope = GuardContext.Provider;

/** A guard of one's own, for whoever provides a scope. */
export const useAnswerGuardState = (): AnswerGuardState => useState(makeAnswerGuard)[0];

/** For an AskQueue: the guard of the scope above it, or, with none, one of its own — built only then, once, and kept. */
export function useQueueGuard(build: () => AnswerGuardState = makeAnswerGuard): AnswerGuardState {
  const above = useContext(GuardContext);
  const own = useRef<AnswerGuardState | null>(null);
  if (above) return above;
  return (own.current ??= build());
}

/** The guard of the scope above, or null outside one. */
export const useScopeGuard = (): AnswerGuardState | null => useContext(GuardContext);

/** Two guards as one: held while either holds, and telling whoever listens when either starts or ends a hold. A hold asked of it goes to
 *  the first, the scope's, so a list that changes still holds the slot's card; the second is a list's own (a scroll, below). */
export function eitherGuard(scope: AnswerGuardState, own: AnswerGuardState): AnswerGuardState {
  return {
    shown: scope.shown,
    hold: scope.hold,
    held: () => scope.held() || own.held(),
    subscribe(listener) {
      const fromScope = scope.subscribe(listener);
      const fromOwn = own.subscribe(listener);
      return () => { fromScope(); fromOwn(); };
    },
  };
}

/** INB5b: a list in the conversation (the away entries on top, a stopped job's card at the end) moves under a still pointer when the
 *  conversation scrolls, as when a reply streams in while it is stuck to the bottom. That holds the list's own answers for the guard
 *  time, on `own`: a guard of the list's, not the scope's, since the slot's card floats and does not move. A scroll of the list, or of
 *  anything around it, counts. So does a change in the size of the content the list sits in (its parent, the conversation's
 *  messages): a reply growing above the card moves it with no scroll at all, in a conversation too short to scroll or one scrolled
 *  up (#611 review, 1). */
export function useScrollHold(ref: { current: HTMLElement | null }, own: AnswerGuardState): void {
  useEffect(() => {
    const onScroll = (e: Event) => {
      const list = ref.current;
      if (list && e.target instanceof Node && (e.target.contains(list) || list.contains(e.target))) own.hold();
    };
    document.addEventListener("scroll", onScroll, true);
    return () => document.removeEventListener("scroll", onScroll, true);
  }, [ref, own]);
  // The list may render after the hook first runs (it waits for its rows), so the content is (re)watched after each render once
  // the list is there, and whenever the list moves to other content.
  const watched = useRef<{ content: Element | null; observer: ResizeObserver | null }>({ content: null, observer: null });
  useEffect(() => {
    const content = ref.current?.parentElement ?? null;
    if (content === watched.current.content) return;
    watched.current.observer?.disconnect();
    let first = true;                                  // an observer reports once on observe: that is not a move
    const observer = content && typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => { if (first) first = false; else own.hold(); }) : null;
    if (content) observer?.observe(content);
    watched.current = { content, observer };
  });
  useEffect(() => () => { watched.current.observer?.disconnect(); }, []);
}

/** For a card's doors: whether an answer (a click on Allow, No or a scope, ⌘⏎, Esc, a note) must be ignored right now. A card
 *  drawn where nobody provided a guard goes by the window's: one put in a new place is never without a hold (a plan on a project's page was). */
export function useAnswerGuard(): () => boolean {
  return (useContext(GuardContext) ?? windowGuard).held;
}

/** For a card's looks: whether that hold is on, so Allow and No can show it. It starts and ends on its own. */
export function useAnswerHeld(): boolean {
  const guard = useContext(GuardContext) ?? windowGuard;
  return useSyncExternalStore(guard.subscribe, guard.held, guard.held);
}
