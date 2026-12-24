/** v0.1.68: the user's own notes that the upgrade put back in use, apart on the Memory page, with an easy way out. */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});

import MemoryList from "../components/companion/MemoryList";
import { UNDO_MS } from "../components/companion/BroughtBack";
import { api, ApiError } from "../api/client";
import { companionApi, type MemoryEntry } from "../api/companion";
import { lessonsApi } from "../api/lessons";
import { memoryPageMessages } from "../locales/memoryPage";

const entry = (over: Partial<MemoryEntry>): MemoryEntry => ({
  id: "x", content: "x", kind: "experience", status: "active", version: 1, revision_id: "r",
  scope: { kind: "global", id: null }, sensitivity: "normal", use_policy: "cloud_allowed", topic: null,
  confirmed_at: null, valid_from: null, review_at: null, expires_at: null, created_at: "2026-10-01T00:00:00Z",
  updated_at: "2026-10-01T00:00:00Z", sources: [], uses_this_week: 0, last_used_at: null, ...over,
} as MemoryEntry);

const LONG = "Since Arslan 0.1.60 every report goes out in German. ".repeat(12).trim();
/** What the server has: the calls below read and change it, so a page opened again shows what is really left. */
let stored: MemoryEntry[];
const back = () => stored.filter(e => e.brought_back);
let remove: ReturnType<typeof vi.fn>;
let keep: ReturnType<typeof vi.fn>;

beforeEach(() => {
  stored = [entry({ id: "a", content: LONG, version: 3, brought_back: true, in_view: "notes", core: "notes" }),
    entry({ id: "b", content: "Berichte auf Deutsch", version: 1, brought_back: true, copies: 2 }),
    entry({ id: "c", content: "Friday review" })];
  vi.spyOn(companionApi, "projects").mockResolvedValue([]);
  vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
  vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
  vi.spyOn(companionApi, "memoryStats").mockResolvedValue(null as never);
  vi.spyOn(api, "embeddingStatus").mockResolvedValue({ embedded: 1, pending: 0, total: 1 } as never);
  vi.spyOn(lessonsApi, "list").mockResolvedValue([]);
  vi.spyOn(companionApi, "memories").mockImplementation(async () => [...stored]);
  vi.spyOn(companionApi, "broughtBack").mockImplementation(async () => back());
  remove = vi.spyOn(companionApi, "deleteMemories").mockImplementation(async rows => {
    const same = (row: MemoryEntry) => stored.some(e => e.id === row.id && e.version === row.version);
    const deleted = rows.filter(same).map(row => row.id), left = rows.filter(row => !same(row)).map(row => row.id);
    stored = stored.filter(e => !deleted.includes(e.id));
    return { deleted, left };
  }) as never;
  keep = vi.spyOn(companionApi, "keepBroughtBack").mockImplementation(async () => {
    stored = stored.map(e => ({ ...e, brought_back: false }));
    return { kept: 2 };
  }) as never;
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); });

async function open() {
  const page = render(<MemoryList />);
  await screen.findByText("memoryPage.broughtBack");
  await waitFor(() => expect(screen.getByText("memoryPage.deleteAll")).toBeEnabled());
  return page;
}
const batch = () => screen.queryByRole("region", { name: "memoryPage.broughtBack" });
const status = () => screen.getByTestId("brought-back-status");
/** Time passes, and what it started settles. */
const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
function deleteAll() {
  vi.useFakeTimers();
  fireEvent.click(screen.getByText("memoryPage.deleteAll"));
}

