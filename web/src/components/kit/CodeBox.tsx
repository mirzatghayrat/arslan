import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useCardLook } from "./cardLook";

/**
 * The folded detail inside an asking card (0.1.55): code, a command, a path.
 * Line numbers, mono; the first `fold` lines shown, the rest behind "show all".
 * `marks` highlights the words the code-derived risk line points at.
 */
export function CodeBox({ code, fold: asked = 6, numbered = true, marks = [], tint }:
  { code: string; fold?: number; numbered?: boolean; marks?: string[];
    /** Lines the card's sentence names, by number: tinted (red for a delete), none of them folded away or below a scroll: the box
     *  is then as tall as its lines, and the card is one that must be seen whole (`wholeFirst`). */
    tint?: { line: number; effect: string }[] }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const fold = Math.max(asked, ...(tint ?? []).map((x) => x.line));
  const tone = (n: number) => {
    const here = (tint ?? []).filter((x) => x.line === n);
    return !here.length ? "" : `-mx-2 rounded-[5px] px-2 text-foreground ${here.some((x) => x.effect === "delete") ? "bg-danger-soft" : "bg-fill"}`;
  };
  // In the window's conversation the box has no fill, only a hairline (v0.1.68).
  const ground = useCardLook().look === "step" ? "rounded-xl border border-border px-3.5" : "rounded-[10px] bg-surface-raised px-3";
  const lines = code.replace(/\s+$/, "").split("\n");
  const shown = open ? lines : lines.slice(0, fold);
  const mark = (line: string) => {
    if (!marks.length) return line;
    const re = new RegExp(`(${marks.map((m) => m.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
    return line.split(re).map((part, i) => (i % 2 ? <span key={i} className="text-ask">{part}</span> : part));
  };
  return (
    <div data-testid="ask-code" className={`${tint?.length ? "" : "max-h-64 overflow-auto"} ${ground} py-2.5 font-mono text-[12px] leading-[19px] text-muted-foreground`}>
      {shown.map((line, i) => (
        <div key={i} data-tint={tone(i + 1) ? "true" : undefined} className={`whitespace-pre-wrap break-all ${tone(i + 1)}`}>
          {numbered && <span className="mr-3 select-none text-subtle-foreground">{i + 1}</span>}
          {mark(line)}
        </div>
      ))}
      {lines.length > fold && (
        <button type="button" onClick={() => setOpen(!open)}
          className="mt-1.5 font-sans text-[12px] text-subtle-foreground hover:text-foreground">
          {open ? t("kit.showLess") : t("kit.showAll", { count: lines.length })} ›
        </button>
      )}
    </div>
  );
}
