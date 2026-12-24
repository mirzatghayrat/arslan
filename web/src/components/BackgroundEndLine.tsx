import { useEffect, useState } from "react";
import { Terminal } from "lucide-react";
import { useTranslation } from "react-i18next";
import { filesApi, type PathStat } from "../api/files";
import type { BackgroundEnd } from "../api/client.types";
import { useWorkbench } from "../stores/workbenchStore";
import { endedLine } from "./BackgroundProcesses";
import CapabilityResultLine, { shownResult } from "./capabilities/CapabilityResultLine";
import { statPath } from "./PathChip";

const SHOWN_CHARS = 60;

/** 0110: the end of a background command, as one quiet event line (not a message from Arslan): which command, how it
 *  ended, how long it ran, and its log. Everything comes from the program's own record (`end`), never from model text;
 *  the command is plain text, shortened, whole on hover. */
export default function BackgroundEndLine({ end }: { end: BackgroundEnd }) {
  const { t } = useTranslation();
  const [stat, setStat] = useState<PathStat | null | undefined>(undefined);
  const openReader = useWorkbench((s) => s.openReader);
  useEffect(() => {
    let alive = true;
    if (end.log) void statPath(end.log).then((s) => { if (alive) setStat(s); });
    return () => { alive = false; };
  }, [end.log]);
  // v0.1.69: a capability added in the background ends with the line it has when it is added at once
  if (end.capability) return <CapabilityResultLine result={shownResult(end.capability)} />;
  // Found at the next start: with its handle, by which the model may still ask, and alone where its words weren't stored
  const named = end.ran_s === null || end.stopped_by === "app_quit" ? `${end.id} ${end.command}`.trim() : end.command;
  const command = named.length > SHOWN_CHARS ? `${named.slice(0, SHOWN_CHARS - 1)}…` : named;
  const open = () => { if (end.log) { if (stat?.readable) openReader({ kind: "path", path: end.log }); else void filesApi.reveal(end.log); } };
  return (
    <div data-testid="background-end" data-state={end.state}
      className="flex min-w-0 items-center gap-1.5 py-0.5 text-[11px] text-muted-foreground">
      <Terminal size={11} className="shrink-0" aria-hidden />
      <code className="min-w-0 truncate font-mono" title={end.command}>{command}</code>
      <span className="max-w-[80%] shrink-0">· {endedLine(end, t)}</span>
      {!end.log && end.adding ? null : !end.log ? <span className="shrink-0">· {t("running.noLog")}</span>
        : stat === undefined ? null
        : stat?.exists ? <button type="button" onClick={open} className="shrink-0 underline underline-offset-2 hover:text-foreground">{t("running.viewLog")}</button>
        : <span className="shrink-0">· {t("running.logGone")}</span>}
    </div>
  );
}
