import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { FileText, Folder, Globe, KeyRound, Laptop, PinOff, Search, Sparkles } from "lucide-react";
import { useTranslation } from "react-i18next";
import { api, ApiError } from "../../api/client";
import { companionApi, type MemoryEntry, type MemoryProposal, type MemoryRevision, type MemoryStats, type MemoryWrite, type Project } from "../../api/companion";
import { lessonsApi, type Lesson } from "../../api/lessons";
import { announceProactiveChange } from "../../api/proactive";
import { loadPendingMemory, type PendingMemoryItem } from "../../lib/pendingMemory";
import { openSection } from "../../lib/sections";
import { Button, Notice, ProposalRow, Tag, confirmSheet } from "../kit";
import { fileName } from "../projects/materialWords";
import BroughtBack from "./BroughtBack";
import CompanionDialog, { buttonClass, primaryClass } from "./CompanionDialog";
import MemoryEditor from "./MemoryEditor";
import StyleReferenceView from "./StyleReferenceView";
import { companionError } from "./errors";

function ReviewProposal({ proposal, scopeLabel, onClose, onSaved }: {
  proposal: MemoryProposal; scopeLabel: string; onClose: () => void; onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [ack, setAck] = useState(false);
  // 0.1.52 (D1): a normal memory is usable with the chosen model by default. v0.1.66 duplicates review: a waiting write that names its own
  // use (the user's form write, local only by default) keeps it unless the user changes it here.
  const [cloud, setCloud] = useState(proposal.candidate?.use_policy
    ? proposal.candidate.use_policy === "cloud_allowed"
    : (proposal.candidate?.sensitivity ?? proposal.entry.sensitivity) === "normal");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sensitive = (proposal.candidate?.sensitivity ?? proposal.entry.sensitivity) !== "normal";
  const stale = proposal.target_version !== proposal.entry.version;
  const unavailable = !(proposal.candidate?.content ?? proposal.entry.content) || proposal.entry.sensitivity === "secret";
  async function decide(accept: boolean) {
    setBusy(true); setError(null);
    try { await companionApi.resolveProposal(proposal.id, accept, ack, cloud); onSaved(); }
    catch (cause) { setError(companionError(cause)); }
    finally { setBusy(false); }
  }
  return <CompanionDialog title={t("companion.pending")} onClose={onClose} busy={busy}>
    <div className="space-y-4 text-sm">
      {proposal.candidate && <div><h3 className="mb-1 text-muted-foreground">{t("companion.current")}</h3><p className="whitespace-pre-wrap rounded-lg bg-fill p-3">{proposal.entry.content}</p></div>}
      <div><h3 className="mb-1 text-muted-foreground">{t("companion.suggested")}</h3><p className="whitespace-pre-wrap rounded-lg border border-border p-3">{proposal.candidate?.content ?? proposal.entry.content}</p></div>
      <p>{t("companion.scope")}: {scopeLabel}</p>
      <StyleReferenceView reference={proposal.candidate ? proposal.candidate.style_reference : proposal.entry.style_reference} />
      {sensitive && <label className="flex items-start gap-2"><input type="checkbox" checked={ack} onChange={event => setAck(event.target.checked)} />{t("companion.sensitiveAck")}</label>}
      <label className="flex items-start gap-2"><input type="checkbox" checked={cloud} onChange={event => setCloud(event.target.checked)} />{t("companion.cloud")}</label>
      <p className="text-xs text-muted-foreground">{t("companion.cloudHint")}</p>
      {stale && <p role="alert" className="text-destructive">{t("companion.conflict")}</p>}
      {unavailable && <p role="alert" className="text-destructive">{t("companion.credentialError")}</p>}
      {error && <p role="alert" className="text-destructive">{t(error)}</p>}
      <div className="flex justify-end gap-2">
        <button className={buttonClass} disabled={busy} onClick={() => void decide(false)}>{t("companion.dismiss")}</button>
        <button className={primaryClass} disabled={busy || stale || unavailable || (sensitive && !ack)} onClick={() => void decide(true)}>{t("companion.confirm")}</button>
      </div>
    </div>
  </CompanionDialog>;
}

function MemoryHistory({ entry, onClose }: { entry: MemoryEntry; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const [rows, setRows] = useState<MemoryRevision[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let alive = true;
    companionApi.history(entry.id).then(value => { if (alive) setRows(value); }).catch(() => { if (alive) setError(true); });
    return () => { alive = false; };
  }, [entry.id]);
  return <CompanionDialog title={t("companion.history")} onClose={onClose}>
    {error ? <p role="alert">{t("brain.read_failed")}</p> : !rows ? <p role="status">{t("companion.loading")}</p> :
      <ol className="space-y-4">{rows.map(row => <li key={row.id} className="rounded-xl border border-border p-3">
        <div className="mb-2 flex justify-between gap-2 text-xs text-muted-foreground"><span>{t("companion.version", { version: row.version })}</span>
          <time dateTime={row.created_at}>{new Date(row.created_at).toLocaleString(i18n.resolvedLanguage)}</time></div>
        <p className="whitespace-pre-wrap break-words text-sm">{row.content}</p>
        <StyleReferenceView reference={row.style_reference} />
      </li>)}</ol>}
  </CompanionDialog>;
}

/** The two always-in-view sets; budgets come from the server (`/memory/stats`). */
const CORE_SETS = [
  { key: "about_you", kind: "preference", label: "memoryPage.inViewAbout" },
  { key: "notes", kind: "experience", label: "memoryPage.inViewNotes" },
] as const;
const coreSetFor = (entry: MemoryEntry) => entry.scope.kind === "global"
  ? CORE_SETS.find(set => set.kind === entry.kind) : undefined;
/** I5 (#1116 round 3): a row's tags come from its copies; the row's own `core`/`use_policy` are its lead's. */
const inViewOf = (entry: MemoryEntry) => entry.in_view !== undefined ? entry.in_view : entry.core;
/** Same entry, with only its always-in-view membership changed. */
export function withCore(entry: MemoryEntry, core: MemoryWrite["core"]): MemoryWrite {
  return { content: entry.content ?? "", kind: entry.kind, scope: entry.scope,
    sensitivity: entry.sensitivity === "secret" ? "unknown" : entry.sensitivity,
    use_policy: entry.use_policy === "never" ? "local_only" : entry.use_policy,
    topic: entry.topic ?? null, valid_from: entry.valid_from, review_at: entry.review_at,
    expires_at: entry.expires_at, core };
}

/** INB2 (v0.1.64): "To sort" groups what was not remembered directly by why it waits. A memory entry's proposal
 *  names its reason; every other one (confirmation_required, and all from before v0.1.64) is "other". */
const TO_SORT = ["same_as_existing", "contradicts", "sensitive", "external_seen", "not_present", "other"] as const;
// v0.1.66 (duplicates): one that says the same as, or contradicts, an entry you have waits against it; its review
// shows both, and keeping it puts its words on that entry.
const WAITS_BECAUSE = new Set<string>(["same_as_existing", "contradicts", "sensitive", "external_seen", "not_present"]);
const sortGroup = (item: PendingMemoryItem) => item.reason && WAITS_BECAUSE.has(item.reason) ? item.reason : "other";

/** Most recently used first; never-used ones after, newest edit first. */
export function byRecentUse(a: MemoryEntry, b: MemoryEntry): number {
  const used = (b.last_used_at ?? "").localeCompare(a.last_used_at ?? "");
  return used || (b.updated_at ?? "").localeCompare(a.updated_at ?? "");
}

const LIVE = new Set(["active", "paused"]);
const FIRST_ROWS = 12;
/** How many entries one request brings. */
const PAGE = 100;
/** How often the list is read again from its start when it changed meanwhile. */
const TRIES = 3;

/** Every entry: search, filters, order and numbers here are only true of the whole list. It comes in parts, newest change first,
 *  and may change in between. So each part starts with the last entry of the one before, and the first part is asked for once
 *  more at the end: if either is not as it was, an entry could be missing, and it is read again. `whole`: false when a part
 *  could not be read, or the list never held still; `rows` is then what came. Under 100 entries it is one request. */
async function allMemories(first: MemoryEntry[], wanted: () => boolean): Promise<{ rows: MemoryEntry[]; whole: boolean }> {
  const same = (a: MemoryEntry | undefined, b: MemoryEntry | undefined) => a?.id === b?.id && a?.version === b?.version;
  let rows = first;
  try {
    for (let attempt = 0; attempt < TRIES && wanted(); attempt++) {
      rows = first;
      let still = true;
      for (let part = first; still && part.length === PAGE && wanted();) {
        part = await companionApi.memories(rows.length - 1);
        still = same(part[0], rows[rows.length - 1]);
        if (still) rows = [...rows, ...part.slice(1)];
      }
      if (rows.length < PAGE) return { rows, whole: true };
      const again = await companionApi.memories();
      if (still && again.length === first.length && again.every((row, i) => same(row, first[i]))) return { rows, whole: true };
      first = again;
    }
  } catch { /* what came before it stays */ }
  return { rows, whole: false };
}

/** A titled block on the page: a quiet heading, then rows on one surface. */
function Block({ title, aside, children, testId }: { title: ReactNode; aside?: ReactNode; children: ReactNode; testId?: string }) {
  return <section data-testid={testId} className="flex flex-col gap-1.5">
    <h2 className="flex items-baseline gap-2 px-1 text-[12px] font-semibold text-muted-foreground">{title}
      {aside ? <span className="ml-auto font-normal">{aside}</span> : null}</h2>
    <div className="overflow-hidden rounded-xl border border-border bg-surface">{children}</div>
  </section>;
}

/** Row actions: shown on hover or keyboard focus, so a long list reads as text, not as buttons. */
function HoverActions({ children }: { children: ReactNode }) {
  return <span className="memory-row__actions flex shrink-0 items-center gap-0.5 rounded-lg border border-border bg-background p-0.5 text-[12px]">{children}</span>;
}
const actionClass = "rounded-md px-2 py-0.5 text-foreground hover:bg-fill disabled:opacity-50";

function RailRow({ icon, title, sub, children }: { icon: ReactNode; title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return <div className="flex items-start gap-2.5 border-t border-border px-3.5 py-2.5 first:border-t-0">
    <span className="mt-0.5 shrink-0 text-subtle-foreground">{icon}</span>
    <div className="flex min-w-0 flex-1 flex-col gap-0.5"><span className="text-[13px]">{title}</span>
      {sub ? <span className="text-[12px] text-subtle-foreground">{sub}</span> : null}{children}</div>
  </div>;
}

/** 0.1.52 S5: what Arslan learned from your corrections and its own detours, with its record.
 *  v0.1.64 (INB1): by state, each with why. In use; not in effect (read outside content, conflicts with
 *  another, the setting was off, …); stopped (followed in three failed turns in a row); retired (folded).
 *  Nothing waits for an OK: one that is not in effect is switched on here, after its full text and the
 *  reason are shown. "Restore" on a retired one goes through the same sheet: it may never have been
 *  in effect (#460 review, F1). */
function LearnedPractices({ lessons, busy, change }: {
  lessons: Lesson[]; busy: boolean; change: (operation: () => Promise<unknown>) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [showRetired, setShowRetired] = useState(false);
  const current = lessons.filter(lesson => lesson.status === "active");
  const waiting = lessons.filter(lesson => lesson.status === "proposed");
  const stopped = lessons.filter(lesson => lesson.status === "stale");
  const retired = lessons.filter(lesson => lesson.status === "archived");
  const source = { user_correction: "companion.sourceUser", detour: "companion.sourceDetour", machine_quirk: "companion.sourceQuirk" } as const;
  // One from a text the user pasted (`kept`) isn't their correction; it is named as a note from one is.
  const from = (lesson: Lesson) => t(lesson.evidence?.read ? "memoryPage.origin_read"
    : lesson.evidence?.kept ? "memoryPage.origin_auto_noticed" : source[lesson.source]);
  // A waiting one learned before v0.1.64 has no reason written: the server counts it as outside content,
  // and the page says it was not recorded. A retired one with no reason written says "retired".
  const reasonOf = (lesson: Lesson) => lesson.status === "proposed" && !lesson.evidence?.not_in_effect ? "legacy"
    : lesson.not_in_effect || (lesson.status === "stale" ? "failed_repeatedly"
      : lesson.status === "archived" ? "retired" : "outside_content");
  const remove = async (lesson: Lesson) => {
    if (await confirmSheet({ title: t("memoryPage.deletePracticeTitle"), body: t("memoryPage.deletePracticeBody"), action: t("companion.remove") }))
      await change(() => lessonsApi.remove(lesson.id));
  };
  const turnOn = async (lesson: Lesson) => {
    const reason = reasonOf(lesson);
    const rivalId = lesson.evidence?.conflicts_with;
    const rival = typeof rivalId === "number" ? lessons.find(other => other.id === rivalId) : undefined;
    const body = <div data-testid="practice-open-sheet" className="flex flex-col gap-2.5">
      <dl className="flex flex-col gap-1 rounded-lg bg-fill px-3 py-2.5">
        <dt className="text-[11px] text-subtle-foreground">{t("companion.practiceWhen")}</dt>
        <dd className="text-[14px] text-foreground">{lesson.situation}</dd>
        <dt className="mt-1 text-[11px] text-subtle-foreground">{t(lesson.polarity === "avoid" ? "companion.practiceAvoid" : "companion.practiceDo")}</dt>
        <dd className="text-[14px] text-foreground">{lesson.advice}</dd>
        {lesson.scope && <dt className="mt-1 text-[11px] text-subtle-foreground">{t("companion.practiceWhere")}</dt>}
        {lesson.scope && <dd className="font-mono text-[12.5px] text-foreground [overflow-wrap:anywhere]">{lesson.scope.folder}</dd>}
        <dd className="mt-1 text-[11px] text-subtle-foreground">{t("companion.practiceFrom", { source: from(lesson) })}</dd>
      </dl>
      <p className="font-semibold text-ask">{t("companion.practiceWhyNot", { reason: t(`companion.why_${reason}`) })}</p>
      <p>{t(`companion.whyDetail_${reason}`)}</p>
      {rival && <p>{t("companion.practiceRival", { text: rival.text })}</p>}
    </div>;
    if (await confirmSheet({ title: t("companion.practiceOpenTitle"), body, action: t("companion.practiceTurnOn"),
      cancel: t("companion.practiceNotNow"), destructive: false }))
      await change(() => lessonsApi.setStatus(lesson.id, "active", lesson.updated_at));
  };
  // L11 (b): where a practice narrowed to one folder applies. Not a Tag, which never wraps: a long path has to. The
  // newline only marks where each language puts the folder, so the path can sit in its own element.
  const scopeTag = (folder: string) => {
    const [before, after] = t("companion.practiceOnlyIn", { folder: "\n" }).split("\n");
    return <span data-testid="practice-scope" className="inline-flex min-w-0 items-center gap-1 rounded-lg bg-fill px-[7px] py-0.5 text-[11px] text-foreground">
      <Folder size={11} className="shrink-0" aria-hidden="true" />
      <span className="min-w-0 [overflow-wrap:anywhere]">{before}<code className="font-mono text-[10.5px]">{folder}</code>{after}</span>
    </span>;
  };
  const row = (lesson: Lesson) => {
    const switchedOn = lesson.status === "active";
    const reasonTag = !switchedOn && reasonOf(lesson) !== "retired";
    return <div key={lesson.id} data-testid={`practice-${lesson.id}`} className="memory-row group flex items-center gap-3 border-t border-border px-4 py-2.5 first:border-t-0">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="break-words text-[14px] leading-snug">{lesson.text}</span>
        <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-subtle-foreground">
          {lesson.scope && scopeTag(lesson.scope.folder)}
          {reasonTag && <Tag tone={lesson.status === "stale" ? "danger" : "ask"}>{t(`companion.whyShort_${reasonOf(lesson)}`)}</Tag>}
          <Tag>{from(lesson)}</Tag>{lesson.pinned ? <Tag>{t("companion.practiceUnpin")}</Tag> : null}
          <span>{t("companion.practiceCounts", { recalled: lesson.recalled, followed: lesson.followed, succeeded: lesson.succeeded, failed: lesson.failed })}</span>
        </span>
      </div>
      <HoverActions>
        {switchedOn ? <button className={actionClass} disabled={busy} onClick={() => void change(() => lessonsApi.setStatus(lesson.id, "archived"))}>{t("companion.practiceRetire")}</button>
          : <button className={actionClass} disabled={busy} onClick={() => void turnOn(lesson)}>{t(lesson.status === "archived" ? "companion.practiceRestore" : "companion.practiceViewAndTurnOn")}</button>}
        {lesson.status === "active" && <button className={actionClass} disabled={busy} onClick={() => void change(() => lessonsApi.pin(lesson.id, !lesson.pinned))}>{t(lesson.pinned ? "companion.practiceUnpin" : "companion.practicePin")}</button>}
        <button className={`${actionClass} !text-destructive`} disabled={busy} onClick={() => void remove(lesson)}>{t("companion.remove")}</button>
      </HoverActions>
    </div>;
  };
  const section = (testId: string, title: string, rows: Lesson[]) => rows.length > 0 && <div data-testid={testId} className="flex flex-col gap-1">
    <h3 className="px-1 text-[12px] font-semibold text-muted-foreground">{title} · {rows.length}</h3>
    <div className="overflow-hidden rounded-xl border border-border bg-surface">{rows.map(row)}</div>
  </div>;
  if (!lessons.length) return null;
  return <div data-testid="learned-practices" className="flex flex-col gap-1.5">
    <Block title={t("memoryPage.practices")}>
      {current.map(row)}
      {!current.length && <p className="px-4 py-3 text-[13px] text-subtle-foreground">{t("companion.practicesHint")}</p>}
    </Block>
    {current.some(lesson => lesson.scope) && <p className="max-w-[65ch] px-1 text-[11.5px] text-muted-foreground">{t("companion.practiceScopeHint")}</p>}
    {section("practices-not-in-effect", t("companion.practicesNotInEffect"), waiting)}
    {section("practices-stopped", t("companion.practicesStopped"), stopped)}
    {retired.length > 0 && <button className="self-start px-1 text-[12px] text-muted-foreground hover:text-foreground" aria-expanded={showRetired}
      onClick={() => setShowRetired(value => !value)}>{t("companion.practiceRetired", { count: retired.length })}</button>}
    {showRetired && <div className="overflow-hidden rounded-xl border border-border bg-surface opacity-75">{retired.map(row)}</div>}
  </div>;
}

type Dialog = { kind: "edit"; entry?: MemoryEntry } | { kind: "history" | "source"; entry: MemoryEntry } | { kind: "proposal"; proposal: MemoryProposal };

export interface MemoryListProps {
  /** Bumped by the page's "Add › Remember something": opens the editor. */
  addRequest?: number;
  /** Called once the editor is open, so a later remount does not open it again. */
  onAddHandled?: () => void;
  /** Feed material / write a note / browse: the page shows its materials view. */
  onOpenMaterials?: (mode: "browse" | "feed" | "note") => void;
}

/**
 * Memory, as one page (0.1.55 §13, board Memory-List-v3): what waits for you, what is
 * always in view, what Arslan knows about you (most recently used first, with how
 * often it was used this week), and what it learned — with materials, this week's
 * use and who can use memory on the right.
 */
export default function MemoryList({ addRequest = 0, onAddHandled, onOpenMaterials }: MemoryListProps) {
  const { t, i18n } = useTranslation();
  const [entries, setEntries] = useState<MemoryEntry[]>([]);
  // The entries always in view, however old: `entries` holds the newest ones only. Null: the server couldn't say.
  const [placed, setPlaced] = useState<MemoryEntry[] | null>(null);
  // v0.1.68: the user's notes the upgrade put back in use, apart until he deletes or keeps them. `taken`: deleted as far
  // as the page shows (BroughtBack).
  const [back, setBack] = useState<MemoryEntry[]>([]);
  const [taken, setTaken] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [pending, setPending] = useState<PendingMemoryItem[]>([]);
  const [stats, setStats] = useState<MemoryStats | null>(null);
  const [loading, setLoading] = useState(true);
  // Part of the list could not be read: the numbers say "+", and a button tries again.
  const [moreEntries, setMoreEntries] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState("all");
  const [showAll, setShowAll] = useState(false);
  const [showPending, setShowPending] = useState(false);
  const [showOther, setShowOther] = useState(false);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [noticed, setNoticed] = useState(0);
  const [practices, setPractices] = useState<Lesson[]>([]);
  const generation = useRef(0);
  const reload = useCallback(async () => {
    const request = ++generation.current;
    setLoading(true); setError(null);
    try {
      const [memories, inView, returned, projectRows, waiting, earlier, learned, numbers] = await Promise.all([companionApi.memories(),
        companionApi.inView().catch(() => null), companionApi.broughtBack().catch(() => [] as MemoryEntry[]), companionApi.projects(),
        loadPendingMemory().catch(() => [] as PendingMemoryItem[]), companionApi.noticedEarlier().catch(() => ({ count: 0 })),
        lessonsApi.list().catch(() => [] as Lesson[]), companionApi.memoryStats().catch(() => null)]);
      const list = await allMemories(memories, () => request === generation.current);
      if (request === generation.current) {
        setNoticed(earlier.count); setPractices(learned); setStats(numbers);
        setEntries(list.rows); setPlaced(inView); setBack(returned); setProjects(projectRows); setPending(waiting);
        setMoreEntries(!list.whole);
        if (!list.whole) setError("brain.read_failed");
      }
    } catch { if (request === generation.current) setError("brain.read_failed"); }
    finally { if (request === generation.current) setLoading(false); }
  }, [t]);
  useEffect(() => { void reload(); return () => { generation.current++; }; }, [reload]);
  useEffect(() => {
    if (addRequest > 0) { setDialog({ kind: "edit" }); onAddHandled?.(); }
  }, [addRequest, onAddHandled]);
  const saved = () => { setDialog(null); void reload(); };
  const scopeName = (entry: MemoryEntry) => entry.scope.kind === "project"
    ? projects.find(project => project.id === entry.scope.id)?.name ?? t("companion.project")
    : `${t(`companion.${entry.scope.kind}`)}${entry.scope.id ? ` · ${entry.scope.id}` : ""}`;
  const sourceName = (kind: string) => t(`companion.${["manual", "user_message", "host", "worker", "extractor", "legacy"].includes(kind) ? kind : "unknownSource"}`);

  // I5 (#1116 round 3): every active in-view copy goes out, each with its own values, so one click clears the tag.
  // If one fails (changed since), those that went stay out and the reload still shows the one left.
  async function takeOutOfView(entry: MemoryEntry) {
    for (const copy of entry.in_view_copies?.length ? entry.in_view_copies : [entry])
      await companionApi.editMemory(copy, withCore(copy, null), false);
  }
  // I5: Pause reaches every active copy, or the statement stays in effect behind a row that still reads active;
  // Resume stays on the lead (one active copy is enough). A failure leaves the reload showing what is left.
  async function pause(entry: MemoryEntry) {
    for (const copy of entry.active_copies?.length ? entry.active_copies : [entry])
      await companionApi.setMemoryStatus(copy, "paused");
  }
  async function change(operation: () => Promise<unknown>) {
    setBusy(true); setError(null);
    try { await operation(); setDialog(null); await reload(); }
    catch (cause) {
      // Refused as stale: show the current version, so trying again sends it (#466 review).
      if (cause instanceof ApiError && cause.message.includes("version_conflict")) await reload();
      setError(companionError(cause));
    }
    finally { setBusy(false); }
  }
  async function answer(run: () => Promise<unknown>) {
    await change(run);
    announceProactiveChange();
  }
  async function remove(entry: MemoryEntry) {
    // I5: a row may stand for copies the list doesn't show; the confirmation says how many go (the audit, 2026-12-03).
    const body = (entry.copies ?? 1) > 1 ? t("memoryPage.deleteBodyCopies", { count: entry.copies }) : t("memoryPage.deleteBody");
    if (await confirmSheet({ title: t("memoryPage.deleteTitle"), body, action: t("companion.remove") }))
      await change(() => companionApi.deleteMemory(entry));
  }

  const needle = query.toLocaleLowerCase().trim();
  const inScope = (entry: MemoryEntry) => scope === "all" || (scope === "global" ? entry.scope.kind === "global"
    : entry.scope.kind === "project" && entry.scope.id === scope.slice("project:".length));
  const matches = (entry: MemoryEntry) => inScope(entry) && (entry.content ?? "").toLocaleLowerCase().includes(needle);
  const apart = useMemo(() => new Set(back.map(entry => entry.id)), [back]);
  const live = useMemo(() => entries.filter(entry => LIVE.has(entry.status) && !apart.has(entry.id)).sort(byRecentUse), [entries, apart]);
  const visible = live.filter(matches);
  const other = entries.filter(entry => !LIVE.has(entry.status) && entry.status !== "proposed" && matches(entry));
  const shown = showAll || needle ? visible : visible.slice(0, FIRST_ROWS);

  const entryRow = (entry: MemoryEntry) => {
    const set = coreSetFor(entry);
    const uses = entry.uses_this_week ?? 0;
    return <div key={entry.id} data-testid={`memory-${entry.id}`} className={`memory-row group flex items-center gap-3 border-t border-border px-4 py-2.5 first:border-t-0 ${entry.status === "active" ? "" : "opacity-70"}`}>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="whitespace-pre-wrap break-words text-[14px] leading-snug">{entry.content ?? t("companion.credentialError")}</span>
        <span className="flex flex-wrap items-center gap-1.5 text-[11px] text-subtle-foreground">
          <Tag>{t(`companion.${entry.kind}`)}</Tag>
          {entry.scope.kind !== "global" && <Tag tone="info">{scopeName(entry)}</Tag>}
          {inViewOf(entry) && <Tag>{t("memoryPage.inViewTag")}</Tag>}
          {entry.status === "paused" && <Tag>{t(entry.against ? "companion.practicesNotInEffect" : "memoryPage.paused")}</Tag>}
          {entry.against && <span data-testid={`memory-against-${entry.id}`}>{entry.against.content === null ? t("memoryPage.againstGone")
            : t("memoryPage.against", { text: entry.against.content })}</span>}
          {entry.status !== "active" && entry.status !== "paused" && <Tag>{t(`companion.${entry.status}`)}</Tag>}
          {/* I5: a warning, so the strictest among the row's copies; the row's own values (edits send them) are its lead's. */}
          {(entry.strictest_sensitivity ?? entry.sensitivity) !== "normal" && <Tag tone="danger">{t("memoryPage.sensitive")}</Tag>}
          {(entry.loosest_use ?? entry.use_policy) !== "cloud_allowed" && <Tag>{t("memoryPage.localOnly")}</Tag>}
          {entry.copies_differ && <Tag tone="ask">{t("memoryPage.copiesDiffer")}</Tag>}
          {entry.confirmation_kind && <span>{t(`memoryPage.origin_${entry.origin === "read" || entry.origin === "kept" ? entry.origin : entry.confirmation_kind}`, { defaultValue: "" })}</span>}
          {entry.from_call && <span>{t("memoryPage.fromCall", { date: new Date(entry.from_call).toLocaleDateString(i18n.resolvedLanguage) })}</span>}
          <button className="hover:text-foreground" onClick={() => setDialog({ kind: "source", entry })}>{t("companion.source")}</button>
        </span>
      </div>
      <span data-testid={`memory-uses-${entry.id}`} className="memory-row__meta shrink-0 text-[12px] text-subtle-foreground">
        {uses > 0 ? t("memoryPage.usedTimes", { count: uses }) : t("memoryPage.notUsed")}</span>
      <HoverActions>
        {set && entry.status === "active" && entry.content && <button className={actionClass} disabled={busy || loading}
          onClick={() => void change(() => inViewOf(entry) ? takeOutOfView(entry) : companionApi.editMemory(entry, withCore(entry, set.key), false))}>
          {t(inViewOf(entry) ? "companion.takeOutOfView" : "companion.keepInView")}</button>}
        <button className={actionClass} disabled={busy || loading || entry.sensitivity === "secret"} onClick={() => setDialog({ kind: "edit", entry })}>{t("companion.edit")}</button>
        {LIVE.has(entry.status) && <button className={actionClass} disabled={busy || loading}
          onClick={() => void change(() => entry.status === "active" ? pause(entry) : companionApi.setMemoryStatus(entry, "active"))}>{t(entry.status === "active" ? "companion.pause" : entry.against ? "companion.practiceTurnOn" : "companion.resume")}</button>}
        <button className={actionClass} disabled={busy || loading} onClick={() => setDialog({ kind: "history", entry })}>{t("companion.history")}</button>
        {/* Not in the batch: its line promises 10 seconds to undo a delete, and only "Delete all" gives them. */}
        {!apart.has(entry.id) && <button className={`${actionClass} !text-destructive`} disabled={busy || loading} onClick={() => void remove(entry)}>{t("companion.remove")}</button>}
      </HoverActions>
    </div>;
  };

  const coreRows = (key: "about_you" | "notes") => (placed ?? entries).filter(entry => inViewOf(entry) === key && entry.status === "active"
    && !(taken && apart.has(entry.id)));
  const coreCard = (set: (typeof CORE_SETS)[number]) => {
    const rows = coreRows(set.key);
    const budget = stats?.core[set.key];
    const used = budget?.used ?? rows.reduce((sum, entry) => sum + (entry.content ?? "").replace(/\s+/g, " ").trim().length, 0);
    const cap = budget?.cap ?? 0;
    return <div key={set.key} data-testid={`in-view-${set.key}`} className="flex min-w-0 flex-1 flex-col gap-2 rounded-xl border border-border bg-surface px-3.5 py-3">
      <span className="flex items-baseline justify-between gap-2 text-[13px] font-semibold">{t(set.label)}
        {cap > 0 && <span className="font-mono text-[11px] font-normal text-subtle-foreground">{t("memoryPage.inViewChars", { used, cap })}</span>}</span>
      {cap > 0 && <div className="h-1 rounded-full bg-fill" aria-hidden="true"><div className="h-full rounded-full bg-foreground" style={{ width: `${Math.min(100, Math.round(100 * used / cap))}%` }} /></div>}
      {rows.length ? <ul className="flex flex-col gap-1">{rows.map(entry => <li key={entry.id} className="group flex items-start gap-2 text-[12px] text-muted-foreground">
        <span className="min-w-0 flex-1 line-clamp-2 break-words">{entry.content}</span>
        <button className="shrink-0 text-subtle-foreground hover:text-foreground" aria-label={t("companion.takeOutOfView")} title={t("companion.takeOutOfView")} disabled={busy || loading}
          onClick={() => void change(() => takeOutOfView(entry))}><PinOff size={13} /></button>
      </li>)}</ul> : <span className="text-[12px] text-subtle-foreground">{t("memoryPage.inViewEmpty")}</span>}
      {(budget?.left_out ?? 0) > 0 && <span className="text-[11px] text-ask">{t("memoryPage.inViewLeftOut", { count: budget!.left_out })}</span>}
    </div>;
  };

  const pendingLabel = (item: PendingMemoryItem) => item.sensitive ? t("pendingMemory.keepLocal") : t("pendingMemory.keep");

  return <section className="h-full overflow-y-auto px-5 py-5 sm:px-8" aria-label={t("memoryPage.title")}>
    <div className="mx-auto flex max-w-6xl flex-col gap-5 lg:flex-row lg:items-start">
      <div className="flex min-w-0 flex-1 flex-col gap-5">
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex h-8 min-w-40 flex-1 items-center gap-1.5 rounded-lg bg-fill px-2.5 text-[13px] text-subtle-foreground">
            <Search size={13} aria-hidden="true" />
            <input type="search" className="min-w-0 flex-1 bg-transparent text-foreground outline-none placeholder:text-subtle-foreground"
              aria-label={t("memoryPage.search")} placeholder={t("memoryPage.search")} value={query} onChange={event => setQuery(event.target.value)} />
          </label>
          <select data-testid="memory-scope" className="h-8 rounded-lg border border-border bg-background px-2 text-[12px] text-muted-foreground"
            aria-label={t("companion.scope")} value={scope} onChange={event => setScope(event.target.value)}>
            <option value="all">{t("memoryPage.scopeAll")}</option>
            <option value="global">{t("memoryPage.scopeGlobal")}</option>
            {projects.map(project => <option key={project.id} value={`project:${project.id}`}>{project.name}</option>)}
          </select>
        </div>

        {error && <Notice tone="error" role="alert">{t(error)}</Notice>}
        {loading && !entries.length && <p role="status" className="text-sm text-muted-foreground">{t("companion.loading")}</p>}

        {/* INB2 (v0.1.64): "To sort", folded. What was not remembered directly, by why it waits; nothing here is
            pushed or counted in the badge, and nothing is answered on its own: every row stays as it was until
            the user answers it, and "Use all" for what was noticed earlier stays.
            v0.1.66 (memory merge): the one review inbox; the graph's inbox and the v1 curation cards are gone.
            DELETE-BY: v0.1.70 when memory files land (the "To sort" rows are merged into them). Re-dated 2026-12-14
            (owner): memory files landing not met (they are unscheduled). */}
        {(pending.length > 0 || noticed > 0) && <section data-testid="memory-to-sort" className="overflow-hidden rounded-xl bg-ask-soft">
          <h2 className="text-[12px]">
            <button type="button" aria-expanded={showPending} onClick={() => setShowPending(value => !value)}
              className="flex w-full items-baseline gap-2 px-4 pb-1 pt-2.5 text-left font-semibold text-ask">
              {t("memoryPage.toSort")} <span data-testid="to-sort-count" className="font-mono">{pending.length}</span>
              <span className="truncate font-normal text-muted-foreground">· {t("memoryPage.toSortHint")}</span>
              <span className="ml-auto shrink-0 font-normal text-muted-foreground">{showPending ? t("memoryPage.toSortClose") : t("memoryPage.toSortOpen")}</span>
            </button>
          </h2>
          {showPending && noticed > 0 && <div data-testid="noticed-earlier" className="border-t border-ask/10">
            <ProposalRow text={t("companion.noticedEarlier", { count: noticed })} actions={
              <Button size="sm" tone="primary" disabled={busy} onClick={async () => {
                setBusy(true);
                try { await companionApi.acceptNoticedEarlier(); setNoticed(0); await reload(); }
                catch { setError("brain.read_failed"); }
                finally { setBusy(false); }
              }}>{t("companion.useAll")}</Button>} />
          </div>}
          {showPending && TO_SORT.map(group => {
            const rows = pending.filter(item => sortGroup(item) === group);
            return rows.length > 0 && <div key={group} data-testid={`to-sort-group-${group}`} className="border-t border-ask/10">
              <h3 className="px-4 pb-0.5 pt-2 text-[11px] font-semibold text-ask">{t(`memoryPage.toSortGroup_${group}`)} <span className="font-mono">{rows.length}</span></h3>
              {rows.map(item => <ProposalRow key={item.key} testId={`pending-memory-${item.key}`} text={item.text}
                meta={<>{item.sensitive ? <Tag tone="danger">{t("memoryPage.sensitive")}</Tag> : null}
                  {item.proposal?.waits_because ? <Tag>{t(`chat.memoryWhy_${item.proposal.waits_because}`)}</Tag> : null}
                  {item.proposal && <button className="hover:text-foreground" onClick={() => setDialog({ kind: "proposal", proposal: item.proposal! })}>{t("memoryPage.review")} ›</button>}</>}
                actions={<>
                  <Button size="sm" tone="primary" disabled={busy} onClick={() => void answer(item.accept)}>{pendingLabel(item)}</Button>
                  <Button size="sm" disabled={busy} onClick={() => void answer(item.reject)}>{t("pendingMemory.drop")}</Button>
                </>} />)}
            </div>;
          })}
        </section>}

        <BroughtBack rows={back} row={entryRow} disabled={busy || loading} onTaken={setTaken}
          onKeep={() => void change(() => companionApi.keepBroughtBack())}
          onDeleted={async deleted => {
            const stays = (entry: MemoryEntry) => !deleted.includes(entry.id);
            setBack(rows => rows.filter(stays)); setEntries(rows => rows.filter(stays)); setPlaced(rows => rows && rows.filter(stays));
            await reload();
          }} />

        <section data-testid="in-view" className="flex flex-col gap-1.5">
          <h2 className="px-1 text-[12px] font-semibold text-muted-foreground">{t("memoryPage.inView")}</h2>
          <div className="flex flex-col gap-3 sm:flex-row">{CORE_SETS.map(coreCard)}</div>
        </section>

        {/* Nothing but the batch above: no empty block that says nothing is remembered. */}
        {(live.length > 0 || !back.length) && <Block testId="memory-about" title={t("memoryPage.aboutYou")}
          aside={visible.length > FIRST_ROWS && !needle && <button className="hover:text-foreground" aria-expanded={showAll} onClick={() => setShowAll(value => !value)}>
            {showAll ? t("memoryPage.showFewer") : `${t("memoryPage.showAll", { count: moreEntries ? `${visible.length}+` : visible.length })} ›`}</button>}>
          {shown.map(entryRow)}
          {!loading && !error && !visible.length && <p className="px-4 py-8 text-center text-[13px] text-subtle-foreground">{t(live.length ? "memoryPage.noMatches" : "memoryPage.empty")}</p>}
        </Block>}
        {moreEntries && (showAll || needle) && <div className="flex flex-col items-start gap-2 px-1"><p className="text-xs text-muted-foreground">{t("companion.loadedSearch")}</p>
          <Button size="sm" disabled={loading || busy} onClick={() => void reload()}>{t("companion.loadMore")}</Button></div>}
        {other.length > 0 && <div className="flex flex-col gap-1.5">
          <button className="self-start px-1 text-[12px] text-muted-foreground hover:text-foreground" aria-expanded={showOther}
            onClick={() => setShowOther(value => !value)}>{t("memoryPage.notInUse", { count: moreEntries ? `${other.length}+` : other.length })}</button>
          {showOther && <div className="overflow-hidden rounded-xl border border-border bg-surface">{other.map(entryRow)}</div>}
        </div>}

        <LearnedPractices lessons={practices} busy={busy || loading} change={change} />
      </div>

      <aside data-testid="memory-rail" className="flex w-full shrink-0 flex-col gap-4 lg:w-[262px]">
        <Block title={t("memoryPage.materials")}>
          <RailRow icon={<FileText size={14} />} title={t("memoryPage.materialsCount", { materials: stats?.materials.count ?? 0, notes: stats?.notes.count ?? 0 })}
            sub={stats?.materials.latest || stats?.notes.latest ? t("memoryPage.latest", { name: fileName(stats?.materials.latest ?? stats?.notes.latest ?? "") }) : undefined} />
          <div className="flex flex-wrap gap-1.5 border-t border-border px-3.5 py-2.5">
            <Button size="sm" onClick={() => onOpenMaterials?.("feed")}>{t("memoryPage.feed")}</Button>
            <Button size="sm" onClick={() => onOpenMaterials?.("note")}>{t("memoryPage.writeNote")}</Button>
            <Button size="sm" tone="plain" onClick={() => onOpenMaterials?.("browse")}>{t("memoryPage.browse")} ›</Button>
          </div>
        </Block>
        {stats && <Block testId="memory-week" title={t("memoryPage.week")}>
          <RailRow icon={<Sparkles size={14} />} title={t("memoryPage.weekRecalled", { count: stats.retrievals })} sub={t("memoryPage.weekConversations", { count: stats.conversations })} />
          <RailRow icon={<Sparkles size={14} />} title={t("memoryPage.weekNew", { count: stats.new_entries })} />
          <RailRow icon={<Sparkles size={14} />} title={t("memoryPage.weekEdits", { count: stats.user_edits })} />
        </Block>}
        <div className="flex flex-col gap-1.5">
          <Block testId="memory-who" title={t("memoryPage.who")}>
            <RailRow icon={<Laptop size={14} />} title={t("memoryPage.whoLocal")} sub={t("memoryPage.whoLocalValue")} />
            <RailRow icon={<Globe size={14} />} title={t("memoryPage.whoCloud")}
              sub={t(stats?.remember_in_conversations === false ? "memoryPage.whoCloudOff" : "memoryPage.whoCloudOn")} />
            <RailRow icon={<KeyRound size={14} />} title={t("memoryPage.whoSensitive")} sub={t(stats?.sensitive_in_conversations ? "memoryPage.whoSensitiveOn" : "memoryPage.whoSensitiveOff")} />
          </Block>
          <p className="flex flex-col gap-0.5 px-1 text-[12px] text-subtle-foreground">
            <button className="self-start hover:text-foreground" onClick={() => openSection("settings", "memory")}>{t("memoryPage.whoFoot")} ›</button>
          </p>
        </div>
      </aside>
    </div>
    {dialog?.kind === "edit" && <MemoryEditor entry={dialog.entry} projects={projects} onClose={() => setDialog(null)} onSaved={saved} />}
    {dialog?.kind === "history" && <MemoryHistory entry={dialog.entry} onClose={() => setDialog(null)} />}
    {dialog?.kind === "proposal" && <ReviewProposal proposal={dialog.proposal} scopeLabel={scopeName(dialog.proposal.entry)} onClose={() => setDialog(null)} onSaved={saved} />}
    {dialog?.kind === "source" && <CompanionDialog title={t("companion.source")} onClose={() => setDialog(null)}>
      <StyleReferenceView reference={dialog.entry.style_reference} />
      <ul className="space-y-3">{dialog.entry.sources.map(source => <li key={source.id} className="rounded-lg border border-border p-3 text-sm">
        <p>{sourceName(source.kind)}{source.observed_at && <> · <time dateTime={source.observed_at}>{new Date(source.observed_at).toLocaleString(i18n.resolvedLanguage)}</time></>}</p><dl className="mt-2 space-y-1 break-all text-xs text-muted-foreground">{Object.entries(source.reference).map(([key, value]) => <div key={key}><dt className="inline">{key}: </dt><dd className="inline">{String(value)}</dd></div>)}</dl>
      </li>)}</ul>
      {!dialog.entry.sources.length && <p className="text-sm">{t("companion.unknownSource")}</p>}
    </CompanionDialog>}
  </section>;
}
