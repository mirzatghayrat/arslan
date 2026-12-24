import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { filesApi, type PathStat } from "../../api/files";
import { useWorkbench } from "../../stores/workbenchStore";
import { statPath } from "../PathChip";

/** A background command's saved log: a press opens it in the reader, or shows it in Finder where the reader may not
 *  read; a log that is gone says so. `lead` stands before either, so nothing is drawn until it is known which. */
export default function LogLink({ log, lead = "" }: { log: string; lead?: string }) {
  const { t } = useTranslation();
  const [stat, setStat] = useState<PathStat | null | undefined>(undefined);
  const openReader = useWorkbench((s) => s.openReader);
  useEffect(() => {
    let alive = true;
    void statPath(log).then((s) => { if (alive) setStat(s); });
    return () => { alive = false; };
  }, [log]);
  if (stat === undefined) return null;
  if (!stat?.exists) return <span className="shrink-0">{lead}{t("running.logGone")}</span>;
  return <button type="button" onClick={() => { if (stat.readable) openReader({ kind: "path", path: log }); else void filesApi.reveal(log); }}
    className="shrink-0 underline underline-offset-2 hover:text-foreground">{t("running.viewLog")}</button>;
}
