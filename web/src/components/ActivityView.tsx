import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, ChevronRight } from "lucide-react";
import { api } from "../api/client";
import type { StoredArtifact } from "../api/client.types";
import type { ProgressDays } from "../api/progress.types";
import { useProgressList, useProgressRun, type ProgressListView } from "../hooks/useProgress";
import type { WaitingView } from "../hooks/useWaiting";
import { openSection } from "../lib/sections";
import { useActivityStore } from "../stores/activityStore";
import HandsTraceCard from "./HandsTraceCard";
import JudgmentsCard from "./JudgmentsCard";
import { isLook, openFile as openAnyFile } from "./look/look";
import ProgressList, { type Only } from "./progress/ProgressList";
import ProgressRun from "./progress/ProgressRun";
import { Waits } from "./progress/parts";

/** What the page needs to name and open what waits on you: the conversations and projects the app already holds, and how it opens
 *  each. A scheduled task opens on the Scheduled page. */
interface Props {
  waiting: WaitingView;
  threads?: { id: string; title: string }[];
  projects?: { id: string; name: string }[];
  onOpenConversation?: (id: string) => void;
  onOpenProject?: (id: string) => void;
}

/**
 * Progress (docs/specs/2026-12-22-progress-page.md): the tasks of the last days, or one of them, never both. Which one is the store's
 * `pickedRunId`, so a reply's "see this turn in Progress" and a scheduled run open here too, and leaving the page keeps it.
 */
export default function ActivityView(props: Props) {
  const { t } = useTranslation();
  const { onOpenConversation } = props;
  const picked = useActivityStore((s) => s.pickedRunId);
  const setPicked = useActivityStore((s) => s.setPickedRun);
  const saveScroll = useActivityStore((s) => s.saveScroll);
  const pageRef = useRef<HTMLDivElement>(null);
  const [days, setDays] = useState<ProgressDays>(7);
  const [only, setOnly] = useState<Only>("all");      // here, so it is as it was on the way back from a task
  const list = useProgressList(days);
  const run = useProgressRun(picked);
  const openConversation = useCallback((id: string) => onOpenConversation?.(id), [onOpenConversation]);
  const openFile = (conversationId: string, file: StoredArtifact) => {
    const source = { kind: "artifact" as const, file };
    openAnyFile(source);
    if (!isLook(source)) openConversation(conversationId);      // a picture is shown here, over the page
  };
  // The list comes back where it was left, with the keyboard on the task that was open; a task opens at its top.
  const last = useRef<number | null>(null);
  const ready = list.status === "ready";
  useLayoutEffect(() => {
    if (pageRef.current) pageRef.current.scrollTop = picked === null && ready ? useActivityStore.getState().scroll.page ?? 0 : 0;
  }, [picked, ready]);
  useEffect(() => {
    if (picked === null && last.current !== null) document.querySelector<HTMLElement>(`[data-testid="progress-row-${last.current}"]`)?.focus({ preventScroll: true });
    last.current = picked;
  }, [picked]);
  return (
    <div ref={pageRef} data-testid="activity-view" className="h-full flex-1 overflow-auto" onScroll={(e) => { if (picked === null) saveScroll("page", e.currentTarget.scrollTop); }}>
      {picked !== null
        ? <ProgressRun view={run} onBack={() => setPicked(null)} onOpenConversation={openConversation} onOpenFile={openFile} />
        : <>
          <ProgressList days={days} onDays={setDays} only={only} onOnly={setOnly} view={list} onOpenRun={(id) => setPicked(id)} onOpenConversation={openConversation}
            also={<AlsoWaiting {...props} list={list} />} />
          {/* The two records stay on Progress (the user, 2026-11-02: Settings is for settings, records belong here), each its own row,
              collapsed and read only when opened: the full Hands trace (the only audit view of what Hands did on this Mac, calls
              outside any run included) and the whole judgment ledger. */}
          <div className="mx-auto w-full max-w-[720px] space-y-2 px-7 pb-12">
            <FootRecord title={t("activityPage.handsRecords")} testId="activity-hands-records"><HandsTraceCard embedded /></FootRecord>
            <FootRecord title={t("activityPage.judgmentRecords")} testId="activity-judgment-records"><JudgmentsCard embedded /></FootRecord>
          </div>
        </>}
    </div>
  );
}

/** What the badge on Progress counts and the list has no card for: a conversation, a project or a scheduled task that waits for the user.
 *  Without these rows the badge would say a number the page shows nothing for. */
function AlsoWaiting({ waiting, threads = [], projects = [], onOpenConversation, onOpenProject, list }: Props & { list: ProgressListView }) {
  const { t } = useTranslation();
  const tasks = useTaskNames([...waiting.scheduled].sort((a, b) => a - b).join(","));
  // Until the list has answered, a conversation it will name is not named twice.
  const named = new Set(list.list?.waiting.map((ask) => ask.conversation_id));
  const conversations = list.status === "loading" ? [] : waiting.conversations.filter((id) => !named.has(id));
  const rows = [
    ...conversations.map((id) => ({ key: `c-${id}`, name: threads.find((x) => x.id === id)?.title, kind: "Conversation", open: () => onOpenConversation?.(id) })),
    ...waiting.projects.map((id) => ({ key: `p-${id}`, name: projects.find((x) => x.id === id)?.name, kind: "Project", open: () => onOpenProject?.(id) })),
    ...waiting.scheduled.map((id) => ({ key: `s-${id}`, name: tasks[id], kind: "Task", open: () => openSection("scheduled") })),
  ];
  return rows.map(({ key, name, kind, open }) => {
    const title = name || t(`activityPage.needsA${kind}`);
    return <Waits key={key} testId={`also-waiting-${key}`} title={title} body={`${t(`activityPage.needs${kind}`)}${t("progressPage.comma")}${t("progressPage.state_waiting")}`} open={open}
      button={t("activityPage.needsOpen")} label={`${t("activityPage.needsOpen")}: ${title}`} />;
  });
}

/** One record at Progress's foot: its title as a row, collapsed until opened; what it holds mounts (and reads) only then. */
function FootRecord({ title, testId, children }: { title: string; testId: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <section>
      <button type="button" aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid={testId}
        className="inline-flex items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground">
        {open ? <ChevronDown size={13} aria-hidden /> : <ChevronRight size={13} aria-hidden />}{title}
      </button>
      {open && <div className="mt-3">{children}</div>}
    </section>
  );
}

/** The scheduled tasks' names, read when the tasks that wait change (the page holds no list of them), keyed on their sorted ids so
 *  one that starts to wait is named too (#633 review, 1) and the same tasks in another order read nothing. A failed read leaves
 *  them unnamed. */
function useTaskNames(waitingIds: string): Record<number, string> {
  const [names, setNames] = useState<Record<number, string>>({});
  useEffect(() => {
    if (!waitingIds) return;
    let alive = true;
    api.listScheduledTasks().then((all) => { if (alive) setNames(Object.fromEntries(all.map((task) => [task.id, task.name]))); })
      .catch(() => { /* named by what it is */ });
    return () => { alive = false; };
  }, [waitingIds]);
  return names;
}
