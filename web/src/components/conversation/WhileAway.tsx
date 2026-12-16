import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { proactiveApi, type ProactiveItem } from "../../api/proactive";
import { isOpen } from "../../lib/proactive";
import NotDoneList from "../proactive/NotDoneList";
import { ReminderCard, useReminderActions } from "../proactive/reminders";
import { Notice } from "../kit";
import { AnswerGuardScope, eitherGuard, useAnswerGuardState, useQueueGuard, useScopeGuard, useScrollHold } from "../kit/guard";

// INB5b (v0.1.64): what waited in the Inbox comes back to its conversation (the INB5 board, approved 2026-10-31). Approval cards
// were already there; these two pieces join them.

/** How long "not done while you were away" stays listed: the window the Inbox always used, and the badge's (progress.AWAY_HOURS). */
const AWAY_HOURS = 24;
const POLL_MS = 30_000;

/** What wasn't done while you were away, on top of the conversation: its own cards that went unanswered, not a scheduled run's
 *  (those are its task's, on the Scheduled page). Nothing at all when nothing waits. */
export function AwayEntries({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation();
  return <NotDoneList conversationId={conversationId} hours={AWAY_HOURS} awayOnly title={t("whileAway.title")}
    className="mx-auto w-full max-w-3xl rounded-xl border border-border bg-surface p-4" />;
}

/** A job that stopped here: its card sits at the end of the conversation with 「接着做」/「先放着」/「不用了」 (the shared reminder card)
 *  while it still waits for an answer. Once it is started, set aside or dismissed it is no longer drawn here: it would otherwise
 *  follow every new message down for days. A card set aside comes back here when it wakes (the server makes it new again). */
export function StoppedJobCards({ conversationId, onOpenConversation, onOpenModelSettings }: {
  conversationId: string;
  /** `created` is true when the app must first make a conversation with this id for the job to report into. */
  onOpenConversation: (conversationId: string, created: boolean) => void;
  /** Where "add a model first" sends the user. */
  onOpenModelSettings?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [items, setItems] = useState<ProactiveItem[]>([]);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const load = useCallback(async () => {
    try {
      const body = await proactiveApi.items("all", { conversationId, kind: "job_followup" });
      // Only what still waits for the user (new or seen); handled, set-aside and expired ones are not drawn.
      if (alive.current) setItems(body.items.filter((item) => isOpen(item)).sort((a, b) => a.id - b.id));   // oldest first, as the conversation reads
    } catch { /* an older server has no such filter: the conversation still works */ }
  }, [conversationId]);
  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);
  const { busyId, notice, doIt, snooze, dismiss } = useReminderActions({ reload: load, onOpenConversation });
  // #602 review: these cards sit at the end of the conversation, under the slot's floating card. When one comes up, changes state or
  // a notice appears above them, what is around them moves: that holds the shared guard (the slot's card included), as the away
  // list does when it changes.
  const guard = useQueueGuard();
  const shownKey = `${notice ? "notice" : ""}|${items.map((item) => `${item.id}:${item.status}`).join(",")}`;
  const mounted = useRef(false);
  useLayoutEffect(() => {
    if (mounted.current || shownKey !== "|") guard.hold();
    mounted.current = true;
  }, [guard, shownKey]);
  // INB5b-3 (#602 re-check): the cards sit at the end of the conversation, so a reply streaming in scrolls them under a still pointer,
  // as it does the away entries: their doors wait it out too (useScrollHold, on a guard of their own; not the slot's card, which floats).
  // Only inside a scope, as everywhere a card answers to one: outside one (a test of the card alone) nothing holds.
  const above = useScopeGuard();
  const own = useAnswerGuardState();
  const doors = useMemo(() => above && eitherGuard(above, own), [above, own]);
  const sectionRef = useRef<HTMLElement>(null);
  useScrollHold(sectionRef, own);
  if (items.length === 0 && !notice) return null;
  const cards = <section ref={sectionRef} aria-label={t("whileAway.stopped")} className="mx-auto flex w-full max-w-3xl flex-col gap-3">
    {notice && <Notice tone={notice.kind === "error" ? "error" : "info"}
      action={notice.needsModel && onOpenModelSettings
        ? <button className="text-[13px] underline" onClick={onOpenModelSettings}>{t("proactive.item.errors.openModels")}</button> : undefined}>
      {notice.text}</Notice>}
    {items.map((item) => <ReminderCard key={item.id} item={item} busy={busyId === item.id} language={i18n.language}
      onDo={() => void doIt(item)} onSnooze={(days) => void snooze(item, days)} onDismiss={(mute) => void dismiss(item, mute)}
      onOpenConversation={() => onOpenConversation(conversationId, false)} />)}
  </section>;
  return doors ? <AnswerGuardScope value={doors}>{cards}</AnswerGuardScope> : cards;
}
