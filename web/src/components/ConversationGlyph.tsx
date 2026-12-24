import { Bell, Check, Clock, Eye, MessageSquare, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { waitingLabel, type ConversationMeta } from "../lib/conversationMeta";

/** One glyph per conversation: what it is and how it stands, the same language as the iPhone's
 *  task list — a progress ring while a task runs, "!" when it waits for you, a check when done, a broken ring
 *  with a dash when it ended without getting it done, a cross when it stopped, a clock for scheduled work. Only two have a
 *  colour (owner, 2026-12-22): blue for what waits for the user, red for what failed. */
export default function ConversationGlyph({ meta, size = 15 }: { meta?: ConversationMeta; size?: number }) {
  const { t } = useTranslation();
  const label = (key: string) => t(`sidebar.glyph.${key}`);
  if (!meta || (meta.kind === "chat" && meta.state === "idle")) {
    return <MessageSquare size={size - 1} className="shrink-0" aria-hidden />;
  }
  // INB5b-3: a stopped job's reminder is an offer, not a decision: a bell in the ring, so it does not read as a card (the "!").
  // INB9-a: a 👀 left by a job's acceptance sheet is a look, not a decision either: an eye in the same ring.
  if (meta.state === "waiting" && (meta.waitingOn === "reminder" || meta.waitingOn === "glance")) {
    const key = waitingLabel(meta.waitingOn), Icon = meta.waitingOn === "glance" ? Eye : Bell;
    return <span role="img" aria-label={label(key)} title={label(key)}
      className="flex shrink-0 items-center justify-center rounded-full border-2 border-info-strong text-info-strong"
      style={{ width: size, height: size }}><Icon size={Math.max(7, size - 7)} strokeWidth={3} aria-hidden /></span>;
  }
  // A card, or one that went unanswered while you were away: the same "!", each with its own label (⓪Plan's review of PR 614, N2).
  if (meta.state === "waiting") {
    const key = waitingLabel(meta.waitingOn);
    return <span role="img" aria-label={label(key)} title={label(key)}
      className="flex shrink-0 items-center justify-center rounded-full border-2 border-info-strong text-[9px] font-extrabold leading-none text-info-strong"
      style={{ width: size, height: size }}>!</span>;
  }
  if (meta.state === "working") {
    const r = 6, c = 2 * Math.PI * r;
    const fraction = meta.job && meta.job.total > 0 ? Math.max(0.12, meta.job.done / meta.job.total) : 0.3;
    return <svg role="img" aria-label={meta.job ? t("sidebar.glyph.progress", { done: meta.job.done, total: meta.job.total }) : label("working")}
      width={size} height={size} viewBox="0 0 16 16" className="shrink-0">
      <circle cx="8" cy="8" r={r} fill="none" strokeWidth="2.2" className="stroke-foreground/15" />
      <circle cx="8" cy="8" r={r} fill="none" strokeWidth="2.2" strokeLinecap="round" className="stroke-foreground/70"
        strokeDasharray={`${(c * fraction).toFixed(1)} ${c.toFixed(1)}`} transform="rotate(-90 8 8)" />
    </svg>;
  }
  if (meta.state === "unfinished") {
    const r = 6, c = 2 * Math.PI * r;
    return <svg role="img" aria-label={label("unfinished")} width={size} height={size} viewBox="0 0 16 16" className="shrink-0">
      <circle cx="8" cy="8" r={r} fill="none" strokeWidth="2.2" strokeLinecap="round" className="stroke-muted-foreground"
        strokeDasharray={`${(c * 0.75).toFixed(1)} ${c.toFixed(1)}`} transform="rotate(-90 8 8)" />
      <path d="M5.6 8h4.8" fill="none" strokeWidth="2.2" strokeLinecap="round" className="stroke-muted-foreground" />
    </svg>;
  }
  // INB4: done, not seen: the check with a small dot, until the window shows it.
  if (meta.state === "done_unseen") return <span role="img" aria-label={label("done_unseen")} className="relative inline-flex shrink-0">
    <Check size={size} strokeWidth={2.4} className="text-muted-foreground" aria-hidden />
    <span aria-hidden className="absolute -right-1 -top-1 h-[7px] w-[7px] rounded-full bg-info-strong ring-2 ring-sidebar" /></span>;
  if (meta.state === "done") return <Check size={size} strokeWidth={2.4} className="shrink-0 text-muted-foreground" role="img" aria-label={label("done")} />;
  if (meta.state === "failed") return <X size={size - 1} strokeWidth={2.4} className="shrink-0 text-danger" role="img" aria-label={label("failed")} />;
  if (meta.kind === "scheduled") return <Clock size={size} className="shrink-0" role="img" aria-label={label("scheduled")} />;
  return <MessageSquare size={size - 1} className="shrink-0" aria-hidden />;
}
