import { useState } from "react";
import { RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import type { ScheduledTaskDto } from "../../api/client.types";
import { announceProactiveChange, proactiveApi, type ProactiveItem } from "../../api/proactive";
import { AWAY_HOURS, scheduledConversation, type ScheduledAttention } from "../../hooks/useScheduledAttention";
import { proactiveErrorText } from "../../lib/proactive";
import { buttonClass } from "../companion/CompanionDialog";
import { Notice } from "../kit";
import NotDoneList from "../proactive/NotDoneList";
import WatchesPanel from "../proactive/WatchesPanel";
import { ReminderCard, useReminderActions } from "../proactive/reminders";
import ScheduledTasksCard from "../ScheduledTasksCard";
import { OPEN_ACTIVITY_RUN_EVENT } from "../reply/ReplyFooter";

/**
 * INB3: the scheduled tasks and the pages and folders Arslan watches, in one place (the INB card, item 3). A row carries a dot when
 * it needs a look: a task the server counts as waiting on you (INB5b-3), red when its run failed or it paused itself; a watch whose
 * page or folder changed. A task's problem and its away entries show under its runs, a change under its watch with the guess and
 * next step. Opening a task's row marks it seen, which clears what its runs could not ask you so far. "Check now" lives here.
 */
/** A scheduled run opens on Progress, as the task it is. */
function openRun(runId: number) {
  window.dispatchEvent(new CustomEvent(OPEN_ACTIVITY_RUN_EVENT, { detail: runId }));
}

export default function ScheduledPage({ attention, waitingTasks, onOpenConversation, onOpenModelSettings, focus }: {
  attention: ScheduledAttention;
  /** SUB5a: a task to open, from a clicked notification (ScheduledTasksCard's `focus`). */
  focus?: { taskId: number; n: number } | null;
  /** The tasks waiting on you, as the server counts them (progress.waiting_on_user's `scheduled`). */
  waitingTasks: number[];
  /** `created` is true when the app must first make a conversation with this id for the job to report into. */
  onOpenConversation: (conversationId: string, created: boolean) => void;
  /** Where "add a model first" sends the user. */
  onOpenModelSettings?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [checking, setChecking] = useState(false);
  const { busyId, notice, setNotice, doIt, snooze, dismiss } = useReminderActions({ reload: attention.reload, onOpenConversation });
  const reminder = (item: ProactiveItem) => <ReminderCard key={item.id} item={item} busy={busyId === item.id} language={i18n.language}
    onDo={() => void doIt(item)} onSnooze={(days) => void snooze(item, days)} onDismiss={(mute) => void dismiss(item, mute)}
    onOpenConversation={() => item.conversation_id && onOpenConversation(item.conversation_id, false)} />;
  const needsLook = (task: ScheduledTaskDto) => {
    if (attention.tasks[task.id]?.failing) return "failing";           // red, as the board drew a task that paused itself
    if (!waitingTasks.includes(task.id)) return null;
    return task.schedule_kind === "once" && task.last_outcome === "error" ? "failing" : "look";
  };
  // Opening a task's row is seeing it: the server stops counting what its runs could not ask you so far, and the badge reads again.
  const markSeen = (taskId: number) => {
    api.markScheduledTaskSeen(taskId).then(announceProactiveChange, () => { /* the next open tries again */ });
  };

  // Its conversation says how the run went, but not what it could not do or its reminders: those are only under the row.
  const openConversation = (task: ScheduledTaskDto) => {
    const { away = 0, problems = [] } = attention.tasks[task.id] ?? {};
    if (!away && !problems.length) markSeen(task.id);
    onOpenConversation(scheduledConversation(task), false);
  };

  async function checkNow() {
    setChecking(true); setNotice(null);
    try {
      const { created } = await proactiveApi.scan();
      setNotice({ kind: "info", text: t(created === 0 ? "proactive.page.checkedNone" : "proactive.page.checkedSome", { count: created }) });
      await attention.reload();
    } catch (cause) { setNotice({ kind: "error", text: proactiveErrorText(t, "item", cause) }); }
    finally { setChecking(false); }
  }

  return <section data-testid="scheduled-page" className="h-full overflow-y-auto px-5 py-6 sm:px-8">
    <div className="mx-auto max-w-[860px] space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-xl font-semibold">{t("nav.scheduled")}</h1>
          <p className="mt-2 max-w-xl text-sm text-muted-foreground">{t("scheduledPage.intro")}</p>
        </div>
        <button className={buttonClass} disabled={checking} onClick={() => void checkNow()}>
          <RefreshCw size={14} className={checking ? "animate-spin" : ""} />{t(checking ? "proactive.page.checking" : "proactive.page.checkNow")}</button>
      </div>
      {notice && <Notice tone={notice.kind === "error" ? "error" : "info"}
        action={notice.needsModel && onOpenModelSettings ? <button className="text-[13px] underline" onClick={onOpenModelSettings}>{t("proactive.item.errors.openModels")}</button> : undefined}>
        {notice.text}</Notice>}
      <ScheduledTasksCard onOpenRun={openRun} onOpenConversation={openConversation}
        attention={needsLook} onOpen={markSeen} focus={focus} details={(task) => <div className="mt-3 space-y-3">
        {(attention.tasks[task.id]?.problems ?? []).map(reminder)}
        <NotDoneList conversationId={scheduledConversation(task)} hours={AWAY_HOURS} unattended title={t("scheduledPage.awayTitle")} />
        <p className="text-[11px] text-muted-foreground">{t("scheduledPage.seenNote")}</p>
      </div>} />
      <section aria-labelledby="scheduled-watches" className="space-y-3">
        <h2 id="scheduled-watches" className="text-[13px] font-semibold text-muted-foreground">{t("scheduledPage.watches")}</h2>
        <WatchesPanel quiet marked={(watch) => (attention.changes[watch.id]?.length ?? 0) > 0}
          below={(watch) => attention.changeRows[watch.id]?.length
            ? <div className="mt-3 space-y-2">{attention.changeRows[watch.id].map(reminder)}</div> : null} />
      </section>
    </div>
  </section>;
}
