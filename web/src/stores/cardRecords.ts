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
  /** Arrival order. */
  seq: number;
  /** Where it was last drawn: at its step (U1's row then says how it ended) or in the end block (its folded row is there). */
  placedAt?: "step" | "end";
}

/** The key U1's step rows use for a tool step: `call:<serial>` when the step carries Arslan's call serial, else `i:<index of the
 *  tool step in the turn>` (notes are not tool steps). Kept equal to U1's `stepKeyOf` (web/src/components/reply/stepSlot.tsx). */
export function stepKeyOf(steps: ToolStep[], index: number): string {
  const step = steps[index] as ToolStep & { call?: number };
  if (typeof step?.call === "number") return `call:${step.call}`;
  return `i:${steps.slice(0, index).filter((s) => s.kind !== "note").length}`;
}

/** The step a card that arrives now belongs to: the one tool step running, or null when there is not exactly one. */
export function runningStepKey(steps: ToolStep[]): string | null {
  const running = steps.flatMap((s, i) => (s.kind !== "note" && s.status === "running" ? [i] : []));
  return running.length === 1 ? stepKeyOf(steps, running[0]) : null;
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
  /** It ended. The first ending recorded stands: a `card_resolved` echoing an answer given here does not overwrite its scope. */
  ended: (callId: string, outcome: CardOutcome, extra?: { scopeText?: string; by?: string }) => void;
  reset: () => void;
}

export const useCardRecords = create<CardRecordsState>((set, get) => ({
  records: {},
  conversationId: undefined,
  setConversation: (id) => set({ conversationId: id }),
  arrived: (callId, at) => {
    if (!callId) return;
    const was = get().records[callId];
    if (was && !was.outcome) return;                     // the same card sent again (a replay): it stays where it is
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
  ended: (callId, outcome, extra) => {
    const r = get().records[callId];
    if (!r || r.outcome) return;                         // not a card of this window, or its end is already recorded
    set((s) => ({ records: { ...s.records, [callId]: { ...r, outcome, ...extra } } }));
  },
  reset: () => set({ records: {}, conversationId: undefined }),
}));
