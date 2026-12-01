import { fireEvent, render, screen, waitFor, cleanup, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { companionMessages } from "../../locales/companion";
import { companionApi, type ConversationContext, type MemoryEntry, type MemoryProposal, type Project } from "../../api/companion";
import { api } from "../../api/client";
import { persistThreads, ACTIVE_THREAD_KEY, THREADS_KEY, restoreThreads } from "../../lib/sessionPersistence";
import { useArslanStore, initialArslanState } from "../../stores/arslanStore";
import MemoryEditor from "./MemoryEditor";
import MemoryList from "./MemoryList";
import { ProjectEditor } from "./ProjectsSection";
import ConversationControls from "./ConversationControls";

vi.mock("./Materials", () => ({ default: () => <div>materials</div> }));

const project: Project = { id: "p-1", name: "Local project", kind: "software", summary: "Build a local tool", workspace_ref: null,
  app_binding: null, collection_ids: [], status: "active", version: 2, updated_at: "2026-09-14T00:00:00Z" };
const context: ConversationContext = { conversation_id: "new", version: 0, project_id: null, no_memory: false,
  no_learning: false, temporary: false, cloud_memory_allowed: false, allow_sensitive: false };

beforeEach(() => { localStorage.clear(); vi.spyOn(companionApi, "projects").mockResolvedValue([project]); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("companion messages", () => {
  it("has nonempty matching keys and interpolation across all six languages", () => {
    const keys = Object.keys(companionMessages.en).sort();
    expect(Object.keys(companionMessages)).toHaveLength(6);
    for (const messages of Object.values(companionMessages)) {
      expect(Object.keys(messages).sort()).toEqual(keys);
      for (const key of keys) {
        const text = messages[key as keyof typeof messages];
        expect(text.trim()).not.toBe("");
        expect(text.match(/\{\{[^}]+\}\}/g) ?? []).toEqual(companionMessages.en[key as keyof typeof messages].match(/\{\{[^}]+\}\}/g) ?? []);
      }
    }
  });
});

describe("memory controls", () => {
  it("loads older memories and preserves the loaded page when the request fails", async () => {
    const entry = { content: "First page", kind: "preference", status: "active", scope: { kind: "global", id: null },
      sensitivity: "normal", use_policy: "local_only", sources: [], updated_at: "2026-09-14T00:00:00Z" };
    const memories = vi.spyOn(companionApi, "memories")
      .mockResolvedValueOnce(Array.from({ length: 100 }, (_, i) => ({ ...entry, id: String(i) }) as MemoryEntry))
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce([{ ...entry, id: "older", content: "Older memory" } as MemoryEntry]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
    render(<MemoryList />);
    // 0.1.55 §13: the list opens with the most recently used few; "All N" shows the rest.
    expect(await screen.findAllByText("First page")).toHaveLength(12);
    fireEvent.click(screen.getByText(/memoryPage\.showAll/));
    fireEvent.click(await screen.findByText("companion.loadMore"));
    expect(await screen.findByRole("alert")).toHaveTextContent("brain.read_failed");
    expect(screen.getAllByText("First page")).toHaveLength(100);
    fireEvent.click(screen.getByText("companion.loadMore"));
    expect(await screen.findByText("Older memory")).toBeVisible();
    expect(memories.mock.calls).toEqual([[], [100], [100]]);
    expect(screen.queryByText("companion.loadMore")).not.toBeInTheDocument();
  });
  it("lists facts noticed earlier once; nothing changes until Use all (0.1.52)", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
    vi.spyOn(companionApi, "noticedEarlier").mockResolvedValueOnce({ count: 2 }).mockResolvedValue({ count: 0 });
    const accept = vi.spyOn(companionApi, "acceptNoticedEarlier").mockResolvedValue({ accepted: 2 });
    render(<MemoryList />);
    fireEvent.click(await screen.findByRole("button", { name: /memoryPage\.toSort/ }));   // INB2: "To sort" is folded
    expect(await screen.findByTestId("noticed-earlier")).toHaveTextContent("companion.noticedEarlier");
    expect(accept).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("companion.useAll"));
    await waitFor(() => expect(accept).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByTestId("noticed-earlier")).toBeNull());
  });
  it("shows the always-in-view sets and pins or unpins by changing only the mark (0.1.52 S4)", async () => {
    const base = { kind: "preference", status: "active", version: 3, scope: { kind: "global", id: null }, topic: null,
      sensitivity: "normal", use_policy: "cloud_allowed", sources: [], updated_at: "2026-10-03T00:00:00Z",
      valid_from: null, review_at: null, expires_at: null };
    vi.spyOn(companionApi, "memories").mockResolvedValue([
      { ...base, id: "a", content: "Answers in Chinese", core: "about_you" },
      { ...base, id: "n", content: "Homebrew at /opt/homebrew", kind: "experience", core: "notes" },
      { ...base, id: "p", content: "Likes orange layouts", core: null },
      { ...base, id: "proj", content: "Tabs in this repo", scope: { kind: "project", id: "x" } },
      { ...base, id: "old", content: "Paused note", kind: "experience", status: "paused", core: "notes" },
    ] as unknown as MemoryEntry[]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
    vi.spyOn(companionApi, "projects").mockResolvedValue([]);
    vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
    const edit = vi.spyOn(companionApi, "editMemory").mockResolvedValue({} as MemoryEntry);
    render(<MemoryList />);
    expect(await screen.findByTestId("in-view-about_you")).toHaveTextContent("Answers in Chinese");
    expect(screen.getByTestId("in-view-notes")).toHaveTextContent("/opt/homebrew");
    expect(screen.getByTestId("in-view")).not.toHaveTextContent("orange");
    expect(screen.getByTestId("in-view")).not.toHaveTextContent("Paused note");
    // a project-scoped preference can never join a set; the unpinned global one can
    expect(screen.getAllByText("companion.keepInView")).toHaveLength(1);
    fireEvent.click(screen.getByText("companion.keepInView"));
    await waitFor(() => expect(edit).toHaveBeenCalledTimes(1));
    const [entry, body, scope] = edit.mock.calls[0];
    expect(entry.id).toBe("p");
    expect(body).toEqual({ content: "Likes orange layouts", kind: "preference", scope: { kind: "global", id: null },
      sensitivity: "normal", use_policy: "cloud_allowed", topic: null, valid_from: null, review_at: null,
      expires_at: null, core: "about_you" });
    expect(scope).toBe(false);
    // Buttons are disabled while the page reloads after a change; wait like a person would.
    await waitFor(() => expect(screen.getAllByLabelText("companion.takeOutOfView")[0]).toBeEnabled());
    fireEvent.click(screen.getAllByLabelText("companion.takeOutOfView")[0]);
    await waitFor(() => expect(edit).toHaveBeenCalledTimes(2));
    expect(edit.mock.calls[1][0].id).toBe("a");
    expect(edit.mock.calls[1][1].core).toBeNull();
    // the same choice from the entry itself in the list
    await waitFor(() => expect(screen.getAllByText("companion.takeOutOfView")[1]).toBeEnabled());
    fireEvent.click(screen.getAllByText("companion.takeOutOfView")[1]);
    await waitFor(() => expect(edit).toHaveBeenCalledTimes(3));
    expect(edit.mock.calls[2][0].id).toBe("n");
    expect(edit.mock.calls[2][1].core).toBeNull();
  });
  it("a normal proposal defaults to usable with your model; a sensitive one does not (0.1.52)", async () => {
    const entry = { id: "e1", content: "Prefers tables", kind: "preference", status: "proposed", version: 1,
      scope: { kind: "global", id: null }, sensitivity: "normal", use_policy: "local_only", sources: [], updated_at: "2026-09-14T00:00:00Z" };
    vi.spyOn(companionApi, "memories").mockResolvedValue([]);
    vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
    vi.spyOn(companionApi, "proposals").mockResolvedValue([
      { id: 1, target_id: "e1", target_version: 1, candidate: null, entry, reason: "" },
      { id: 2, target_id: "e2", target_version: 1, candidate: null, entry: { ...entry, id: "e2", content: "Salary detail", sensitivity: "sensitive" }, reason: "" },
    ] as unknown as MemoryProposal[]);
    render(<MemoryList />);
    const review = async (key: string) => {
      fireEvent.click(await screen.findByRole("button", { name: /memoryPage\.toSort/ }));   // INB2: "To sort" is folded
      const row = await screen.findByTestId(`pending-memory-${key}`);
      fireEvent.click(within(row).getByText(/memoryPage\.review/));
    };
    await review("m:1");
    expect((screen.getByLabelText("companion.cloud") as HTMLInputElement).checked).toBe(true);
    cleanup();
    render(<MemoryList />);
    await review("m:2");
    expect((screen.getByLabelText("companion.cloud") as HTMLInputElement).checked).toBe(false);
  });
  it("renders withheld legacy credential content without crashing or offering edit", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([{ id: "restricted", content: null, kind: "preference", status: "quarantined",
      scope: { kind: "global", id: null }, sensitivity: "secret", use_policy: "never", sources: [], updated_at: "2026-09-14T00:00:00Z" } as unknown as MemoryEntry]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
    render(<MemoryList />);
    // Not active, not paused: folded under "not in use".
    fireEvent.click(await screen.findByText("memoryPage.notInUse"));
    expect(await screen.findByText("companion.credentialError")).toBeVisible();
    expect(screen.getByText("companion.edit")).toBeDisabled();
  });
  it("requires a separate acknowledgement for sensitive memory and defaults to local only", async () => {
    const create = vi.spyOn(companionApi, "createMemory").mockResolvedValue({} as MemoryEntry);
    const saved = vi.fn();
    render(<MemoryEditor projects={[]} onClose={() => {}} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText("companion.content"), { target: { value: "Private preference" } });
    fireEvent.click(screen.getByLabelText("companion.sensitive"));
    expect(screen.getByText("companion.save")).toBeDisabled();
    fireEvent.click(screen.getByLabelText("companion.sensitiveAck"));
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(saved).toHaveBeenCalledOnce());
    expect(create.mock.calls[0][0]).toMatchObject({ content: "Private preference", sensitivity: "sensitive", sensitive_acknowledged: true, use_policy: "local_only" });
  });
  it("v0.1.66: a new memory that repeats or contradicts one you have says it waits in To sort, then closes", async () => {
    vi.spyOn(companionApi, "createMemory").mockResolvedValue(
      { id: "old", status: "proposed", reason: "contradicts", proposal_id: 7 } as unknown as MemoryEntry);
    const saved = vi.fn();
    render(<MemoryEditor projects={[]} onClose={() => {}} onSaved={saved} />);
    fireEvent.change(screen.getByLabelText("companion.content"), { target: { value: "Long answers" } });
    fireEvent.click(screen.getByText("companion.save"));
    expect(await screen.findByTestId("memory-waits")).toHaveTextContent("memoryPage.savedWaits_contradicts");
    expect(saved).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("companion.close"));
    expect(saved).toHaveBeenCalledOnce();
  });
  it("retains typed memory content after a failed save", async () => {
    vi.spyOn(companionApi, "createMemory").mockRejectedValue(new Error("offline"));
    render(<MemoryEditor projects={[]} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.change(screen.getByLabelText("companion.content"), { target: { value: "Keep this draft" } });
    fireEvent.click(screen.getByText("companion.save"));
    expect(await screen.findByRole("alert")).toHaveTextContent("companion.failure");
    expect(screen.getByLabelText("companion.content")).toHaveValue("Keep this draft");
  });
});

