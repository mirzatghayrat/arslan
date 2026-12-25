/** 0.1.56 P2: the projects board, a new project, and a project's page. */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { act, render, screen, fireEvent, cleanup, waitFor, within } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, o?: Record<string, unknown>) => (o ? `${key}:${JSON.stringify(o)}` : key),
    i18n: { resolvedLanguage: "en", language: "en" },
  }),
}));

import ProjectsBoard from "../components/projects/ProjectsBoard";
import NewProject from "../components/projects/NewProject";
import ProjectPage from "../components/projects/ProjectPage";
import PlanEditor from "../components/projects/PlanEditor";
import { evidenceText } from "../components/projects/projectUi";
import type { TFunction } from "i18next";
import { ConfirmHost, ToastHost } from "../components/kit";
import { api } from "../api/client";
import { projectsMessages } from "../locales/projects";
import { companionApi, type Project } from "../api/companion";
import { projectsApi, type Board, type BoardCard, type Level, type Material, type Plan } from "../api/projects";
import { OPEN_CONVERSATION_EVENT } from "../lib/openConversation";

const card = (over: Partial<BoardCard>): BoardCard => ({
  id: "p1", name: "Tidepool", template: "game", kind: "general", finish_line: "On the App Store", stage: "active",
  paused: false, column: "doing", levels: [{ name: "Idea", band: "shaping", state: "cleared" }, { name: "Slice", band: "doing", state: "current" },
    { name: "Launch", band: "done", state: "todo" }],
  current: { position: 2, name: "Slice", started_at: new Date(Date.now() - 3 * 86_400_000).toISOString() },
  left: 2, proposal: null, done_at: null, has_plan: true, ...over,
});
const board = (cards: BoardCard[], over: Partial<Board> = {}): Board => ({
  cards, counts: { paused: 1, archived: 2 }, ...over,
});

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("the board", () => {
  it("puts each card in the column the server derived, with its level and what is left", () => {
    render(<ProjectsBoard board={board([card({}), card({ id: "p2", name: "Lisbon", column: "idea", template: "trip", has_plan: true,
      current: null, levels: [{ name: "Dates", band: "shaping", state: "todo" }], left: 1 }), card({ id: "p3", name: "Old", column: "idea",
      template: null, kind: "research", has_plan: false, levels: [], current: null, left: 0 })])}
      onOpen={() => {}} onNew={() => {}} onPlan={() => {}} onDecide={() => {}} />);
    const doing = screen.getByTestId("projects-col-doing");
    expect(within(doing).getByTestId("project-card-p1")).toHaveTextContent('projectsUI.level:{"n":2}');
    expect(within(doing).getByTestId("project-card-p1")).toHaveTextContent('projectsUI.left:{"count":2}');
    expect(within(doing).getByTestId("project-card-p1")).toHaveTextContent('projectsUI.dayIn:{"days":4}');
    expect(within(screen.getByTestId("projects-col-idea")).getByTestId("project-card-p2")).toBeInTheDocument();
    // A project from before 0.1.56 shows its old kind's type, and offers to plan it.
    const old = screen.getByTestId("project-card-p3");
    expect(old).toHaveTextContent("projectsUI.type_research");
    expect(within(old).getByTestId("project-plan-p3")).toBeInTheDocument();
    expect(screen.getByTestId("projects-counts")).toHaveTextContent('projectsUI.paused:{"count":1}');
  });

  it("a proposal waits on its card with its evidence; the user moves it on or not", () => {
    const onDecide = vi.fn();
    const c = card({ proposal: { id: "e1", level: "Slice", next: "Production", evidence: { kind: "said", quote: "slice looks right" },
      moves_column: false, last: false } });
    render(<ProjectsBoard board={board([c])} onOpen={() => {}} onNew={() => {}} onPlan={() => {}} onDecide={onDecide} />);
    expect(screen.getByTestId("project-proposal-p1")).toHaveTextContent("slice looks right");
    fireEvent.click(screen.getByTestId("project-accept-p1"));
    fireEvent.click(screen.getByTestId("project-decline-p1"));
    expect(onDecide.mock.calls).toEqual([[c, true], [c, false]]);
  });

  it("the last level's proposal never offers to finish the project for the user", () => {
    const c = card({ proposal: { id: "e2", level: "Launch", next: null, evidence: { kind: "said", quote: "it is out" }, moves_column: false, last: true } });
    render(<ProjectsBoard board={board([c])} onOpen={() => {}} onNew={() => {}} onPlan={() => {}} onDecide={() => {}} />);
    expect(screen.getByTestId("project-proposal-p1")).toHaveTextContent("projectsUI.proposalLast");
    expect(screen.queryByTestId("project-decline-p1")).toBeNull();
    expect(screen.getByTestId("project-accept-p1")).toHaveTextContent("projectsUI.gotIt");
  });

  it("dropped projects fold under Done; the list view shows every project", () => {
    render(<ProjectsBoard board={board([card({}), card({ id: "p9", name: "Gone", column: "dropped" })])}
      onOpen={() => {}} onNew={() => {}} onPlan={() => {}} onDecide={() => {}} />);
    expect(screen.queryByTestId("project-card-p9")).toBeNull();
    fireEvent.click(screen.getByTestId("projects-dropped-toggle"));
    expect(screen.getByTestId("project-card-p9")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("projects-view-list"));
    expect(within(screen.getByTestId("projects-list")).getAllByRole("row")).toHaveLength(3);
  });
});

