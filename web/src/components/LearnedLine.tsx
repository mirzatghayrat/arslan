import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { lessonsApi } from "../api/lessons";
import { openSection } from "../lib/sections";

/** 0.1.52 S5: one quiet line after a turn that learned a practice — "Learned: … [Undo]".
 *  v0.1.64 (INB1): a practice that did not take effect no longer asks "remember or not": it links to Memory, where it
 *  can be read in full and switched on.
 *  #1361 (owner request): the line sits in the footer of the reply it belongs to, short ("Learned one · off until you
 *  review"); the full sentence with the reason is its tip, shown on hover and on keyboard focus, and its button's
 *  description, so a screen reader hears it too. Memory shows the reason as well. */
export default function LearnedLine({ id, text, status, notInEffect }: {
  id: number; text: string; status: string; notInEffect?: string | null;
}) {
  const { t } = useTranslation();
  const [undone, setUndone] = useState(false);
  const [busy, setBusy] = useState(false);
  const [tip, setTip] = useState(false);
  const tipId = useId();
  async function undo() {
    setBusy(true);
    try { await lessonsApi.setStatus(id, "archived"); setUndone(true); }
    catch { /* the line stays; Memory has the same controls */ }
    finally { setBusy(false); }
  }
  const off = status !== "active";
  const full = off ? t("chat.learnedNotInEffect", { reason: t(`companion.why_${notInEffect || "outside_content"}`) })
    : t("chat.learned", { text });
  const button = "shrink-0 underline underline-offset-2 hover:text-foreground disabled:opacity-50";
  return (
    <span data-testid="learned-line" className="relative inline-flex min-w-0 max-w-full items-center gap-2 text-[11px] text-muted-foreground"
      onMouseEnter={() => setTip(true)} onMouseLeave={() => setTip(false)}
      onFocus={() => setTip(true)} onBlur={() => setTip(false)}
      onKeyDown={(e) => { if (e.key === "Escape") setTip(false); }}>
      <span className="truncate">{off ? t("chat.learnedOff") : full}</span>
      <span id={tipId} hidden>{full}</span>
      {off ? <button type="button" className={button} aria-describedby={tipId}
          onClick={() => openSection("brain")}>{t("chat.learnedSeeInMemory")}</button>
        : undone ? <span className="shrink-0">{t("chat.learnedUndone")}</span>
        : <button type="button" className={button} aria-describedby={tipId} disabled={busy}
            onClick={() => void undo()}>{t("chat.learnedUndo")}</button>}
      {tip && <span role="tooltip" data-testid="learned-tip"
        className="absolute bottom-full left-0 z-30 mb-1.5 w-72 max-w-[calc(100vw-2rem)] whitespace-normal rounded-lg border border-border bg-background px-3 py-2 text-[11.5px] leading-snug text-muted-foreground shadow-lg">
        {full}</span>}
    </span>
  );
}
