import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../../api/client";
import type { ArslanServerMessage, RunCheckpoint, TurnUndone, UndoneRun } from "../../api/client.types";
import { useArslanStore } from "../../stores/arslanStore";
import { Button, Dialog, toast } from "../kit";
import { isolate } from "../CapabilitySwitches";
import { formatUiDateTime } from "../../lib/localeFormatting";

/** S3b: a conversation was taken back; `detail` is the undo's result with the conversation's history now
 * (App replaces the open conversation's messages with it). */
export const TURN_UNDONE_EVENT = "arslan:turn-undone";
export type TurnUndoneDetail = NonNullable<TurnUndone["conversation"]>;

/** App: the open conversation shows what the server now has (the store's own history handling). */
export function showUndone(detail: TurnUndoneDetail | undefined, openConversationId: string): boolean {
  if (!detail || detail.conversation_id !== openConversationId) return false;
  useArslanStore.getState().handleFrame({ type: "history", messages: detail.history } as ArslanServerMessage);
  return true;
}

const SKIPS = new Set(["too_large", "low_disk", "other_volume", "unreadable"]);
const KNOWN = new Set(["none", "job", "not_own_turn", "already", "summarised", "running", "finishing",
  "not_finished", "changed"]);
type Failed = Omit<UndoneRun, "run_id">;

/** What could not be put back, from a files result ("both" refused with files_failed). v0.1.66: a path whose version
 *  went to the Trash and couldn't come back says the name it has there. #1161: so does one that went to the Trash
 *  where what is under that name now isn't what was checked (never moved back). */
function failedPaths(files: { runs?: Failed[] } | undefined, inTrash: (name: string) => string,
  unconfirmed: (name: string) => string, noTrash = ""): string[] {
  const said = (r: Failed, rel: string) => {
    if (noTrash && r.no_trash?.includes(rel)) return `${rel} (${noTrash})`;     // #1161: the user's "A"
    const odd = r.unconfirmed?.[rel];
    if (odd) return `${rel} (${unconfirmed(odd.split("/").pop() ?? "")})`;
    return r.in_trash?.[rel] ? `${rel} (${inTrash(r.in_trash[rel].split("/").pop() ?? "")})` : rel;
  };
  return (files?.runs ?? []).flatMap((r) => [
    ...(r.failed ?? []).map((rel) => said(r, rel)),
    ...(r.git === "failed" ? [said(r, ".git")] : [])]);
}

const KEPT = ["changed", "with", "copy", "missing"] as const;
type Stayed = Record<(typeof KEPT)[number], string[]> & { git: boolean };

/** What an undo left as it was although it was asked for (what couldn't be put back is `failedPaths`), or null when it
 *  all came back. `changed`: changed since the run; `copy`: its saved copy isn't as saved; `with`: the rest of a change
 *  that goes back whole or not at all; `missing`: not in the saved copy; `git`: the repository, kept. The runs come newest
 *  first, so a path a later run kept and an earlier one then put back came back. */
function whatStayed(runs: Failed[]): Stayed | null {
  const why = new Map<string, (typeof KEPT)[number]>();
  let git = false;
  for (const r of runs) {
    for (const rel of [...(r.restored ?? []), ...(r.trashed ?? [])]) why.delete(rel);
    for (const unit of r.kept_whole ?? []) {
      git ||= unit.paths.some((rel) => rel === ".git" || rel.startsWith(".git/"));
      for (const rel of unit.paths) {
        if (!rel.startsWith(".git/")) why.set(rel, unit.copy_changed.includes(rel) ? "copy" : "with");
      }
    }
    for (const rel of r.user_changed ?? []) why.set(rel, "changed");
    for (const rel of r.not_saved ?? []) why.set(rel, "missing");
    git = r.git === "kept" || (git && r.git !== "restored" && r.git !== "trashed");
  }
  if (!why.size && !git) return null;
  const of = (kind: string) => [...why].filter(([, one]) => one === kind).map(([rel]) => rel);
  return { changed: of("changed"), with: of("with"), copy: of("copy"), missing: of("missing"), git };
}

type Listed = NonNullable<RunCheckpoint["listed"]>["changed"][number];
type Row = { key: string; unit: "repository" | "move" | "unsorted" | "tree" | null; paths: Listed[]; text: string };