const drafted = (finish = ""): Level[] => [
  { name: "Idea", band: "shaping", checkpoints: [] },
  { name: "Launch", band: "done", clear_condition: finish, checkpoints: [] },
];

describe("a new project", () => {
  beforeEach(() => {
    vi.spyOn(projectsApi, "draft").mockImplementation(async (template, finish) => ({
      levels: template === "trip" ? [{ name: "Dates", band: "shaping", checkpoints: [] }, { name: "Leave", band: "done", clear_condition: finish, checkpoints: [] }]
        : drafted(finish), source: "template" }));
  });

  it("drafts the levels for the type; the finish line becomes the last level's condition", async () => {
    render(<NewProject onDone={() => {}} onCancel={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("plan-level-1")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("new-project-finish"), { target: { value: "On the App Store" } });
    expect(within(screen.getByTestId("plan-level-1")).getByLabelText("projectsUI.clearCondition")).toHaveValue("On the App Store");
    fireEvent.click(screen.getByTestId("new-project-type-trip"));
    await waitFor(() => expect(within(screen.getByTestId("plan-level-0")).getByLabelText("projectsUI.levelName")).toHaveValue("Dates"));
    expect(projectsApi.draft).toHaveBeenLastCalledWith("trip", "On the App Store", "en");
  });

  it("an edited condition is not overwritten by the finish line", async () => {
    render(<NewProject onDone={() => {}} onCancel={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("plan-level-1")).toBeInTheDocument());
    const condition = within(screen.getByTestId("plan-level-1")).getByLabelText("projectsUI.clearCondition");
    fireEvent.change(condition, { target: { value: "My own words" } });
    fireEvent.change(screen.getByTestId("new-project-finish"), { target: { value: "Something else" } });
    expect(condition).toHaveValue("My own words");
  });

  it("creates the project with its type, finish line and folder, then saves the plan", async () => {
    const created = { id: "new-1" } as Project;
    const create = vi.spyOn(companionApi, "createProject").mockResolvedValue(created);
    const save = vi.spyOn(projectsApi, "savePlan").mockResolvedValue({} as Plan);
    const onDone = vi.fn();
    render(<NewProject onDone={onDone} onCancel={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("plan-level-1")).toBeInTheDocument());
    expect(screen.getByTestId("new-project-create")).toBeDisabled();          // no name yet
    fireEvent.click(screen.getByTestId("new-project-type-game"));
    fireEvent.change(screen.getByTestId("new-project-name"), { target: { value: "Tidepool" } });
    fireEvent.change(screen.getByTestId("new-project-finish"), { target: { value: "On the App Store" } });
    fireEvent.change(screen.getByTestId("new-project-folder"), { target: { value: "~/Arslan/Tidepool" } });
    await waitFor(() => expect(screen.getByTestId("new-project-create")).toBeEnabled());
    fireEvent.click(screen.getByTestId("new-project-create"));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("new-1"));
    expect(create.mock.calls[0][0]).toMatchObject({ name: "Tidepool", template: "game", finish_line: "On the App Store",
      workspace_ref: "~/Arslan/Tidepool" });
    expect(save.mock.calls[0][0]).toBe("new-1");
    expect(save.mock.calls[0][1]).toBe(0);
    expect(save.mock.calls[0][2].map((l: Level) => l.name)).toEqual(["Idea", "Launch"]);
  });

  it("a level with no name cannot be saved", async () => {
    render(<NewProject onDone={() => {}} onCancel={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("plan-level-0")).toBeInTheDocument());
    fireEvent.change(screen.getByTestId("new-project-name"), { target: { value: "X" } });
    fireEvent.change(within(screen.getByTestId("plan-level-0")).getByLabelText("projectsUI.levelName"), { target: { value: " " } });
    expect(screen.getByTestId("new-project-create")).toBeDisabled();
  });
});

