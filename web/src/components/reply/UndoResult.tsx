import { useState } from "react";
import { useTranslation } from "react-i18next";
import { create } from "zustand";
import type { TrashedItem, UndoneRun } from "../../api/client.types";
import { isolate } from "../CapabilitySwitches";
import { Button, Dialog } from "../kit";

export type Failed = Omit<UndoneRun, "run_id">;

const KEPT = ["again", "changed", "with", "copy", "missing"] as const;
type Moved = { path: string; from: string | null };
export type Stayed = Record<(typeof KEPT)[number], string[]> & { git: boolean; gone: string[];
  renamed: Moved[]; only: Moved[]; trashed: Moved[]; toTrash: string[] };

/** What the delete tool moved that is in the Trash now and that undo doesn't bring back whole. */
export const onlyInTrash = (items: TrashedItem[] = []) => items.filter((one) => one.in_trash === "there" && one.undo !== "whole")
  .map((one) => one.path);

/** What an undo left as it was although it was asked for (what couldn't be put back is `failedPaths`), or null when it
 *  all came back. `changed`: changed since the run; `again`: such a saved file, whose version from before the run is
 *  still saved, so another undo can bring it back; `copy`: its saved copy isn't as saved; `with`: the rest of a change
 *  that goes back whole or not at all; `missing`: not in the saved copy, and `gone`: those of them
 *  deleted; `git`: the repository, kept; `renamed`, `only`: is, or may be, the only copy of a file that wasn't saved;
 *  `trashed`: may be one too, in the Trash; `toTrash`: `onlyInTrash`. The runs come newest first, so a path a later run
 *  kept and an earlier one then put back came back. */
export function whatStayed(runs: Failed[]): Stayed | null {
  const why = new Map<string, (typeof KEPT)[number]>();
  const held = new Map<string, NonNullable<Failed["held"]>[number]>();
  const trashed: Moved[] = [];
  const gone = new Map<string, boolean>();
  const toTrash = onlyInTrash(runs.flatMap((r) => r.to_trash ?? []));
  let git = false;
  for (const r of runs) {
    for (const one of r.held ?? []) held.set(one.path, one);
    trashed.push(...Object.entries(r.only_copy ?? {}).map(([path, from]) => ({ path, from })));
    for (const rel of [...(r.restored ?? []), ...(r.trashed ?? [])]) why.delete(rel);
    for (const unit of r.kept_whole ?? []) {
      git ||= unit.paths.some((rel) => rel === ".git" || rel.startsWith(".git/"));
      for (const rel of unit.paths) {
        if (!rel.startsWith(".git/")) why.set(rel, unit.copy_changed.includes(rel) ? "copy" : "with");
      }
    }
    for (const rel of r.user_changed ?? []) why.set(rel, r.again?.includes(rel) ? "again" : "changed");
    for (const rel of r.not_saved ?? []) {
      why.set(rel, "missing");
      if (!gone.has(rel)) gone.set(rel, !!r.gone?.includes(rel));            // the newest run's word
    }
    git = r.git === "kept" || (git && r.git !== "restored" && r.git !== "trashed");
  }
  if (!why.size && !git && !held.size && !trashed.length && !toTrash.length) return null;
  const of = (kind: string) => [...why].filter(([, one]) => one === kind).map(([rel]) => rel);
  return { again: of("again"), changed: of("changed"), with: of("with"), copy: of("copy"), missing: of("missing"), git, trashed,
    toTrash: [...new Set(toTrash)], gone: of("missing").filter((rel) => gone.get(rel)),
    renamed: [...held.values()].filter((one) => one.renamed), only: [...held.values()].filter((one) => !one.renamed) };
}

/** Up to this many rows of a group are listed open; more are folded, always openable. The server names at most 200
 *  paths of each group (`listed`); the rest are counted as "N more" (`counts`). */
export const OPEN_ROWS = 8;

/** A line that names files: the first few, and a button with the count of the rest. `names` are ready to show (isolated);
 *  `count` is how many there are when the server cut the list, and `more` then asks for all of them. */