/** The box's ticks: one per path, one per change of several paths (`unit`): "a → b" for a move, `.git` for the
 *  repository, every path for a folder that couldn't be sorted; a large folder made during the turn (a fresh clone) is
 *  one row, `dir/` with how many files (the server's `count`). */
export function groupRows(listed: Listed[], group = ""): Row[] {
  const rows: Row[] = [];
  const units = new Map<string, Row>();
  for (const p of listed) {
    if (p.count != null) {
      // #1298 review: a new folder can have a certain row and a changed row with the same `dir/`: the key has the group.
      rows.push({ key: `${group}\u0000${p.folder}\u0000${p.path}`, unit: "tree", paths: [p], text: p.path });
      continue;
    }
    if (!p.unit) {
      rows.push({ key: `${group}\u0000${p.folder}\u0000${p.path}`, unit: null, paths: [p], text: p.path });
      continue;
    }
    let row = units.get(p.unit);
    if (!row) {
      row = { key: `${group}\u0000unit\u0000${p.unit}`, unit: p.unit_kind ?? "move", paths: [], text: "" };
      units.set(p.unit, row);
      rows.push(row);
    }
    row.paths.push(p);
  }
  for (const row of units.values()) {
    const gone = row.paths.find((p) => p.kind === "deleted")?.path ?? "";
    const made = row.paths.find((p) => p.kind !== "deleted")?.path ?? "";
    row.text = row.unit === "move" ? `${gone} → ${made}` : row.paths.map((p) => p.path).join(", ");
  }
  return rows;
}

/** Up to this many rows of a group are listed open; more are folded, always openable. The server names at most 200
 *  paths of each group (`listed`); the rest are counted as "N more" (`counts`). */
const OPEN_ROWS = 8;

/** A line that names files: the first few, and a button with the count of the rest. `names` are ready to show (isolated);
 *  `count` is how many there are when the server cut the list, and `more` then asks for all of them. */