const PROJECT = { id: "p1", name: "Tidepool", kind: "general", summary: "", workspace_ref: null, app_binding: null,
  status: "active", version: 3, updated_at: "", template: "game", finish_line: "On the App Store", stage: "active" } as Project;
const PLAN: Plan = {
  project_id: "p1", version: 5, stage: "active", paused: false, column: "doing", levels: [
    { id: "l1", name: "Idea", band: "shaping", state: "cleared", checkpoints: [] },
    { id: "l2", name: "Slice", band: "doing", state: "current", started_at: new Date().toISOString(), clear_condition: "It plays end to end",
      checkpoints: [{ id: "c1", text: "Art direction", state: "done", done_by: "arslan", evidence: { kind: "said", quote: "go with B" } },
        { id: "c2", text: "First level", state: "todo" }] },
    { id: "l3", name: "Launch", band: "done", state: "todo", checkpoints: [] },
  ],
};

function mountPage(onStart = vi.fn().mockResolvedValue(undefined), project: Project = PROJECT, materials: Material[] = [], plan = PLAN) {
  vi.spyOn(companionApi, "projects").mockResolvedValue([project]);
  vi.spyOn(projectsApi, "plan").mockResolvedValue(plan);
  vi.spyOn(projectsApi, "events").mockResolvedValue([
    { id: "ev1", kind: "tick", actor: "arslan", payload: { text: "Art direction", evidence: { kind: "said", quote: "go with B" } }, outcome: null, created_at: "" },
    { id: "ev0", kind: "tick", actor: "arslan", payload: { text: "Old" }, outcome: "undone", created_at: "" },
    { id: "ev2", kind: "plan_change", actor: "user", payload: {}, outcome: null, created_at: "" },
  ]);
  vi.spyOn(projectsApi, "conversations").mockResolvedValue([{ conversation_id: "c-9", messages: 4, last_at: null, opening: "Draw the art" }]);
  vi.spyOn(projectsApi, "materials").mockResolvedValue(materials);
  render(<><ProjectPage projectId="p1" onBack={() => {}} onStart={onStart} onPlan={() => {}} onChanged={() => {}} /><ConfirmHost /><ToastHost /></>);
  return onStart;
}

