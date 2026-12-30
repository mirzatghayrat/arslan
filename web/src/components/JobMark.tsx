import { CircleDashed } from "lucide-react";
import DotMark from "./kit/DotMark";

/**
 * A background job's mark beside its words: dots that move while it works, a still dashed ring while it only waits its
 * turn (moving means busy). The record doesn't say which tool a job is using, so the dots are the plain "busy" ones.
 */
export default function JobMark({ phase, className = "" }: { phase: string; className?: string }) {
  return phase === "queued"
    ? <CircleDashed size={14} className={`mx-px shrink-0 text-subtle-foreground ${className}`} aria-hidden data-job-mark="queued" />
    : <DotMark mark="think" size={16} className={`text-foreground ${className}`} testId="job-dots" />;
}
