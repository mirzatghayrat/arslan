import { Terminal } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { BackgroundEnd } from "../api/client.types";
import LogLink from "./background/LogLink";
import { endedLine } from "./background/words";
import CapabilityResultLine, { shownResult } from "./capabilities/CapabilityResultLine";

const SHOWN_CHARS = 60;

/** 0110: the end of a background command, as one quiet event line (not a message from Arslan): which command, how it
 *  ended, how long it ran, and its log. Everything comes from the program's own record (`end`), never from model text;
 *  the command is plain text, shortened, whole on hover. */
export default function BackgroundEndLine({ end }: { end: BackgroundEnd }) {
  const { t } = useTranslation();
  // v0.1.69: a capability added in the background ends with the line it has when it is added at once
  if (end.capability) return <CapabilityResultLine result={shownResult(end.capability)} />;
  // Found at the next start: with its handle, by which the model may still ask, and alone where its words weren't stored
  const named = end.ran_s === null || end.stopped_by === "app_quit" ? `${end.id} ${end.command}`.trim() : end.command;
  const command = named.length > SHOWN_CHARS ? `${named.slice(0, SHOWN_CHARS - 1)}…` : named;
  return (
    <div data-testid="background-end" data-state={end.state}
      className="flex min-w-0 items-center gap-1.5 py-0.5 text-[11px] text-muted-foreground">
      <Terminal size={11} className="shrink-0" aria-hidden />
      <code className="min-w-0 truncate font-mono" title={end.command}>{command}</code>
      <span className="max-w-[80%] shrink-0">· {endedLine(end, t)}</span>
      {!end.log && (end.adding || end.left) ? null : !end.log ? <span className="shrink-0">· {t("running.noLog")}</span>
        : <LogLink log={end.log} lead="· " />}
    </div>
  );
}