describe("a project's page", () => {
  it("shows the current level, its checkpoints with evidence, and what to do next", async () => {
    mountPage();
    expect(await screen.findByTestId("level-map")).toBeInTheDocument();
    expect(screen.getByTestId("level-node-1")).toHaveAttribute("data-state", "current");
    const cps = screen.getByTestId("project-checkpoints");
    expect(within(cps).getByTestId("checkpoint-c1")).toBeChecked();
    expect(cps).toHaveTextContent("go with B");
    expect(cps).toHaveTextContent("It plays end to end");
    expect(screen.getByTestId("project-next")).toHaveTextContent("First level");
    expect(screen.getByTestId("project-left")).toHaveTextContent('"count":2');
  });

  it("hand to Arslan opens a project conversation with the request typed, not sent", async () => {
    const onStart = mountPage();
    fireEvent.click(await screen.findByTestId("project-hand-off"));
    expect(onStart).toHaveBeenCalledTimes(1);
    const [project, prefill, checkpointId] = onStart.mock.calls[0];
    expect(project.id).toBe("p1");
    expect(checkpointId).toBe("c2");          // §4.4: a done job in that conversation ticks it
    expect(prefill).toContain("projectsUI.handOffText");
    expect(prefill).toContain("First level");
  });

  it("ticking, clearing by hand and undoing go through the API", async () => {
    mountPage();
    const tick = vi.spyOn(projectsApi, "tick").mockResolvedValue(PLAN);
    const advance = vi.spyOn(projectsApi, "advance").mockResolvedValue(PLAN);
    const undo = vi.spyOn(projectsApi, "undo").mockResolvedValue(PLAN);
    fireEvent.click(await screen.findByTestId("checkpoint-c2"));
    await waitFor(() => expect(tick).toHaveBeenCalledWith("p1", "c2", true));
    // 0.1.58 §5: with a checkpoint still open, clearing asks what happens to it first.
    fireEvent.click(screen.getByTestId("project-clear-early"));
    fireEvent.click(within(await screen.findByTestId("leftover-sheet")).getByTestId("leftover-confirm"));
    await waitFor(() => expect(advance).toHaveBeenCalledWith("p1", { leftover: "move", note: undefined }));
    // Only Arslan's own, not-undone steps are listed for undo.
    const recent = screen.getByTestId("project-recent");
    expect(recent).toHaveTextContent('projectsUI.recentTick:{"text":"Art direction"}');
    expect(recent).not.toHaveTextContent('"text":"Old"');
    fireEvent.click(screen.getByTestId("project-undo-ev1"));
    await waitFor(() => expect(undo).toHaveBeenCalledWith("p1", "ev1"));
  });

  it("dropping asks first; done and pause are one click", async () => {
    mountPage();
    const stage = vi.spyOn(projectsApi, "stage").mockResolvedValue(PLAN);
    fireEvent.click(await screen.findByTestId("project-drop"));
    expect(stage).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByTestId("confirm-action"));
    await waitFor(() => expect(stage).toHaveBeenCalledWith("p1", { stage: "dropped" }));
    fireEvent.click(screen.getByTestId("project-pause"));
    await waitFor(() => expect(stage).toHaveBeenCalledWith("p1", { paused: true }));
  });

  it("its conversations open in the chat", async () => {
    mountPage();
    fireEvent.click(await screen.findByTestId("project-tab-conversations"));
    const seen: unknown[] = [];
    const on = (e: Event) => seen.push((e as CustomEvent).detail);
    window.addEventListener(OPEN_CONVERSATION_EVENT, on);
    fireEvent.click(screen.getByText("Draw the art"));
    window.removeEventListener(OPEN_CONVERSATION_EVENT, on);
    expect(seen).toEqual(["c-9"]);
  });

  const HELD: Material[] = [{ id: 9, name: "tide.pdf", type: "PDF", added_at: "2026-12-20T09:00:00Z" },
    { id: 4, name: "tide.pdf", type: "PDF", added_at: "2026-11-02T09:00:00Z" }];

  it("#1378: the materials tab says who uses them and lists each file with its day", async () => {
    mountPage(undefined, PROJECT, HELD);
    fireEvent.click(await screen.findByTestId("project-tab-materials"));
    const tab = screen.getByTestId("project-materials");
    expect(within(tab).getByTestId("materials-use")).toHaveTextContent(
      "projectsUI.materialsUse projectsUI.materialsStay projectsUI.materialsStop");
    const rows = within(tab).getAllByRole("listitem");
    expect(rows.map(row => row.textContent)).toEqual(HELD.map(m =>
      `tide.pdf${m.type} · ${new Date(m.added_at!).toLocaleDateString()}projectsUI.takeOut`));
    expect(within(tab).queryByText("projectsUI.noMaterials")).toBeNull();
    expect(screen.queryByTestId("project-materials-notice")).toBeNull();
  });

  it.each([[[], "tookOut"], [[{ conversation_id: "c1", title: "Trip" }], "tookOutStops"]])(
  "#1378: taking one out names that file only, says so if work stops (%j), and Undo puts it back", async (stopped, said) => {
    mountPage(undefined, PROJECT, HELD);
    const out = vi.spyOn(projectsApi, "takeMaterialOut").mockResolvedValue({ stopped });
    const put = vi.spyOn(projectsApi, "putMaterial").mockResolvedValue(undefined);
    fireEvent.click(await screen.findByTestId("project-tab-materials"));
    vi.mocked(projectsApi.materials).mockResolvedValue([HELD[0]]);
    fireEvent.click(within(screen.getAllByRole("listitem")[1]).getByText("projectsUI.takeOut"));
    await waitFor(() => expect(within(screen.getByTestId("project-materials")).getAllByRole("listitem")).toHaveLength(1));
    expect(out.mock.calls).toEqual([["p1", 4]]);
    expect((await screen.findAllByTestId("kit-toast")).at(-1)).toHaveTextContent(`projectsUI.${said}:{"name":"tide.pdf"}`);
    fireEvent.click(await screen.findByTestId("kit-toast-action"));
    await waitFor(() => expect(put.mock.calls).toEqual([["p1", 4]]));
  });

  it("#1378: with none, it says so and offers nothing that does nothing", async () => {
    mountPage();
    fireEvent.click(await screen.findByTestId("project-tab-materials"));
    const tab = screen.getByTestId("project-materials");
    expect(within(tab).getByText("projectsUI.noMaterials")).toBeVisible();
    expect(within(tab).queryAllByRole("button")).toEqual([]);
    expect(within(tab).getByTestId("materials-use")).not.toHaveTextContent("projectsUI.materialsStop");
  });

  it("#1378: a project that held whole types says once what it holds now, and leads to the list", async () => {
    const shown = vi.spyOn(projectsApi, "materialsNoticeShown").mockResolvedValue(undefined);
    mountPage(undefined, { ...PROJECT, materials_notice: true }, HELD);
    const notice = await screen.findByTestId("project-materials-notice");
    expect(notice).toHaveTextContent('projectsUI.materialsKept:{"count":2} projectsUI.materialsUse');
    expect(shown).toHaveBeenCalledWith("p1");
    fireEvent.click(within(notice).getByText("projectsUI.seeMaterials"));
    expect(screen.getAllByText("projectsUI.takeOut")).toHaveLength(2);
    expect(within(notice).queryByText("projectsUI.seeMaterials")).toBeNull();
  });

  it("#1378: no notice for a project without the mark, nor for one that holds nothing now", async () => {
    const shown = vi.spyOn(projectsApi, "materialsNoticeShown").mockResolvedValue(undefined);
    mountPage(undefined, PROJECT, HELD);
    await screen.findByTestId("level-map");
    expect(screen.queryByTestId("project-materials-notice")).toBeNull();
    cleanup();
    mountPage(undefined, { ...PROJECT, materials_notice: true });
    await screen.findByTestId("level-map");
    expect(screen.queryByTestId("project-materials-notice")).toBeNull();
    expect(shown).not.toHaveBeenCalled();
  });

  it("#1378: the calls the picker will use", async () => {
    const stopped = [{ conversation_id: "c1", title: "Trip" }];
    const fetched = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ stopped }), { status: 200 }));
    await projectsApi.allMaterials();
    await projectsApi.putMaterial("p1", 4);
    expect(await projectsApi.takeMaterialOut("p1", 4)).toEqual({ stopped });
    await api.ingestCollectionFile(3, new File(["x"], "a.pdf"), "p1");
    await api.ingestCollectionFile(3, new File(["x"], "a.pdf"));
    expect(fetched.mock.calls.map(([url, init]) => `${init?.method ?? "GET"} ${String(url).replace(/^.*\/api\/v1/, "")}`)).toEqual([
      "GET /materials", "PUT /projects/p1/materials/4", "DELETE /projects/p1/materials/4",
      "POST /collections/3/ingest", "POST /collections/3/ingest"]);
    expect(fetched.mock.calls.slice(3).map(([, init]) => (init!.body as FormData).get("project_id"))).toEqual(["p1", null]);
  });

  it("#1378: six languages say it, cloud models by name, what stops, and nothing about archiving (no button does it)", () => {
    const words = { en: ["cloud models included", "stops", "archiv"], zh: ["\u4e91\u7aef\u6a21\u578b", "\u505c\u4e0b", "\u5f52\u6863"],
      ja: ["\u30af\u30e9\u30a6\u30c9", "\u505c\u6b62\u3057\u307e\u3059", "\u30a2\u30fc\u30ab\u30a4\u30d6"], es: ["nube", "detiene", "archivar"],
      de: ["Cloud", "stoppt", "rchivier"], fr: ["cloud", "arrête", "archiv"] };
    for (const [language, [cloud, stops, archiving]] of Object.entries(words)) {
      const said = (projectsMessages as Record<string, Record<string, string>>)[language];
      expect(said.materialsUse).toContain(cloud);
      expect(said.materialsStop).toContain(stops);
      expect(said.tookOutStops).toContain(stops);
      expect(said.tookOutStops).toContain("{{name}}");
      expect(Object.entries(said).filter(([key, text]) => key.startsWith("materials") && text.includes(archiving))).toEqual([]);
      expect(said.materialsKept_other ?? said.materialsKept).toContain("{{count}}");
    }
  });

  it("changing the plan sends the plan's own version", async () => {
    mountPage();
    const save = vi.spyOn(projectsApi, "savePlan").mockResolvedValue(PLAN);
    fireEvent.click(await screen.findByTestId("project-edit-plan"));
    fireEvent.click(await screen.findByTestId("project-save-plan"));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][0]).toBe("p1");
    expect(save.mock.calls[0][1]).toBe(5);
  });
});

