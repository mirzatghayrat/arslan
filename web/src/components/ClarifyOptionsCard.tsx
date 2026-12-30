import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { MessageCircleQuestion } from "lucide-react";
import { noteInput, takeCameIn, type CameIn } from "../lib/cameIn";
import { CardTile } from "./kit/CardTile";

interface Props {
  /** The clarifying question Arslan needs answered before it can proceed. */
  question: string;
  /** 2-4 options, validated/clamped server-side. Label is the text sent on pick. */
  options: { label: string; hint?: string }[];
  /** True once the user picked: the card folds into one line (one-shot; a re-click never re-sends). */
  answered?: boolean;
  /** Called with the picked option's LABEL, or with the person's own words and how they came in, sent as a normal user_message. */
  onPick: (text: string, cameIn?: CameIn) => void;
}

const ROW = "flex min-h-11 w-full items-center gap-3.5 rounded-[10px] px-2 py-1 text-left";
const letter = (i: number) => String.fromCharCode(65 + i);

function Letter({ i }: { i: number }) {
  return <span aria-hidden="true" className="mx-1.5 grid size-6 flex-none place-items-center rounded-[7px] bg-fill text-[11px] font-medium text-muted-foreground group-hover:bg-surface group-focus-within:bg-surface">
    {letter(i)}</span>;
}

/**
 * PA-3 structured clarification for a backend `clarify_options` frame, in the shape of the conversation's other cards: the
 * question as its title, then the 2-4 answers as plain rows, and a last row for an answer of the person's own. Any of them is
 * sent over the SAME WS send path the composer uses, so one click advances the conversation. A letter key answers only while
 * the focus is inside the card, so nothing typed elsewhere can.
 */
export default function ClarifyOptionsCard({ question, options, answered, onPick }: Props) {
  const { t } = useTranslation();
  const titleId = useId();
  const [own, setOwn] = useState("");
  const [picked, setPicked] = useState<string | null>(null);
  const pick = (label: string) => { setPicked(label); onPick(label); };
  const sendOwn = () => { const text = own.trim(); setPicked(text); onPick(text, takeCameIn(titleId, own)); };

  if (answered) {
    return (
      <div data-testid="clarify-options-card" data-answered="true" className="flex min-h-[38px] w-full items-baseline gap-3 px-1 py-2 text-[14px] leading-[21px]">
        <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{question}</span>
        <span data-testid="clarify-answered" className="max-w-[45%] truncate text-[12.5px] text-muted-foreground">{picked ?? t("clarify_card.answered")}</span>
      </div>
    );
  }
  return (
    <div data-testid="clarify-options-card" data-answered="false" role="group" aria-labelledby={titleId}
      onKeyDown={(e) => {
        if (e.metaKey || e.ctrlKey || e.altKey || e.target instanceof HTMLInputElement) return;
        const o = options.find((_, i) => letter(i) === e.key.toUpperCase());
        if (o) { e.preventDefault(); pick(o.label); }
      }}
      className="card-unfold flex w-full flex-col gap-3 rounded-2xl border border-border bg-surface px-[18px] pb-3 pt-[18px] text-[13px] leading-5 text-foreground shadow-card">
      <div className="flex items-start gap-3.5">
        <CardTile icon={MessageCircleQuestion} />
        <h3 id={titleId} className="flex min-h-9 min-w-0 flex-1 items-center text-[15px] font-semibold leading-[21px] [overflow-wrap:anywhere]">{question}</h3>
      </div>
      <div className="-mx-2 flex flex-col gap-0.5">
        {options.map((o, i) => (
          <button key={o.label} type="button" data-testid="clarify-option" onClick={() => pick(o.label)} className={`group ${ROW} hover:bg-fill`}>
            <Letter i={i} />
            <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
              <span className="block font-medium">{o.label}</span>
              {o.hint && <span className="block text-[12px] leading-[17px] text-muted-foreground">{o.hint}</span>}
            </span>
          </button>
        ))}
        <form className={`group ${ROW} focus-within:bg-fill`} onSubmit={(e) => { e.preventDefault(); if (own.trim()) sendOwn(); }}>
          <Letter i={options.length} />
          <input data-testid="clarify-own" value={own} onChange={(e) => { noteInput(titleId, own, e); setOwn(e.target.value); }} placeholder={t("cards.question.own")}
            aria-label={t("cards.question.own")} enterKeyHint="send"
            // Enter that ends an input method's composition picks a word; it does not send.
            onKeyDown={(e) => { if (e.key === "Enter" && (e.nativeEvent.isComposing || e.keyCode === 229)) e.preventDefault(); }}
            className="h-8 min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground" />
          {own.trim() ? <button type="submit" data-testid="clarify-own-send" className="flex-none rounded-lg bg-foreground px-3 py-1 text-[12px] font-semibold text-background">
            {t("cards.question.send")}</button> : null}
        </form>
      </div>
    </div>
  );
}
