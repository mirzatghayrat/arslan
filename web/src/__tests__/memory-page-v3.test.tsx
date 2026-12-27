/** 0.1.55 §13: Memory as one page — to sort, always in view, about you by recent use, rail. */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor, within } from "@testing-library/react";

// One `t` for every render, as react-i18next gives: a new one each render would re-create Memory's reload
// and load the page again after every change.
vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) => (o && "count" in o ? `${key}:${o.count}`
    : o && "cap" in o ? `${key}:${o.used}/${o.cap}` : o && "text" in o ? `${key}:${o.text}` : key);
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});
vi.mock("../components/companion/Materials", () => ({
  default: (props: { mode?: string }) => <div data-testid="materials" data-mode={props.mode} />,
}));

import MemoryList, { byRecentUse } from "../components/companion/MemoryList";
import MemorySection from "../components/companion/MemorySection";
import { ConfirmHost } from "../components/kit";
import { api } from "../api/client";
import { companionApi, type MemoryEntry, type MemoryProposal, type MemoryStats } from "../api/companion";
import { lessonsApi, type Lesson } from "../api/lessons";
import { OPEN_SECTION_EVENT, readOpenSection } from "../lib/sections";
import { loadPendingMemory } from "../lib/pendingMemory";
import { resolveSection } from "../components/settings/sectionRegistry";
import { memoryPageMessages } from "../locales/memoryPage";

const entry = (over: Partial<MemoryEntry>): MemoryEntry => ({
  id: "x", content: "x", kind: "preference", status: "active", version: 1, revision_id: "r",
  scope: { kind: "global", id: null }, sensitivity: "normal", use_policy: "cloud_allowed", topic: null,
  confirmed_at: null, valid_from: null, review_at: null, expires_at: null, created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-10-01T00:00:00Z", sources: [], uses_this_week: 0, last_used_at: null, ...over,
} as MemoryEntry);

const stats = (over: Partial<MemoryStats> = {}): MemoryStats => ({
  days: 7, retrievals: 23, conversations: 9, new_entries: 4, user_edits: 2,
  core: { about_you: { used: 412, cap: 1500, entries: 1, left_out: 2 }, notes: { used: 0, cap: 2500, entries: 0, left_out: 0 } },
  remember_in_conversations: true, sensitive_in_conversations: false, materials: { count: 14, latest: "spec.md" }, notes: { count: 6, latest: null }, ...over,
});

