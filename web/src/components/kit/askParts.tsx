import { useContext, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { appleScriptRisk } from "../../lib/scriptRisk";
import { useAnswerGuard } from "./guard";
import { ChosenScopeContext, cardDrafts, useCardLook } from "./cardLook";
import { isolate } from "../../lib/outsideText";
import { VERBATIM } from "../ComposerInput";

/** A context line's icon, sized like the mock (15px, secondary label colour). */
export const lineIcon = (Icon: (p: { className?: string; "aria-hidden"?: boolean }) => ReactNode) =>
  <Icon className="h-[15px] w-[15px] shrink-0" aria-hidden />;

/** "这段脚本会删除东西（第 2 行：delete）· 以代码为准", from the code, or null when it only reads. */
export function scriptRiskLine(code: string, t: TFunction): string | null {
  const r = appleScriptRisk(code);
  if (!r) return null;
  if (!r.effects.length) return t("kit.riskUnknown");
  return t("kit.riskLine", {
    what: r.effects.map((e) => t(`kit.risk.${e}`)).join(t("kit.riskJoin")),
    lines: r.lines.join(", "), words: r.words.join(", "),
  });
}

/** The same in the conversation: every effect with its own lines, and, whatever else was found, that part of the script can't be
 *  read. An unmarked line is never said to be harmless. */
export function scriptSentences(code: string, t: TFunction): string | null {
  const r = appleScriptRisk(code);
  if (!r) return null;
  const at = r.effects.map((e) => t("cards.script.at", {
    what: t(`kit.risk.${e}`), lines: r.found.filter((f) => f.effect === e).map((f) => f.line).join(", ") }));
  return [at.length ? t("cards.script.will", { what: at.join(t("kit.riskJoin")) }) : "",
          r.unknown ? t(at.length ? "cards.script.also" : "kit.riskUnknown") : ""].filter(Boolean).join(t("cards.stop")) + t("cards.end");
}

/** Fingerprints of another machine, for a person to compare against the machine itself. */
export function Fingerprints({ label, list, testId }: { label: string; list: string[]; testId: string }) {
  const step = useCardLook().look === "step";
  if (!list.length) return null;
  return (
    <div data-testid={testId} className={`flex flex-col gap-1 ${step ? "" : "rounded-[10px] bg-surface-raised px-3 py-2.5"}`}>
      <span className="text-[12px] text-muted-foreground">{label}</span>
      {list.map((fp) => <code key={fp} className="break-all font-mono text-[11.5px] text-foreground">{fp}</code>)}
    </div>
  );
}

/** 0.1.61 §A4: the only scope ids a card answers with. */
export const SCOPES = ["once", "task", "conversation", "always"] as const;

/** The choices a card shows: the frame's own options, in its order, known ids only, each once, and
 *  "always" only with its literal scope (a bare "Always" would not say what it allows). */
export function visibleScopes(options: string[] | undefined, alwaysLabel?: string): string[] {
  const hasLabel = !!alwaysLabel?.trim();                       // a label of spaces says nothing
  const shown: string[] = [];
  for (const o of options ?? []) {
    if (!(SCOPES as readonly string[]).includes(o) || shown.includes(o)) continue;     // unknown, or repeated
    if (o === "always" && !hasLabel) continue;
    shown.push(o);
  }
  return shown;
}

/** What a yes is sent with: the choice when the card shows it, else the card's first SHOWN option
 *  that is not "always". Always is sent only when the person picked it: never as a default. */
export function scopeToSend(options: string[] | undefined, chosen: string | undefined, alwaysLabel?: string): string | undefined {
  const shown = visibleScopes(options, alwaysLabel);
  if (chosen && shown.includes(chosen)) return chosen;
  return shown.find((o) => o !== "always");
}

/** What the window puts on the wire for a yes: a scope longer than this time only when that choice was drawn on that card
 *  (`drawn`, told by `ScopeChoice`), whatever the card's code or the order of the frame's options says. Otherwise this
 *  time, or no scope where the card doesn't offer that: the server then takes its narrowest choice. */
export function sentScope(options: string[] | undefined, chosen: string | undefined, drawn: readonly string[], alwaysLabel?: string): string | undefined {
  const scope = scopeToSend(options, chosen, alwaysLabel);
  if (scope === undefined || scope === "once" || drawn.includes(scope)) return scope;
  return visibleScopes(options, alwaysLabel).includes("once") ? "once" : undefined;
}

/** 0.1.61 (plan R14): the permission kinds whose Allow is drawn red — the step pays, or cannot be
 *  undone. The one definition, for every card that carries the frame's `perm_kind`; the names are
 *  checked against the server's `permissions.KINDS` by tests/server/test_card_kinds.py. */
export const RED_KINDS = new Set(["money", "app_risky", "destructive"]);

/** The kinds a card answers for this one time only. Mirrors the server's `permissions._ONCE_ONLY`; keep the
 *  two in step (plan R14: tests/server/test_card_kinds.py is where the web's kind names meet the server's). */
export const ONCE_ONLY_KINDS = new Set(["money", "app_risky", "capability", "other_agent", "system", "opaque", "remote", "takeover", "run_later",
  "git_refused", "app_data", "outside", "trash"]);

/** The kinds whose card is answered only where its whole card is shown (0.1.57: installing code wants the whole card): the server swallows the
 *  phone's yes and refuses the Inbox's and the island's for a card of one of these, whatever type of frame carries it (`approvals.window_only`),
 *  so the Inbox draws "Open in Arslan" for it instead of Allow. Keep it equal to the server's `approvals.WINDOW_ONLY_KINDS`
 *  (tests/server/test_card_kinds.py). */
export const WINDOW_ONLY_KINDS = new Set(["capability"]);

/** S1: the kinds whose card starts on "In this conversation" in the window: an MCP tool is usually used again
 *  in the same conversation. Only the window's starting choice: the options' order is the server's, and the island
 *  and the phone still answer the first ("this time"). Checked against the server's kinds by
 *  tests/server/test_card_kinds.py. */
export const CONVERSATION_FIRST_KINDS = new Set(["mcp_tool"]);

/** The choices a card is willing to offer. For a once-only kind that is the frame's first alone,
 *  whatever else it lists: the server already clamps, so this only keeps a mistaken frame from
 *  drawing — or sending — a longer yes than the kind allows. */
export function offeredScopes(options: string[] | undefined, permKind?: string): string[] | undefined {
  return permKind && ONCE_ONLY_KINDS.has(permKind) ? options?.slice(0, 1) : options;
}

/** 0.1.61 §A4: how long a yes lasts — exactly the choices the card offers. What is ticked is what a
 *  yes will send (`scopeToSend`), so a value the card does not show ticks its default. One choice
 *  (or none) needs no picker, so nothing is drawn — except Always, which is drawn even alone: it
 *  is only ever sent by being picked where the person can see it. */
export function ScopeChoice({ options, value, onChange, alwaysLabel, conversationLabel, conversationServer, stillAsks, subSession, onceWords, testId = "ask-scope" }: {
  options: string[] | undefined; value: string; onChange: (v: string) => void; alwaysLabel?: string;
  /** What "In this conversation" covers when that is more than the request on the card (every command of its kind, any
   *  scheduled task, any file in the folder): said on the choice, as "Always" says its literal scope. */
  conversationLabel?: string;
  /** The MCP server whose tools "In this conversation" covers: named on the choice, with a line under it that says which. */
  conversationServer?: string;
  /** That server's tool the yes doesn't cover, said on the same line. */
  stillAsks?: string;
  /** SUB3: a sub-session's card, shown in the conversation that started it: the grant is the sub-session's, not this one's. */
  subSession?: boolean;
  /** In the conversation: this time only in this card's own words, when "just once" would say something else. */
  onceWords?: { short: string; line: string }; testId?: string;
}) {
  const { t } = useTranslation();
  const name = useId();
  const guarded = useAnswerGuard();                           // a pick right after the card came up in a queue is not for it
  const look = useCardLook();
  const shown = visibleScopes(options, alwaysLabel);
  const ticked = scopeToSend(options, value, alwaysLabel);
  const words = (o: string) => scopeWords(t, o, { alwaysLabel, conversationLabel, conversationServer, subSession, step: look.look === "step" });
  const covers = (o: string) => o === "conversation" && conversationServer ? (
    <span data-testid={`${testId}-covers`} className="block text-[12.5px] text-muted-foreground">
      {t("kit.scope.serverToolsCovers", { server: isolate(conversationServer) })}
      {stillAsks ? ` ${t("kit.scope.serverToolsStillAsks", { tool: isolate(stillAsks) })}` : null}</span>) : null;
  // D6: what the yes will say on its folded row is the ticked row's words, as drawn.
  const noteScope = look.noteScope;
  const tickedWords = ticked === "once" && onceWords ? onceWords.short : ticked ? words(ticked) : "";
  useEffect(() => { noteScope?.(tickedWords); }, [noteScope, tickedWords]);
  const rows = shown.length >= 2 || shown.includes("always");
  const noteDrawn = look.noteDrawn;
  const drawnKey = rows ? shown.join("|") : "";
  useLayoutEffect(() => {
    noteDrawn?.(drawnKey ? drawnKey.split("|") : []);
    return () => noteDrawn?.([]);
  }, [noteDrawn, drawnKey]);
  // A card drawn again in another place (its step row appeared, the list opened) keeps the row it had ticked.
  const draftId = look.look === "step" ? look.callId : undefined;
  useEffect(() => {
    const kept = draftId ? cardDrafts.get(draftId)?.scope : undefined;
    if (kept && kept !== value && shown.includes(kept)) onChange(kept);
  }, [draftId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (draftId && ticked) cardDrafts.set(draftId, { ...cardDrafts.get(draftId), scope: ticked });
  }, [draftId, ticked]);
  // Before the paint, so the row, its line and the card's yes change in one frame.
  const noteChosen = useContext(ChosenScopeContext);
  const chosenKey = ticked === "conversation" && subSession ? "subSession" : ticked ?? null;
  useLayoutEffect(() => { noteChosen?.(rows ? chosenKey : null); return () => noteChosen?.(null); }, [noteChosen, rows, chosenKey]);
  if (!rows) return null;
  if (look.look === "step") {
    // v0.1.68: one row of equal buttons, and under it, always, what the chosen one covers in full. A click only chooses.
    // Every line lies in the same place, so the card is as tall as the longest needs and no choice moves the answers.
    const line = (o: string) => (o === "once" ? onceWords?.line ?? t("cards.scope.onceLine") : words(o) + t("cards.end"));
    const extra = (o: string) => (o === "conversation" && conversationServer
      ? ` ${t("kit.scope.serverToolsCovers", { server: isolate(conversationServer) })}${stillAsks
        ? ` ${t("kit.scope.serverToolsStillAsks", { tool: isolate(stillAsks) })}` : ""}` : "");
    const short = (o: string) => (o === "once" && onceWords?.short) || t(`cards.scope.${o === "conversation" && subSession ? "subSession" : o}`);
    return (
      <div className="flex flex-col gap-2">
        <div role="radiogroup" aria-label={t("kit.scope.label")} data-testid={testId} className="grid grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))] gap-1.5">
          {shown.map((o) => (
            <label key={o} data-selected={ticked === o ? "true" : undefined} className="relative flex cursor-pointer">
              <input type="radio" name={name} value={o} checked={ticked === o} onChange={() => { if (!guarded()) onChange(o); }}
                data-testid={`${testId}-${o}`} aria-label={`${short(o)}. ${line(o)}${extra(o)}`} className="sr-only" />
              <span className="scope-pick">{short(o)}</span>
            </label>
          ))}
        </div>
        <div className="grid text-muted-foreground">
          {shown.map((o) => (
            <p key={o} data-testid={ticked === o ? `${testId}-line` : undefined} aria-hidden={ticked === o ? undefined : true}
              className={`m-0 [grid-area:1/1] [overflow-wrap:anywhere] ${ticked === o ? "" : "invisible"}`}>
              {line(o)}{extra(o) ? <span data-testid={ticked === o ? `${testId}-covers` : undefined}>{extra(o)}</span> : null}</p>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div role="radiogroup" aria-label={t("kit.scope.label")} data-testid={testId} className="flex flex-col gap-1.5">
      {shown.map((o) => (
        <label key={o} className="flex items-start gap-2 text-[13px] text-muted-foreground">
          <input type="radio" name={name} value={o} checked={ticked === o} onChange={() => { if (!guarded()) onChange(o); }}
            data-testid={`${testId}-${o}`} className="mt-[3px] accent-foreground" />
          <span className="min-w-0 [overflow-wrap:anywhere]">{words(o)}{covers(o)}</span>
        </label>
      ))}
    </div>
  );
}

/** A choice's words. The float look (island, Inbox) keeps its words; the window's conversation (`step`) says them as board "卡 2" does:
 *  "只这一次", "这个对话里 git push 不再问", "以后 git push 都不再问". The same choices either way: only the words differ. */
export function scopeWords(t: TFunction, o: string, { alwaysLabel, conversationLabel, conversationServer, subSession, step }: {
  alwaysLabel?: string; conversationLabel?: string; conversationServer?: string; subSession?: boolean; step?: boolean }): string {
  const base = step ? "kit.step.scope" : "kit.scope";
  if (o === "always") return t(`${base}.always`, { label: alwaysLabel?.trim() ?? "" });
  if (o === "conversation" && conversationServer) {
    return t(subSession ? "kit.scope.serverToolsSub" : "kit.scope.serverTools", { server: isolate(conversationServer) });
  }
  if (o === "conversation" && conversationLabel?.trim()) {
    return t(subSession ? `${base}.subSessionFor` : `${base}.conversationFor`, { label: conversationLabel.trim() });
  }
  if (o === "conversation" && subSession) return t(`${base}.subSession`);
  return t(`${base}.${o}`);
}

/**
 * 0.1.61 §A4: while a card's own apply is in flight (enrolling a machine) its Allow, No and keys are off, and a REST call
 * has no client timeout. This is the way out that is not an answer: the apply goes on, the card leaves, and the chat says how it ended.
 */
export function HideWhileBusy({ onHide, testId }: { onHide: () => void; testId: string }) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col items-center gap-0.5 text-center">
      <button type="button" data-testid={testId} onClick={onHide}
        className="text-[12px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline">
        {t("kit.hide")}
      </button>
      <span className="text-[12px] text-subtle-foreground">{t("kit.hideHint")}</span>
    </div>
  );
}

/**
 * "No — tell Arslan what to do instead" (0.1.61 §A4): a link that opens one optional line.
 * A plain No stays the card's own button. The line owns its keys (the input's and its Say no button's),
 * so nothing typed in it is lost or turned into a yes: ⏎ or ⌘⏎ says No with the note; esc closes the
 * line and keeps the text. `disabled` (a card that is already busy answering) sends nothing.
 */
export function DeclineNote({ onDeclineWithNote, disabled = false, testId = "ask-note" }: {
  onDeclineWithNote: (note: string) => void; disabled?: boolean; testId?: string;
}) {
  const { t } = useTranslation();
  const guarded = useAnswerGuard();                           // a note sent right after its card came up in a queue is not for it
  const look = useCardLook();
  const draftId = look.look === "step" ? look.callId : undefined;
  // A card drawn again elsewhere keeps what was typed (cardDrafts), and shows it.
  const [note, setNoteState] = useState(() => (draftId ? cardDrafts.get(draftId)?.note ?? "" : ""));
  const [open, setOpen] = useState(!!note);
  const clicked = useRef(false);                               // the line takes the focus when it was opened, never by coming up
  const setNote = (text: string) => {
    setNoteState(text);
    if (draftId) cardDrafts.set(draftId, { ...cardDrafts.get(draftId), note: text });
  };
  const link = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) link.current?.focus();    // back where the user was
    wasOpen.current = open;
  }, [open]);
  // In the conversation the link stands in the answers' row, on the left; opened, the line takes a row of its own above them.
  const step = look.look === "step";
  const send = () => { if (!disabled && !guarded()) onDeclineWithNote(note.trim()); };
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (e.nativeEvent.isComposing || e.keyCode === 229) return;      // an input method's ⏎ / esc
    if (e.key === "Escape") {
      e.preventDefault(); e.stopPropagation();                      // never the card's esc
      setOpen(false);
    } else if (e.key === "Enter") {
      e.preventDefault(); e.stopPropagation();                      // never the card's ⌘⏎
      if (!e.repeat) send();      // a held ⏎ says No once; its repeats are cancelled too, or the form would submit on each
    }
  };
  if (!open) {
    return (
      <button ref={link} type="button" data-testid={`${testId}-open`} onClick={() => { clicked.current = true; setOpen(true); }}
        className={step ? "min-h-9 text-left text-muted-foreground hover:text-foreground"
          : "mx-auto text-[12px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"}>
        {t(step ? "cards.else" : "kit.noteLink")}
      </button>
    );
  }
  return (
    <form data-testid={testId} className={`flex gap-2 ${step ? "basis-full" : ""}`} onKeyDown={onKey} onSubmit={(e) => { e.preventDefault(); send(); }}>
      <input autoFocus={clicked.current} {...VERBATIM} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500}
        aria-label={t("kit.notePlaceholder")} placeholder={t("kit.notePlaceholder")} data-testid={`${testId}-input`}
        className={`min-w-0 flex-1 border border-border px-2.5 py-1.5 text-[13px] ${step ? "h-9 rounded-[10px] bg-surface" : "rounded-lg bg-surface-raised"}`} />
      <button type="submit" disabled={disabled} data-testid={`${testId}-send`}
        className={`border border-border px-3 text-[13px] disabled:opacity-40 ${step ? "h-9 rounded-[10px] font-semibold hover:bg-fill" : "rounded-lg"}`}>
        {t("kit.noteSend")}
      </button>
    </form>
  );
}