describe("project controls", () => {
  it("stores an explicit App version and shows the account-access gate", async () => {
    vi.spyOn(api, "listCollections").mockResolvedValue([]);
    const save = vi.spyOn(companionApi, "editProject").mockResolvedValue(project);
    // 0.1.56: the editor opens from a project's Settings tab; it is the same component.
    render(<ProjectEditor project={{ ...project, template: "game", finish_line: "Shipped" }} onClose={() => {}} onSaved={() => {}} />);
    fireEvent.change(screen.getByLabelText("companion.appId"), { target: { value: "123" } });
    fireEvent.change(screen.getByLabelText("companion.bundleId"), { target: { value: "com.example.app" } });
    fireEvent.change(screen.getByLabelText("companion.appVersionId"), { target: { value: "version-1" } });
    fireEvent.change(screen.getByLabelText("companion.appPlatform"), { target: { value: "IOS" } });
    expect(screen.getByText("companion.ascDisabled")).toBeVisible();
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][1].app_binding).toMatchObject({ app_id: "123", bundle_id: "com.example.app", version_id: "version-1", platform: "IOS" });
    // An edit keeps the project's type and finish line (the API stores what it is sent).
    expect(save.mock.calls[0][1]).toMatchObject({ template: "game", finish_line: "Shipped" });
  });
  it("creates a project with user-chosen collection identifiers", async () => {
    vi.spyOn(api, "listCollections").mockResolvedValue([{ id: 7, name: "Documents", chunks: 1, sources: 1, spawn_ids: [] }]);
    const create = vi.spyOn(companionApi, "createProject").mockResolvedValue(project);
    render(<ProjectEditor onClose={() => {}} onSaved={() => {}} />);
    fireEvent.change(screen.getByLabelText("companion.name"), { target: { value: "New project" } });
    fireEvent.click(await screen.findByLabelText("Documents"));
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(create).toHaveBeenCalled());
    expect(create.mock.calls[0][0]).toMatchObject({ name: "New project", collection_ids: [7], app_binding: null });
  });
});