beforeEach(() => {
  vi.spyOn(companionApi, "projects").mockResolvedValue([{ id: "p1", name: "Game", kind: "general", summary: "", workspace_ref: null,
    app_binding: null, status: "active", version: 1, updated_at: "" }]);
  vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
  vi.spyOn(companionApi, "broughtBack").mockResolvedValue([]);
  vi.spyOn(companionApi, "inView").mockRejectedValue(new Error("not asked here"));      // the card then reads the loaded rows
  vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
  vi.spyOn(companionApi, "memoryStats").mockResolvedValue(stats());
  vi.spyOn(lessonsApi, "list").mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("about you", () => {
  it("says of a note that it comes from a call, and when", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "said", from_call: "2026-12-28T12:00:00Z" }),
      entry({ id: "typed", from_call: null })]);
    render(<MemoryList />);
    expect(await screen.findByTestId("memory-said")).toHaveTextContent("memoryPage.fromCall");
    expect(screen.getByTestId("memory-typed")).not.toHaveTextContent("memoryPage.fromCall");
    for (const texts of Object.values(memoryPageMessages)) expect(texts.fromCall).toContain("{{date}}");
  });

  it("orders by most recent use, then newest edit for the never-used", () => {
    const rows = [
      entry({ id: "never-old", updated_at: "2026-09-01T00:00:00Z" }),
      entry({ id: "used-earlier", last_used_at: "2026-10-07T08:00:00Z" }),
      entry({ id: "never-new", updated_at: "2026-10-05T00:00:00Z" }),
      entry({ id: "used-latest", last_used_at: "2026-10-08T09:00:00Z" }),
    ];
    expect(rows.sort(byRecentUse).map(r => r.id)).toEqual(["used-latest", "used-earlier", "never-new", "never-old"]);
  });

  it("says of a note out of effect for a heavier one what it goes against, never that it was paused, and turns it on", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([
      entry({ id: "a", content: "In /opt" }),
      entry({ id: "b", content: "In /usr/local", status: "paused", against: { id: "a", content: "In /opt" } }),
      entry({ id: "c", content: "In /home", status: "paused", against: { id: "gone", content: null } }),
      entry({ id: "d", content: "Old habit", status: "paused", against: null }),
    ]);
    const turned = vi.spyOn(companionApi, "setMemoryStatus").mockResolvedValue(entry({ id: "b" }));
    render(<MemoryList />);
    const b = await screen.findByTestId("memory-b");
    expect(b).toHaveTextContent("companion.practicesNotInEffect");
    expect(screen.getByTestId("memory-against-b")).toHaveTextContent("memoryPage.against:In /opt");
    expect(screen.getByTestId("memory-against-c")).toHaveTextContent("memoryPage.againstGone");
    for (const id of ["b", "c"]) expect(screen.getByTestId(`memory-${id}`)).not.toHaveTextContent("memoryPage.paused");
    expect(screen.getByTestId("memory-d")).toHaveTextContent("memoryPage.paused");
    expect(screen.queryByTestId("memory-against-d")).toBeNull();
    expect(within(screen.getByTestId("memory-d")).queryByText("companion.practiceTurnOn")).toBeNull();
    fireEvent.click(within(b).getByText("companion.practiceTurnOn"));
    await waitFor(() => expect(turned.mock.calls.map(([of, status]) => [of.id, status])).toEqual([["b", "active"]]));
  });

  it("shows how often each was used this week, and the paused ones after the active", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([
      entry({ id: "a", content: "Answers first", uses_this_week: 9, last_used_at: "2026-10-08T00:00:00Z" }),
      entry({ id: "b", content: "Friday review", confirmation_kind: "auto_noticed", use_policy: "local_only" }),
      entry({ id: "c", content: "Old habit", status: "paused", confirmation_kind: "arslan_note", origin: "read" }),
    ]);
    render(<MemoryList />);
    expect(await screen.findByTestId("memory-uses-a")).toHaveTextContent("memoryPage.usedTimes:9");
    expect(screen.getByTestId("memory-uses-b")).toHaveTextContent("memoryPage.notUsed");
    const b = screen.getByTestId("memory-b");
    expect(b).toHaveTextContent("memoryPage.origin_auto_noticed");
    expect(b).toHaveTextContent("memoryPage.localOnly");
    expect(screen.getByTestId("memory-c")).toHaveTextContent("memoryPage.paused");
    expect(screen.getByTestId("memory-c")).toHaveTextContent("memoryPage.origin_read");
    expect(screen.getByTestId("memory-c")).not.toHaveTextContent("memoryPage.origin_arslan_note");
    const order = [...screen.getByTestId("memory-about").querySelectorAll("[data-testid='memory-a'],[data-testid='memory-b'],[data-testid='memory-c']")]
      .map(el => el.getAttribute("data-testid"));
    expect(order).toEqual(["memory-a", "memory-b", "memory-c"]);
  });

  it("says of a note from a pasted text where it is from, also once it is kept in view, and names Arslan's about the user", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([
      entry({ id: "a", content: "The gate code changes", confirmation_kind: "arslan_note", origin: "kept" }),
      entry({ id: "b", content: "The bins go out", confirmation_kind: "user_form", origin: "kept" }),
      entry({ id: "c", content: "Likes tea", confirmation_kind: "arslan_about_you", origin: "arslan" }),
    ]);
    render(<MemoryList />);
    for (const id of ["a", "b"]) expect(await screen.findByTestId(`memory-${id}`)).toHaveTextContent("memoryPage.origin_kept");
    expect(screen.getByTestId("memory-b")).not.toHaveTextContent("memoryPage.origin_user_form");
    expect(screen.getByTestId("memory-c")).toHaveTextContent("memoryPage.origin_arslan_about_you");
    for (const texts of Object.values(memoryPageMessages)) {
      expect(texts.origin_kept).toBeTruthy();
      expect(texts.origin_arslan_about_you).toBe(texts.origin_arslan_note);
    }
  });

  it("filters by scope", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([
      entry({ id: "g", content: "Everywhere fact" }),
      entry({ id: "p", content: "Game fact", scope: { kind: "project", id: "p1" } }),
    ]);
    render(<MemoryList />);
    await screen.findByText("Game fact");
    fireEvent.change(screen.getByTestId("memory-scope"), { target: { value: "project:p1" } });
    expect(screen.queryByText("Everywhere fact")).toBeNull();
    expect(screen.getByText("Game fact")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("memory-scope"), { target: { value: "global" } });
    expect(screen.queryByText("Game fact")).toBeNull();
  });

  it("delete asks first; cancelling deletes nothing", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "a", content: "Answers first" })]);
    const del = vi.spyOn(companionApi, "deleteMemory").mockResolvedValue({} as never);
    render(<><MemoryList /><ConfirmHost /></>);
    const row = await screen.findByTestId("memory-a");
    fireEvent.click(within(row).getByText("companion.remove"));
    expect((await screen.findAllByText("memoryPage.deleteTitle")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByTestId("confirm-cancel"));
    await waitFor(() => expect(screen.queryAllByText("memoryPage.deleteTitle")).toHaveLength(0));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByText("companion.remove"));
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(del).toHaveBeenCalledTimes(1));
    expect(del.mock.calls[0][0].id).toBe("a");
  });

  it("I5: a row that stands for copies says how many go, and the request names that number", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "a", content: "Answers first", copies: 3 })]);
    const fetched = vi.fn(async (_url: string, _init?: RequestInit) => ({ ok: true, status: 200, json: async () => ({}) }));
    vi.stubGlobal("fetch", fetched);
    render(<><MemoryList /><ConfirmHost /></>);
    const row = await screen.findByTestId("memory-a");
    fireEvent.click(within(row).getByText("companion.remove"));
    expect((await screen.findAllByText("memoryPage.deleteBodyCopies:3")).length).toBeGreaterThan(0);
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(fetched.mock.calls.some(([url]) => String(url).includes("/memory/entries/a?"))).toBe(true));
    const url = String(fetched.mock.calls.find(([u]) => String(u).includes("/memory/entries/a?"))![0]);
    expect(url).toContain("expected_copies=3");
    vi.unstubAllGlobals();
  });

  it("I5: the tag warns with the strictest copy, and keep-in-view sends the row's own values", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "c", content: "Answers first", copies: 2,
      sensitivity: "normal", strictest_sensitivity: "sensitive", use_policy: "cloud_allowed" })]);
    const edit = vi.spyOn(companionApi, "editMemory").mockResolvedValue({} as never);
    render(<MemoryList />);
    const row = await screen.findByTestId("memory-c");
    expect(within(row).getByText("memoryPage.sensitive")).toBeInTheDocument();
    fireEvent.click(within(row).getByText("companion.keepInView"));
    await waitFor(() => expect(edit).toHaveBeenCalledTimes(1));
    expect(edit.mock.calls[0][1]).toMatchObject({ sensitivity: "normal", use_policy: "cloud_allowed", core: "about_you" });
  });

  it("I5 round 3: the tags say what the copies have in effect, not the lead's own values", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "d", content: "Answers first", copies: 2,
      core: null, use_policy: "local_only", in_view: "about_you", loosest_use: "cloud_allowed", copies_differ: true,
      in_view_copies: [entry({ id: "d2", version: 4, content: "Answers first", core: "about_you", use_policy: "local_only" })] })]);
    render(<MemoryList />);
    const row = await screen.findByTestId("memory-d");
    expect(within(row).getByText("memoryPage.inViewTag")).toBeInTheDocument();
    expect(within(row).queryByText("memoryPage.localOnly")).toBeNull();
    expect(within(row).getByText("memoryPage.copiesDiffer")).toBeInTheDocument();
    expect(within(row).getByText("companion.takeOutOfView")).toBeInTheDocument();
  });

  it("I5 round 3: Take out of view sends every in-view copy back with its own values", async () => {
    const one = entry({ id: "e1", version: 2, content: "Answers first", core: "about_you", sensitivity: "sensitive", use_policy: "local_only" });
    const two = entry({ id: "e2", version: 5, content: "Answers first", core: "about_you", sensitivity: "normal", use_policy: "cloud_allowed" });
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ ...two, copies: 2, in_view: "about_you",
      loosest_use: "cloud_allowed", in_view_copies: [one, two] })]);
    const edit = vi.spyOn(companionApi, "editMemory").mockResolvedValue({} as never);
    render(<MemoryList />);
    fireEvent.click(within(await screen.findByTestId("memory-e2")).getByText("companion.takeOutOfView"));
    await waitFor(() => expect(edit).toHaveBeenCalledTimes(2));
    expect(edit.mock.calls.map(([copy, write]) => [copy.id, copy.version, write.sensitivity, write.use_policy, write.core]))
      .toEqual([["e1", 2, "sensitive", "local_only", null], ["e2", 5, "normal", "cloud_allowed", null]]);
  });

  it("I5: Pause reaches every active copy; Resume only the row's own", async () => {
    const one = entry({ id: "p1", version: 3, content: "Answers first" });
    const two = entry({ id: "p2", version: 7, content: "Answers first" });
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ ...two, copies: 2, active_copies: [one, two] }),
      entry({ id: "q", content: "Paused one", status: "paused", copies: 2, active_copies: [] })]);
    const status = vi.spyOn(companionApi, "setMemoryStatus").mockResolvedValue({} as never);
    render(<MemoryList />);
    fireEvent.click(within(await screen.findByTestId("memory-p2")).getByText("companion.pause"));
    await waitFor(() => expect(status).toHaveBeenCalledTimes(2));
    expect(status.mock.calls.map(([copy, value]) => [copy.id, copy.version, value])).toEqual([["p1", 3, "paused"], ["p2", 7, "paused"]]);
    status.mockClear();
    fireEvent.click(within(await screen.findByTestId("memory-q")).getByText("companion.resume"));
    await waitFor(() => expect(status).toHaveBeenCalledWith(expect.objectContaining({ id: "q" }), "active"));
    expect(status.mock.calls.map(([copy, value]) => [copy.id, value])).toEqual([["q", "active"]]);
  });

  it("a single entry keeps the plain confirmation and names one copy", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "b", content: "Answers first" })]);
    const fetched = vi.fn(async (_url: string, _init?: RequestInit) => ({ ok: true, status: 200, json: async () => ({}) }));
    vi.stubGlobal("fetch", fetched);
    render(<><MemoryList /><ConfirmHost /></>);
    fireEvent.click(within(await screen.findByTestId("memory-b")).getByText("companion.remove"));
    expect((await screen.findAllByText("memoryPage.deleteBody")).length).toBeGreaterThan(0);
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(fetched.mock.calls.some(([u]) => String(u).includes("expected_copies=1"))).toBe(true));
    vi.unstubAllGlobals();
  });
});

