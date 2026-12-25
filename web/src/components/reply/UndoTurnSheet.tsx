import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../../api/client";
import type { ArslanServerMessage, ListedChange as Listed, RunCheckpoint, TurnUndone } from "../../api/client.types";
import { useArslanStore } from "../../stores/arslanStore";
import { Button, Dialog, toast } from "../kit";
import { isolate } from "../CapabilitySwitches";
import { formatUiDateTime } from "../../lib/localeFormatting";
import { Names, onlyInTrash, OPEN_ROWS, StayedLines, useUndoResult, whatStayed, type Failed, type Stayed } from "./UndoResult";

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
  "not_finished", "moved", "changed", "commands"]);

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

/** One group of the box. D1 (2026-12-12, like Claude Code): what the turn certainly changed is ticked, what else changed
 *  while it ran is unticked (not undone); `flipped` are the rows the user changed from that default, and `says` is the
 *  heading's number when it isn't `count`. New files that aren't as Arslan's file tools left them ("new") have no box:
 *  the server refuses them too (spec 8.8). */
function TickList({ group, rows, count, says = count, shown, flipped, flip, more }: {
  group: "certain" | "changed" | "new"; rows: Row[]; count: number; says?: number; shown: number; flipped?: ReadonlySet<string>;
  flip?: (key: string) => void; more: () => void;
}) {
  const { t } = useTranslation();
  if (count === 0) return null;
  const list = <ul className="max-h-40 overflow-y-auto rounded-md border border-border px-2 py-1" data-testid={`undo-list-${group}`}>
    {rows.map((row) => <li key={row.key}>
      <label className="flex min-w-0 items-center gap-2 py-0.5 text-[12.5px]">
        {flipped && flip && <input type="checkbox" checked={(group === "certain") !== flipped.has(row.key)}
          onChange={() => flip(row.key)} data-testid="undo-tick" data-unit={row.unit ?? undefined} />}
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
    <p className="text-[13.5px] font-medium text-foreground">{t(`process.undoGroup_${group}`, { count: says })}</p>
    {group === "changed" && <p className="text-[12.5px] leading-normal text-warning" data-testid="undo-changed-note">
      {t("process.undoChangedNote")}</p>}
    {group === "new" && <p className="text-[12.5px] leading-normal text-muted-foreground" data-testid="undo-new-note">
      {t("process.undoNewNote")}</p>}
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
  // The buttons don't scroll with the text, so what a try couldn't put back is brought into view.
  const failure = useRef<HTMLParagraphElement>(null);
  useEffect(() => { if (notBack) failure.current?.scrollIntoView?.({ block: "nearest" }); }, [notBack]);
  const files = info.exists && info.saved !== false && !info.restored_at && !info.running;
  // D1 (2026-12-12): what the turn certainly changed goes back, ticked; what else changed while it ran is listed unticked
  // and stays unless ticked. A change of several paths (a move, `.git`, a large new folder) is one tick, so a tick never
  // splits it (server: units). The server takes the default plus these flips (`keep`, `add`), so a row past the 200
  // listed keeps its default.
  const [full, setFull] = useState<RunCheckpoint | null>(null);
  const shown = files && !info.legacy ? full?.listed ?? info.listed : undefined;
  const more = () => { void api.runCheckpoint(runId, true).then(setFull).catch(() => {}); };
  // What this undo can't bring back. A folder's own path is said when the turn's folders are more than one.
  const unsaved = full?.unsaved ?? info.unsaved;
  const kept = full?.kept ?? info.kept;
  const folders = new Set([...Object.values(unsaved ?? {}), ...Object.values(kept ?? {})].flat().map((one) => one.folder));
  const where = (one: { folder: string; path: string }, whole = folders.size > 1) =>
    isolate(one.path === "." ? one.folder : whole ? `${one.folder}/${one.path}` : one.path);
  const reason = (code: string) => (SKIPS.has(code) ? ` (${t(`process.undoSkip_${code}`)})` : "");
  const notSaved = [...(info.skipped ?? []).map((s) => isolate(s.path) + reason(s.reason)),
    ...(unsaved?.unreadable ?? []).map((one) => where(one, true) + reason("unreadable"))];
  const certainRows = groupRows(shown?.certain ?? [], "certain");
  const changedRows = groupRows(shown?.changed ?? [], "changed");
  const newRows = groupRows(shown?.new ?? [], "new");
  const [flipped, setFlipped] = useState<ReadonlySet<string>>(new Set());
  const flip = (k: string) => setFlipped((now) => { const next = new Set(now); if (next.has(k)) next.delete(k); else next.add(k); return next; });
  const pairs = (rows: Row[]) => rows.filter((row) => flipped.has(row.key))
    .flatMap((row) => row.paths.map(({ folder, path }) => ({ folder, path })));
  // Said by name: files that weren't saved and have another name now, and saved files whose version now isn't only
  // Arslan's own, while they are ticked (one that isn't stays; one that `waits` isn't at first, and its box may be
  // another path's: `tick`).
  const turned = new Set(pairs([...certainRows, ...changedRows]).map((p) => `${p.folder}\u0000${p.path}`));
  const named = { ...kept,
    over: kept?.over?.filter((one) => one.later || turned.has(`${one.folder}\u0000${one.tick ?? one.path}`) === !!one.waits) };
  // v0.1.69: its commands that still run. What they changed since the turn ended is recorded when they stop, so the files
  // can be undone with none listed yet: else the conversation would go alone, and with it the way back to them.
  const going = info.commands ?? [];
  // Nothing would go back: every certain row unticked (and none past the listed ones), no other row ticked.
  const nothingTicked = !!shown && !going.length && pairs(changedRows).length === 0
    && (info.counts?.certain ?? 0) <= shown.certain.length && certainRows.every((row) => flipped.has(row.key));
  // Nothing has a box: a button that can never be pressed isn't offered, and the conversation can go alone.
  const undoable = files && !(shown && !going.length && (info.counts?.certain ?? 0) + (info.counts?.changed ?? 0) === 0);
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
  /** The undo is done: the short message, or, when something stayed, the list (UndoResultHost, which outlives this). */
  const done = (runs: Failed[], short: string, line: string | null) => {
    const { [runId]: _, ...tries } = useUndoResult.getState().tries;
    const left = whatStayed(runs);
    const skipped = runs.length ? (info.skipped ?? []).filter((one) => one.wrote) : [];
    useUndoResult.setState({ tries, ...(left || skipped.length ? { shown: { line, stayed: left,
      skipped: skipped.map((one) => isolate(one.path) + reason(one.reason)),
      maybe: (unsaved?.maybe ?? []).map((one) => where(one)) } } : {}) });
    if (!left && !skipped.length) toast(short);
    onClose();
  };
  /** This try's results after those of the tries before it, which put back and kept things too. Not for the conversation
   *  alone: its files are no part of that undo, and another one may have put them back since. */
  const withEarlier = (what: string, runs: Failed[]) =>
    [...(what !== "conversation" && useUndoResult.getState().tries[runId] || []), ...runs];
  const failed = (runs: Failed[], stuck: string[]) => {
    useUndoResult.setState((s) => ({ tries: { ...s.tries, [runId]: runs } }));
    setStayed(whatStayed(runs));
    setNotBack(stuck);
  };
  const undo = async (what: "files" | "conversation" | "both") => {
    setBusy(true);
    try {
      const keep = what === "conversation" ? [] : pairs(certainRows);
      const add = what === "conversation" ? [] : pairs(changedRows);
      const stop: [string[]?] = going.length ? [going.map((one) => one.id)] : [];
      const out = await api.undoTurn(runId, what, info.last_message_id, keep, add, ...stop);
      // v0.1.66: the result says where every replaced version went; the toast says how many are in the Trash.
      const now = out.runs ?? out.files?.runs ?? [];
      const runs = withEarlier(what, now);
      // #1094 high review: "files" answers 200 even when some paths failed. Those (and any version left in the Trash)
      // stay on the sheet, as a refusal's do, so they can be tried again; never "done".
      const stuck = failedPaths({ runs: now }, (name) => t("process.undoInTrash", { name }),
        (name) => t("process.undoUnconfirmed", { name }), t("process.undoNoTrash"));
      if (stuck.length) {
        failed(runs, stuck);
        return;
      }
      // At once: a message or a running reply that comes after the undo is never overwritten by it.
      if (out.conversation) window.dispatchEvent(new CustomEvent<TurnUndoneDetail>(TURN_UNDONE_EVENT, { detail: out.conversation }));
      const inTrash = runs.reduce((n, r) => n + Object.keys(r.trash ?? {}).length, 0);
      const line = inTrash ? t("process.undoDoneTrash", { count: inTrash }) : t("process.undoDone");
      const some = !!out.conversation || inTrash > 0 || runs.some((r) => r.restored?.length || r.git === "restored");
      done(runs, line, some ? line : null);
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail as { code?: string; reason?: string; files?: { runs?: Failed[] } }
        | undefined : undefined;
      const runs = withEarlier(what, detail?.files?.runs ?? []);
      if (detail?.code === "files_failed") {
        failed(runs, failedPaths(detail.files, (name) => t("process.undoInTrash", { name }),
          (name) => t("process.undoUnconfirmed", { name }), t("process.undoNoTrash")));  // files can be tried again
      } else if (detail?.code === "conversation_failed") {
        const line = t("process.undoConversationFailed");
        done(runs, line, line);
      } else {
        toast(why(detail?.code) ?? t("process.undoFailed"));
      }
    } finally {
      setBusy(false);
    }
  };
  const line = "text-[13.5px] leading-normal text-muted-foreground";
  return (
    <Dialog open onClose={onClose} busy={busy} width={460} testId="undo-turn" title={t("process.undoTitle")} footer={
      <div className="flex w-full flex-col gap-2.5">
        {undoable && info.expires_at && <p className="text-[12.5px] leading-normal text-muted-foreground"
          data-testid="undo-until">
          {t("process.undoUntil", { date: formatUiDateTime(info.expires_at, i18n.resolvedLanguage) })}</p>}
        <div className="flex flex-wrap gap-2">
          <Button tone="secondary" grow={1} onClick={onClose} disabled={busy} data-testid="undo-cancel">{t("kit.cancel")}</Button>
          {undoable && <Button tone="destructive" grow={1} disabled={busy || nothingTicked}
            onClick={() => undo("files")} data-testid="undo-files">{t("process.undoFilesBtn")}</Button>}
          {conversation && !undoable && <Button tone="destructive" grow={1} disabled={busy}
            onClick={() => undo("conversation")} data-testid="undo-conversation">{t("process.undoConvBtn")}</Button>}
          {undoable && conversation && <Button tone="destructive" grow={1} disabled={busy} onClick={() => undo("both")}
            data-testid="undo-both">{t("process.undoBothBtn")}</Button>}
        </div>
      </div>}>
      <div className="flex flex-col gap-2.5 px-5 pb-1 pt-2">
        {conversation && (info.later_turns ?? 0) > 0 && (
          <p className="text-[14px] font-semibold text-warning" data-testid="undo-later-turns">
            {t("process.undoLater", { count: info.later_turns })}</p>
        )}
        {going.length > 0 && (undoable || conversation) && <p className="text-[13.5px] leading-normal text-warning"
          data-testid="undo-commands">
          {t("process.undoCommands", { names: isolate(going.map((one) => one.command || one.id).join(", ")) })}</p>}
        {conversation ? <>
          <p className={line}>{t("process.undoMessages", { count: info.messages_after ?? 0 })}</p>
          {(info.facts ?? 0) > 0 && <p className={line} data-testid="undo-facts">{t("process.undoFacts", { count: info.facts })}</p>}
          <p className={line} data-testid="undo-phone">{t("process.undoPhone")}</p>
        </> : <p className={line} data-testid="undo-why">{why(info.reason)}</p>}
        {files ? <>
          <p className={line} data-testid="undo-files-line">{t("process.undoFiles", tally)}</p>
          {(["secret", "maybe", "other"] as const).map((kind) => <Names key={kind} text={`process.undoUnsaved_${kind}`}
            names={(unsaved?.[kind] ?? []).map((one) => (one.gone == null ? where(one)
              : t(one.gone ? "process.undoGone" : "process.undoChangedName", { name: where(one) })))}
            count={info.unsaved_counts?.[kind] ?? 0} more={more}
            id={`undo-unsaved-${kind}`} className={kind === "secret" ? "text-[13.5px] leading-normal text-warning" : line} />)}
          {(["over", "renamed", "maybe"] as const).map((kind) => <Names key={kind} text={`process.undoHeld_${kind}`}
            names={(named[kind] ?? []).map((one) => (one.from == null ? where(one)
              : t(kind === "renamed" ? "process.undoWas" : "process.undoFrom",
                { name: where(one), from: isolate(one.from) })))}
            count={(info.kept_counts?.[kind] ?? 0) + (named[kind]?.length ?? 0)
              - (kept?.[kind]?.filter((one) => !one.waits).length ?? 0)}
            more={more} id={`undo-held-${kind}`} className={line} />)}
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
              says={(info.counts?.certain ?? 0) - pairs(certainRows).length}
              flipped={flipped} flip={flip} more={more} />
            <TickList group="changed" rows={changedRows} count={info.counts?.changed ?? 0} shown={shown.changed.length}
              flipped={flipped} flip={flip} more={more} />
            <TickList group="new" rows={newRows} count={info.counts?.new ?? 0} shown={shown.new?.length ?? 0} more={more} />
          </>}
          {(info.excluded?.length ?? 0) > 0 && <p className={line}>{t("process.undoExcluded", { names: info.excluded!.join(", ") })}</p>}
        </> : info.exists && info.saved === false && notSaved.length > 0
          ? <Names text="process.undoNothingSaved" names={notSaved} id="undo-nothing-saved" className={line} />
          : <p className={line}>{info.running ? why("running") : info.restored_at ? why("already") : t("process.undoNoFiles")}</p>}
        <Names text="process.undoToTrash" names={onlyInTrash(info.to_trash).map(isolate)} id="undo-to-trash" className={line} />
        {/* #1258: a file written outside the folders saved for the turn (a command let out of the sandbox) is never
            saved, so say so rather than leave a 0/0 to explain itself. */}
        <p className={line} data-testid="undo-work-folder-only">{t("process.undoWorkFolderOnly")}</p>
        {notBack && <p className="text-[13.5px] font-semibold text-warning" data-testid="undo-not-back" ref={failure}>
          {t("process.undoFilesFailed", { paths: notBack.join(", ") })}</p>}
        {stayed && <StayedLines stayed={stayed} className={line} />}
      </div>
    </Dialog>
  );
}