describe("temporary conversation", () => {
  it("never persists temporary title, history, id or active selection", () => {
    persistThreads([{ id: "regular", title: "Regular" }, { id: "private-id", title: "private title", temporary: true, history: ["private body"] }], "private-id");
    expect(localStorage.getItem(THREADS_KEY)).not.toContain("private");
    expect(localStorage.getItem(ACTIVE_THREAD_KEY)).toBe("regular");
    expect(restoreThreads().threads).toHaveLength(1);
  });
  it("keeps its cancellation id while live but never shows a replay link afterwards", () => {
    useArslanStore.setState(initialArslanState(), true);
    useArslanStore.getState().handleFrame({ type: "stream_start", source: "arslan", run_id: -1 });
    expect(useArslanStore.getState().activeRunId).toBe(-1);
    useArslanStore.getState().handleFrame({ type: "stream_chunk", content: "Ephemeral answer" });
    useArslanStore.getState().handleFrame({ type: "stream_end", message_id: null, run_id: -1, temporary: true });
    expect(useArslanStore.getState().items.at(-1)?.runId).toBeNull();
    expect(useArslanStore.getState().activeRunId).toBeNull();
  });
  it("saves all temporary privacy flags together and reports confirmed state only", async () => {
    vi.spyOn(companionApi, "context").mockResolvedValue(context);
    const next = { ...context, temporary: true, no_memory: true, no_learning: true, version: 1 };
    const save = vi.spyOn(companionApi, "saveContext").mockResolvedValue(next);
    const changed = vi.fn();
    render(<ConversationControls conversationId="new" empty running={false} onChanged={changed} />);
    await waitFor(() => expect(screen.getByText("companion.conversationSettings")).not.toBeDisabled());
    fireEvent.click(screen.getByText("companion.conversationSettings"));
    fireEvent.click(screen.getByLabelText("companion.temporary"));
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(changed).toHaveBeenLastCalledWith(next));
    expect(save.mock.calls[0][1]).toMatchObject({ temporary: true, no_memory: true, no_learning: true, cloud_memory_allowed: false, allow_sensitive: false });
  });
  it("with memory on by default, hides the cloud switch and one tick allows sensitive memory (0.1.52)", async () => {
    const onByDefault = { ...context, memory_by_default: true };
    vi.spyOn(companionApi, "context").mockResolvedValue(onByDefault);
    const save = vi.spyOn(companionApi, "saveContext").mockImplementation(async (_c, changes) => ({ ...onByDefault, ...changes, version: 1 }));
    render(<ConversationControls conversationId="new" empty running={false} onChanged={() => {}} />);
    await waitFor(() => expect(screen.getByText("companion.conversationSettings")).not.toBeDisabled());
    fireEvent.click(screen.getByText("companion.conversationSettings"));
    expect(screen.queryByLabelText("companion.conversationCloud")).toBeNull();
    expect(screen.queryByLabelText("companion.allowSensitive")).toBeNull();
    expect(screen.getByTestId("memory-by-default-note")).toHaveTextContent("companion.memoryByDefaultNote");
    fireEvent.click(screen.getByTestId("allow-sensitive-cloud"));
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][1]).toMatchObject({ allow_sensitive: true, cloud_memory_allowed: true });
  });
  it("never sends the read-only default back to the server", async () => {
    const put = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ ...context, version: 1 }), { status: 200 }));
    await companionApi.saveContext({ ...context, memory_by_default: true }, { no_learning: true });
    const body = JSON.parse(String((put.mock.calls[0][1] as RequestInit).body));
    expect(body).not.toHaveProperty("memory_by_default");
    expect(body).toMatchObject({ no_learning: true, expected_version: 0 });
  });
  it("does not offer temporary mode for an existing transcript", async () => {
    vi.spyOn(companionApi, "context").mockResolvedValue(context);
    render(<ConversationControls conversationId="new" empty={false} running={false} onChanged={() => {}} />);
    await waitFor(() => expect(screen.getByText("companion.conversationSettings")).not.toBeDisabled());
    fireEvent.click(screen.getByText("companion.conversationSettings"));
    expect(screen.getByLabelText("companion.temporary")).toBeDisabled();
  });
});