describe("the batch", () => {
  it("stands apart, in full, and nowhere else in the list", async () => {
    await open();
    const shown = within(batch()!);
    for (const line of ["broughtBackHint", "broughtBackUndo", "deleteAll", "keepAll"]) expect(shown.getByText(`memoryPage.${line}`)).toBeInTheDocument();
    expect(shown.getByTestId("memory-a")).toHaveTextContent(LONG);
    expect(shown.getByTestId("memory-b")).toBeInTheDocument();
    const about = within(screen.getByTestId("memory-about"));
    expect(about.getByTestId("memory-c")).toBeInTheDocument();
    expect(about.queryByTestId("memory-a")).toBeNull();
    // A single Remove has no 10 seconds to undo, which is what the batch promises.
    expect(shown.queryByText("companion.remove")).toBeNull();
    expect(about.getByText("companion.remove")).toBeInTheDocument();
  });

  it("doesn't say that nothing is remembered while it is there, or while it can still be undone", async () => {
    stored = back();
    await open();
    expect(screen.queryByText("memoryPage.empty")).toBeNull();
    deleteAll();
    expect(screen.queryByText("memoryPage.empty")).toBeNull();
    await pass(UNDO_MS);
    expect(screen.getByText("memoryPage.empty")).toBeInTheDocument();
  });

  it("says in each language that the 10 seconds are this page's", () => {
    const here = { en: /10 seconds .* while this page is open/, zh: /在这个页面里有 10 秒/, ja: /このページを開いている間、.*10 秒/, // lang-check: allow (the app's own texts)
      es: /10 segundos .* mientras esta página esté abierta/, de: /Solange diese Seite offen ist, .* 10 Sekunden/, fr: /10 secondes .* tant que cette page est ouverte/ };
    for (const [language, says] of Object.entries(here)) expect(memoryPageMessages[language as keyof typeof here].broughtBackUndo).toMatch(says);
  });

  it("shows nothing when nothing came back, or when the server can't say", async () => {
    vi.mocked(companionApi.broughtBack).mockRejectedValue(new Error("offline"));
    render(<MemoryList />);
    expect(await within(await screen.findByTestId("memory-about")).findByTestId("memory-a")).toBeInTheDocument();
    expect(batch()).toBeNull();
  });

  it("Keep all ends it, keeps the notes, and leaves the focus in the page", async () => {
    await open();
    screen.getByText("memoryPage.keepAll").focus();
    fireEvent.click(screen.getByText("memoryPage.keepAll"));
    await waitFor(() => expect(batch()).toBeNull());
    expect(keep).toHaveBeenCalledTimes(1);
    expect(remove).not.toHaveBeenCalled();
    expect(within(screen.getByTestId("memory-about")).getByTestId("memory-a")).toBeInTheDocument();
    expect(screen.getByTestId("brought-back")).toHaveFocus();
  });
});