describe("待整理 (to sort): what was not remembered directly (INB2)", () => {
  const proposal = (id: number, reason: string, over: Partial<MemoryEntry> = {}) => ({ id, target_id: `e${id}`,
    target_version: 1, candidate: null, reason, entry: entry({ id: `e${id}`, content: `memory ${id}`, status: "proposed", ...over }) });
  const practice = { id: 5, text: "Rename → use the shell", status: "proposed", source: "detour", situation: "", advice: "",
    polarity: "do", pinned: false, recalled: 0, followed: 0, succeeded: 0, failed: 0, evidence: {}, last_used_at: null,
    created_at: "2026-10-06T00:00:00Z", updated_at: "" } as Lesson;

  it("loads memory entries that wait, with why; practices are not among them", async () => {
    vi.spyOn(companionApi, "proposals").mockResolvedValue([proposal(1, "external_seen", { sensitivity: "sensitive" })] as never);
    vi.spyOn(lessonsApi, "list").mockResolvedValue([practice]);
    const items = await loadPendingMemory();
    expect(items.map((i) => [i.key, i.reason, i.sensitive])).toEqual([["m:1", "external_seen", true]]);
  });

  it("loads every waiting row, page by page, not only the first page (#475 review)", async () => {
    const proposals = vi.spyOn(companionApi, "proposals").mockImplementation(async (offset = 0) =>
      (offset === 0 ? Array.from({ length: 100 }, (_, i) => proposal(i + 1, "external_seen")) : [proposal(501, "sensitive")]) as never);
    const items = await loadPendingMemory();
    expect(items).toHaveLength(101);
    expect(proposals.mock.calls.map((c) => c[0])).toEqual([0, 100]);
  });

  it("is folded, counts every row, and opened lists them by why they wait; nothing is answered on its own", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([
      proposal(1, "external_seen"), proposal(2, "sensitive", { sensitivity: "sensitive" }), proposal(3, "confirmation_required"),
      proposal(4, "not_present"), proposal(6, "external_seen", { sensitivity: "sensitive" }),
    ] as unknown as MemoryProposal[]);
    vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 1 });
    vi.spyOn(lessonsApi, "list").mockResolvedValue([practice]);
    const resolve = vi.spyOn(companionApi, "resolveProposal").mockResolvedValue({} as never);
    const useAll = vi.spyOn(companionApi, "acceptNoticedEarlier").mockResolvedValue({ accepted: 0 });
    render(<MemoryList />);
    const block = await screen.findByTestId("memory-to-sort");
    const toggle = within(block).getByRole("button", { name: /memoryPage\.toSort/ });
    await waitFor(() => expect(within(toggle).getByTestId("to-sort-count")).toHaveTextContent("5"));
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(within(block).queryAllByTestId(/^pending-memory-/)).toHaveLength(0);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const groups = within(block).getAllByTestId(/^to-sort-group-/);
    expect(groups.map((group) => group.dataset.testid)).toEqual(["to-sort-group-sensitive", "to-sort-group-external_seen",
      "to-sort-group-not_present", "to-sort-group-other"]);
    const rows = (group: HTMLElement) => within(group).getAllByTestId(/^pending-memory-/).map((row) => row.dataset.testid);
    expect(groups.map(rows)).toEqual([["pending-memory-m:2"], ["pending-memory-m:1", "pending-memory-m:6"],
      ["pending-memory-m:4"], ["pending-memory-m:3"]]);
    expect(within(groups[1]).getByTestId("pending-memory-m:6")).toHaveTextContent("memoryPage.sensitive");
    expect(within(block).getByText("companion.useAll")).toBeInTheDocument();      // "Use all" for what was noticed earlier stays
    // v0.1.64 (INB1): a practice that is not in effect is listed with its reason, not here.
    expect(within(block).queryByTestId("pending-memory-l:5")).toBeNull();
    expect(within(await screen.findByTestId("practices-not-in-effect")).getByTestId("practice-5")).toBeInTheDocument();
    expect(resolve).not.toHaveBeenCalled();
    expect(useAll).not.toHaveBeenCalled();
  });

  it("each row is answered in place: a sensitive one for this Mac only, any one dropped", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([proposal(2, "sensitive", { sensitivity: "sensitive" }),
      proposal(1, "external_seen")] as unknown as MemoryProposal[]);
    const resolve = vi.spyOn(companionApi, "resolveProposal").mockResolvedValue({} as never);
    render(<MemoryList />);
    const block = await screen.findByTestId("memory-to-sort");
    fireEvent.click(within(block).getByRole("button", { name: /memoryPage\.toSort/ }));
    const press = async (row: string, label: string) => {
      const button = within(await within(block).findByTestId(row)).getByText(label);
      await waitFor(() => expect(button).not.toBeDisabled());
      fireEvent.click(button);
    };
    await press("pending-memory-m:2", "pendingMemory.keepLocal");
    // #475 recheck, G4: each row names the version it showed, as the chat line does.
    await waitFor(() => expect(resolve).toHaveBeenCalledWith(2, true, true, false, 1));
    await press("pending-memory-m:1", "pendingMemory.drop");
    await waitFor(() => expect(resolve).toHaveBeenLastCalledWith(1, false, false, false, 1));
    expect(within(block).getByRole("button", { name: /memoryPage\.toSort/ })).toHaveAttribute("aria-expanded", "true");
  });
});