// SIDE-1 review 4: opening a side chat or a sub-session gives the parent its first settings row, so the version the
// dialog read is no longer current. The fake server below holds one row and refuses a PUT whose expected_version
// is not its current one, as server/api/companion.py does.
describe("conversation settings that meet a newer version", () => {
  const other: Project = { ...project, id: "p-2", name: "Other project" };
  function fakeServer(firstPut?: Response) {
    let row: ConversationContext = { ...context };
    const puts: Record<string, unknown>[] = [];
    let gets = 0;
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
      if ((init?.method ?? "GET") === "GET") { gets++; return new Response(JSON.stringify(row), { status: 200 }); }
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      puts.push(body);
      if (firstPut && puts.length === 1) return firstPut;
      if (body.expected_version !== row.version)
        return new Response(JSON.stringify({ detail: { code: "conversation_version_conflict" } }), { status: 409 });
      const { expected_version: _expected, ...settings } = body;
      void _expected;
      row = { ...row, ...settings, version: row.version + 1 } as ConversationContext;
      return new Response(JSON.stringify(row), { status: 200 });
    });
    return { fetch, puts, gets: () => gets, row: () => row, moveOn: (changes: Partial<ConversationContext>) => {
      row = { ...row, ...changes, version: row.version + 1 };
    } };
  }
  async function openSettings(changed = vi.fn()) {
    render(<ConversationControls conversationId="new" empty running={false} onChanged={changed} />);
    await waitFor(() => expect(screen.getByText("companion.conversationSettings")).not.toBeDisabled());
    fireEvent.click(screen.getByText("companion.conversationSettings"));
    return changed;
  }

  it("reads the current version on a 409, keeps the draft, and the next save goes through", async () => {
    const server = fakeServer();
    const changed = await openSettings();
    server.moveOn({});                                            // side_chats.create: the default row, version 1
    fireEvent.click(screen.getByLabelText("companion.noLearning"));
    fireEvent.click(screen.getByText("companion.save"));
    expect(await within(screen.getByTestId("companion-dialog")).findByRole("alert")).toHaveTextContent("companion.conflict");
    expect(server.gets()).toBe(2);
    expect(screen.getByLabelText("companion.noLearning")).toBeChecked();
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(screen.queryByTestId("companion-dialog")).toBeNull());
    expect(server.puts.map(body => body.expected_version)).toEqual([0, 1]);
    expect(server.puts[1]).toMatchObject({ no_learning: true });
    expect(changed).toHaveBeenLastCalledWith({ ...context, no_learning: true, version: 2 });
    expect(screen.getByText("companion.noLearning")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps what the user changed and takes what changed elsewhere for the rest", async () => {
    vi.spyOn(companionApi, "projects").mockResolvedValue([project, other]);
    const server = fakeServer();
    await openSettings();
    server.moveOn({ project_id: "p-2", no_learning: true });     // set from another window meanwhile
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "p-1" } });
    fireEvent.click(screen.getByText("companion.save"));
    expect(await within(screen.getByTestId("companion-dialog")).findByRole("alert")).toHaveTextContent("companion.conflict");
    expect(screen.getByRole("combobox")).toHaveValue("p-1");
    expect(screen.getByLabelText("companion.noLearning")).toBeChecked();
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(screen.queryByTestId("companion-dialog")).toBeNull());
    expect(server.puts[1]).toMatchObject({ expected_version: 1, project_id: "p-1", no_learning: true, no_memory: false });
  });

  it("on any other failure shows it and reads nothing again, as before", async () => {
    const server = fakeServer(new Response(JSON.stringify({ detail: "boom" }), { status: 500 }));
    await openSettings();
    fireEvent.click(screen.getByLabelText("companion.noMemory"));
    fireEvent.click(screen.getByText("companion.save"));
    expect(await within(screen.getByTestId("companion-dialog")).findByRole("alert")).toHaveTextContent("companion.failure");
    expect(server.gets()).toBe(1);
    expect(screen.getByLabelText("companion.noMemory")).toBeChecked();
    fireEvent.click(screen.getByText("companion.save"));
    await waitFor(() => expect(screen.queryByTestId("companion-dialog")).toBeNull());
    expect(server.puts.map(body => body.expected_version)).toEqual([0, 0]);
  });
});
