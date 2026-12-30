import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, request } from "../../api/client";
import { announceProactiveChange } from "../../api/proactive";
import { formatUiDateTime } from "../../lib/localeFormatting";
import { Escaped, isolate } from "../../lib/outsideText";
import { eitherGuard, useAnswerGuardState, useQueueGuard, useScrollHold } from "../kit/guard";

/** It changes only when something goes undone for want of someone to ask: twice a minute is enough. */
const POLL_MS = 30_000;
/** How long "Undo" is offered after an "Always allow": a durable one-click, taken with the list moving, must be reversible. */
const UNDO_MS = 10_000;

/**
 * One entry of GET /approvals/refused (0.1.61 §A4, R12): something that could not be asked while nobody
 * was there — a scheduled run's step, or a card a job or a chat turn never opened once an earlier one
 * went unanswered — one entry per kind and target, newest first, at most 100.
 */
export interface Refusal {
  /** The entry's latest ledger row: what "Always allow" sends back. */
  id: number;
  /** Its latest time and its first, both UTC. */
  created_at: string;
  first_at: string;
  count: number;
  conversation_id: string | null;
  /** One of the server's permission kinds (`permissions.KINDS`). */
  kind: string;
  target: string;
  detail: string;
  /** The card would have offered "Always". Without it there is nothing to allow. */
  always_ok: boolean;
  /** Exactly what "Always allow" will store, each rule in the words its card used. */
  always: { kind: string; target: string; label: string }[];
  /** S1: refused by a scheduled run, which never takes a step that needs an OK: no "Always" answers it. */
  unattended?: boolean;
  /** S6 (S4a follow-up 1): an expiry, said one of two ways: the card never opened because an earlier one went
   *  unanswered (true), or it was shown and nobody answered it in time (false). Absent from an older server. */
  unopened?: boolean;
  /** NET-a (Codex round 1, F7): the sites its card's "In this conversation" allows in the entry's conversation, not allowed
   *  there yet (POST /permissions/grants {refused_id}). Empty for a scheduled run's entry (S1: a run with nobody to ask reads
   *  no grant) and any other entry; absent from an older server. */
  sites?: string[];
  /** v0.1.69: for a scheduled run's entry, the sites it was refused; the list in Settings opens them for every run. */
  site_names?: string[];
}

/** What a row says, a line to a thing: the command, the file, the cadence, each app of a many-app entry (their detail is newline-joined; their target
 *  is joined by a separator). Never the raw target ("rules:send-mail"); never merged into one string. */
const whatLines = (r: Refusal) => (r.detail || r.target).split(/[\n\u001e]+/).map((line) => line.replace(/\s+/g, " ").trim()).filter(Boolean);

/** What "Always allow" made: the entry it was clicked on, where it stood, and the rules the server created (what Undo deletes);
 *  for "In this conversation" (NET-a), the grants. */
interface Allowed { row: Refusal; at: number; rules: number[]; grants: number[] }

/**
 * "Not done while you were away" (0.1.61 §A4, R12, R13). A row says what "Always allow" would store
 * before it is clicked — every rule, one to a line, in the words its card used, wrapping rather than
 * clipped — and offers the click only when the card would have offered "Always". The click is held for
 * 500 ms after the list changes (a row that shifts under the pointer is not clicked), and can be undone
 * for ten seconds. Nothing here says declined or refused: an away entry is an expiry, nobody said no.
 * Fails quietly: an older server has no such list, and the page around it must still work. INB5: it was the Inbox's "InboxRefused";
 * the Inbox is gone, and a conversation (WhileAway) and the Scheduled page show it. Its test ids and `inbox.*` keys keep their names.
 * INB3: `conversationId` lists one conversation's entries (the server filters before it groups, #568) over `hours` (1 to 168);
 * `unattended` keeps only a scheduled run's own, since a task may write into an ordinary conversation.
 * NET-a (Codex round 1, F7): an entry of NET-a's card offers that card's "In this conversation" for the sites it names (`sites`),
 * held and undone as "Always allow" is. A scheduled run's entry has none (S1): it says the run never takes such a step.
 */
