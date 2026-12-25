import { useCallback, useRef, useState } from "react";
import type { ArslanServerMessage } from "../api/client.types";
import { announceProactiveChange } from "../api/proactive";
import type { TurnFailure } from "../types";
import type { CameIn } from "../lib/cameIn";
import { _cardV2, type PendingAction } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";
import { useWebSocket } from "./useWebSocket";

export interface SideLine { id: number; role: "user" | "arslan"; text: string; cancelled?: boolean; failed?: TurnFailure }

type Frame = { type?: string; messages?: { message_id: number; role: string; content: string; turn_failed?: TurnFailure }[];
  message_id?: number | null; role?: string; content?: string; message?: string };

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
  // In the store: a card can run out while its tab is closed or another is in front, and the tab says so when it is back.
  const expired = useWorkbench((s) => !!s.sideExpired[id]);
  const setExpired = useCallback((on: boolean) => useWorkbench.getState().setSideExpired(id, on), [id]);
  const live = useRef<string | null>(null);

  const onFrame = useCallback((raw: unknown) => {
    const f = raw as Frame;
    const end = (text: string | null, messageId: number | null | undefined, cancelled = false) => {
      live.current = null;
      setStreaming(null);
      setBusy(false);
      if (text) setLines((prev) => (messageId != null && prev.some((l) => l.id === messageId) ? prev
        : [...prev, { id: messageId ?? clientSeq--, role: "arslan", text, ...(cancelled ? { cancelled } : {}) }]));
    };
    switch (f.type) {
      case "history":
        live.current = null;
        setStreaming(null);
        setBusy(false);
        setCards([]);      // those that still wait come right after
        setHeard(true);
        setLines((f.messages ?? []).filter((m) => m.role === "user" || m.role === "arslan")
          .map((m) => ({ id: m.message_id, role: m.role as SideLine["role"], text: m.content,
            ...(m.turn_failed ? { failed: m.turn_failed } : {}) })));
        break;
      case "message":
        if ((f.role === "user" || f.role === "arslan") && f.content && f.message_id != null)
          setLines((prev) => [...prev, { id: f.message_id!, role: f.role as SideLine["role"], text: f.content! }]);
        break;
      case "run_in_progress":
        setBusy(true);
        break;
      case "stream_start":
        live.current = "";
        setStreaming("");
        setBusy(true);
        break;
      case "stream_chunk":
        if (live.current == null) break;
        live.current += f.content ?? "";
        setStreaming(live.current);
        break;
      case "stream_end":
        end(live.current, f.message_id);
        break;
      case "run_cancelled":
        end(live.current || null, f.message_id, true);
        break;
      case "propose_action": {
        const c = raw as ActionFrame;
        const card: PendingAction = { callId: c.call_id, kind: c.kind, target: c.target, detail: c.detail,
          background: c.background === true, ..._cardV2(c), receivedAt: Date.now() };
        setExpired(false);
        setHeard(true);
        setCards((prev) => (prev.some((p) => p.callId === card.callId) ? prev.map((p) => (p.callId === card.callId ? card : p)) : [...prev, card]));
        break;
      }
      case "card_resolved": {
        const { call_id, outcome } = raw as ResolvedFrame;
        setCards((prev) => prev.filter((p) => p.callId !== call_id));
        if (outcome === "expired") setExpired(true);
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
  }, [setExpired]);

  const { send: wsSend } = useWebSocket(`/ws/arslan/${id}`, onFrame);
  const send = useCallback((content: string, cameIn?: CameIn) => {
    if (!content.trim()) return;
    setLines((prev) => [...prev, { id: clientSeq--, role: "user", text: content }]);
    setBusy(true);
    setExpired(false);
    wsSend({ type: "user_message", content, ...cameIn });
  }, [wsSend, setExpired]);

  /** The person's answer to one of `cards`, which leaves with it. */
  const answer = useCallback((callId: string, frame: Record<string, unknown>) => {
    wsSend({ ...frame, call_id: callId });
    setCards((prev) => prev.filter((p) => p.callId !== callId));
    announceProactiveChange();
  }, [wsSend]);
  /** A card whose time is up: the server says nothing to the window that asked, so it leaves by its own clock. */
  const expire = useCallback((callId: string) => {
    setCards((prev) => prev.filter((p) => p.callId !== callId));
    setExpired(true);
  }, [setExpired]);
  const dismissExpired = useCallback(() => setExpired(false), [setExpired]);

  return { lines, streaming, busy, send, heard, cards, answer, expired: expired && !cards.length, expire, dismissExpired };
}
