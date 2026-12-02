import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, api } from "../../api/client";
import type { ArslanServerMessage, RunCheckpoint, TurnUndone } from "../../api/client.types";
import { useArslanStore } from "../../stores/arslanStore";
import { Button, Dialog, toast } from "../kit";
import { isolate } from "../CapabilitySwitches";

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

const KNOWN = new Set(["none", "job", "not_own_turn", "already", "summarised", "running", "finishing",
  "not_finished", "changed"]);
type Failed = { failed?: string[]; git?: string | null; in_trash?: Record<string, string> };

/** What could not be put back, from a files result ("both" refused with files_failed). v0.1.66: a path whose version
 *  went to the Trash and couldn't come back says the name it has there. */
function failedPaths(files: { runs?: Failed[] } | undefined, inTrash: (name: string) => string): string[] {
  return (files?.runs ?? []).flatMap((r) => [
    ...(r.failed ?? []).map((rel) => r.in_trash?.[rel] ? `${rel} (${inTrash(r.in_trash[rel].split("/").pop() ?? "")})` : rel),
    ...(r.git === "failed" ? [".git"] : [])]);
}

type Other = NonNullable<RunCheckpoint["other"]>[number];
type Row = { key: string; unit: "repository" | "move" | "unsorted" | null; paths: Other[]; text: string };

/** The box's ticks: one per path, one per change of several paths (`unit`): "a → b" for a move, the repository's
 *  files (`.git` shown once) for the repository or a folder that couldn't be sorted. */
export function groupRows(others: Other[]): Row[] {
  const rows: Row[] = [];
  const units = new Map<string, Row>();
  for (const p of others) {
    if (!p.unit) {
      rows.push({ key: `${p.folder}\u0000${p.path}`, unit: null, paths: [p], text: p.path });
      continue;
    }
    let row = units.get(p.unit);
    if (!row) {
      row = { key: `unit\u0000${p.unit}`, unit: p.unit_kind ?? "move", paths: [], text: "" };
      units.set(p.unit, row);
      rows.push(row);
    }
    row.paths.push(p);
  }
  for (const row of units.values()) {
    const gone = row.paths.find((p) => p.kind === "deleted")?.path ?? "";
    const made = row.paths.find((p) => p.kind === "made")?.path ?? "";
    const git = row.paths.some((p) => p.path === ".git" || p.path.startsWith(".git/")) ? [".git"] : [];
    row.text = row.unit === "move" ? `${gone} → ${made}`
      : [...git, ...row.paths.filter((p) => p.path !== ".git" && !p.path.startsWith(".git/")).map((p) => p.path)].join(", ");
  }
  return rows;
}

/** v0.1.66 (the user's condition 1): before the click, the box says how many files this turn certainly wrote and names
 *  each file it includes because it changed where the turn's commands worked, with its reason (folded when long). */
function IncludedList({ info }: { info: RunCheckpoint }) {
  const { t } = useTranslation();
  const included = info.included ?? [];
  const count = info.included_count ?? included.length;
  const line = "text-[13.5px] leading-normal text-muted-foreground";
  if (count === 0) {
    return <p className={line} data-testid="undo-split">{t("process.undoSplitCertain", { certain: info.certain ?? 0 })}</p>;
  }
  const rows = <ul className="max-h-40 overflow-y-auto rounded-md border border-border px-2 py-1" data-testid="undo-included">
    {included.map((p) => <li key={`${p.folder}\u0000${p.path}`} className="flex min-w-0 items-center gap-2 py-0.5 text-[12.5px]"
      title={isolate(`${p.folder}/${p.path}`)}>
      <span className="min-w-0 truncate">{isolate(p.path)}</span>
      <span className="min-w-0 shrink truncate text-[11px] text-subtle-foreground" data-testid="undo-included-by"
        data-by={p.by}>{t(`workbench.by_${p.by}`)}</span>
    </li>)}
    {count > included.length && <li className="py-0.5 text-[11.5px] text-subtle-foreground">
      {t("workbench.morePaths", { count: count - included.length })}</li>}
  </ul>;
  return <div className="flex flex-col gap-1">
    <p className={line} data-testid="undo-split">{t("process.undoSplit", { certain: info.certain ?? 0, count })}</p>
    {count <= INCLUDED_OPEN ? rows : <details data-testid="undo-included-fold">
      <summary className="cursor-pointer text-[12.5px] text-primary-text">{t("process.undoIncludedShow", { count })}</summary>
      {rows}
    </details>}
    {/* #1094 audit: another app's or the user's save during a command is in this list too, said before the click. */}
    <p className="text-[12.5px] leading-normal text-warning" data-testid="undo-included-note">{t("process.undoIncludedNote")}</p>
  </div>;
}

/** Up to this many included files are listed open; more are folded, always openable. The server lists at most 200
 *  (`included`); the rest are counted as "N more" (`included_count`). */
