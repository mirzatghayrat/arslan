/**
 * What an undo may touch, as the sheet says it (spec 8.8): a file that only has another name now is named with the old
 * one and is never a tick; a saved file that not only Arslan's tools changed is named with what happens to it; a new
 * file they didn't make is listed without a box; and with nothing saved there is no "Undo files", one line instead.
 */
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { undoTurn, runCheckpoint } = vi.hoisted(() => ({ undoTurn: vi.fn(), runCheckpoint: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { undoTurn, runCheckpoint } }));

import type { RunCheckpoint } from "../api/client.types";
import { UndoResultHost, useUndoResult } from "../components/reply/UndoResult";
import UndoTurnSheet from "../components/reply/UndoTurnSheet";
import { processMessages } from "../locales/process";

afterEach(() => { cleanup(); vi.clearAllMocks(); useUndoResult.setState({ shown: null, tries: {} }); });

const BOX: RunCheckpoint = {
  exists: true, saved: true, changed: 1, created: 0, skipped: [], excluded: [], later: [], running: false,
  restored_at: null, conversation: false, reason: "none", legacy: false, counts: { certain: 1, changed: 0, new: 0 },
  listed: { certain: [{ folder: "/w", path: "a.md", kind: "edited", by: "wrote" }], changed: [], new: [] },
};
const made = (path: string, more = {}) => ({ folder: "/w", path, kind: "made" as const, by: "changed" as const, ...more });
const NOTHING = { renamed: [], maybe: [], over: [] };
const kept = (kind: keyof typeof NOTHING, path: string, from: string | null, more = {}): Partial<RunCheckpoint> => ({
  kept: { ...NOTHING, [kind]: [{ folder: "/w", path, from, ...more }] },
  kept_counts: { renamed: 0, maybe: 0, over: 0, [kind]: 1 } });
/** A line's text without the marks that keep a file name's own direction (isolate). */
const text = (id: string) => screen.getByTestId(id).textContent!.replace(/[\u2066-\u2069]/g, "");
const open = (info: RunCheckpoint) => render(<><UndoTurnSheet runId={7} info={info} onClose={vi.fn()} /><UndoResultHost /></>);

