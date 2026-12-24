import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { companionApi, type MemoryEntry } from "../../api/companion";
import { Button, Notice } from "../kit";
import { companionError } from "./errors";

/** How long "Deleted · Undo" stands before the delete is sent. */
export const UNDO_MS = 10_000;

type Phase = "shown" | "undo" | "sending";

/**
 * The user's own notes that v0.1.68's upgrade put back in use (0112), apart from the rest until he deletes or keeps them.
 * "Delete all" sends nothing for UNDO_MS: only then, or as he leaves the page, are the notes deleted, each with the
 * version he was shown. An app that quits before sent nothing, so they are listed again.
 */
export default function BroughtBack({ rows, row, disabled, onKeep, onTaken, onDeleted }: {
  rows: MemoryEntry[];
  row: (entry: MemoryEntry) => ReactNode;
  disabled: boolean;
  onKeep: () => void;
  /** Whether the notes are out of sight: deleted as far as the page shows. */
  onTaken: (taken: boolean) => void;
  /** The notes are gone; resolves when the page shows what is left. */
  onDeleted: (deleted: string[]) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [phase, setPhase] = useState<Phase>("shown");
  const [error, setError] = useState<string | null>(null);
  const [left, setLeft] = useState<MemoryEntry[]>([]);
  const box = useRef<HTMLDivElement>(null);
  const undo = useRef<HTMLButtonElement>(null);
  /** The notes and the timer while they can still be undone. */
  const waiting = useRef<{ rows: MemoryEntry[]; timer: number } | null>(null);
  /** The focus was in here when the button that had it went away. */
  const refocus = useRef(false);

  useEffect(() => () => {
    const held = waiting.current;
    if (!held) return;
    window.clearTimeout(held.timer);
    waiting.current = null;
    void companionApi.deleteMemories(held.rows).catch(() => undefined);      // what fails is listed again next time
  }, []);
  useLayoutEffect(() => {
    if (!refocus.current) return;
    refocus.current = false;
    (undo.current ?? box.current?.querySelector<HTMLElement>("[data-testid=delete-all]") ?? box.current)?.focus();
  }, [phase]);

  const move = (next: Phase, focus = !!box.current?.contains(document.activeElement)) => {
    refocus.current = focus;
    setPhase(next);
    onTaken(next !== "shown");
  };
  async function send() {
    const held = waiting.current;
    if (!held) return;
    waiting.current = null;
    move("sending");
    try {
      const answer = await companionApi.deleteMemories(held.rows);
      await onDeleted(answer.deleted);
      setLeft(held.rows.filter(entry => answer.left.includes(entry.id)));
    } catch (cause) { setError(companionError(cause)); }
    move("shown");
  }
  function take() {
    setError(null); setLeft([]);
    waiting.current = { rows, timer: window.setTimeout(() => void send(), UNDO_MS) };
    move("undo", true);
  }
  function putBack() {
    if (!waiting.current) return;
    window.clearTimeout(waiting.current.timer);
    waiting.current = null;
    move("shown", true);
  }

  const batch = phase === "shown" && rows.length > 0;
  const empty = !batch && !error && !left.length && phase !== "undo";
  return <div ref={box} tabIndex={-1} data-testid="brought-back" className={`flex flex-col gap-1.5 outline-none ${empty ? "absolute" : ""}`}>
    {/* Always there, so what appears in it is read out. */}
    <div role="status" aria-live="polite" data-testid="brought-back-status" className="flex flex-col gap-1.5">
      {phase === "undo" && <p className="flex items-center gap-1.5 px-1 text-[13px] text-muted-foreground">{t("memoryPage.deletedAll")} ·{" "}
        <button ref={undo} className="font-semibold text-foreground hover:underline" onClick={putBack}>{t("memoryPage.undoDelete")}</button></p>}
      {left.length > 0 && <div data-testid="brought-back-left" className="flex flex-col gap-0.5 px-1 text-[13px] text-muted-foreground">
        <p>{t("memoryPage.broughtBackLeft")}</p>
        <ul className="list-disc pl-5 text-foreground">{left.map(entry => <li key={entry.id} className="break-words">{entry.content}</li>)}</ul>
      </div>}
    </div>
    {error && <Notice tone="error">{t(error)}</Notice>}
    {batch && <section aria-labelledby="brought-back-title" className="flex flex-col gap-1.5">
      <h2 id="brought-back-title" className="px-1 text-[12px] font-semibold text-muted-foreground">{t("memoryPage.broughtBack")}</h2>
      <div className="overflow-hidden rounded-xl border border-border bg-surface">
        <div className="flex flex-col gap-2 border-b border-border px-4 py-3">
          <p className="text-[13px]">{t("memoryPage.broughtBackHint")}</p>
          <p className="text-[12px] text-muted-foreground">{t("memoryPage.broughtBackUndo")}</p>
          <div className="flex flex-wrap gap-1.5">
            <Button data-testid="delete-all" size="sm" tone="destructive" disabled={disabled} onClick={take}>{t("memoryPage.deleteAll")}</Button>
            <Button size="sm" disabled={disabled} onClick={() => { box.current?.focus(); setError(null); onKeep(); }}>{t("memoryPage.keepAll")}</Button>
          </div>
        </div>
        {rows.map(row)}
      </div>
    </section>}
  </div>;
}