const INCLUDED_OPEN = 8;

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
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [notBack, setNotBack] = useState<string[] | null>(null);
  const files = info.exists && !info.restored_at && !info.running;
  // v0.1.66: what changed while the turn ran but isn't tied to it stays unless the user picks it, path by path.
  const others = files && !info.legacy ? info.other ?? [] : [];
  // A change of several paths (a move, the repository) is one tick: it goes back whole or not at all (server: units).
  const rows = groupRows(others);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const pick = (k: string) => setPicked((now) => { const next = new Set(now); if (next.has(k)) next.delete(k); else next.add(k); return next; });
  const conversation = info.conversation;
  const why = (code: string | null | undefined) => (code && KNOWN.has(code) ? t(`process.undoWhy_${code}`) : null);
  const undo = async (what: "files" | "conversation" | "both") => {
    setBusy(true);
    try {
      const paths = what === "conversation" ? [] : rows.filter((row) => picked.has(row.key))
        .flatMap((row) => row.paths.map(({ folder, path }) => ({ folder, path })));
      const out = await api.undoTurn(runId, what, info.last_message_id, paths);
      if (out.conversation) {
        window.dispatchEvent(new CustomEvent<TurnUndoneDetail>(TURN_UNDONE_EVENT, { detail: out.conversation }));
      }
      toast(t("process.undoDone"));
      onClose();
    } catch (err) {
      const detail = err instanceof ApiError ? err.detail as { code?: string; reason?: string; files?: { runs?: Failed[] } }
        | undefined : undefined;
      if (detail?.code === "files_failed") {
        setNotBack(failedPaths(detail.files, (name) => t("process.undoInTrash", { name })));  // files can be tried again
      } else if (detail?.code === "conversation_failed") {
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
          <p className={line}>{t("process.undoFiles", { changed: info.changed ?? 0, created: info.created ?? 0 })}</p>
          {!info.legacy && info.certain !== undefined && <IncludedList info={info} />}
          {(info.later?.length ?? 0) > 0 && <p className={line}>{t("process.undoLaterRuns", { count: info.later!.length })}</p>}
          <p className={line} data-testid="undo-replaced-trash">{t("process.undoReplacedTrash")}</p>
          {info.legacy && <p className={line} data-testid="undo-legacy">{t("process.undoLegacy")}</p>}
          {info.partly && <p className={line} data-testid="undo-partly">{t("process.undoPartly")}</p>}
          {others.length > 0 && <div className="flex flex-col gap-1" data-testid="undo-others">
            <div className="flex items-center gap-2">
              <p className="min-w-0 flex-1 text-[13.5px] font-medium text-foreground">
                {t("process.undoOtherH", { count: info.other_count ?? others.length })}</p>
              <button type="button" className="shrink-0 text-[12.5px] text-primary-text hover:underline" data-testid="undo-others-all"
                onClick={() => setPicked(picked.size === rows.length ? new Set() : new Set(rows.map((row) => row.key)))}>
                {t(picked.size === rows.length ? "process.undoOtherNone" : "process.undoOtherAll")}</button>
            </div>
            <p className="text-[12.5px] leading-normal text-warning" data-testid="undo-others-risk">{t("process.undoOtherNote")}</p>
            <ul className="max-h-40 overflow-y-auto rounded-md border border-border px-2 py-1">
              {rows.map((row) => <li key={row.key}>
                <label className="flex min-w-0 items-center gap-2 py-0.5 text-[12.5px]">
                  <input type="checkbox" checked={picked.has(row.key)} onChange={() => pick(row.key)} data-testid="undo-other"
                    data-unit={row.unit ?? undefined} />
                  <span className="shrink-0 text-[11px] text-muted-foreground">
                    {t(row.unit === "repository" ? "process.undoRepository" : row.unit === "move" ? "process.undoMove"
                      : row.unit === "unsorted" ? "process.undoUnsorted" : `workbench.${row.paths[0].kind}`)}</span>
                  <span className="min-w-0 truncate" title={isolate(row.text)}>{isolate(row.text)}</span>
                </label></li>)}
            </ul>
          </div>}
          {(info.excluded?.length ?? 0) > 0 && <p className={line}>{t("process.undoExcluded", { names: info.excluded!.join(", ") })}</p>}
          {(info.skipped?.length ?? 0) > 0 && (
            <p className={line}>{t("process.undoSkipped", { names: info.skipped!.map((s) => s.path).join(", ") })}</p>
          )}
        </> : <p className={line}>{info.running ? why("running") : info.restored_at ? why("already") : t("process.undoNoFiles")}</p>}
        {notBack && <p className="text-[13.5px] font-semibold text-warning" data-testid="undo-not-back">
          {t("process.undoFilesFailed", { paths: notBack.join(", ") })}</p>}
        <div className="mt-1.5 flex flex-wrap gap-2">
          <Button tone="secondary" grow={1} onClick={onClose} disabled={busy} data-testid="undo-cancel">{t("kit.cancel")}</Button>
          {files && <Button tone="destructive" grow={1} disabled={busy} onClick={() => undo("files")}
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
