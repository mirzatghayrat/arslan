import { Check } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { SubStatus } from "../lib/subTree";
import DotMark from "./kit/DotMark";

/** SUB5d: a sub-session's status as a mark, its word the tooltip and the label. Only work moves (design language v1):
 *  running is the moving dots, waiting on you a still blue dot, done a quiet check. */
export default function SubStatusIcon({ status, size = 14 }: { status: SubStatus; size?: number }) {
  const { t } = useTranslation();
  const label = t(`subTree.status.${status}`);
  // Ended without finishing (stopped, failed, interrupted): a still grey hollow ring; the label says which.
  const working = status === "running" || status === "reporting";
  const ended = !working && status !== "waiting" && status !== "done";
  const look = working ? "dots" : status === "waiting" ? "dot" : ended ? "hollow-ring" : "check";
  return <span role="img" aria-label={label} title={label} data-status={status} data-look={look}
    className="inline-flex shrink-0 items-center justify-center" style={{ width: size, height: size }}>
    {working && <DotMark mark="think" size={size} className="text-foreground" />}
    {status === "waiting" && <span aria-hidden className="block rounded-full bg-info-strong" style={{ width: size / 2, height: size / 2 }} />}
    {ended && <span aria-hidden className="block rounded-full border-[1.5px] border-subtle-foreground/70"
      style={{ width: size - 5, height: size - 5 }} />}
    {status === "done" && <Check aria-hidden size={size - 2} strokeWidth={2} className="text-muted-foreground" />}
  </span>;
}