describe("what is always in view", () => {
  it("shows the server's budgets, and says what did not fit", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry({ id: "a", content: "Short replies", core: "about_you" })]);
    render(<MemoryList />);
    const card = await screen.findByTestId("in-view-about_you");
    await waitFor(() => expect(card).toHaveTextContent("memoryPage.inViewChars:412/1500"));
    expect(card).toHaveTextContent("memoryPage.inViewLeftOut:2");
    expect(screen.getByTestId("in-view-notes")).toHaveTextContent("memoryPage.inViewEmpty");
  });
});

describe("what is always in view, whatever its age", () => {
  // The server's store, newest first: the page loads 100 rows of it at a time, and the card asks for those in view.
  let stored: MemoryEntry[];
  const card = (key: string) => within(screen.getByTestId(`in-view-${key}`));
  const lines = (key: string) => card(key).queryAllByRole("listitem").map(line => line.textContent);
  const idle = () => waitFor(() => expect(screen.getAllByText("companion.edit")[0]).toBeEnabled());
  beforeEach(() => {
    stored = Array.from({ length: 119 }, (_, i) => entry({ id: `n${i}`, content: `Note ${i}` }));
    stored[3] = entry({ id: "new", content: "Short replies", core: "about_you", in_view: "about_you" });
    stored.push(entry({ id: "old", content: "The build machine is upstairs", kind: "experience", core: "notes", in_view: "notes" }));
    vi.spyOn(companionApi, "memories").mockImplementation(async (offset = 0) => stored.slice(offset, offset + 100));
    vi.spyOn(companionApi, "inView").mockImplementation(async () => stored.filter(row => row.in_view && row.status === "active"));
    const put = (id: string, over: Partial<MemoryEntry>) => { stored = stored.map(row => row.id === id ? { ...row, ...over } : row); return {} as never; };
    vi.spyOn(companionApi, "editMemory").mockImplementation(async (row, write) => put(row.id, { core: write.core, in_view: write.core }));
    vi.spyOn(companionApi, "setMemoryStatus").mockImplementation(async (row, status) => put(row.id, { status }));
    vi.spyOn(companionApi, "deleteMemory").mockImplementation(async row => { stored = stored.filter(one => one.id !== row.id); });
  });

  it("lists one older than the loaded rows, and takes it out of view there; the list keeps its own rows", async () => {
    render(<MemoryList />);
    await screen.findByText("The build machine is upstairs");
    expect([lines("about_you"), lines("notes")]).toEqual([["Short replies"], ["The build machine is upstairs"]]);
    expect(screen.queryByTestId("memory-old")).toBeNull();
    expect(screen.getByText(/memoryPage.showAll:100/)).toBeInTheDocument();
    await idle();
    fireEvent.click(card("notes").getByLabelText("companion.takeOutOfView"));
    await waitFor(() => expect(lines("notes")).toEqual([]));
    expect(screen.getByTestId("in-view-notes")).toHaveTextContent("memoryPage.inViewEmpty");
    expect(lines("about_you")).toEqual(["Short replies"]);
  });

  it("lists it once when more of the list is loaded, and no longer once it is paused or deleted", async () => {
    render(<><MemoryList /><ConfirmHost /></>);
    await screen.findByText("The build machine is upstairs");
    await idle();
    fireEvent.click(screen.getByText(/memoryPage.showAll:100/));
    fireEvent.click(screen.getByText("companion.loadMore"));
    await screen.findByTestId("memory-old");                                  // now in both
    expect(lines("notes")).toEqual(["The build machine is upstairs"]);
    await idle();
    fireEvent.click(within(screen.getByTestId("memory-new")).getByText("companion.pause"));
    await waitFor(() => expect(lines("about_you")).toEqual([]));
    expect(lines("notes")).toEqual(["The build machine is upstairs"]);
    await idle();
    fireEvent.click(screen.getByText("companion.loadMore"));
    const old = await screen.findByTestId("memory-old");
    await idle();
    fireEvent.click(within(old).getByText("companion.remove"));
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(lines("notes")).toEqual([]));
  });

  it("takes every copy of a row out of view, as the list does", async () => {
    const copies = [entry({ id: "k1", version: 2, core: "about_you" }), entry({ id: "k2", version: 5, core: "about_you" })];
    stored = [entry({ ...copies[0], copies: 2, in_view: "about_you", in_view_copies: copies })];
    render(<MemoryList />);
    await waitFor(() => expect(lines("about_you")).toHaveLength(1));
    await idle();
    fireEvent.click(card("about_you").getByLabelText("companion.takeOutOfView"));
    await waitFor(() => expect(vi.mocked(companionApi.editMemory).mock.calls.map(([row]) => row.id)).toEqual(["k1", "k2"]));
  });

  it("reads the loaded rows when the server can't say", async () => {
    vi.mocked(companionApi.inView).mockRejectedValue(new Error("offline"));
    render(<MemoryList />);
    await waitFor(() => expect(lines("about_you")).toEqual(["Short replies"]));
  });
});

