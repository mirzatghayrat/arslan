/**
 * The side panel's page for the conversation beside it (v0.1.69, the owner's mock of 2026-12-24; Overview until then):
 * what it made, what it changed turn by turn, and at the foot the folders' rules and the room it takes. The two "All"
 * lists open from it. The branch of a code folder is diff2-repo.test.tsx's.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { files, jobsApi, client, conv } = vi.hoisted(() => ({
  files: { list: vi.fn(), read: vi.fn(), stat: vi.fn(), open: vi.fn(), reveal: vi.fn(), home: vi.fn(), conversationFiles: vi.fn(), changes: vi.fn() },
  jobsApi: { list: vi.fn(), stop: vi.fn() },
  client: { fetchProviderModels: vi.fn(), updateProviderConfig: vi.fn(), api: { runCheckpoint: vi.fn(), undoTurn: vi.fn() } },
  conv: { get: vi.fn(), set: vi.fn(), clear: vi.fn() },
}));
vi.mock("../api/files", () => ({ filesApi: files }));
vi.mock("../api/tasks", () => ({ backgroundJobsApi: jobsApi }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), ...client }));
vi.mock("../api/conversationModel", () => ({ conversationModelApi: conv }));
vi.mock("../components/BrowserReader", () => ({ default: () => <div data-testid="browser-reader" /> }));

import type { ProviderConfig, StoredArtifact } from "../api/client.types";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useSettingsStore } from "../stores/settingsStore";
import { useWorkbench } from "../stores/workbenchStore";
import { _resetChipCatalogs, ringRows } from "../components/models/ConversationModelChip";
import Workbench from "../components/workbench/Workbench";
import { UndoResultHost } from "../components/reply/UndoResult";
import { CHANGES_MS } from "../components/workbench/useChanges";
import { FILES_SHOWN, PATHS_AT_HOME, TURNS_SHOWN } from "../components/workbench/HomePage";
import { PATHS_SHOWN } from "../components/workbench/ChangesPage";
import { newestFirst } from "../components/workbench/MadeFiles";
import { byDay, dayLabel, shortWhen } from "../components/workbench/when";
import { ApiError } from "../api/client";

const cfg = { id: 1, provider: "deepseek", model: "deepseek-chat", is_primary: true, label: "DeepSeek" } as ProviderConfig;
const PARTS = { system: 1000, tools: 3000, context: 500, history: 4000, turn: 1500 };
const art = (title: string, created_at: string | undefined, i: number) => ({ kind: "file", run_id: 9, filename: `run_9_${i}_${title}`,
  title, bytes: 2048, sha256: "b".repeat(64), media_type: "text/plain", url: "", created_at }) as StoredArtifact & { created_at?: string };
const mount = () => render(<Workbench conversationId="c1" taskId={null} temporary={false}
  configs={[cfg]} />);

beforeEach(() => {
  _resetChipCatalogs();
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: false, tab: "overview", extras: [], files: [], reader: null, folder: null, at: null, rows: {} });
  useSettingsStore.setState({ settings: { phone_bridge_enabled: true } } as never);
  files.home.mockResolvedValue({ path: "~/Arslan", project: null });
  files.conversationFiles.mockResolvedValue({ files: [] });
  files.list.mockResolvedValue({ path: "~/Arslan", root: "~/Arslan", crumbs: [], total: 0, more: false, entries: [] });
  jobsApi.list.mockResolvedValue({ jobs: [] });
  client.fetchProviderModels.mockResolvedValue({ models: [{ id: "deepseek-chat", context_window: 64000, capabilities: ["tools"] }] });
  conv.get.mockResolvedValue({ choice: null });
  files.changes.mockResolvedValue({ turns: [] });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const turn = (run_id: number, paths: string[], undone = false, at = "2026-10-30T09:31:00Z") => ({ run_id, at, undone,
  paths: paths.map((path) => ({ folder: "~/Arslan", path, kind: "edited" as const })) });

describe("the working folder's name", () => {
  const PROJECT = { id: "p1", name: "Garden" };
  const offered = async () => {
    fireEvent.click(screen.getByTestId("workbench-add"));
    const name = screen.getByTestId("workbench-add-files").textContent;
    fireEvent.click(screen.getByTestId("workbench-add"));
    return name;
  };
  const inPanel = (conversationId: string) => <Workbench conversationId={conversationId} taskId={null} temporary={false} configs={[cfg]} />;

  it("is the project's when the folder is the project's own, in the menu and on its tab", async () => {
    files.home.mockResolvedValue({ path: "~/Garden", project: PROJECT, own: true });
    useWorkbench.getState().show();
    mount();
    await waitFor(async () => expect(await offered()).toBe("\u2068Garden\u2069"));
    act(() => { useWorkbench.getState().show("files"); });
    expect(screen.getByTestId("workbench-tab-files")).toHaveAccessibleName("\u2068Garden\u2069");
  });

  it.each([["shared", { own: false }], ["not said, by an older server", {}]])("is just the folder when whose it is is %s", async (_n, extra) => {
    files.home.mockResolvedValue({ path: "~/Arslan", project: PROJECT, ...extra });
    useWorkbench.getState().show();
    mount();
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(await offered()).toBe("workbench.folder");
  });

  it("is never another conversation's, not even while its own is on the way", async () => {
    files.home.mockImplementation((id: string) => (id === "c1" ? Promise.resolve({ path: "~/Garden", project: PROJECT, own: true }) : new Promise(() => {})));
    useWorkbench.getState().show();
    const { rerender } = render(inPanel("c1"));
    await waitFor(async () => expect(await offered()).toBe("\u2068Garden\u2069"));
    rerender(inPanel("c2"));
    expect(await offered()).toBe("workbench.folder");
  });
});

describe("the page", () => {
  it("is the first tab and the one shown when the panel opens", async () => {
    useWorkbench.getState().show();
    mount();
    expect(within(screen.getByRole("tablist")).getAllByRole("tab")[0]).toHaveAttribute("data-testid", "workbench-tab-overview");
    expect(await screen.findByTestId("overview-tab")).toBeInTheDocument();
  });

  it("a new conversation says where things will be, only once the answers are in, and has no foot", async () => {
    let land!: (v: unknown) => void;
    files.changes.mockReturnValue(new Promise((r) => { land = r; }));
    useWorkbench.getState().show();
    mount();
    await waitFor(() => expect(files.conversationFiles).toHaveBeenCalled());
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.queryByTestId("home-empty")).toBeNull();
    await act(async () => { land({ turns: [] }); });
    expect(await screen.findByTestId("home-empty")).toHaveTextContent("panelHome.empty");
    expect(screen.queryByTestId("home-foot")).toBeNull();
    expect(screen.queryByTestId("overview-deliverables")).toBeNull();
    expect(screen.queryByTestId("overview-changes")).toBeNull();
  });

  it("what it made: newest first, a press opens the file in a tab of its own", async () => {
    files.conversationFiles.mockResolvedValue({ files: [art("old.md", "2026-10-29T08:00:00", 1), art("new.md", "2026-10-30T09:00:00", 2),
      art("mid.md", "2026-10-30T08:00:00", 3)] });
    useWorkbench.getState().show();
    mount();
    const list = await screen.findByTestId("conv-files");
    expect(within(list).getAllByTestId("made-name").map((n) => n.textContent)).toEqual(["\u2068new.md\u2069", "\u2068mid.md\u2069", "\u2068old.md\u2069"]);
    expect(screen.queryByTestId("home-all-files")).toBeNull();                       // all of it is already here
    fireEvent.click(within(list).getAllByRole("button")[0]);
    expect(useWorkbench.getState().reader).toMatchObject({ kind: "artifact", file: { title: "new.md" } });
  });

  it("many files: the newest few here, all of them under All, by name and by kind", async () => {
    const names = ["a.md", "b.xlsx", "c.png", "d.html", "deck.pptx", "e.csv", "f.pdf", "g.txt", "h.docx", "report-a.md"];
    files.conversationFiles.mockResolvedValue({ files: names.map((n, i) => art(n, `2026-10-30T09:${10 + i}:00`, i)) });
    useWorkbench.getState().show();
    mount();
    expect(within(await screen.findByTestId("conv-files")).getAllByRole("button")).toHaveLength(FILES_SHOWN);
    fireEvent.click(screen.getByTestId("home-all-files"));
    expect(screen.getByTestId("workbench-tab-made")).toHaveAttribute("aria-selected", "true");
    const page = screen.getByTestId("all-files");
    const shown = () => within(page).queryAllByTestId("made-name").map((n) => n.textContent!.slice(1, -1));
    expect(shown()).toEqual([...names].reverse());
    fireEvent.click(screen.getByTestId("pick-table"));
    expect(shown()).toEqual(["e.csv", "b.xlsx"]);
    fireEvent.click(screen.getByTestId("pick-doc"));
    expect(shown()).toEqual(["report-a.md", "h.docx", "g.txt", "f.pdf", "deck.pptx", "a.md"]);
    fireEvent.change(screen.getByTestId("panel-find"), { target: { value: "REPORT" } });
    expect(shown()).toEqual(["report-a.md"]);
    fireEvent.change(screen.getByTestId("panel-find"), { target: { value: "zzz" } });
    expect(page).toHaveTextContent("panelHome.none");
  });

  it("never draws another conversation's files, not even before the new one's answer", async () => {
    files.conversationFiles.mockResolvedValueOnce({ files: [art("one.md", "2026-10-30T09:00:00", 1)] });
    useWorkbench.getState().show();
    const view = mount();
    expect(await screen.findByTestId("conv-files")).toHaveTextContent("one.md");
    files.conversationFiles.mockReturnValue(new Promise(() => {}));
    view.rerender(<Workbench conversationId="c2" taskId={null} temporary={false} configs={[cfg]} />);
    expect(screen.queryByTestId("conv-files")).toBeNull();
  });
});

describe("the foot", () => {
  it("how full the model's room is, and its parts, against the model's window", async () => {
    useArslanStore.setState({ items: [{ kind: "message", id: "a", role: "arslan", text: "hi", usage: { last_input: 48000, context_parts: PARTS } }] } as never);
    useWorkbench.getState().show();
    mount();
    const ring = await screen.findByTestId("foot-usage");
    expect(ring).toHaveTextContent("75%");
    expect(screen.queryByTestId("overview-context")).toBeNull();
    fireEvent.click(ring);
    const sheet = screen.getByTestId("overview-context");
    expect(sheet).toHaveTextContent("48,000 / 64,000");
    for (const row of ringRows(PARTS, 48000)) {
      const li = within(sheet).getByTestId(`overview-part-${row.key}`);
      expect(li).toHaveTextContent(`models.about:{"value":"${row.tokens.toLocaleString("en")}"}`);
      expect(li).toHaveTextContent(`${row.pct}%`);
    }
    expect(sheet).toHaveTextContent("models.contextEstimated");
    fireEvent.click(ring);
    expect(screen.queryByTestId("overview-context")).toBeNull();
  });
});

describe("what it changed", () => {
  const turns = [
    { run_id: 12, at: "2026-10-30T09:31:00", undone: false, paths: [
      { folder: "~/Arslan", path: "tm-exclusions.txt", kind: "edited", by: "wrote", group: "certain" },
      { folder: "~/Arslan", path: "drive-check.png", kind: "made", by: "named", group: "certain" }] },
    { run_id: 11, at: "2026-10-30T09:12:00", undone: true, paths: [{ folder: "~/Arslan", path: "old.md", kind: "deleted" }] },
  ];

  it("a line for each turn, the newest open with its files and Undo; one stands open at a time", async () => {
    files.changes.mockResolvedValue({ turns });
    useWorkbench.getState().show();
    mount();
    const t12 = await screen.findByTestId("overview-turn-12"), t11 = screen.getByTestId("overview-turn-11");
    expect(files.changes).toHaveBeenCalledWith("c1");
    expect(screen.getByTestId("overview-changes")).toHaveTextContent('panelHome.turns:{"count":2}');
    expect(t12).toHaveTextContent("workbench.edited");
    expect(t12).toHaveTextContent("tm-exclusions.txt");
    expect(t12).toHaveTextContent("workbench.made");
    expect(within(t12).getByTestId("overview-undo-12")).toHaveTextContent("process.undoTurn");
    expect(within(t12).queryByTestId("changes-group-certain")).toBeNull();          // the only group needs no heading
    expect(t11).not.toHaveTextContent("old.md");
    fireEvent.click(screen.getByTestId("turn-line-11"));
    expect(t11).toHaveTextContent("workbench.deleted");
    expect(t11).toHaveTextContent("workbench.legacyNote");                         // recorded before v0.1.66
    expect(within(t11).queryByTestId("overview-undo-11")).toBeNull();              // already undone
    expect(screen.queryByTestId("overview-undo-12")).toBeNull();
    fireEvent.click(screen.getByTestId("turn-line-11"));
    expect(t11).not.toHaveTextContent("old.md");
  });

  it("what only changed while a turn ran stands under its own heading, and each file says how it is known", async () => {
    files.changes.mockResolvedValue({ turns: [{ ...turns[0], paths: [turns[0].paths[0],
      { folder: "~/Arslan", path: "sync.log", kind: "edited", by: "changed", group: "changed" }] }] });
    useWorkbench.getState().show();
    mount();
    const t12 = await screen.findByTestId("overview-turn-12");
    expect(within(t12).getByTestId("changes-group-certain")).toBeInTheDocument();
    // Its heading says what the group is; what that means for an undo is one press away.
    const note = within(t12).getByText("workbench.changedNote");
    expect(within(t12).getByText("workbench.changedH")).toBeVisible();
    expect(note).not.toBeVisible();
    const about = within(t12).getByTestId("changes-about-changed");
    expect(about).toHaveAttribute("aria-controls", note.id);
    fireEvent.click(about);
    expect(about).toHaveAttribute("aria-expanded", "true");
    expect(note).toBeVisible();
    expect(within(t12).getByTitle(/sync\.log/).title).toContain("workbench.by_changed");
  });

  it("a file already put back by a part of an undo is struck out", async () => {
    files.changes.mockResolvedValue({ turns: [{ ...turns[0], paths: [{ ...turns[0].paths[0], undone: true }] }] });
    useWorkbench.getState().show();
    mount();
    expect((await screen.findByTestId("overview-change-open")).className).toContain("line-through");
  });

  it("opens today's undo sheet for that turn", async () => {
    files.changes.mockResolvedValue({ turns });
    client.api.runCheckpoint.mockResolvedValue({ exists: true, changed: 1, created: 1, skipped: [], excluded: [], overlap: [],
      later: [], running: false, restored_at: null, expires_at: "2026-11-06T00:00:00", conversation: false });
    useWorkbench.getState().show();
    mount();
    fireEvent.click(await screen.findByTestId("overview-undo-12"));
    await waitFor(() => expect(client.api.runCheckpoint).toHaveBeenCalledWith(12));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("marks a CI file, and only that one (HR-2b)", async () => {
    files.changes.mockResolvedValue({ turns: [{ run_id: 13, at: "2026-10-30T09:40:00", undone: false, paths: [
      { folder: "~/w", path: ".github/workflows/zz.yml", kind: "made", ci: true }, { folder: "~/w", path: "zz.txt", kind: "made" }] }] });
    useWorkbench.getState().show();
    mount();
    const [mark, ...more] = within(await screen.findByTestId("overview-turn-13")).getAllByTestId("change-ci");
    expect(more).toHaveLength(0);
    expect(mark).toHaveAttribute("title", "workbench.ciFile");
    expect(mark.closest("li")).toHaveTextContent("zz.yml");
  });

  it("a long turn: a few files here; the rest, pressed, open in the list of all changes with that turn open", async () => {
    const many = Array.from({ length: PATHS_SHOWN + 2 }, (_, i) => `dir/sub/file-${i}.txt`);
    files.changes.mockResolvedValue({ turns: [turn(13, ["x.txt"]), turn(12, many)] });
    useWorkbench.getState().show();
    mount();
    fireEvent.click(await screen.findByTestId("turn-line-12"));
    const names = () => within(screen.getByTestId("overview-turn-12")).getAllByTestId("overview-change-name").map((n) => n.textContent);
    expect(names()).toHaveLength(PATHS_AT_HOME);
    expect(names()[0]).toBe("\u2068file-0.txt\u2069");                            // the name, isolated
    fireEvent.click(screen.getByTestId("overview-more-12"));
    expect(screen.getByTestId("workbench-tab-changes")).toHaveAttribute("aria-selected", "true");
    expect(names()).toHaveLength(PATHS_SHOWN);
    expect(screen.getByTestId("overview-more-12")).toHaveTextContent('workbench.morePaths:{"count":2}');
    fireEvent.click(screen.getByTestId("overview-more-12"));
    expect(names()).toHaveLength(PATHS_SHOWN + 2);
  });

  it("many turns: the newest here, all of them under All, found by a file's name", async () => {
    files.changes.mockResolvedValue({ turns: Array.from({ length: TURNS_SHOWN + 2 }, (_, i) => turn(20 - i, [`note-${i}.md`])) });
    useWorkbench.getState().show();
    mount();
    expect(await screen.findAllByTestId(/^turn-line-/)).toHaveLength(TURNS_SHOWN);
    fireEvent.click(screen.getByTestId("home-all-changes"));
    expect(screen.getAllByTestId(/^turn-line-/)).toHaveLength(TURNS_SHOWN + 2);
    expect(screen.getByTestId("changes-page")).toHaveTextContent("panelHome.kept");
    expect(screen.queryByTestId("pick-branch")).toBeNull();                          // not a git repo
    fireEvent.change(screen.getByTestId("panel-find"), { target: { value: "note-4" } });
    expect(screen.getAllByTestId(/^turn-line-/).map((e) => e.dataset.testid)).toEqual(["turn-line-16"]);
  });

  it("is left out when no turn changed anything", async () => {
    files.conversationFiles.mockResolvedValue({ files: [art("a.md", "2026-10-30T09:00:00", 1)] });
    useWorkbench.getState().show();
    mount();
    await screen.findByTestId("overview-deliverables");
    await waitFor(() => expect(files.changes).toHaveBeenCalled());
    expect(screen.queryByTestId("overview-changes")).toBeNull();
  });
});

describe("Changes after review (④参谋, PR 545)", () => {
  const info = { exists: true, changed: 1, created: 0, skipped: [], excluded: [], overlap: [], later: [], running: false,
    restored_at: null, expires_at: "2026-11-06T00:00:00", conversation: false };

  it("never shows another conversation's turns: a new one with no runs (404) shows none", async () => {
    files.changes.mockResolvedValueOnce({ turns: [turn(12, ["a.txt"])] });
    useWorkbench.getState().show();
    const view = mount();
    expect(await screen.findByTestId("overview-turn-12")).toBeInTheDocument();     // positive control
    files.changes.mockRejectedValueOnce(new ApiError("not found", 404, { code: "conversation_not_found" }));
    view.rerender(<Workbench conversationId="c2" taskId={null} temporary={false}
      configs={[cfg]} />);
    await waitFor(() => expect(files.changes).toHaveBeenLastCalledWith("c2"));
    await waitFor(() => expect(screen.queryByTestId("overview-changes")).toBeNull());
  });

  it("empties the list when its own conversation is gone (404), but keeps it through any other failure", async () => {
    files.changes.mockResolvedValueOnce({ turns: [turn(12, ["a.txt"])] });
    useWorkbench.getState().show();
    mount();
    expect(await screen.findByTestId("overview-turn-12")).toBeInTheDocument();
    files.changes.mockRejectedValueOnce(new Error("offline"));
    act(() => { useArslanStore.setState({ items: [{ kind: "message", id: "r1", role: "arslan", text: "x" }] } as never); });
    await waitFor(() => expect(files.changes).toHaveBeenCalledTimes(2));
    expect(screen.getByTestId("overview-turn-12")).toBeInTheDocument();          // offline: the last list stays
    files.changes.mockRejectedValueOnce(new ApiError("not found", 404, { code: "conversation_not_found" }));
    act(() => { useArslanStore.setState({ items: [{ kind: "message", id: "r1", role: "arslan", text: "x" },
      { kind: "message", id: "r2", role: "arslan", text: "y" }] } as never); });             // one more turn
    await waitFor(() => expect(screen.queryByTestId("overview-changes")).toBeNull());
  });

  it("drops a late answer for the conversation no longer shown", async () => {
    let answerA: (value: { turns: unknown[] }) => void = () => {};
    files.changes.mockImplementationOnce(() => new Promise((resolve) => { answerA = resolve; }));
    useWorkbench.getState().show();
    const view = mount();
    await waitFor(() => expect(files.changes).toHaveBeenCalledWith("c1"));
    files.changes.mockResolvedValue({ turns: [] });
    view.rerender(<Workbench conversationId="c2" taskId={null} temporary={false}
      configs={[cfg]} />);
    await waitFor(() => expect(files.changes).toHaveBeenLastCalledWith("c2"));
    await act(async () => { answerA({ turns: [turn(12, ["a.txt"])] }); });
    expect(screen.queryByTestId("overview-changes")).toBeNull();
  });

  it("reloads when a turn ends, even one that delivered no file", async () => {
    useWorkbench.getState().show();
    mount();
    await waitFor(() => expect(files.changes).toHaveBeenCalledTimes(1));
    act(() => { useArslanStore.setState({ items: [{ kind: "message", id: "r", role: "arslan", text: "done" }] } as never); });
    await waitFor(() => expect(files.changes).toHaveBeenCalledTimes(2));
  });

  it("isolates a name, so a right-to-left override can't fake its extension", async () => {
    files.changes.mockResolvedValue({ turns: [turn(12, ["invoice\u202Etxt.exe"])] });
    useWorkbench.getState().show();
    mount();
    const name = await screen.findByTestId("overview-change-name");
    expect(name.textContent).toBe("\u2068invoicetxt.exe\u2069");
  });

  it("undoes that turn's run, then reloads and puts focus on the turn's line", async () => {
    // The server lists the turn as undone once the undo is done, so its Undo button goes.
    files.changes.mockImplementation(async () => ({ turns: [turn(12, ["a.txt"], client.api.undoTurn.mock.calls.length > 0)] }));
    client.api.runCheckpoint.mockResolvedValue(info);
    client.api.undoTurn.mockResolvedValue({ files: { runs: [] } });
    useWorkbench.getState().show();
    mount();
    fireEvent.click(await screen.findByTestId("overview-undo-12"));
    fireEvent.click(await screen.findByTestId("undo-files"));
    await waitFor(() => expect(client.api.undoTurn).toHaveBeenCalledWith(12, "files", undefined, [], []));
    await waitFor(() => expect(files.changes.mock.calls.length).toBeGreaterThanOrEqual(2));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("turn-line-12")));
  });

  it("the focus stays in the list of what stayed until it is closed, then comes back to the turn's line", async () => {
    files.changes.mockImplementation(async () => ({ turns: [turn(12, ["a.txt"], client.api.undoTurn.mock.calls.length > 0)] }));
    client.api.runCheckpoint.mockResolvedValue(info);
    client.api.undoTurn.mockResolvedValue({ runs: [{ run_id: 12, user_changed: ["a.txt"] }] });
    useWorkbench.getState().show();
    render(<UndoResultHost />);
    mount();
    fireEvent.click(await screen.findByTestId("overview-undo-12"));
    fireEvent.click(await screen.findByTestId("undo-files"));
    const list = await screen.findByTestId("undo-result");
    await waitFor(() => expect(files.changes.mock.calls.length).toBeGreaterThanOrEqual(2));
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    expect(list.contains(document.activeElement)).toBe(true);
    fireEvent.click(screen.getByTestId("undo-close"));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("turn-line-12")));
  });

  it("puts focus back on the Undo button when the sheet is cancelled", async () => {
    files.changes.mockResolvedValue({ turns: [turn(12, ["a.txt"])] });
    client.api.runCheckpoint.mockResolvedValue(info);
    useWorkbench.getState().show();
    mount();
    fireEvent.click(await screen.findByTestId("overview-undo-12"));
    fireEvent.click(await screen.findByTestId("undo-cancel"));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByTestId("overview-undo-12")));
    expect(client.api.undoTurn).not.toHaveBeenCalled();
  });

  it("empties the list when the conversation changes, even if the new one's answer fails", async () => {
    files.changes.mockResolvedValueOnce({ turns: [turn(12, ["a.txt"])] });
    useWorkbench.getState().show();
    const view = mount();
    expect(await screen.findByTestId("overview-turn-12")).toBeInTheDocument();     // positive control
    files.changes.mockRejectedValue(new Error("offline"));                        // not a 404: no empty list from it
    view.rerender(<Workbench conversationId="c2" taskId={null} temporary={false}
      configs={[cfg]} />);
    await waitFor(() => expect(files.changes).toHaveBeenLastCalledWith("c2"));
    expect(screen.queryByTestId("overview-changes")).toBeNull();
  });

  it("shows a turn whose checkpoint was written after the turn ended, at the next poll", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      files.changes.mockResolvedValue({ turns: [] });                             // the turn ended, finish not yet run
      useWorkbench.getState().show();
      mount();
      act(() => { useArslanStore.setState({ items: [{ kind: "message", id: "r", role: "arslan", text: "done" }] } as never); });
      await waitFor(() => expect(files.changes).toHaveBeenCalledTimes(2));
      expect(screen.queryByTestId("overview-changes")).toBeNull();
      files.changes.mockResolvedValue({ turns: [turn(12, ["a.txt"])] });          // finish has written it now
      await act(async () => { vi.advanceTimersByTime(CHANGES_MS); });
      expect(await screen.findByTestId("overview-turn-12")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("says so when the undo can't be read", async () => {
    files.changes.mockResolvedValue({ turns: [turn(12, ["a.txt"])] });
    client.api.runCheckpoint.mockRejectedValue(new Error("offline"));
    useWorkbench.getState().show();
    mount();
    fireEvent.click(await screen.findByTestId("overview-undo-12"));
    await waitFor(() => expect(screen.queryByTestId("undo-turn")).toBeNull());
    expect(client.api.runCheckpoint).toHaveBeenCalledWith(12);
  });
});

describe("the helpers", () => {
  it("newestFirst sorts by creation time and keeps the newest of untimed ones first", () => {
    const a = art("a", undefined, 1), b = art("b", undefined, 2), c = art("c", "2026-10-30T09:00:00", 3);
    expect(newestFirst([a, b, c]).map((f) => f.title)).toEqual(["c", "b", "a"]);
  });

  it("days: today, yesterday, a weekday for the last week, then the month, with the year when it is another", () => {
    const now = new Date(2026, 11, 25, 10);
    const at = (...d: [number, number, number, number?]) => new Date(d[0], d[1], d[2], d[3] ?? 23).toISOString();
    expect([at(2026, 11, 25, 1), at(2026, 11, 24), at(2026, 11, 23), at(2026, 11, 18), at(2025, 11, 25)].map((d) => dayLabel(d, "en", now)))
      .toEqual(["Today", "Yesterday", "Wednesday", "December", "December 2025"]);
    expect(dayLabel(null, "en", now)).toBe("");
    expect(dayLabel(at(2026, 11, 24), "zh", now)).toBe("昨天");
    expect(shortWhen(at(2026, 11, 24), "en", false, now)).toBe("Yesterday");
    expect(shortWhen(at(2026, 11, 23), "en", false, now)).toBe("Dec 23");
    expect(shortWhen(at(2026, 11, 23), "en", true, now)).toMatch(/^11:00/);           // its heading names the day
    expect(shortWhen(at(2026, 11, 18), "en", true, now)).toBe("Dec 18");
  });

  it("byDay cuts a list where the day changes and keeps its order", () => {
    const list = ["2020-01-02T12:00:00Z", "2020-01-01T12:00:00Z", "2019-12-30T12:00:00Z"];
    expect(byDay(list, (x) => x, "en").map((d) => [d.day, d.items.length])).toEqual([["January 2020", 2], ["December 2019", 1]]);
  });
});