describe("evidence (P4)", () => {
  it("each kind says what Arslan saw", () => {
    const t = ((key: string, o?: Record<string, unknown>) => (o ? `${key}:${JSON.stringify(o)}` : key)) as unknown as TFunction;
    expect(evidenceText(t, { kind: "file", paths: ["levels/a.json", "levels/b.json"], count: 3, pattern: "levels/*.json" }))
      .toBe('projectsUI.ev_files:{"count":3,"pattern":"levels/*.json"}');
    expect(evidenceText(t, { kind: "file", paths: ["outline.md"], count: 1, pattern: "outline.md" }))
      .toBe('projectsUI.ev_file:{"path":"outline.md"}');
    expect(evidenceText(t, { kind: "run", job_id: "job-1", goal: "Run the fun test" }))
      .toBe('projectsUI.ev_runGoal:{"goal":"Run the fun test"}');
    expect(evidenceText(t, { kind: "run" })).toBe("projectsUI.ev_run");
    expect(evidenceText(t, null)).toBe("");
  });

  it("a checkpoint can name the file that shows it is done; clearing it removes the expectation", () => {
    const onChange = vi.fn();
    const levels: Level[] = [{ name: "Build", band: "doing", checkpoints: [{ text: "Three levels", expects: { kind: "file", pattern: "x", min: 3 } }] }];
    render(<PlanEditor levels={levels} onChange={onChange} />);
    const field = screen.getByTestId("plan-cp-file-0-0");
    expect(field).toHaveValue("x");
    fireEvent.change(field, { target: { value: "levels/*.json" } });
    expect(onChange.mock.calls[0][0][0].checkpoints[0].expects).toEqual({ kind: "file", pattern: "levels/*.json", min: 3 });
    fireEvent.change(field, { target: { value: "  " } });
    expect(onChange.mock.calls[1][0][0].checkpoints[0].expects).toBeNull();
  });
});