describe("the rail", () => {
  it("shows this week, and who can use memory follows the remember-me setting", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    vi.spyOn(companionApi, "memoryStats").mockResolvedValue(stats({ remember_in_conversations: false }));
    render(<MemoryList />);
    const week = await screen.findByTestId("memory-week");
    expect(week).toHaveTextContent("memoryPage.weekRecalled:23");
    expect(week).toHaveTextContent("memoryPage.weekConversations:9");
    expect(week).toHaveTextContent("memoryPage.weekEdits:2");
    expect(screen.getByTestId("memory-who")).toHaveTextContent("memoryPage.whoCloudOff");
  });

  it("says whether sensitive entries are used", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    const seen = vi.spyOn(companionApi, "memoryStats").mockResolvedValue(stats({ sensitive_in_conversations: true }));
    const { unmount } = render(<MemoryList />);
    await waitFor(() => expect(screen.getByTestId("memory-who")).toHaveTextContent("memoryPage.whoSensitiveOn"));
    unmount();
    seen.mockResolvedValue(stats({}));
    render(<MemoryList />);
    await screen.findByTestId("memory-week");
    expect(screen.getByTestId("memory-who")).toHaveTextContent("memoryPage.whoSensitiveOff");
  });

  it("opens Settings at Memory & privacy", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    const seen: unknown[] = [];
    const on = (e: Event) => seen.push((e as CustomEvent).detail);
    window.addEventListener(OPEN_SECTION_EVENT, on);
    render(<MemoryList />);
    fireEvent.click(await screen.findByText(/memoryPage\.whoFoot/));
    window.removeEventListener(OPEN_SECTION_EVENT, on);
    expect(seen).toEqual([{ section: "settings", sub: "memory" }]);
  });
});