function Names({ text, names, count = names.length, id, className, more }: {
  text: string; names: string[]; count?: number; id: string; className: string; more?: () => void;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  if (count === 0) return null;
  const shown = all ? names : names.slice(0, OPEN_ROWS);
  return <p className={`${className} break-words`} data-testid={id}>
    {t(text, { names: shown.join(", ") })}
    {count > shown.length && <> <button type="button" className="text-primary-text hover:underline" data-testid={`${id}-more`}
      onClick={() => { setAll(true); if (names.length < count) more?.(); }}>
      {t("process.undoMore", { count: count - shown.length })}</button></>}
  </p>;
}

/** What stayed, a line for each reason. */
function StayedLines({ stayed, className }: { stayed: Stayed; className: string }) {
  const { t } = useTranslation();
  return <>
    {KEPT.map((kind) => <Names key={kind} text={`process.undoKept_${kind}`} names={stayed[kind].map(isolate)}
      id={`undo-kept-${kind}`} className={className} />)}
    {stayed.git && <p className={className} data-testid="undo-kept-git">{t("process.undoKeptGit")}</p>}
  </>;
}

/** One group of the box. D1 (2026-12-12, like Claude Code): what the turn certainly wrote is ticked, what else changed
 *  while it ran is unticked (not undone); `flipped` are the rows the user changed from that default. */
function TickList({ group, rows, count, shown, flipped, flip, more }: {
  group: "certain" | "changed"; rows: Row[]; count: number; shown: number; flipped: ReadonlySet<string>;
  flip: (key: string) => void; more: () => void;
}) {
  const { t } = useTranslation();
  if (count === 0) return null;
  const list = <ul className="max-h-40 overflow-y-auto rounded-md border border-border px-2 py-1" data-testid={`undo-list-${group}`}>
    {rows.map((row) => <li key={row.key}>
      <label className="flex min-w-0 items-center gap-2 py-0.5 text-[12.5px]">
        <input type="checkbox" checked={(group === "certain") !== flipped.has(row.key)} onChange={() => flip(row.key)}
          data-testid="undo-tick" data-unit={row.unit ?? undefined} />
        <span className="shrink-0 text-[11px] text-muted-foreground">
          {row.unit === "tree" ? t("process.undoTree", { count: row.paths[0].count })
            : t(row.unit === "repository" ? "process.undoRepository" : row.unit === "move" ? "process.undoMove"
            : row.unit === "unsorted" ? "process.undoUnsorted" : `workbench.${row.paths[0].kind}`)}</span>
        <span className="min-w-0 truncate" title={isolate(row.text)}>{isolate(row.text)}</span>
      </label></li>)}
    {count > shown && <li className="py-0.5">
      {/* Never a silent cap: the rest are named too, on asking (the server's `full`). */}
      <button type="button" className="text-[11.5px] text-primary-text hover:underline" onClick={more}
        data-testid={`undo-more-${group}`}>{t("process.undoMore", { count: count - shown })}</button></li>}
  </ul>;
  return <div className="flex flex-col gap-1" data-testid={`undo-group-${group}`}>
    <p className="text-[13.5px] font-medium text-foreground">{t(`process.undoGroup_${group}`, { count })}</p>
    {group === "changed" && <p className="text-[12.5px] leading-normal text-warning" data-testid="undo-changed-note">
      {t("process.undoChangedNote")}</p>}
    {rows.length <= OPEN_ROWS ? list : <details data-testid={`undo-fold-${group}`}>
      <summary className="cursor-pointer text-[12.5px] text-primary-text">{t("process.undoShowAll", { count })}</summary>
      {list}
    </details>}
  </div>;
}

/**
 * 0.1.63 S3b: what undoing a turn covers, before anything changes. Only the choices that can happen are
 * offered: its files (S3a), its conversation (this turn, every later one, the facts they taught), or both.
 * The later turns that go too are said first and plainly (⓪Plan's Q2). When its files can be undone, the
 * conversation goes only with them: afterwards the reply, and with it this menu, is gone (review 🟡11).
 * The undo is held to the messages this box counted (`last_message_id`, review 🟠1).
 */
export default function UndoTurnSheet({ runId, info, onClose }: {
  runId: number; info: RunCheckpoint; onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [notBack, setNotBack] = useState<string[] | null>(null);
  const [stayed, setStayed] = useState<Stayed | null>(null);
  // It is undone, but not all of it came back: the sheet lists what stayed. The undone conversation is shown on closing,
  // since the reply this sheet belongs to goes with it.
  const [result, setResult] = useState<{ line: string | null; conversation?: TurnUndoneDetail } | null>(null);
  const files = info.exists && !info.restored_at && !info.running;
  // D1 (2026-12-12): what the turn certainly wrote goes back, ticked; what else changed while it ran is listed unticked
  // and stays unless ticked. A change of several paths (a move, `.git`, a large new folder) is one tick, so a tick never
  // splits it (server: units). The server takes the default plus these flips (`keep`, `add`), so a row past the 200
  // listed keeps its default.
  const [full, setFull] = useState<RunCheckpoint | null>(null);
  const shown = files && !info.legacy ? full?.listed ?? info.listed : undefined;
  const more = () => { void api.runCheckpoint(runId, true).then(setFull).catch(() => {}); };
  // What this undo can't bring back. A folder's own path is said when the turn's folders are more than one.
  const unsaved = full?.unsaved ?? info.unsaved;
  const folders = new Set(Object.values(unsaved ?? {}).flat().map((one) => one.folder));
  const where = (one: { folder: string; path: string }, whole = folders.size > 1) =>
    isolate(one.path === "." ? one.folder : whole ? `${one.folder}/${one.path}` : one.path);
  const reason = (code: string) => (SKIPS.has(code) ? ` (${t(`process.undoSkip_${code}`)})` : "");
  const notSaved = [...(info.skipped ?? []).map((s) => isolate(s.path) + reason(s.reason)),
    ...(unsaved?.unreadable ?? []).map((one) => where(one, true) + reason("unreadable"))];
  const certainRows = groupRows(shown?.certain ?? [], "certain");
  const changedRows = groupRows(shown?.changed ?? [], "changed");
  const [flipped, setFlipped] = useState<ReadonlySet<string>>(new Set());
  const flip = (k: string) => setFlipped((now) => { const next = new Set(now); if (next.has(k)) next.delete(k); else next.add(k); return next; });
  const pairs = (rows: Row[]) => rows.filter((row) => flipped.has(row.key))
    .flatMap((row) => row.paths.map(({ folder, path }) => ({ folder, path })));
  // Nothing would go back: every certain row unticked (and none past the listed ones), no other row ticked.
  const nothingTicked = !!shown && pairs(changedRows).length === 0
    && (info.counts?.certain ?? 0) <= shown.certain.length && certainRows.every((row) => flipped.has(row.key));
  // The "Files:" line follows the ticks: the server's counts are the default (the certain paths), each flipped row moves
  // its own paths in or out (a large new folder its `count` new files, the repository one changed item).
  const tally = { changed: info.changed ?? 0, created: info.created ?? 0 };
  for (const [rows, sign] of [[certainRows, -1], [changedRows, 1]] as const) {
    for (const row of rows.filter((r) => flipped.has(r.key))) {
      for (const p of row.paths) {
        if (p.count != null) tally.created += sign * p.count;
        else tally[p.kind === "made" ? "created" : "changed"] += sign;
      }
    }
  }
  const conversation = info.conversation;
  const why = (code: string | null | undefined) => (code && KNOWN.has(code) ? t(`process.undoWhy_${code}`) : null);
  const showConversation = (detail: TurnUndoneDetail) =>
    window.dispatchEvent(new CustomEvent<TurnUndoneDetail>(TURN_UNDONE_EVENT, { detail }));
  const close = () => {
    if (result?.conversation) showConversation(result.conversation);
    onClose();
  };
  const undo = async (what: "files" | "conversation" | "both") => {
    setBusy(true);
    try {
      const keep = what === "conversation" ? [] : pairs(certainRows);
      const add = what === "conversation" ? [] : pairs(changedRows);
      const out = await api.undoTurn(runId, what, info.last_message_id, keep, add);
      // v0.1.66: the result says where every replaced version went; the toast says how many are in the Trash.
      const runs = out.runs ?? out.files?.runs ?? [];
      // #1094 high review: "files" answers 200 even when some paths failed. Those (and any version left in the Trash)
      // stay on the sheet, as a refusal's do, so they can be tried again; never "done".
      const stuck = failedPaths({ runs }, (name) => t("process.undoInTrash", { name }),
        (name) => t("process.undoUnconfirmed", { name }), t("process.undoNoTrash"));
      const left = whatStayed(runs);
      setStayed(left);
      if (stuck.length) {
        setNotBack(stuck);
        return;
      }
      const inTrash = runs.reduce((n, r) => n + Object.keys(r.trash ?? {}).length, 0);
      const line = inTrash ? t("process.undoDoneTrash", { count: inTrash }) : t("process.undoDone");
      if (left) {
        const some = !!out.conversation || inTrash > 0 || runs.some((r) => r.restored?.length || r.git === "restored");
        setResult({ line: some ? line : null, conversation: out.conversation });
        return;
      }
      if (out.conversation) showConversation(out.conversation);
      toast(line);
      onClose();
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail as { code?: string; reason?: string; files?: { runs?: Failed[] } }
        | undefined : undefined;
      if (detail?.code === "files_failed") {
        setNotBack(failedPaths(detail.files, (name) => t("process.undoInTrash", { name }),
        (name) => t("process.undoUnconfirmed", { name }), t("process.undoNoTrash")));  // files can be tried again
        setStayed(whatStayed(detail.files?.runs ?? []));
      } else if (detail?.code === "conversation_failed") {
        const left = whatStayed(detail.files?.runs ?? []);
        if (left) {
          setStayed(left);
          setResult({ line: t("process.undoConversationFailed") });
          return;
        }
        toast(t("process.undoConversationFailed"));
        onClose();
      } else {
        toast(why(detail?.code) ?? t("process.undoFailed"));
      }
    } finally {
      setBusy(false);
    }
  };
  const line = "text-[13.5px] leading-normal text-muted-foreground";
  if (result && stayed) return (
    <Dialog open onClose={close} width={460} testId="undo-turn" title={t("process.undoStayedTitle")}>
      <div className="flex flex-col gap-2.5 px-5 pb-4 pt-2" data-testid="undo-stayed">
        {result.line && <p className={line} data-testid="undo-result">{result.line}</p>}
        <StayedLines stayed={stayed} className={line} />
        <div className="mt-1.5 flex"><Button tone="secondary" grow={1} onClick={close} data-testid="undo-close">{t("kit.close")}</Button></div>
      </div>
    </Dialog>
  );
  return (
    <Dialog open onClose={onClose} busy={busy} width={460} testId="undo-turn" title={t("process.undoTitle")}>
      <div className="flex flex-col gap-2.5 px-5 pb-4 pt-2">
        {conversation && (info.later_turns ?? 0) > 0 && (
          <p className="text-[14px] font-semibold text-warning" data-testid="undo-later-turns">
            {t("process.undoLater", { count: info.later_turns })}</p>
        )}
        {conversation ? <>
          <p className={line}>{t("process.undoMessages", { count: info.messages_after ?? 0 })}</p>
          {(info.facts ?? 0) > 0 && <p className={line} data-testid="undo-facts">{t("process.undoFacts", { count: info.facts })}</p>}
          <p className={line} data-testid="undo-phone">{t("process.undoPhone")}</p>
        </> : <p className={line} data-testid="undo-why">{why(info.reason)}</p>}
        {files ? <>
          <p className={line} data-testid="undo-files-line">{t("process.undoFiles", tally)}</p>
          {(["secret", "maybe", "other"] as const).map((kind) => <Names key={kind} text={`process.undoUnsaved_${kind}`}
            names={(unsaved?.[kind] ?? []).map((one) => where(one))} count={info.unsaved_counts?.[kind] ?? 0} more={more}
            id={`undo-unsaved-${kind}`} className={kind === "secret" ? "text-[13.5px] leading-normal text-warning" : line} />)}
          <Names text="process.undoSkipped" names={notSaved} more={more} id="undo-skipped" className={line}
            count={(info.skipped?.length ?? 0) + (info.unsaved_counts?.unreadable ?? 0)} />
          {(info.later?.length ?? 0) > 0 && <p className={line}>{t("process.undoLaterRuns", { count: info.later!.length })}</p>}
          {(info.later_elsewhere ?? 0) > 0 && <p className={line} data-testid="undo-later-elsewhere">
            {t("process.undoLaterElsewhere", { count: info.later_elsewhere })}</p>}
          <p className={line} data-testid="undo-replaced-trash">{t("process.undoReplacedTrash")}</p>
          {info.legacy && <p className={line} data-testid="undo-legacy">{t("process.undoLegacy")}</p>}
          {info.partly && <p className={line} data-testid="undo-partly">{t("process.undoPartly")}</p>}
          {shown && <>
            <TickList group="certain" rows={certainRows} count={info.counts?.certain ?? 0} shown={shown.certain.length}
              flipped={flipped} flip={flip} more={more} />
            <TickList group="changed" rows={changedRows} count={info.counts?.changed ?? 0} shown={shown.changed.length}
              flipped={flipped} flip={flip} more={more} />
          </>}
          {(info.excluded?.length ?? 0) > 0 && <p className={line}>{t("process.undoExcluded", { names: info.excluded!.join(", ") })}</p>}
          {info.expires_at && <p className={line} data-testid="undo-until">
            {t("process.undoUntil", { date: formatUiDateTime(info.expires_at, i18n.resolvedLanguage) })}</p>}
        </> : <p className={line}>{info.running ? why("running") : info.restored_at ? why("already") : t("process.undoNoFiles")}</p>}
        {/* #1258: a file written outside the folders saved for the turn (a command let out of the sandbox) is never
            saved, so say so rather than leave a 0/0 to explain itself. */}
        <p className={line} data-testid="undo-work-folder-only">{t("process.undoWorkFolderOnly")}</p>
        {notBack && <p className="text-[13.5px] font-semibold text-warning" data-testid="undo-not-back">
          {t("process.undoFilesFailed", { paths: notBack.join(", ") })}</p>}
        {stayed && <StayedLines stayed={stayed} className={line} />}
        <div className="mt-1.5 flex flex-wrap gap-2">
          <Button tone="secondary" grow={1} onClick={onClose} disabled={busy} data-testid="undo-cancel">{t("kit.cancel")}</Button>
          {files && <Button tone="destructive" grow={1} disabled={busy || nothingTicked} onClick={() => undo("files")}
            data-testid="undo-files">{t("process.undoFilesBtn")}</Button>}
          {conversation && !files && <Button tone="destructive" grow={1} disabled={busy} onClick={() => undo("conversation")}
            data-testid="undo-conversation">{t("process.undoConvBtn")}</Button>}
          {files && conversation && <Button tone="destructive" grow={1} disabled={busy} onClick={() => undo("both")}
            data-testid="undo-both">{t("process.undoBothBtn")}</Button>}
        </div>
      </div>
    </Dialog>
  );
}
