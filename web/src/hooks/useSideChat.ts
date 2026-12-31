import { useCallback, useRef, useState } from "react";
import type { ArslanServerMessage, OpenedPage, PastedPicture } from "../api/client.types";
import { announceProactiveChange } from "../api/proactive";
import type { SentAttachments } from "../lib/lastSend";
import type { MessageAttachment, TurnFailure } from "../types";
import type { CameIn } from "../lib/cameIn";
import { cutBy, withStopped, type TurnStopped } from "../lib/turnStopped";
import { _cardV2, type PendingAction } from "../stores/arslanStore";
import { cardDrafts } from "../components/kit/cardLook";
import { useWorkbench, type SideEnd } from "../stores/workbenchStore";
import { useWebSocket } from "./useWebSocket";

/** An attachment as it is sent and stored: its name and, when not all of it was read, why. */
export interface AttachedEarlier { name: string; status?: string }
export interface SideLine {
  id: number; role: "user" | "arslan"; text: string; runId?: number; cancelled?: boolean | "interrupted"; textCut?: boolean; failed?: TurnFailure;
  /** What was attached to a message sent from here (this window's own previews); a stored one's names and saved pictures. */
  attachments?: MessageAttachment[]; attached?: AttachedEarlier[]; pasted?: PastedPicture[];
  /** The web pages opened for a reply. */
  pages?: OpenedPage[];
  /** Sent before the conversation's history came: not in it, so it is kept when it arrives. */
  ahead?: boolean;
}

type Frame = { type?: string; messages?: { message_id: number; role: string; content: string; turn_failed?: TurnFailure; turn_stopped?: TurnStopped; attached?: AttachedEarlier[]; pasted?: PastedPicture[]; opened_pages?: OpenedPage[] }[];
  run_id?: number; by?: TurnStopped["by"]; erased?: boolean; run_ids?: number[];
  message_id?: number | null; role?: string; content?: string; message?: string; opened_pages?: OpenedPage[] };

type ActionFrame = Extract<ArslanServerMessage, { type: "propose_action" }>;
type ResolvedFrame = Extract<ArslanServerMessage, { type: "card_resolved" }>;

let clientSeq = -1;

/**
 * SIDE-2: a side chat is a conversation of its own, so its tab talks to it over its own socket, as the main chat does
 * for its conversation (`/ws/arslan/{id}`, `user_message`). Only what a read-only side chat shows is kept: its messages
 * and the reply being streamed, and the cards its turn waits on (v0.1.69; before, it waited half an hour on a card nobody
 * saw). Its five tools raise one sort, `propose_action` (a file in another app's private data). They arrive over this
 * socket and are answered over it, so the main chat never draws one, and the tab opened again gets those that still wait
 * (the server sends them after the history). Nothing is sent but what `send` and `answer` are given.
 */
