import { create } from "zustand";
import type { ToolStep } from "../api/client.types";

/**
 * 0.1.66-final (spec D1, D6): where each of the Mac window's cards sits, and how it ended.
 *
 * D1: a card whose call is a step of the open conversation is drawn at that step. Card frames carry no step id (their call id is
 * a fresh uuid, server/services/command_confirm.py), so the window binds a card to the step that is running when it arrives, and
 * only when that is certain: one tool step running, and the card is the window's own (not a background job's, not a
 * sub-session's). Anything else — none running, several running (a parallel batch), a job — has no step here and is drawn at
 * the end of the conversation. Never a guessed step.
 *
 * D6: after the answer the card folds into one row where it stood, saying what was chosen. The row is read from what was
 * recorded here when it ended: the answer given in this window (with its scope's words), or the server's `card_resolved`
 * (`outcome`, and `by: "phone"` for "confirmed on the phone"). Never from model text.
 */
export type CardOutcome = "approved" | "declined" | "expired";

export interface CardRecord {
  callId: string;
  /** The step the card was drawn at (D1), when it had one. */
  stepKey?: string;
  /** The conversation open when the card arrived: its folded row stays in that conversation. */
  conversationId?: string;
  /** The card's title as it was drawn, for the folded row. */
  title?: string;
  /** A background job asked (the end block's tag). */
  background?: boolean;
  outcome?: CardOutcome;
  /** The scope's words as the card showed them, for a yes given here. */
  scopeText?: string;
  /** Who answered, when the server said (`card_resolved.by`). */
  by?: string;
  /** The end recorded is the server's. */
  fromServer?: boolean;
  /** Arrival order. */
  seq: number;
  /** It left this window with no end known here (a reconnect's replay no longer lists it, another conversation was opened):
   *  not waiting any more, and no folded row. Sent again, it waits again. */
  gone?: boolean;
  /** Where it was last drawn: at its step (U1's row then says how it ended) or in the end block (its folded row is there). */
  placedAt?: "step" | "end";
}

/** A step's key: its run, then `call:<serial>` when the step carries Arslan's call serial, else `i:<index of the tool step in the
 *  turn>` (notes are not tool steps). With the run in it, an older reply's first step never takes a card of the live turn, and a
 *  serial that starts again (a server restart) is another run. U1's step rows must use the same key (`stepKeyOf`). */
export function stepKeyOf(steps: ToolStep[], index: number, runId: number | null | undefined): string {
  const step = steps[index] as ToolStep & { call?: number };
  const run = runId ?? "live";
  if (typeof step?.call === "number") return `${run}/call:${step.call}`;
  return `${run}/i:${steps.slice(0, index).filter((s) => s.kind !== "note").length}`;
}

/** The index of the step a card was bound to, by the key it was bound with (its run part as it was then: a run named after the
 *  card arrived does not lose the step), or -1. */
export function stepAtKey(steps: ToolStep[], key: string): number {
  const run = key.slice(0, key.lastIndexOf("/"));
  let toolIndex = -1;
  const keyOf = (s: ToolStep & { call?: number }, i: number) => (typeof s.call === "number" ? `${run}/call:${s.call}` : `${run}/i:${i}`);
  return steps.findIndex((s) => s.kind !== "note" && keyOf(s, ++toolIndex) === key);
}

/** The step a card that arrives now belongs to: exactly one tool step running, or null (never a guess between several). */
export function soleRunningStepKey(steps: ToolStep[], runId: number | null | undefined): string | null {
  const running = steps.flatMap((s, i) => (s.kind !== "note" && s.status === "running" ? [i] : []));
  return running.length === 1 ? stepKeyOf(steps, running[0], runId) : null;
}

let _seq = 0;

interface CardRecordsState {
  records: Record<string, CardRecord>;
  /** The conversation the window has open (ConversationStage sets it). */
  conversationId?: string;
  setConversation: (id: string | undefined) => void;
  /** A card arrived: where it sits. `stepKey` only for a card of this window's own turn. */
  arrived: (callId: string, at: { stepKey?: string | null; background?: boolean }) => void;
  placed: (callId: string, at: "step" | "end") => void;
  /** The card was drawn with this title. */
  titled: (callId: string, title: string) => void;
  /** It ended. The server's `card_resolved` is the authority: it overrides an end recorded here (an answer here, then the island's
   *  No that won), keeping the scope's words only when it says the same. An answer recorded here after the server's is ignored. */
  ended: (callId: string, outcome: CardOutcome, extra?: { scopeText?: string; by?: string }, fromServer?: boolean) => void;
  /** These left this window with no end known here. */
  gone: (callIds: string[]) => void;
  reset: () => void;
}

export const useCardRecords = create<CardRecordsState>((set, get) => ({
  records: {},
  conversationId: undefined,
  setConversation: (id) => set({ conversationId: id }),
  arrived: (callId, at) => {
    if (!callId) return;
    const was = get().records[callId];
    if (was && !was.outcome) {                           // the same card sent again (a replay): it stays where it is, waiting
      if (was.gone) set((s) => ({ records: { ...s.records, [callId]: { ...was, gone: false } } }));
      return;
    }
    set((s) => ({ records: { ...s.records, [callId]: {
      callId, seq: ++_seq, conversationId: s.conversationId,
      ...(at.stepKey && !at.background ? { stepKey: at.stepKey } : {}),
      ...(at.background ? { background: true } : {}),
    } } }));
  },
  placed: (callId, at) => {
    const r = get().records[callId];
    if (r && r.placedAt !== at) set((s) => ({ records: { ...s.records, [callId]: { ...r, placedAt: at } } }));
  },
  titled: (callId, title) => {
    const r = get().records[callId];
    if (r && r.title !== title) set((s) => ({ records: { ...s.records, [callId]: { ...r, title } } }));
  },
  ended: (callId, outcome, extra, fromServer) => {
    const r = get().records[callId];
    if (!r || (r.outcome && (!fromServer || r.fromServer))) return;   // not this window's card, or its end is settled
    const keep = r.outcome === outcome ? { scopeText: r.scopeText } : { scopeText: undefined };
    set((s) => ({ records: { ...s.records, [callId]: { ...r, ...(fromServer ? keep : {}), outcome, gone: false, fromServer: !!fromServer, ...extra } } }));
  },
  gone: (callIds) => {
    const records = get().records;
    const hit = callIds.filter((id) => records[id] && !records[id].outcome && !records[id].gone);
    if (!hit.length) return;
    set((s) => ({ records: { ...s.records, ...Object.fromEntries(hit.map((id) => [id, { ...s.records[id], gone: true }])) } }));
  },
  reset: () => set({ records: {}, conversationId: undefined }),
}));
