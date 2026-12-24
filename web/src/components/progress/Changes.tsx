/** What one task changed on this Mac: a number each, its list under it when pressed, and what can be undone (spec 2.2). */
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ProgressOutside, ProgressRunDetail, ProgressUndo } from "../../api/progress.types";
import { baseName, dirName } from "../../lib/fileKinds";
import { uiDate, uiLocale } from "../../lib/localeFormatting";
import { groupOf } from "../changes/ChangeTie";
import { Quiet, type Words } from "./parts";

type Changed = ProgressRunDetail["changed"];
type Name = "created" | "edited" | "deleted" | "trashed" | "outside";
const NAMES: Name[] = ["created", "edited", "deleted", "trashed", "outside"];
const WHO = ["user", "grant", "rule", "mode", "away"];

export default function Changes({ run, w, onUndo }: { run: ProgressRunDetail; w: Words; onUndo: (runId: number) => void }) {
  const [open, setOpen] = useState<Name | null>(null);
  const { changed } = run;
  const active = run.state === "running" || run.state === "waiting";
  if (active) return <p className="text-muted-foreground">{w("countLater")}</p>;
  // Files are complete or not together; the commands' count is a record of its own and is whole or not known.
  const shownCount = (name: Name) => {
    const { count } = changed[name];
    return count === null ? null : name !== "outside" && name !== "trashed" && !changed.complete ? w("atLeastN", { count }) : String(count);
  };
  const names = NAMES.filter((name) => name !== "deleted" || changed.deleted.count !== 0);
  const lost = changed.no_copy.count ?? 0;
  return (
    <>
      <div className="-mx-2 flex flex-wrap gap-x-3 gap-y-1">
        {names.map((name) => {
          const text = shownCount(name);
          const words = <><span className="text-muted-foreground">{w(name)}</span> {text === null ? <span className="text-muted-foreground">{w("notKnown")}</span> : <b className="text-[15px] font-semibold">{text}</b>}</>;
          return changed[name].items.length > 0
            ? <button key={name} type="button" data-testid={`progress-count-${name}`} aria-expanded={open === name} onClick={() => setOpen(open === name ? null : name)}
                className={`min-h-8 rounded-[9px] px-2 text-left ${open === name ? "bg-fill" : "hover:bg-fill/60"}`}>{words}</button>
            : <span key={name} data-testid={`progress-count-${name}`} className="flex min-h-8 items-center gap-1 px-2">{words}</span>;
        })}
      </div>
      {open && <div data-testid="progress-count-list" className="mb-2 mt-1 max-h-80 overflow-y-auto rounded-[10px] bg-fill/50 px-3 py-2">
        <ul className="space-y-1.5">{open === "outside" ? changed.outside.items.map((item, i) => <Command key={i} item={item} w={w} />) : <Files name={open} changed={changed} w={w} />}</ul>
        {(changed[open].count ?? 0) > changed[open].items.length && <p className="mt-2 text-[12px] text-muted-foreground">{w("listCut", { n: changed[open].items.length, total: changed[open].count })}</p>}
        {open === "outside" && <p className="mt-2 text-[12px] text-muted-foreground">{w("leftOut")}</p>}
      </div>}
      <div className="mt-1.5 space-y-1 text-[12.5px] text-muted-foreground">
        {changed.outside.sandbox_off && <p className="text-foreground">{w("sandboxOff")}</p>}
        {lost > 0 && <div className="text-foreground"><p>{w("noCopy", { count: lost })}</p>
          <p className="break-words text-muted-foreground">{changed.no_copy.items.slice(0, 5).map((item) => item.path).join(w("comma"))}{lost > 5 ? "…" : ""}</p></div>}
        <Undo run={run} w={w} onUndo={onUndo} />
      </div>
    </>
  );
}

function Files({ name, changed, w }: { name: Exclude<Name, "outside">; changed: Changed; w: Words }) {
  if (name === "trashed") return changed.trashed.items.map((item, i) => <File key={i} path={item.path} folder="" notes={[
    item.in_trash === "gone" && w("leftTrash")]} />);
  if (name === "created") return changed.created.items.map((item, i) => <File key={i} path={item.path} folder={item.folder} notes={[
    groupOf(item) !== "certain" && w("whileRan"), item.from && w(item.renamed ? "wasNamed" : "onlyCopy", { name: item.from }), item.undone && w("itemUndone")]} />);
  if (name === "edited") return changed.edited.items.map((item, i) => <File key={i} path={item.path} folder={item.folder} notes={[
    groupOf(item) !== "certain" && w("whileRan"), item.undone && w("itemUndone")]} />);
  return changed.deleted.items.map((item, i) => <File key={i} path={item.path} folder={item.folder} strong={item.copy === false} notes={[
    w(item.copy === null ? "copyUnknown" : item.copy ? "copyYes" : "copyNo"), groupOf(item) !== "certain" && w("whileRan"), item.undone && w("itemUndone")]} />);
}

