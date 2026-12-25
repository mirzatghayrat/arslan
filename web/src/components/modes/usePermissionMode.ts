import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { permissionModeApi, type ChoosableMode, type ModeState } from "../../api/permissionMode";
import { useArslanStore } from "../../stores/arslanStore";
import { useSettingsStore } from "../../stores/settingsStore";
import { asMode, isSideChat } from "./modes";

/**
 * S5a: one conversation's permission mode, for the pill and the strip above the composer. The server says when undo is off
 * or back (#1266) and when it knows better whether the sandbox starts here, both with `permission_mode_changed`; for the
 * rest the window asks again: on a conversation switch, when a turn ends, when this window's settings change what the
 * fallback reads, and when the window comes back into view. No polling.
 */
export function usePermissionMode(conversationId: string) {
  // Each answer is kept with the conversation it is for, so the first render after a switch already shows nothing of
  // the last one (no effect has to clear it first).
  const [held, setHeld] = useState<{ id: string; state: ModeState } | null>(null);
  const [failedFor, setFailedFor] = useState<string | null>(null);
  const state = held?.id === conversationId ? held.state : null;
  const saveFailed = failedFor === conversationId;
  // The conversation open now: a PUT or a POST that answers after a switch is dropped, not shown on the next one.
  const open = useRef(conversationId);
  useLayoutEffect(() => { open.current = conversationId; }, [conversationId]);
  // SIDE-1: a side chat runs in its parent's mode and never sets one (the server answers 422).
  const inherited = isSideChat(conversationId);
  // Each stored change counts here, so the answer to a GET asked before it is dropped, not shown over it.
  const changes = useRef(0);
  const [asks, setAsks] = useState(0);
  const askAgain = useCallback(() => setAsks((n) => n + 1), []);
  const defaultMode = asMode(useSettingsStore((s) => s.settings?.default_permission_mode));
  const settingsKey = useSettingsStore((s) =>
    `${s.settings?.terminal_sandbox_enabled}|${s.settings?.workspace_dir}|${s.settings?.default_permission_mode}`);

  useEffect(() => {
    let alive = true;
    const asked = changes.current;
    Promise.resolve().then(() => permissionModeApi.get(conversationId))
      .then((r) => { if (alive && changes.current === asked) setHeld({ id: conversationId, state: r }); })
      .catch(() => {});
    return () => { alive = false; };
  }, [conversationId, settingsKey, asks]);

  const streaming = useArslanStore((s) => s.streaming);
  const wasStreaming = useRef(streaming);
  useEffect(() => {
    if (wasStreaming.current && !streaming) askAgain();
    wasStreaming.current = streaming;
  }, [streaming, askAgain]);

  // #1266 (audit P2 on #1270): the server says mid-turn that undo is off (or back), before the change it learnt it for;
  // shown at once, then asked again so the rest of the state is the server's.
  const pushed = useArslanStore((s) => s.undoOffPush);
  const seen = useRef(pushed?.n ?? 0);
  useEffect(() => {
    if (!pushed || pushed.n === seen.current) return;
    seen.current = pushed.n;
    setHeld((h) => (h && h.id === conversationId ? { id: h.id, state: { ...h.state, undo_off: pushed.undoOff } } : h));
    askAgain();
  }, [pushed, conversationId, askAgain]);

  useEffect(() => {
    const onVisible = () => { if (document.visibilityState === "visible") askAgain(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [askAgain]);

  /** A PUT's or a POST's answer for `id`; once another conversation is open it is dropped and drops no GET. */
  const stored = (id: string, r: ModeState) => {
    if (open.current !== id) return;
    changes.current += 1;
    setHeld({ id, state: r });
  };
  const failed = (id: string) => { if (open.current === id) setFailedFor(id); };

  const pick = useCallback(async (mode: ChoosableMode) => {
    if (inherited) return;
    const id = conversationId;
    setFailedFor(null);
    try {
      stored(id, await permissionModeApi.set(id, mode));
    } catch {
      failed(id);
    }
  }, [conversationId, inherited]);

  const start = useCallback(async () => {
    if (inherited) return;
    const id = conversationId;
    setFailedFor(null);
    try {
      stored(id, await permissionModeApi.start(id));
    } catch (e) {
      // 409: another window already pressed Start; show what the server has now.
      if ((e as { status?: number }).status !== 409) failed(id);
      else if (open.current === id) askAgain();
    }
  }, [conversationId, inherited, askAgain]);

  return { state, defaultMode, saveFailed, inherited, pick, start };
}

export type PermissionModeControl = ReturnType<typeof usePermissionMode>;