describe("the project client", () => {
  it("an edit sends the type and finish line, so the API does not clear them", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await companionApi.editProject(PROJECT, PROJECT);
    const body = JSON.parse(String((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body));
    expect(body.project).toMatchObject({ template: "game", finish_line: "On the App Store" });
    vi.unstubAllGlobals();
  });

  it("a hand-off links the conversation to the checkpoint", async () => {
    const fetchMock = vi.fn(async () => new Response('{"id":"e1"}', { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await projectsApi.handoff("p1", "c2", "thread-1");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toContain("/projects/p1/handoff");
    expect(JSON.parse(String(init.body))).toEqual({ checkpoint_id: "c2", conversation_id: "thread-1" });
    vi.unstubAllGlobals();
  });
});

describe("refining the draft with the model (P3)", () => {
  it("is one call on the button, with what the editor shows; a failure keeps the draft", async () => {
    const draft = vi.spyOn(projectsApi, "draft")
      .mockResolvedValueOnce({ levels: drafted(), source: "template" })
      .mockResolvedValueOnce({ levels: [{ name: "Pitch", band: "shaping", checkpoints: [] }, { name: "Ship", band: "done", checkpoints: [] }], source: "model" })
      .mockResolvedValueOnce({ levels: [{ name: "Pitch", band: "shaping", checkpoints: [] }, { name: "Ship", band: "done", checkpoints: [] }], source: "template", refine_failed: true });
    render(<NewProject onDone={() => {}} onCancel={() => {}} />);
    await waitFor(() => expect(screen.getByTestId("plan-level-1")).toBeInTheDocument());
    expect(draft).toHaveBeenCalledTimes(1);                                    // the template draft: no model
    expect(screen.getByText("projectsUI.refineHint")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("new-project-refine"));
    await waitFor(() => expect(within(screen.getByTestId("plan-level-0")).getByLabelText("projectsUI.levelName")).toHaveValue("Pitch"));
    expect(draft.mock.calls[1][3]).toEqual({ refine: true, levels: drafted() });
    expect(screen.getByText("projectsUI.refined")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("new-project-refine"));
    await waitFor(() => expect(screen.getByText("projectsUI.refineFailed")).toBeInTheDocument());
  });
});

import PlanProposalCard from "../components/projects/PlanProposalCard";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { toUiMessages } from "../api/adapters";

const PROPOSAL = { id: "pp1", reason: "no online mode", cleared: 3, diff: [
  { op: "add" as const, level: "Six more levels", band: "doing" as const },
  { op: "remove" as const, level: "Stress test" },
  { op: "change" as const, level: "Beta", added: ["Solo playtest"], removed: [], band: null },
] };

describe("a changed plan, proposed (P3)", () => {
  it("shows what changes and keeps cleared levels; taking it goes through the projects API", async () => {
    const decide = vi.spyOn(projectsApi, "decidePlan").mockResolvedValue(PLAN);
    const onDone = vi.fn();
    render(<PlanProposalCard projectId="p1" proposal={PROPOSAL} onDone={onDone} />);
    const diff = screen.getByTestId("plan-diff");
    expect(diff).toHaveTextContent('projectsUI.diffAdd:{"level":"Six more levels"}');
    expect(diff).toHaveTextContent('projectsUI.diffRemove:{"level":"Stress test"}');
    expect(diff).toHaveTextContent('"added":"Solo playtest"');
    expect(diff).toHaveTextContent('projectsUI.diffKept:{"count":3}');
    expect(screen.getByTestId("plan-proposal")).toHaveTextContent("no online mode");
    fireEvent.click(screen.getByTestId("plan-proposal-take"));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("p1", "pp1", true));
    expect(await screen.findByTestId("plan-proposal-decided")).toHaveTextContent("projectsUI.planTaken");
    expect(onDone).toHaveBeenCalled();
  });

  it("keeping the plan declines it", async () => {
    const decide = vi.spyOn(projectsApi, "decidePlan").mockResolvedValue(PLAN);
    render(<PlanProposalCard projectId="p1" proposal={PROPOSAL} />);
    fireEvent.click(screen.getByTestId("plan-proposal-keep"));
    await waitFor(() => expect(decide).toHaveBeenCalledWith("p1", "pp1", false));
    expect(await screen.findByTestId("plan-proposal-decided")).toHaveTextContent("projectsUI.planKept");
  });

  it("the plan_proposed frame becomes a card in the conversation", () => {
    useArslanStore.setState(initialArslanState());
    useArslanStore.getState().handleFrame({ type: "plan_proposed", project_id: "p1", proposal_id: "pp1", diff: PROPOSAL.diff,
      reason: "no online mode", cleared: 3 });
    const items = useArslanStore.getState().items;
    expect(items[items.length - 1]).toMatchObject({ kind: "plan", planProposal: { projectId: "p1", id: "pp1", cleared: 3 } });
    const messages = toUiMessages(items);
    expect(messages[messages.length - 1].planProposal).toMatchObject({ projectId: "p1", id: "pp1" });
  });

  it("an open proposal shows on the project page too", async () => {
    vi.spyOn(companionApi, "projects").mockResolvedValue([PROJECT]);
    vi.spyOn(projectsApi, "plan").mockResolvedValue({ ...PLAN, plan_proposal: PROPOSAL });
    vi.spyOn(projectsApi, "events").mockResolvedValue([]);
    vi.spyOn(projectsApi, "conversations").mockResolvedValue([]);
    vi.spyOn(projectsApi, "materials").mockResolvedValue([]);
    render(<ProjectPage projectId="p1" onBack={() => {}} onStart={async () => {}} onPlan={() => {}} onChanged={() => {}} />);
    expect(await screen.findByTestId("plan-proposal")).toBeInTheDocument();
  });

  it("a plan that has just come up on the page is not for the press or the click that was already on its way", async () => {
    const decide = vi.spyOn(projectsApi, "decidePlan").mockResolvedValue(PLAN);
    mountPage(undefined, PROJECT, [], { ...PLAN, plan_proposal: PROPOSAL });
    await screen.findByTestId("plan-proposal");
    fireEvent.click(screen.getByTestId("plan-proposal-take"));
    fireEvent.keyDown(document.body, { key: "Enter", metaKey: true });
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(decide).not.toHaveBeenCalled();
    await act(() => new Promise((done) => { setTimeout(done, 550); }));
    fireEvent.click(screen.getByTestId("plan-proposal-take"));
    expect(decide.mock.calls).toEqual([["p1", "pp1", true]]);
    await screen.findByTestId("plan-proposal-decided");
  });

  it.each([["Enter", true], ["Escape", false]] as const)("%s twice on the page's Drop question answers it only, not the waiting plan behind it", async (key, takes) => {
    mountPage(undefined, PROJECT, [], { ...PLAN, plan_proposal: PROPOSAL });
    const stage = vi.spyOn(projectsApi, "stage").mockResolvedValue(PLAN);
    const decide = vi.spyOn(projectsApi, "decidePlan").mockResolvedValue(PLAN);
    await screen.findByTestId("plan-proposal");
    const press = () => { (document.activeElement as HTMLElement | null)?.blur(); fireEvent.keyDown(document.body, { key, metaKey: key === "Enter" }); };
    const wait = (ms: number) => act(() => new Promise((done) => { setTimeout(done, ms); }));
    await wait(550);                         // past the hold it has when it comes up
    fireEvent.click(screen.getByTestId("project-drop"));
    await screen.findByTestId("confirm-action");
    press();
    await wait(120);
    expect(screen.queryByTestId("confirm-action")).toBeNull();
    press();
    expect(decide).not.toHaveBeenCalled();
    expect(stage).toHaveBeenCalledTimes(takes ? 1 : 0);
    await wait(550);
    press();                                 // past the hold it is the plan's
    expect(decide.mock.calls).toEqual([["p1", "pp1", takes]]);
    await screen.findByTestId("plan-proposal-decided");
  });
});