export default function NotDoneList({ onCount, conversationId, hours = 24, unattended = false, awayOnly = false, title, className = "" }: {
  onCount?: (n: number) => void; conversationId?: string; hours?: number; unattended?: boolean;
  /** INB5b: only a card that went unanswered (`away`), as a conversation shows; a scheduled run's entries are its task's. */
  awayOnly?: boolean; title?: string;
  /** INB5b: how it sits where it is shown (a conversation shows it as a card). */
  className?: string;
}) {
  const { t, i18n } = useTranslation();
  const [rows, setRows] = useState<Refusal[]>([]);
  // Keyed by the entry's id (its latest ledger row), so a newer refusal of the same thing is a new entry.
  const [allowed, setAllowed] = useState<Map<number, Allowed>>(new Map());
  const [undoable, setUndoable] = useState<Set<number>>(new Set());
  const [eachTime, setEachTime] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState<number | null>(null);
  const alive = useRef(true);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());
  useEffect(() => {
    alive.current = true;
    const open = timers.current;
    return () => { alive.current = false; open.forEach((timer) => clearTimeout(timer)); open.clear(); };
  }, []);

  // One gesture, one change: when the list changes (a new entry on top, one gone) the rows move, and for 500 ms no "Always allow" is taken.
  // The guard of the scope above when there is one: in the window, the one App shares with the ask slot (INB5b), so a card leaving the
  // slot holds these rows and a change here holds the slot. Held on every change of this list, its first appearance included (it
  // pushes down what was there).
  // #602 review: in a conversation this list sits on top of the messages, and the conversation's scroll (a reply streaming in while it
  // is stuck to the bottom) moves these rows under a pointer that did not move. That holds this list's own clicks (useScrollHold, on a
  // guard of its own): not the shared guard, since the slot's card floats and does not move. INB5b-3: the buttons look held meanwhile.
  const scope = useQueueGuard();
  const own = useAnswerGuardState();
  const guard = useMemo(() => eitherGuard(scope, own), [scope, own]);
  const held = useSyncExternalStore(guard.subscribe, guard.held, guard.held);
  const mounted = useRef(false);
  const listRef = useRef<HTMLElement>(null);
  useScrollHold(listRef, own);

  const load = useCallback(async () => {
    try {
      // An empty id is sent, not dropped: the server refuses it, rather than listing every conversation's entries (#602 review).
      const query = new URLSearchParams({ hours: String(hours), ...(conversationId !== undefined ? { conversation_id: conversationId } : {}) });
      const body = await request<Refusal[]>(`/approvals/refused?${query}`);
      if (!alive.current) return;
      const list = (Array.isArray(body) ? body : []).filter((row) => (!unattended || row.unattended) && (!awayOnly || !row.unattended));
      setRows(list);
      onCount?.(list.length);
    } catch { /* the page around it still works */ }
  }, [onCount, conversationId, hours, unattended, awayOnly]);
  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (document.visibilityState !== "hidden") void load(); }, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  const closeUndo = (id: number) => {
    clearTimeout(timers.current.get(id));
    timers.current.delete(id);
    setUndoable((s) => { const n = new Set(s); n.delete(id); return n; });
  };

  /** "Always allow", or (`here`, NET-a) "In this conversation" for the entry's sites. */
  async function allowAlways(r: Refusal, here = false) {
    if (guard.held()) return;
    setBusy(r.id);
    try {
      // Only the entry's id: the server stores what its card would have offered, never a kind or a target from here.
      const made = await request<{ id?: number; rules?: { id: number }[]; grants?: { id: number }[] }>(
        here ? "/permissions/grants" : "/permissions/rules", { method: "POST", body: JSON.stringify({ refused_id: r.id }) });
      if (!alive.current) return;
      const rules = here ? [] : Array.isArray(made?.rules) ? made.rules.map((rule) => rule.id) : typeof made?.id === "number" ? [made.id] : [];
      const grants = here && Array.isArray(made?.grants) ? made.grants.map((grant) => grant.id) : [];
      setAllowed((m) => new Map(m).set(r.id, { row: r, at: Math.max(0, rows.findIndex((x) => x.id === r.id)), rules, grants }));
      guard.hold();                                                     // Undo comes up where "Always allow" was: not for the second click
      announceProactiveChange();                                        // #605 review F4: the count on Progress follows at once
      if (rules.length || grants.length) {
        setUndoable((s) => new Set(s).add(r.id));
        timers.current.set(r.id, setTimeout(() => closeUndo(r.id), UNDO_MS));
      }
    } catch (e) {
      if (!alive.current) return;
      if (e instanceof ApiError && e.status === 409) setEachTime((s) => new Set(s).add(r.id));   // nothing to allow after all
      else if (e instanceof ApiError && e.status === 404) void load();                              // the entry has gone
    } finally {
      if (alive.current) setBusy(null);
    }
  }

  /** Delete exactly the rules (or grants) the click created. One that is gone already counts as undone; any other failure keeps Undo for a retry. */
  async function undo(r: Refusal) {
    if (guard.held()) return;
    const made = allowed.get(r.id);
    if (!made) return;
    setBusy(r.id);
    let failed = false;
    for (const path of [...made.rules.map((id) => `/permissions/rules/${id}`), ...made.grants.map((id) => `/permissions/grants/${id}`)]) {
      try { await request(path, { method: "DELETE" }); }
      catch (e) { if (!(e instanceof ApiError && e.status === 404)) failed = true; }
    }
    if (!alive.current) return;
    setBusy(null);
    if (failed) return;
    closeUndo(r.id);
    setAllowed((m) => { const n = new Map(m); n.delete(r.id); return n; });
    guard.hold();                                                       // "Always allow" comes back where Undo was: not for the second click
    announceProactiveChange();
    void load();                                                        // the server lists it again
  }

  // The server leaves out what is allowed: a row allowed a moment ago stays where it was while its Undo is open.
  const shown = [...rows];
  for (const made of [...allowed.values()].sort((a, b) => a.at - b.at)) {
    if (undoable.has(made.row.id) && !shown.some((r) => r.id === made.row.id)) shown.splice(Math.min(made.at, shown.length), 0, made.row);
  }
  // Held on every change of the rows drawn, their first appearance included: a new list from the server, and also a row that was kept in
  // place for its Undo leaving when the Undo ends or is pressed (the rows below move up into its place; the server's list did not change).
  const shownKey = shown.map((r) => r.id).join(",");
  useLayoutEffect(() => {
    if (mounted.current || shownKey) guard.hold();
    mounted.current = true;
  }, [guard, shownKey]);
  if (!shown.length) return null;
  return (
    <section ref={listRef} data-testid="inbox-refused" aria-label={title ?? t("inbox.refusedTitle")} className={`flex flex-col gap-2 ${className}`}>
      <h2 className="flex items-center gap-2 text-[13px] font-semibold">
        <span aria-hidden="true" className="h-[7px] w-[7px] rounded-full bg-subtle-foreground" />{title ?? t("inbox.refusedTitle")}
        <span className="font-mono text-[12px] text-subtle-foreground">{rows.length}</span>
      </h2>
      {/* At most 100 entries (the server's cap): they scroll here rather than push the rest of the page away. */}
      <ul className="flex max-h-[28rem] flex-col gap-1.5 overflow-y-auto">
        {shown.map((row) => {
          const lines = whatLines(row);
          const done = allowed.has(row.id);
          // Only with something listed to store: the click is never asked for without its result in front of the person.
          const offered = !row.unattended && row.always_ok && row.always.length > 0 && !eachTime.has(row.id);
          // NET-a: its card's "In this conversation", for the sites the server listed (their card never offers "Always").
          const sites = eachTime.has(row.id) ? [] : row.sites ?? [];
          const made = allowed.get(row.id);
          const granted = made?.grants.length ? made.row.sites ?? [] : [];
          return (
            <li key={`${row.kind}\u0000${row.target}\u0000${row.unattended ? "scheduled" : "away"}`} data-testid="inbox-refused-row"
              className="flex items-center gap-3 rounded-xl bg-surface px-3.5 py-2.5">
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                {/* What was attempted comes from outside (a command, or Arslan's sentence around a UI element's or a file's name): shown as
                    stored, a bidi control as a marker (#602 review). */}
                <div className="flex min-w-0 flex-col" title={isolate(lines.join(", "))}>
                  {lines.map((line, i) => <span key={i} data-testid="inbox-refused-what" className="truncate font-mono text-[12px] text-foreground"><Escaped text={line} /></span>)}
                </div>
                <span className="text-[12px] text-muted-foreground">
                  {row.count > 1
                    ? t("inbox.refusedTimes", { count: row.count, since: formatUiDateTime(row.first_at, i18n?.language) })
                    : formatUiDateTime(row.created_at, i18n?.language)}
                </span>
                {/* S6: a card nobody answered expired; it was never refused, and the person may have been right there. */}
                {!row.unattended && typeof row.unopened === "boolean" && <span data-testid="inbox-refused-expired"
                  className="text-[12px] text-muted-foreground">{t(row.unopened ? "inbox.expiredUnopened" : "inbox.expiredShown")}</span>}
                {offered && !done && <div data-testid="inbox-refused-stores" className="flex flex-col gap-0.5">
                  {row.always.map((rule, i) => {
                    const label = rule.label || rule.target;
                    return <span key={i} data-testid="inbox-refused-rule" title={isolate(label)} className="text-[12px] text-muted-foreground [overflow-wrap:anywhere]">
                      {t("inbox.alwaysStores", { what: isolate(label) })}</span>;
                  })}
                </div>}
              </div>
              {done
                ? <span className="flex shrink-0 items-center gap-2">
                    <span data-testid="inbox-refused-allowed" className="text-[12px] text-muted-foreground">
                      {granted.length ? t("remembered.grant.other", { name: isolate(granted.join(", ")) }) : t("inbox.allowedNow")}</span>
                    {undoable.has(row.id) && <button type="button" disabled={busy === row.id} aria-disabled={held || undefined} onClick={() => void undo(row)} data-testid="inbox-refused-undo"
                      className="rounded-lg bg-fill px-2.5 py-1 text-[12px] font-semibold hover:bg-fill-strong disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50">{t("inbox.undo")}</button>}
                  </span>
                : sites.length > 0
                  ? <button type="button" disabled={busy === row.id} aria-disabled={held || undefined} onClick={() => void allowAlways(row, true)} data-testid="inbox-refused-allow-here"
                      className="shrink-0 rounded-lg bg-fill px-2.5 py-1 text-[12px] font-semibold hover:bg-fill-strong disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50">
                      {t("kit.scope.conversationFor", { label: isolate(sites.join(", ")) })}
                    </button>
                : offered
                  ? <button type="button" disabled={busy === row.id} aria-disabled={held || undefined} onClick={() => void allowAlways(row)} data-testid="inbox-refused-allow"
                      className="shrink-0 rounded-lg bg-fill px-2.5 py-1 text-[12px] font-semibold hover:bg-fill-strong disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50">
                      {t("inbox.alwaysAllow")}
                    </button>
                  : <span data-testid="inbox-refused-each-time" className="max-w-[50%] shrink-0 text-[12px] text-muted-foreground">
                      {/* SBX-5b: another app's private data is never asked of a run with nobody there; it says so. */}
                      {row.unattended && row.site_names?.length
                        ? t("inbox.scheduledSite", { sites: isolate(row.site_names.join(", ")) })
                        : t(!row.unattended ? "inbox.asksEachTime"
                        : row.kind === "app_data" ? "inbox.appDataUnattended" : "inbox.scheduledNeverAsks")}</span>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