export function useSideChat(id: string) {
  const [lines, setLines] = useState<SideLine[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [cards, setCards] = useState<PendingAction[]>([]);
  const [heard, setHeard] = useState(false);
  // In the store: a card can end while its tab is closed or another is in front, and the tab says so when it is back.
  const ended = useWorkbench((s) => s.sideEnded[id]);
  const setEnded = useCallback((how: SideEnd | null) => useWorkbench.getState().setSideEnded(id, how), [id]);
  /** Whether it was heard how the last card to go ended; not when a new connection simply no longer brings it. */
  const endKnown = useRef(true);
  /** A card ended here or was told to: what was typed on it goes, and the others stay. */
  const over = useCallback((callId: string) => {
    endKnown.current = true;
    cardDrafts.delete(callId);
    setCards((prev) => prev.filter((p) => p.callId !== callId));
  }, []);
  const live = useRef<string | null>(null);
  const run = useRef<number | null>(null);           // whose frames `live` is made of
  /** Whether one of `lines` waits for the history that comes with the connection. */
  const aheadOfHistory = useRef(false);

  const onFrame = useCallback((raw: unknown) => {
    const f = raw as Frame;
    const end = (text: string | null, messageId: number | null | undefined, cut: Pick<SideLine, "cancelled" | "runId"> = {}, pages?: OpenedPage[]) => {
      live.current = run.current = null;
      setStreaming(null);
      setBusy(false);
      if (text) setLines((prev) => (messageId != null && prev.some((l) => l.id === messageId)
        || cut.cancelled && prev.some((l) => l.cancelled && l.runId === cut.runId) ? prev
        : [...prev, { id: messageId ?? clientSeq--, role: "arslan", text, ...cut, ...(pages?.length ? { pages } : {}) }]));
    };
    switch (f.type) {
      case "history":
        live.current = run.current = null;
        setStreaming(null);
        setBusy(aheadOfHistory.current);
        aheadOfHistory.current = false;
        setCards([]);      // those that still wait come right after
        endKnown.current = false;
        setHeard(true);
        setLines((prev) => [...withStopped((f.messages ?? []).filter((m) => m.role === "user" || m.role === "arslan"),
          (m): SideLine => ({ id: m.message_id, role: m.role as SideLine["role"], text: m.content,
            ...(m.turn_failed ? { failed: m.turn_failed } : {}),
            ...(m.role === "arslan" && m.opened_pages?.length ? { pages: m.opened_pages } : {}),
            ...(m.role === "user" && m.attached?.length ? { attached: m.attached } : {}),
            ...(m.role === "user" && m.pasted?.length ? { pasted: m.pasted } : {}) }),
          (cut): SideLine => ({ id: clientSeq--, role: "arslan", text: cut.text, runId: cut.run_id, cancelled: cutBy(cut.by), textCut: cut.cut }))
          .filter((l) => l.text || l.role === "user"),       // it shows no steps, so one that said nothing is nothing here
          ...prev.filter((l) => l.ahead).map(({ ahead: _, failed: __, ...l }) => l)]);
        break;
      case "message":
        if ((f.role === "user" || f.role === "arslan") && f.content && f.message_id != null)
          setLines((prev) => [...prev, { id: f.message_id!, role: f.role as SideLine["role"], text: f.content! }]);
        break;
      case "run_in_progress":
        run.current = f.run_id ?? null;
        setBusy(true);
        break;
      case "stream_start":
        live.current = "";
        run.current = f.run_id ?? null;
        setStreaming("");
        setBusy(true);
        break;
      case "stream_chunk":
        if (live.current == null) break;
        live.current += f.content ?? "";
        setStreaming(live.current);
        break;
      case "stream_end":
        end(live.current, f.message_id, {}, f.opened_pages);
        break;
      case "run_cancelled":
        if (run.current != null ? run.current !== f.run_id : live.current == null) break;     // another run's
        end((!f.erased && live.current) || null, f.message_id, { cancelled: cutBy(f.by), runId: f.run_id });
        break;
      case "run_erased":
        setLines((prev) => prev.filter((l) => !(l.cancelled && l.runId != null && f.run_ids?.includes(l.runId))));
        break;
      case "propose_action": {
        const c = raw as ActionFrame;
        const card: PendingAction = { callId: c.call_id, kind: c.kind, target: c.target, detail: c.detail,
          background: c.background === true, ..._cardV2(c), receivedAt: Date.now() };
        setEnded(null);
        setHeard(true);
        setCards((prev) => (prev.some((p) => p.callId === card.callId) ? prev.map((p) => (p.callId === card.callId ? card : p)) : [...prev, card]));
        break;
      }
      case "card_resolved": {
        const { call_id, outcome } = raw as ResolvedFrame;
        over(call_id);
        if (outcome === "expired") setEnded("expired");
        announceProactiveChange();
        break;
      }
      case "error":
        end(live.current, null);
        setLines((prev) => {
          const asked = prev.map((l) => l.role).lastIndexOf("user");
          return prev.map((l, i) => (i === asked ? { ...l, failed: { outcome: "failed", reason: f.message ?? "" } } : l));
        });
        break;
    }
  }, [setEnded, over]);

  const { send: wsSend, reconnecting } = useWebSocket(`/ws/arslan/${id}`, onFrame);
  const send = useCallback((content: string, cameIn?: CameIn, attached?: SentAttachments) => {
    if (!content.trim()) return;
    const line = clientSeq--;
    setLines((prev) => [...prev, { id: line, role: "user", text: content,
      ...(attached?.display?.length ? { attachments: attached.display } : {}) }]);
    setBusy(true);
    setEnded(null);
    // The main chat's fields (App's `user_message`), each left out when there is nothing for it.
    const sent = wsSend({ type: "user_message", content, ...(attached?.context ? { attached_context: attached.context } : {}),
      ...(attached?.display?.length ? { attached: attached.display.map((a) => ({ name: a.name, ...(a.extractionStatus ? { status: a.extractionStatus } : {}) })) } : {}),
      ...(attached?.images?.length ? { images: attached.images } : {}), ...cameIn });
    if (sent === false) {
      aheadOfHistory.current = true;
      setLines((prev) => prev.map((l) => (l.id === line ? { ...l, ahead: true } : l)));
    }
  }, [wsSend, setEnded]);

  /** The person's answer to one of `cards`, which leaves with it. */
  const answer = useCallback((callId: string, frame: Record<string, unknown>) => {
    wsSend({ ...frame, call_id: callId });
    over(callId);
    announceProactiveChange();
  }, [wsSend, over]);
  /** A card whose time is up: the server says nothing to the window that asked, so it leaves by its own clock. That it ran out is
   *  known only if nothing was missed: not while the connection is away, nor when the clock itself comes late (the Mac slept). */
  const expire = useCallback((callId: string, late: boolean) => {
    over(callId);
    setEnded(late || reconnecting ? "gone" : "expired");
  }, [over, setEnded, reconnecting]);
  const dismissEnded = useCallback(() => setEnded(null), [setEnded]);

  return { lines, streaming, busy, send, heard, cards, endKnown, answer, ended: cards.length ? undefined : ended, expire, dismissEnded };
}