function File({ path, folder, notes, strong }: { path: string; folder: string; notes: (string | false | undefined)[]; strong?: boolean }) {
  const whole = path.endsWith("/");
  const name = whole ? `${baseName(path.slice(0, -1))}/` : baseName(path);
  const inside = dirName(whole ? path.slice(0, -1) : path);
  return (
    <li className="flex flex-wrap items-baseline gap-x-2.5" title={folder ? `${folder}/${path}` : path}>
      <bdi className="min-w-0 break-all">{name}</bdi>
      {inside && <bdi className="min-w-0 break-all text-[12px] text-muted-foreground">{inside}</bdi>}
      {notes.filter(Boolean).map((note) => <span key={note as string} className={`text-[12px] ${strong ? "font-medium text-foreground" : "text-muted-foreground"}`}>{note}</span>)}
    </li>
  );
}

function Command({ item, w }: { item: ProgressOutside; w: Words }) {
  const by = item.how === "sandbox_off" ? w("by_off") : item.permission && WHO.includes(item.permission.by) ? w(`by_${item.permission.by}`) : "";
  return (
    <li>
      {item.command !== null ? <code className="block whitespace-pre-wrap break-all font-mono text-[12px]">{item.command}</code>
        : <span className="text-muted-foreground">{w(`hidden_${item.hidden ?? "not_available"}`)}</span>}
      <span className="block text-[12px] text-muted-foreground">{[by, item.cut ? w("cmdCut") : ""].filter(Boolean).join(w("comma"))}</span>
    </li>
  );
}

/** What can be taken back and until when, or why not. Each part of the task that kept copies has a button of its own: the sheet undoes one. */
function Undo({ run, w, onUndo }: { run: ProgressRunDetail; w: Words; onUndo: (runId: number) => void }) {
  const { i18n } = useTranslation();
  const day = (at: string) => uiDate(at).toLocaleDateString(uiLocale(i18n.language), { month: "long", day: "numeric" });
  const can = run.undo.filter((part) => part.state === "kept" && !part.undone);
  const until = can.map((part) => part.kept_until).filter((at): at is string => at !== null).sort()[0];
  const leaves = [...new Set(can.flatMap((part) => [...part.excluded, ...part.skipped.map((one) => one.path)]))];
  const why = (part: ProgressUndo) => part.undone ? w("undoDone") : part.state === "expired" ? part.expired_since ? w("undoGoneSince", { date: day(part.expired_since) }) : w("undoGone")
    : part.state === "not_saved" ? w("undoNotSaved") : part.state === "interrupted" ? w("undoNotKept") : part.state === "finishing" || part.state === "running" ? w("undoSaving") : "";
  const cannot = [...new Set(run.undo.filter((part) => !can.includes(part)).map(why))].filter(Boolean);
  const title = (part: ProgressUndo) => {
    const sub = run.moments.find((m) => m.kind === "sub_session" && m.run_id === part.run_id);
    return part.run_id === run.run_id ? w("undoTask") : w("undoPart", { title: (sub?.kind === "sub_session" && sub.title) || w(part.sub_session_id ? "part_sub" : "part_summary") });
  };
  const lines: ReactNode[] = [
    ...(can.length ? [`${until ? w("undoUntil", { date: day(until) }) : w("undoCan")}${/^(zh|ja)$/.test(uiLocale(i18n.language)) ? "" : " "}${leaves.length ? w("undoLeaves", { names: leaves.slice(0, 4).join(w("comma")) + (leaves.length > 4 ? "…" : "") }) : ""}`] : []), ...cannot];
  return (
    <div data-testid="progress-undo">
      {lines.map((line, i) => <p key={i} className="break-words">{line}</p>)}
      {can.length > 0 && <div className="mt-2.5 flex flex-wrap gap-2 text-[13px] text-foreground">{can.map((part) => <Quiet key={part.run_id} onClick={() => onUndo(part.run_id)}>{title(part)}</Quiet>)}</div>}
    </div>
  );
}