describe("before the click", () => {
  it.each(["renamed", "maybe", "over"] as const)("names a file (%s) with where it came from, and no tick", (kind) => {
    open({ ...BOX, ...kept(kind, "settings.txt", ".env") });
    expect(text(`undo-held-${kind}`)).toContain(`process.undoHeld_${kind}:`);
    // "was" only where it certainly is that file
    const said = `process.${kind === "renamed" ? "undoWas" : "undoFrom"}:{"name":"settings.txt","from":".env"}`;
    expect(text(`undo-held-${kind}`)).toContain(JSON.stringify(said).slice(1, -1));
    expect(screen.getAllByTestId("undo-tick")).toHaveLength(1);              // a.md's alone
  });

  it("names a saved file that a command, too, changed; not once it's unticked: then it stays", () => {
    open({ ...BOX, ...kept("over", "a.md", null) });
    expect(text("undo-held-over")).toBe('process.undoHeld_over:{"names":"a.md","count":1}');
    expect(text("undo-group-certain")).toContain('process.undoGroup_certain:{"count":1}');
    fireEvent.click(screen.getByTestId("undo-tick"));
    expect(screen.queryByTestId("undo-held-over")).toBeNull();
    expect(text("undo-group-certain")).toContain('process.undoGroup_certain:{"count":0}');      // what will be undone
    expect((screen.getByTestId("undo-files") as HTMLButtonElement).disabled).toBe(true);
  });

  it("names one that isn't ticked at first only once it is, and counts only what it names", () => {
    const over = [{ folder: "/w", path: "a.md", from: null },
      { folder: "/w", path: "log.txt", from: null, waits: true }];
    open({ ...BOX, kept: { ...NOTHING, over }, kept_counts: { renamed: 0, maybe: 0, over: 1 },
      counts: { certain: 1, changed: 1, new: 0 },
      listed: { ...BOX.listed!, changed: [{ folder: "/w", path: "log.txt", kind: "edited", by: "changed" }] } });
    expect(text("undo-held-over")).toBe('process.undoHeld_over:{"names":"a.md","count":1}');
    fireEvent.click(screen.getAllByTestId("undo-tick")[1]);
    expect(text("undo-held-over")).toBe('process.undoHeld_over:{"names":"a.md, log.txt","count":2}');
  });

  it("says how many there are when the server cut the names, from the start and after a tick", () => {
    const over = [...Array.from({ length: 200 }, (_, n) => ({ folder: "/w", path: `f${n}.md`, from: null })),
      { folder: "/w", path: "log.txt", from: null, waits: true }];
    open({ ...BOX, kept: { ...NOTHING, over }, kept_counts: { renamed: 0, maybe: 0, over: 250 },
      counts: { certain: 1, changed: 1, new: 0 }, listed: { ...BOX.listed!,
        certain: over.slice(0, 200).map(({ folder, path }) => ({ folder, path, kind: "edited", by: "changed" })),
        changed: [{ folder: "/w", path: "log.txt", kind: "edited", by: "changed" }] } });
    expect(text("undo-held-over")).toContain('"count":250}');
    expect(text("undo-held-over-more")).toBe('process.undoMore:{"count":242}');
    fireEvent.click(screen.getAllByTestId("undo-tick")[200]);
    expect(text("undo-held-over")).toContain('"count":251}');
  });

  it("names what a tick replaces through a later turn's move, at another path than its own", () => {
    const over = [{ folder: "/w", path: "b.txt", from: null, waits: true, tick: "a.txt" }];
    open({ ...BOX, kept: { ...NOTHING, over }, kept_counts: { renamed: 0, maybe: 0, over: 0 },
      counts: { certain: 1, changed: 1, new: 0 },
      listed: { ...BOX.listed!, changed: [{ folder: "/w", path: "a.txt", kind: "edited", by: "changed" }] } });
    expect(screen.queryByTestId("undo-held-over")).toBeNull();
    fireEvent.click(screen.getAllByTestId("undo-tick")[1]);
    expect(text("undo-held-over")).toBe('process.undoHeld_over:{"names":"b.txt","count":1}');
  });

  it("goes on naming it when undoing a later turn does it, which no tick here stops", () => {
    open({ ...BOX, ...kept("over", "a.md", null, { later: true }) });
    fireEvent.click(screen.getByTestId("undo-tick"));
    expect(text("undo-held-over")).toContain("a.md");
  });

  it("lists a new file of unknown origin without a box to tick, a large new folder with its count", () => {
    open({ ...BOX, counts: { certain: 1, changed: 0, new: 2 },
      listed: { ...BOX.listed!, new: [made("clone/", { count: 60 }), made("made.txt")] } });
    const group = screen.getByTestId("undo-group-new");
    expect(text("undo-group-new")).toContain('process.undoGroup_new:{"count":2}');
    expect(text("undo-group-new")).toContain('process.undoTree:{"count":60}');
    expect(group.textContent).toContain("made.txt");
    expect(screen.getByTestId("undo-new-note").textContent).toBe("process.undoNewNote");
    expect(within(group).queryAllByRole("checkbox")).toHaveLength(0);
  });

  it("with only such files there is no Undo files, and the conversation can go alone", async () => {
    undoTurn.mockResolvedValue({ conversation: { conversation_id: "c", history: [] } });
    open({ ...BOX, changed: 0, conversation: true, expires_at: "2026-12-29T10:00:00",
      counts: { certain: 0, changed: 0, new: 1 }, listed: { certain: [], changed: [], new: [made("x")] } });
    for (const id of ["undo-files", "undo-both", "undo-until"]) expect(screen.queryByTestId(id)).toBeNull();
    expect(text("undo-group-new")).toContain("x");
    fireEvent.click(screen.getByTestId("undo-conversation"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "conversation", undefined, [], []));
  });

  it("with only unticked changes the button waits for a tick", () => {
    open({ ...BOX, changed: 0, conversation: true, counts: { certain: 0, changed: 1, new: 0 },
      listed: { certain: [], changed: [{ folder: "/w", path: "b.md", kind: "edited", by: "changed" }], new: [] } });
    const button = screen.getByTestId("undo-files") as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.queryByTestId("undo-conversation")).toBeNull();
    fireEvent.click(screen.getByTestId("undo-tick"));
    expect(button.disabled).toBe(false);
  });

  it("with no folder saved there is no Undo files, and one line says so with the reason", () => {
    open({ ...BOX, saved: false, skipped: [{ path: "/w", reason: "too_large" }], conversation: true });
    expect(screen.queryByTestId("undo-files")).toBeNull();
    expect(screen.queryByTestId("undo-both")).toBeNull();
    expect(screen.getByTestId("undo-conversation")).toBeTruthy();
    expect(text("undo-nothing-saved")).toBe('process.undoNothingSaved:{"names":"/w (process.undoSkip_too_large)","count":1}');
    expect(screen.queryByTestId("undo-skipped")).toBeNull();                 // not said twice
  });
});