describe("Delete all", () => {
  it("is one click, sends nothing for 10 seconds, then each note with the version shown", async () => {
    await open();
    const shown = back();
    deleteAll();
    expect(batch()).toBeNull();
    expect(screen.queryByText(LONG)).toBeNull();                          // nor in the in-view card
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(status()).toHaveTextContent("memoryPage.deletedAll · memoryPage.undoDelete");
    await pass(UNDO_MS - 1);
    expect(remove).not.toHaveBeenCalled();
    await pass(1);
    expect(UNDO_MS).toBe(10_000);
    expect(remove).toHaveBeenCalledTimes(1);
    expect(remove).toHaveBeenCalledWith(shown);
    expect(status()).toBeEmptyDOMElement();
    expect(batch()).toBeNull();
    expect(stored.map(e => e.id)).toEqual(["c"]);
  });

  it("sends the version and the copies the page showed", async () => {
    vi.mocked(companionApi.deleteMemories).mockRestore();
    const sent = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ deleted: [], left: [] })));
    await companionApi.deleteMemories(back());
    expect(sent.mock.calls[0][0]).toMatch(/\/memory\/entries\/delete$/);
    expect(JSON.parse(sent.mock.calls[0][1]!.body as string)).toEqual({ entries: [
      { id: "a", expected_version: 3, expected_copies: 1 }, { id: "b", expected_version: 1, expected_copies: 2 }] });
  });

  it("Undo sends nothing, then or later", async () => {
    const page = await open();
    deleteAll();
    await pass(UNDO_MS - 1);
    fireEvent.click(screen.getByText("memoryPage.undoDelete"));
    expect(batch()).not.toBeNull();
    await pass(2 * UNDO_MS);
    page.unmount();
    expect(remove).not.toHaveBeenCalled();
  });

  it("leaving the page sends it at once, and once", async () => {
    const page = await open();
    deleteAll();
    page.unmount();
    expect(remove).toHaveBeenCalledTimes(1);
    await pass(2 * UNDO_MS);
    expect(remove).toHaveBeenCalledTimes(1);
  });

  it("an app that quits in the 10 seconds has deleted nothing: the batch is listed again", async () => {
    await open();
    deleteAll();
    await pass(UNDO_MS / 2);
    // Quitting ends the page without React taking it down: its events fire, its timers never do.
    window.dispatchEvent(new Event("beforeunload"));
    window.dispatchEvent(new Event("pagehide"));
    document.dispatchEvent(new Event("visibilitychange"));
    vi.clearAllTimers();
    vi.useRealTimers();
    expect(remove).not.toHaveBeenCalled();
    document.body.innerHTML = "";
    await open();
    expect(within(batch()!).getByTestId("memory-a")).toHaveTextContent(LONG);
    expect(within(batch()!).getByTestId("memory-b")).toBeInTheDocument();
  });

  it("leaves a note that changed since, and names it", async () => {
    await open();
    deleteAll();
    stored = stored.map(e => e.id === "b" ? { ...e, version: 2, brought_back: false } : e);
    await pass(UNDO_MS);
    expect(stored.map(e => e.id)).toEqual(["b", "c"]);
    expect(within(status()).getByTestId("brought-back-left")).toHaveTextContent("memoryPage.broughtBackLeftBerichte auf Deutsch");
    expect(batch()).toBeNull();
    expect(within(screen.getByTestId("memory-about")).getByTestId("memory-b")).toBeInTheDocument();
  });

  it("brings the batch back with the error when the request fails", async () => {
    remove.mockRejectedValueOnce(new ApiError("memory_version_conflict", 409));
    await open();
    deleteAll();
    await pass(UNDO_MS);
    expect(within(batch()!).getByTestId("memory-a")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("companion.conflict");
    fireEvent.click(screen.getByText("memoryPage.deleteAll"));
    expect(screen.queryByRole("alert")).toBeNull();
    await pass(UNDO_MS);
    expect(stored.map(e => e.id)).toEqual(["c"]);
  });

  it("can't be undone once it is on its way", async () => {
    let answer = (_: unknown) => {};
    remove.mockReturnValueOnce(new Promise(resolve => { answer = resolve; }));
    await open();
    deleteAll();
    await pass(UNDO_MS);
    expect(screen.queryByText("memoryPage.undoDelete")).toBeNull();
    expect(batch()).toBeNull();
    stored = [stored[2]];
    await act(async () => answer({ deleted: ["a", "b"], left: [] }));
    expect(batch()).toBeNull();
  });
});

describe("keyboard and VoiceOver", () => {
  it("reads the line in a polite region that was there before it", async () => {
    await open();
    const region = status();
    expect(region).toBeEmptyDOMElement();
    expect(region).toHaveAttribute("role", "status");
    expect(region).toHaveAttribute("aria-live", "polite");
    deleteAll();
    expect(status()).toBe(region);
    expect(within(region).getByRole("button", { name: "memoryPage.undoDelete" })).toBeInTheDocument();
  });

  it("moves the focus with the button that had it: to Undo, back to Delete all, or to the page", async () => {
    await open();
    deleteAll();                                       // WebKit gives a clicked button no focus: it is set anyway
    expect(screen.getByText("memoryPage.undoDelete")).toHaveFocus();
    fireEvent.click(screen.getByText("memoryPage.undoDelete"));
    expect(screen.getByText("memoryPage.deleteAll")).toHaveFocus();
    fireEvent.click(screen.getByText("memoryPage.deleteAll"));
    await pass(UNDO_MS);
    expect(screen.getByTestId("brought-back")).toHaveFocus();
  });

  it("takes no focus from where the user has gone meanwhile", async () => {
    await open();
    deleteAll();
    screen.getByRole("searchbox").focus();
    await pass(UNDO_MS);
    expect(screen.getByRole("searchbox")).toHaveFocus();
  });
});
