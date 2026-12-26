/** v0.1.69: a project's materials — the list, the picker, and what he is told when one is taken out. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) => (o ? `${key}:${JSON.stringify(o)}` : key);
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en", language: "en" } }) };
});

import ProjectPage from "../components/projects/ProjectPage";
import { dayOf, fileName, iconName, shownName, webAddress } from "../components/projects/materialWords";
import { api, ApiError } from "../api/client";
import { companionApi, type Project } from "../api/companion";
import { projectsApi, type Material, type Plan } from "../api/projects";
import { OPEN_CONVERSATION_EVENT } from "../lib/openConversation";

const PROJECT = { id: "p1", name: "Kitchen", kind: "general", summary: "", template: null, finish_line: null, workspace_ref: null,
  app_binding: null, version: 1, archived: false, materials_notice: false } as unknown as Project;
const row = (id: number, name: string, type: string, added_at = "2026-12-20T09:00:00Z"): Material => ({ id, name, type, added_at });
const ALL = [row(9, "Scan.pdf", "PDF"), row(7, "https://www.tiles.example/oak/", "Web pages"), row(5, "Scan.pdf", "PDF", "2026-12-03T09:00:00Z"), row(2, "plan.png", "Images")];

let held: Material[];
beforeEach(() => {
  held = [ALL[3]];
  vi.spyOn(companionApi, "projects").mockResolvedValue([PROJECT]);
  vi.spyOn(projectsApi, "plan").mockResolvedValue({ project_id: "p1", version: 1, stage: "active", paused: false, column: "doing", levels: [] } as Plan);
  vi.spyOn(projectsApi, "events").mockResolvedValue([]);
  vi.spyOn(projectsApi, "conversations").mockResolvedValue([]);
  vi.spyOn(projectsApi, "materials").mockImplementation(async () => [...held]);
  vi.spyOn(projectsApi, "allMaterials").mockResolvedValue(ALL);
  vi.spyOn(projectsApi, "putMaterial").mockImplementation(async (_, id) => { held = [ALL.find(m => m.id === id)!, ...held]; });
  vi.spyOn(api, "listCollections").mockResolvedValue([{ id: 3, name: "feed.bucket.pdf", chunks: 0, sources: 0, spawn_ids: [] },
    { id: 4, name: "feed.bucket.web", chunks: 0, sources: 0, spawn_ids: [] }, { id: 5, name: "feed.bucket.image", chunks: 0, sources: 0, spawn_ids: [] }]);
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

async function openTab() {
  render(<ProjectPage projectId="p1" onBack={() => {}} onStart={vi.fn()} onPlan={() => {}} onChanged={() => {}} />);
  fireEvent.click(await screen.findByTestId("project-tab-materials"));
  const tab = screen.getByTestId("project-materials");
  await waitFor(() => expect(within(tab).queryByText("projectMaterials.loading")).toBeNull());
  return tab;
}
async function openPicker() {
  await openTab();
  fireEvent.click(screen.getByTestId("materials-add"));
  await screen.findAllByRole("checkbox");
  return screen.getByTestId("materials-picker");
}
const names = () => within(screen.getByTestId("project-materials")).queryAllByRole("listitem").map(li => li.textContent);
const file = (name: string) => new File(["x"], name);
const dropped = (...files: File[]) => ({ dataTransfer: { types: ["Files"], files } });

describe("the list", () => {
  it("says who may read them, cloud models too, and shows each with its kind and day", async () => {
    const tab = await openTab();
    expect(within(tab).getByTestId("materials-use")).toHaveTextContent("projectsUI.materialsUseprojectsUI.materialsStay");
    expect(names()).toEqual([`plan.pngImages · projectMaterials.added:{"day":"${dayOf(ALL[3].added_at!, "en")}"}projectMaterials.remove`]);
  });

  it("a scan stands under its own name, in the list and in the picker; the stored name is the hover text", async () => {
    held = [row(11, "[OCR:scan.pdf]", "PDF")];
    vi.mocked(projectsApi.allMaterials).mockResolvedValue([held[0], row(12, "[OCR:other.pdf (image description)]", "PDF")]);
    const picker = await openPicker();
    expect(within(screen.getByTestId("project-materials")).getByText("scan.pdf")).toHaveAttribute("title", "[OCR:scan.pdf]");
    expect(within(picker).getByText("other.pdf")).toHaveAttribute("title", "[OCR:other.pdf (image description)]");
    expect(document.body).not.toHaveTextContent("OCR:");
  });

  it("with none, offers to add and nothing else", async () => {
    held = [];
    const tab = await openTab();
    expect(within(tab).getByTestId("materials-none")).toHaveTextContent("projectMaterials.emptyTitle");
    expect(within(tab).getAllByRole("button").map(b => b.textContent)).toEqual(["projectMaterials.add"]);
  });

  it("a list that can't be loaded says so, and is not shown as empty", async () => {
    vi.mocked(projectsApi.materials).mockRejectedValue(new ApiError("no", 500));
    const tab = await openTab();
    expect(await within(tab).findByRole("alert")).toBeInTheDocument();
    expect(within(tab).queryByTestId("materials-none")).toBeNull();
  });
});

describe("taking one out", () => {
  const remove = () => fireEvent.click(screen.getByText("projectMaterials.remove"));

  it("asks nothing, takes that one out, and the line goes by itself after six seconds", async () => {
    vi.spyOn(projectsApi, "takeMaterialOut").mockResolvedValue({ stopped: [] });
    await openTab();
    vi.useFakeTimers();
    remove();
    await act(() => vi.advanceTimersByTimeAsync(300));
    expect(projectsApi.takeMaterialOut).toHaveBeenCalledWith("p1", 2);
    expect(screen.getByTestId("materials-out")).toHaveTextContent("projectsUI.tookOut");
    expect(screen.queryByLabelText("projectMaterials.close")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(5600));
    expect(screen.getByTestId("materials-out")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(screen.queryByTestId("materials-out")).toBeNull();
  });

  it("names every conversation whose work stops, leads to it, and stays until it is closed", async () => {
    vi.spyOn(projectsApi, "takeMaterialOut").mockResolvedValue({ stopped: [{ conversation_id: "c1", title: "Compare quotes" }, { conversation_id: "c2", title: "" }] });
    await openTab();
    vi.useFakeTimers();
    remove();
    await act(() => vi.advanceTimersByTimeAsync(300));
    const line = screen.getByTestId("materials-out");
    expect(line).toHaveTextContent("projectMaterials.stops");
    const seen: unknown[] = [];
    const on = (e: Event) => seen.push((e as CustomEvent).detail);
    window.addEventListener(OPEN_CONVERSATION_EVENT, on);
    fireEvent.click(within(line).getByText(/Compare quotes/));
    fireEvent.click(within(line).getByText("projectsUI.untitled"));
    window.removeEventListener(OPEN_CONVERSATION_EVENT, on);
    expect(seen).toEqual(["c1", "c2"]);
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(screen.getByTestId("materials-out")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("projectMaterials.close"));
    expect(screen.queryByTestId("materials-out")).toBeNull();
  });

  it("Undo puts it back", async () => {
    vi.spyOn(projectsApi, "takeMaterialOut").mockImplementation(async () => { held = []; return { stopped: [] }; });
    await openTab();
    remove();
    fireEvent.click(await screen.findByText("projectsUI.undo"));
    await waitFor(() => expect(names()).toHaveLength(1));
    expect(projectsApi.putMaterial).toHaveBeenCalledWith("p1", 2);
    expect(screen.queryByTestId("materials-out")).toBeNull();
  });

  it("one that couldn't be taken out stays, and the page says so", async () => {
    vi.spyOn(projectsApi, "takeMaterialOut").mockRejectedValue(new ApiError("no", 500));
    const tab = await openTab();
    remove();
    expect(await within(tab).findByRole("alert")).toBeInTheDocument();
    expect(names()).toHaveLength(1);
    expect(screen.queryByTestId("materials-out")).toBeNull();
  });
});

describe("the picker", () => {
  it("lists what is there, two of one name apart by their day, and the ones in the project last and not to be chosen", async () => {
    const picker = await openPicker();
    expect(within(picker).getAllByRole("checkbox").map(b => b.textContent)).toEqual([ALL[0], ALL[1], ALL[2]].map(m =>
      `${shownName(m.name)}projectMaterials.added:{"day":"${dayOf(m.added_at!, "en")}"}`));
    expect(within(picker).getByTestId("picker-list").lastElementChild).toHaveTextContent("plan.pngprojectMaterials.inHere");
    expect(within(picker).getByTestId("picker-add")).toBeDisabled();
  });

  it("finds by name and by kind, and keeps what was chosen", async () => {
    const picker = await openPicker();
    fireEvent.click(within(picker).getAllByRole("checkbox")[0]);
    fireEvent.click(within(picker).getByRole("button", { name: "Web pages" }));
    expect(within(picker).getAllByRole("checkbox")).toHaveLength(1);
    fireEvent.change(within(picker).getByLabelText("projectMaterials.search"), { target: { value: "SCAN" } });
    expect(within(picker).getByText("projectMaterials.none")).toBeInTheDocument();
    expect(within(picker).getByTestId("picker-add")).toHaveTextContent('projectMaterials.addCount:{"count":1}');
  });

  it("adds the chosen ones and closes", async () => {
    const picker = await openPicker();
    const boxes = within(picker).getAllByRole("checkbox");
    fireEvent.click(boxes[0]); fireEvent.click(boxes[2]); fireEvent.click(boxes[1]); fireEvent.click(boxes[1]);
    fireEvent.click(within(picker).getByTestId("picker-add"));
    await waitFor(() => expect(screen.queryByTestId("materials-picker")).toBeNull());
    expect(vi.mocked(projectsApi.putMaterial).mock.calls).toEqual([["p1", 9], ["p1", 5]]);
    expect(names()).toHaveLength(3);
  });

  it("stays open with the ones that didn't go in still chosen", async () => {
    const picker = await openPicker();
    vi.mocked(projectsApi.putMaterial).mockImplementation(async (_, id) => { if (id === 9) throw new ApiError("gone", 404); });
    const boxes = within(picker).getAllByRole("checkbox");
    fireEvent.click(boxes[0]); fireEvent.click(boxes[1]);
    fireEvent.click(within(picker).getByTestId("picker-add"));
    expect(await within(picker).findByText("projectMaterials.notAll")).toBeInTheDocument();
    expect(within(picker).getAllByRole("checkbox").map(b => b.getAttribute("aria-checked"))).toEqual(["true", "false", "false"]);
  });

  it("a list that can't be loaded can be asked for again", async () => {
    vi.mocked(projectsApi.allMaterials).mockRejectedValueOnce(new Error("offline"));
    await openTab();
    fireEvent.click(screen.getByTestId("materials-add"));
    fireEvent.click(await screen.findByText("projectMaterials.retry"));
    expect(await screen.findAllByRole("checkbox")).toHaveLength(3);
  });

  it("takes a link, and refuses what can't be one", async () => {
    const web = vi.spyOn(api, "ingestCollection").mockResolvedValue({ source: "x", chunks_added: 2 });
    const picker = await openPicker();
    fireEvent.click(within(picker).getByText("projectMaterials.paste"));
    const field = within(picker).getByLabelText("projectMaterials.linkLabel");
    fireEvent.change(field, { target: { value: "not a link" } });
    fireEvent.submit(field);
    expect(within(picker).getByText("projectMaterials.notLink")).toBeInTheDocument();
    fireEvent.change(field, { target: { value: "tiles.example/oak" } });
    fireEvent.submit(field);
    await waitFor(() => expect(web).toHaveBeenCalledWith(4, { url: "https://tiles.example/oak", project_id: "p1" }));
    expect(screen.queryByTestId("materials-picker")).toBeNull();
  });
});

describe("something new", () => {
  it("a file goes into the project in one step; its row says Reading until it is there", async () => {
    let done = (_: { source: string; chunks_added: number }) => {};
    const sent = vi.spyOn(api, "ingestCollectionFile").mockImplementation(() => new Promise(r => { done = r; }));
    await openPicker();
    fireEvent.change(screen.getByTestId("picker-files"), { target: { files: [file("quote.pdf")] } });
    expect(screen.queryByTestId("materials-picker")).toBeNull();
    expect(names()[0]).toContain("projectMaterials.reading");
    await waitFor(() => expect(sent.mock.calls.map(([id, f, project]) => [id, f.name, project])).toEqual([[3, "quote.pdf", "p1"]]));
    held = [row(12, "quote.pdf", "PDF"), ...held];
    await act(async () => done({ source: "quote.pdf", chunks_added: 4 }));
    await waitFor(() => expect(names()[0]).toContain("quote.pdfPDF"));
    expect(names()).toHaveLength(2);
  });

  it("dropping files on the page adds them, one after the other; a kind it can't read says so and sends nothing", async () => {
    const sent = vi.spyOn(api, "ingestCollectionFile").mockResolvedValue({ source: "x", chunks_added: 1 });
    await openTab();
    const page = screen.getByTestId("project-page");
    fireEvent.dragEnter(page, dropped());
    expect(screen.getByTestId("drop-glass")).toBeInTheDocument();
    fireEvent.drop(page, dropped(file("a.pdf"), file("b.pdf"), file("song.mp3")));
    expect(screen.queryByTestId("drop-glass")).toBeNull();
    await waitFor(() => expect(sent.mock.calls.map(([, f]) => f.name)).toEqual(["a.pdf", "b.pdf"]));
    expect(await screen.findByText("projectMaterials.badKind")).toBeInTheDocument();
    fireEvent.click(screen.getByText("projectMaterials.dismiss"));
    expect(screen.queryByText("projectMaterials.badKind")).toBeNull();
  });

  it("only on the Materials tab, and only for files", async () => {
    await openTab();
    fireEvent.dragEnter(screen.getByTestId("project-page"), { dataTransfer: { types: ["text/plain"], files: [] } });
    expect(screen.queryByTestId("drop-glass")).toBeNull();
    fireEvent.click(screen.getByTestId("project-tab-levels"));
    fireEvent.dragEnter(screen.getByTestId("project-page"), dropped());
    expect(screen.queryByTestId("drop-glass")).toBeNull();
  });

  it.each([
    ["nothing in it", "a.pdf", () => Promise.resolve({ source: "a.pdf", chunks_added: 0 }), "badEmpty", 1],
    ["a picture nobody read", "a.png", () => Promise.resolve({ source: "a.png", chunks_added: 0 }), "badImage", 1],
    ["refused by the server", "a.pdf", () => Promise.reject(new ApiError("could not parse file", 400)), "badEmpty", 1],
    ["no answer: it may be there, so the list is read again", "a.pdf", () => Promise.reject(new TypeError("Failed to fetch")), "badUnsure", 2],
  ])("%s", async (_, name, answer, said, reads) => {
    vi.spyOn(api, "ingestCollectionFile").mockImplementation(answer);
    await openTab();
    fireEvent.drop(screen.getByTestId("project-page"), dropped(file(name)));
    expect(await screen.findByText(`projectMaterials.${said}`)).toBeInTheDocument();
    expect(projectsApi.materials).toHaveBeenCalledTimes(reads);
  });

  it("a file being read stays while he looks at another tab", async () => {
    vi.spyOn(api, "ingestCollectionFile").mockImplementation(() => new Promise(() => {}));
    await openTab();
    fireEvent.drop(screen.getByTestId("project-page"), dropped(file("a.pdf")));
    fireEvent.click(screen.getByTestId("project-tab-levels"));
    fireEvent.click(screen.getByTestId("project-tab-materials"));
    expect(names()[0]).toContain("projectMaterials.reading");
  });
});

describe("words", () => {
  it("an address: what he types, with https in front when it has none", () => {
    expect(["tiles.example", " HTTPS://a.example/B ", "ftp://a.example", "two words.example", "localhost", ""].map(webAddress))
      .toEqual(["https://tiles.example", "https://a.example/B", null, null, null, null]);
  });
  it("a file is shown by its own name, without the marks the server put around it", () => {
    const stored = ["[OCR:scan.pdf]", "plan.png (image description)", "[OCR:both.pdf (image description)]", "a [1].docx"];
    expect(stored.map(shownName)).toEqual(["scan.pdf", "plan.png", "both.pdf", "a [1].docx"]);
    expect(stored.map(fileName)).toEqual(stored.map(shownName));
    expect(shownName("https://www.a.example/b/")).toBe("a.example/b");
  });
  it("an icon goes by the file's own ending, whatever the server put around its name", () => {
    expect(["plan.png (image description)", "[OCR:scan.pdf]", "https://a.example/b.pdf", "a (1).docx"].map(iconName)).toEqual(["plan.png", "scan.pdf", "page.html", "a (1).docx"]);
  });
  it("the year only when it is another one", () => {
    const year = new Date().getFullYear();
    expect(dayOf(`${year}-06-05T12:00:00Z`, "en")).not.toContain(String(year));
    expect(dayOf(`${year - 1}-06-05T12:00:00Z`, "en")).toContain(String(year - 1));
  });
});