describe("after it", () => {
  it("says which saved file it couldn't put back but still has; not one an earlier turn's undo then put back", async () => {
    undoTurn.mockResolvedValue({ run_id: 7, later: [8], runs: [
      { run_id: 8, user_changed: ["b.md"], again: ["b.md"] },
      { run_id: 7, restored: ["b.md"], user_changed: ["a.md", "new.md"], again: ["a.md"] }] });
    open(BOX);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => screen.getByTestId("undo-stayed"));
    expect(text("undo-kept-again")).toBe('process.undoKept_again:{"names":"a.md","count":1}');
    expect(text("undo-kept-changed")).toBe('process.undoKept_changed:{"names":"new.md","count":1}');
  });

  it("says again what it left, and which version in the Trash may be the only copy", async () => {
    undoTurn.mockResolvedValue({ run_id: 7, later: [], runs: [{ run_id: 7, restored: ["config.txt"], trash: { "config.txt": "T config.txt" },
      held: [{ path: "settings.txt", from: ".env", renamed: true }, { path: "out.txt", from: ".env", renamed: false }],
      only_copy: { "T config.txt": "dist/.env", "T b.txt": null } }] });
    open(BOX);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => screen.getByTestId("undo-stayed"));
    expect(text("undo-kept-renamed")).toContain("settings.txt");
    expect(text("undo-kept-maybe-only")).toContain("out.txt");
    expect(text("undo-only-copy")).toContain("T config.txt");
    expect(text("undo-only-copy")).toContain("dist/.env");
    expect(text("undo-only-copy")).toMatch(/, T b\.txt"/);
  });
});

it("every language has the words, with the places for the names", () => {
  for (const [lang, all] of Object.entries(processMessages)) {
    const words = all as Record<string, string>;
    for (const key of ["undoHeld_renamed", "undoHeld_maybe", "undoHeld_over", "undoOnlyCopy", "undoNothingSaved",
      "undoKept_again"]) {
      expect(words[key], `${lang} ${key}`).toContain("{{names}}");
    }
    for (const key of ["undoGone", "undoChangedName"]) expect(words[key], `${lang} ${key}`).toContain("{{name}}");
    for (const key of ["undoWas", "undoFrom"]) expect(words[key], `${lang} ${key}`).toMatch(/{{name}}.*{{from}}/);
    for (const key of ["undoGroup_certain", "undoGroup_new", "undoHeld_over"]) expect(words[key], `${lang} ${key}`).toContain("{{count}}");
    expect(words.undoNewNote, lang).toBeTruthy();
  }
});