describe("the page", () => {
  it("v0.1.66: one view, the list, even where an older version stored the graph as the view", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    localStorage.setItem("arslan.memory.view", "graph");
    render(<MemorySection />);
    expect(await screen.findByTestId("memory-rail")).toBeInTheDocument();
    expect(screen.queryByRole("tablist")).toBeNull();
    fireEvent.click(screen.getByTestId("memory-add"));
    fireEvent.click(screen.getByText("memoryPage.addMemory"));
    expect(await screen.findByText("companion.addMemory")).toBeInTheDocument();
    localStorage.clear();
  });

  it("feed and note open the materials sub-page in that mode, with a way back", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    render(<MemorySection />);
    fireEvent.click(await screen.findByText("memoryPage.feed"));
    expect(screen.getByTestId("materials")).toHaveAttribute("data-mode", "feed");
    fireEvent.click(screen.getByTestId("memory-back"));
    fireEvent.click(screen.getByTestId("memory-add"));
    fireEvent.click(screen.getByText("memoryPage.addNote"));
    expect(screen.getByTestId("materials")).toHaveAttribute("data-mode", "note");
  });
});

describe("opening a part of a page", () => {
  it("reads a plain page, a page with a part, and refuses unknown pages", () => {
    expect(readOpenSection("brain")).toEqual({ section: "brain" });
    expect(readOpenSection({ section: "settings", sub: "memory" })).toEqual({ section: "settings", sub: "memory" });
    expect(readOpenSection({ section: "nowhere", sub: "memory" })).toBeNull();
    expect(readOpenSection(42)).toBeNull();
    // App hands the part to Settings through the same resolver as old deep links.
    expect(resolveSection(readOpenSection({ section: "settings", sub: "memory" })!.sub)).toBe("memory");
  });
});

describe("memory page strings", () => {
  it("has the same nonempty keys and placeholders in all six languages", () => {
    const keys = Object.keys(memoryPageMessages.en).sort();
    expect(Object.keys(memoryPageMessages)).toHaveLength(6);
    for (const messages of Object.values(memoryPageMessages)) {
      expect(Object.keys(messages).sort()).toEqual(keys);
      for (const key of keys) {
        const text = messages[key as keyof typeof messages];
        expect(text.trim()).not.toBe("");
        expect((text.match(/\{\{[^}]+\}\}/g) ?? []).sort())
          .toEqual((memoryPageMessages.en[key as keyof typeof messages].match(/\{\{[^}]+\}\}/g) ?? []).sort());
      }
    }
  });
});
