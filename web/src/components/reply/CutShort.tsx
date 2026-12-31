import { useTranslation } from "react-i18next";
import type { Message } from "../../types";

/** `textCut`: the reply above is only the beginning of what it had said, as its run's details have it whole.
 *  S3-M1: the quiet line under a reply that was cut short: stopped, or interrupted by its own time limit or by Arslan
 *  quitting. Never `working.stalled`, which says the connection was lost. */
export default function CutShort({ how, textCut }: { how: NonNullable<Message["cancelled"]>; textCut?: boolean }) {
  const { t } = useTranslation();
  return (<>
    {textCut && <p data-testid="cut-text" className="mt-2 text-[12px] text-muted-foreground">{t("working.cutText")}</p>}
    <div data-testid="run-cancelled-marker" className="mt-2 text-[11px] font-mono text-muted-foreground select-none">
      ⏸ {t(how === "interrupted" ? "working.interrupted" : "working.stopped")}
    </div>
  </>);
}
