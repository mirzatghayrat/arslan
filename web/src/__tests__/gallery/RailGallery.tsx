import { useState } from "react";
import Sidebar from "../../components/Sidebar";
import type { Section } from "../../lib/sections";
import type { ConversationMeta } from "../../lib/conversationMeta";

const day = 86_400_000;
const chat = (over: Partial<ConversationMeta>, daysAgo = 0): ConversationMeta =>
  ({ kind: "chat", state: "idle", origin: "mac", files: 0, lastAt: new Date(Date.now() - daysAgo * day - 60_000).toISOString(), ...over });
const THREADS = [["a", "March sales report"], ["b", "Compare three shelf systems"], ["c", "Rename the holiday photos"], ["d", "Letter to the landlord"],
  ["e", "Weekly plan"], ["f", "Find a train to the coast"], ["g", "Kitchen drawings"], ["h", "Paint and tiles"], ["i", "Shop: opening hours"]].map(([id, title]) => ({ id, title }));

/** Dev-only: the rail beside an empty page, with made-up conversations and projects. */
export default function RailGallery() {
  const quiet = location.hash.includes("quiet");
  const [section, setSection] = useState<Section>("arslan");
  const [active, setActive] = useState("b");
  const meta: Record<string, ConversationMeta> = {
    a: chat({ state: quiet ? "idle" : "waiting", waitingOn: quiet ? undefined : "card" }), b: chat({}), c: chat({ kind: "task", state: "working", job: { id: "j", step: "", done: 2, total: 5 } }),
    d: chat({ pinned: true }, 3), e: chat({ kind: "scheduled" }, 1), f: chat({ state: "done_unseen" }, 1),
    g: chat({ projectId: "p1", state: quiet ? "idle" : "waiting", waitingOn: quiet ? undefined : "card" }), h: chat({ projectId: "p1" }, 2), i: chat({ projectId: "p2" }, 4) };
  return <div className="flex h-screen bg-background font-sans text-foreground">
    <Sidebar threads={THREADS} activeThreadId={active} onSelectThread={setActive} onAddThread={() => {}} activeSection={section} onChangeSection={setSection}
      onArchiveThread={() => {}} onUnarchiveThread={() => {}} onDeleteThread={() => {}} onRenameThread={() => {}} onPinThread={() => {}} onMoveToProject={() => {}}
      onStartInProject={() => {}} onOpenProject={() => setSection("projects")} backendStatus={location.hash.includes("offline") ? "offline" : "online"} meta={meta}
      projects={[{ id: "p1", name: "New kitchen" }, { id: "p2", name: "Shop" }, { id: "p3", name: "Summer trip" }]} scheduledDot={!quiet} />
    <main className="flex min-w-0 flex-1 flex-col"><div className="h-14 shrink-0 border-b border-border pl-8 pt-4 text-xs font-medium">{section}</div>
      <textarea aria-label="composer" className="m-8 mt-auto h-20 rounded-[18px] border border-border bg-surface p-3 text-sm" /></main>
  </div>;
}