export function Names({ text, names, count = names.length, id, className, more }: {
  text: string; names: string[]; count?: number; id: string; className: string; more?: () => void;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  if (count === 0) return null;
  const shown = all ? names : names.slice(0, OPEN_ROWS);
  return <p className={`${className} break-words`} data-testid={id}>
    {t(text, { names: shown.join(", "), count })}
    {count > shown.length && <> <button type="button" className="text-primary-text hover:underline" data-testid={`${id}-more`}
      onClick={() => { setAll(true); if (names.length < count) more?.(); }}>
      {t("process.undoMore", { count: count - shown.length })}</button></>}
  </p>;
}

/** What stayed, a line for each reason, and what went to the Trash though it may be an only copy. */
export function StayedLines({ stayed, className }: { stayed: Stayed; className: string }) {
  const { t } = useTranslation();
  const named = (key: string) => (one: Moved) => (one.from == null ? isolate(one.path)
    : t(key, { name: isolate(one.path), from: isolate(one.from) }));
  return <>
    <Names text="process.undoOnlyCopy" names={stayed.trashed.map(named("process.undoFrom"))} id="undo-only-copy"
      className="text-[13.5px] leading-normal text-warning" />
    <Names text="process.undoToTrash" names={stayed.toTrash.map(isolate)} id="undo-kept-to-trash" className={className} />
    <Names text="process.undoHeld_renamed" names={stayed.renamed.map(named("process.undoWas"))} id="undo-kept-renamed" className={className} />
    <Names text="process.undoHeld_maybe" names={stayed.only.map(named("process.undoFrom"))} id="undo-kept-maybe-only" className={className} />
    {KEPT.map((kind) => <Names key={kind} text={`process.undoKept_${kind}`} names={stayed[kind].map((rel) => (
      kind === "missing" && stayed.gone.includes(rel) ? t("process.undoGone", { name: isolate(rel) }) : isolate(rel)))}
      id={`undo-kept-${kind}`} className={className} />)}
    {stayed.git && <p className={className} data-testid="undo-kept-git">{t("process.undoKeptGit")}</p>}
  </>;
}

/** What an undo that is done has to say beyond "Turn undone". `line`: what was done, when anything was; `skipped`: the
 *  folders that weren't saved and that the turn wrote into; `maybe`: secret files that may have changed. */
export interface UndoResult { line: string | null; stayed: Stayed | null; skipped: string[]; maybe: string[] }

/** Outside the reply: once a conversation is taken back, the reply (and the sheet on it) is gone. `tries`: the results of
 *  each run's undos that left failures, so that the one that ends it also says what those kept. */
export const useUndoResult = create<{ shown: UndoResult | null; tries: Record<number, Failed[]> }>(
  () => ({ shown: null, tries: {} }));

/** `then` once no result is on screen: now, or when the one shown is closed. */
export function afterUndoResult(then: () => void) {
  if (!useUndoResult.getState().shown) { then(); return; }
  const stop = useUndoResult.subscribe((s) => { if (!s.shown) { stop(); then(); } });
}

/** Mounted once (App). */
export function UndoResultHost() {
  const { t } = useTranslation();
  const shown = useUndoResult((s) => s.shown);
  if (!shown) return null;
  const close = () => useUndoResult.setState({ shown: null });
  const line = "text-[13.5px] leading-normal text-muted-foreground";
  return (
    <Dialog open onClose={close} width={460} testId="undo-result" title={t("process.undoStayedTitle")}
      footer={<Button tone="secondary" grow={1} onClick={close} data-testid="undo-close">{t("kit.close")}</Button>}>
      <div className="flex flex-col gap-2.5 px-5 pb-1 pt-2" data-testid="undo-stayed">
        {shown.line && <p className={line} data-testid="undo-result-line">{shown.line}</p>}
        {shown.stayed && <StayedLines stayed={shown.stayed} className={line} />}
        <Names text="process.undoSkipped" names={shown.skipped} id="undo-kept-skipped" className={line} />
        <Names text="process.undoUnsaved_maybe" names={shown.maybe} id="undo-kept-maybe" className={line} />
      </div>
    </Dialog>
  );
}
