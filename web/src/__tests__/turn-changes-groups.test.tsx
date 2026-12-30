/**
 * D1 (the user's decision of 2026-12-12, like Claude Code): "Undo this turn" puts back by default only what the turn
 * certainly wrote. The box names both groups before the click: what the turn certainly wrote (ticked), and what else
 * changed in the work folder while it ran (unticked, not undone). The user can flip any; a move, `.git` or a large new
 * folder is one tick. The versions an undo replaces go to the Trash, and the box says so. A turn recorded before
 * v0.1.66 lists nothing to tick. Synthetic paths only.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { undoTurn, runCheckpoint, toast } = vi.hoisted(() => ({ undoTurn: vi.fn(), runCheckpoint: vi.fn(), toast: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { undoTurn, runCheckpoint } }));
vi.mock("../components/kit", async (orig) => ({ ...(await orig<object>()), toast }));

import { ApiError } from "../api/client";
import type { RunCheckpoint } from "../api/client.types";
import { GroupHeading, groupOf, LegacyNote, startsGroup, TieChip } from "../components/changes/ChangeTie";
import UndoTurnSheet from "../components/reply/UndoTurnSheet";
import { processMessages } from "../locales/process";
import { workbenchMessages } from "../locales/workbench";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const BOX: RunCheckpoint = {
  exists: true, changed: 3, created: 1, skipped: [], excluded: [], later: [], running: false, restored_at: null,
  conversation: false, reason: "none", legacy: false, counts: { certain: 1, changed: 3 },
  listed: {
    certain: [{ folder: "/w", path: "Reports/weekly.md", kind: "made", by: "named" }],
    changed: [{ folder: "/w", path: "Reports/history.csv", kind: "edited", by: "changed" },
              { folder: "/w", path: "sub/sync.log", kind: "edited", by: "changed" },
              { folder: "/w", path: ".git", kind: "edited", by: "changed", unit: "0:0", unit_kind: "repository" }],
  },
};

describe("the undo box", () => {
  it("names both groups before the click, only the turn's own writes ticked, and says replaced versions go to the Trash", () => {
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    expect(screen.getByTestId("undo-group-certain").textContent).toContain('process.undoGroup_certain:{"count":1}');
    expect(screen.getByTestId("undo-group-changed").textContent).toContain('process.undoGroup_changed:{"count":3}');
    expect(screen.getByTestId("undo-list-changed").textContent).toContain("sub/sync.log");
    expect(screen.getByTestId("undo-changed-note").textContent).toBe("process.undoChangedNote");
    expect(screen.getByTestId("undo-replaced-trash").textContent).toBe("process.undoReplacedTrash");
    const ticked = (group: string) => [...screen.getByTestId(`undo-list-${group}`).querySelectorAll("input")]
      .map((box) => box.checked);
    expect(ticked("certain")).toEqual([true]);
    expect(ticked("changed")).toEqual([false, false, false]);
  });

  it("with nothing flipped, sends no selection: only what the turn certainly wrote goes back", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, [], []));
  });

  it("sends an unticked own write as keep and a ticked other change as add", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    const ticks = screen.getAllByTestId("undo-tick");
    fireEvent.click(ticks[0]);                                       // the report: unticked
    fireEvent.click(ticks[2]);                                       // sub/sync.log: ticked
    expect((ticks[2] as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined,
      [{ folder: "/w", path: "Reports/weekly.md" }], [{ folder: "/w", path: "sub/sync.log" }]));
  });

  it("with nothing ticked, undoing the files alone can't be pressed", () => {
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    const button = screen.getByTestId("undo-files") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    fireEvent.click(screen.getAllByTestId("undo-tick")[0]);          // the only own write, unticked
    expect(button.disabled).toBe(true);
    fireEvent.click(screen.getAllByTestId("undo-tick")[1]);          // another change ticked
    expect(button.disabled).toBe(false);
  });

  it("a large new folder is one row with a count, unticked; ticked, it is sent as that folder", async () => {
    undoTurn.mockResolvedValue({});
    const cloned: RunCheckpoint = { ...BOX, counts: { certain: 1, changed: 1 }, listed: { certain: BOX.listed!.certain,
      changed: [{ folder: "/w", path: "clone/", kind: "made", by: "changed", count: 3220 }] } };
    render(<UndoTurnSheet runId={7} info={cloned} onClose={() => {}} />);
    const [row] = screen.getByTestId("undo-list-changed").querySelectorAll("input");
    expect(row.checked).toBe(false);
    expect(row.closest("label")!.textContent).toContain('process.undoTree:{"count":3220}');
    expect(row.closest("label")!.textContent).toContain("clone/");
    fireEvent.click(row);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, [],
      [{ folder: "/w", path: "clone/" }]));
  });

  it("a new folder with a certain row and a changed row: each row is its own tick (#1298 review)", async () => {
    undoTurn.mockResolvedValue({});
    const both: RunCheckpoint = { ...BOX, counts: { certain: 1, changed: 1 }, listed: {
      certain: [{ folder: "/w", path: "clone/", kind: "made", by: "named", count: 60 }],
      changed: [{ folder: "/w", path: "clone/", kind: "made", by: "changed", count: 70 }] } };
    render(<UndoTurnSheet runId={7} info={both} onClose={() => {}} />);
    const [mine] = screen.getByTestId("undo-list-certain").querySelectorAll("input");
    const [other] = screen.getByTestId("undo-list-changed").querySelectorAll("input");
    fireEvent.click(mine);                                           // untick the turn's own files: the other row stays
    expect([mine.checked, other.checked]).toEqual([false, false]);
    fireEvent.click(mine);
    fireEvent.click(other);                                          // tick the other program's files: the turn's stay
    expect([mine.checked, other.checked]).toEqual([true, true]);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, [],
      [{ folder: "/w", path: "clone/" }]));
  });

  it("the Files line counts what the current ticks put back, not the default", () => {
    render(<UndoTurnSheet runId={7} info={{ ...BOX, changed: 0, created: 1 }} onClose={() => {}} />);
    const line = () => screen.getByTestId("undo-files-line").textContent;
    expect(line()).toBe('process.undoFiles:{"changed":0,"created":1}');
    const ticks = screen.getAllByTestId("undo-tick");
    fireEvent.click(ticks[0]);                                       // the report (made): unticked
    fireEvent.click(ticks[1]);                                       // history.csv (edited): ticked
    fireEvent.click(ticks[2]);                                       // sync.log (edited): ticked
    expect(line()).toBe('process.undoFiles:{"changed":2,"created":0}');
    cleanup();
    const cloned: RunCheckpoint = { ...BOX, changed: 0, created: 1, counts: { certain: 1, changed: 1 },
      listed: { certain: BOX.listed!.certain, changed: [{ folder: "/w", path: "clone/", kind: "made", by: "changed", count: 3220 }] } };
    render(<UndoTurnSheet runId={7} info={cloned} onClose={() => {}} />);
    fireEvent.click(screen.getAllByTestId("undo-tick")[1]);
    expect(line()).toBe('process.undoFiles:{"changed":0,"created":3221}');
  });

  it("a move and .git are one tick each, and ticking one takes all of it", async () => {
    undoTurn.mockResolvedValue({});
    const moved: RunCheckpoint = { ...BOX, counts: { certain: 0, changed: 2 }, listed: { certain: [], changed: [
      { folder: "/w", path: "draft.txt", kind: "deleted", by: "changed", unit: "0:0", unit_kind: "move" },
      { folder: "/w", path: "final.txt", kind: "made", by: "changed", unit: "0:0", unit_kind: "move" }] } };
    render(<UndoTurnSheet runId={7} info={moved} onClose={() => {}} />);
    const [box] = screen.getAllByTestId("undo-tick");
    expect(screen.getAllByTestId("undo-tick")).toHaveLength(1);
    expect(box.closest("label")!.textContent).toContain("draft.txt → final.txt");
    expect((box as HTMLInputElement).checked).toBe(false);
    fireEvent.click(box);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, [],
      [{ folder: "/w", path: "draft.txt" }, { folder: "/w", path: "final.txt" }]));
    cleanup();
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    const git = screen.getAllByTestId("undo-tick").find((tick) => tick.dataset.unit === "repository")!;
    expect(git.closest("label")!.textContent).toContain("process.undoRepository");
  });

  it("names every file: a long group folds, and \"and N more\" opens the rest from the server, never a silent cap", async () => {
    const row = (i: number) => ({ folder: "/w", path: `logs/r${i}.log`, kind: "edited" as const, by: "changed" as const });
    const many = Array.from({ length: 12 }, (_, i) => row(i));
    const all = Array.from({ length: 230 }, (_, i) => row(i));
    runCheckpoint.mockResolvedValue({ ...BOX, listed: { certain: [], changed: all }, counts: { certain: 0, changed: 230 } });
    render(<UndoTurnSheet runId={7} info={{ ...BOX, listed: { certain: [], changed: many }, counts: { certain: 0, changed: 230 } }}
      onClose={() => {}} />);
    expect(screen.getByTestId("undo-fold-changed").textContent).toContain('process.undoShowAll:{"count":230}');
    expect(screen.getByTestId("undo-more-changed").textContent).toBe('process.undoMore:{"count":218}');
    expect(screen.queryByTestId("undo-group-certain")).toBeNull();
    fireEvent.click(screen.getByTestId("undo-more-changed"));
    await waitFor(() => expect(screen.getAllByTestId("undo-tick")).toHaveLength(230));
    expect(runCheckpoint).toHaveBeenCalledWith(7, true);
    expect(screen.queryByTestId("undo-more-changed")).toBeNull();
    expect(screen.getAllByTestId("undo-tick").some((box) => (box as HTMLInputElement).checked)).toBe(false);
  });

  it("says, after the undo, how many replaced versions are now in the Trash", async () => {
    undoTurn.mockResolvedValue({ run_id: 7, later: [], runs: [{ run_id: 7, trash: { "Reports/weekly.md": "Arslan undo weekly.md",
      "Reports/daily.log": "Arslan undo daily.log" } }] });
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('process.undoDoneTrash:{"count":2}'));
  });

  it("a files undo that answered with failures shows them and stays open, never \"done\"", async () => {
    undoTurn.mockResolvedValue({ run_id: 7, later: [], runs: [{ run_id: 7, failed: ["notes.md"],
      in_trash: { "notes.md": "/synthetic/home/.Trash/Arslan undo notes.md" }, trash: {} }] });
    const closed = vi.fn();
    render(<UndoTurnSheet runId={7} info={BOX} onClose={closed} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    const line = await screen.findByTestId("undo-not-back");
    expect(line.textContent).toContain("Arslan undo notes.md");
    expect(toast).not.toHaveBeenCalled();
    expect(closed).not.toHaveBeenCalled();
    expect(screen.getByTestId("undo-files")).toBeTruthy();
  });

  it("a turn an earlier undo left paths of says so, and stays undoable", () => {
    render(<UndoTurnSheet runId={7} info={{ ...BOX, partly: true }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-partly").textContent).toBe("process.undoPartly");
    expect(screen.getByTestId("undo-files")).toBeTruthy();
  });

  it("a path whose replaced version couldn't come back names where it is in the Trash", async () => {
    undoTurn.mockRejectedValue(new ApiError("refused", 409, { code: "files_failed", files: { runs: [{ failed: ["notes.md"],
      in_trash: { "notes.md": "/synthetic/home/.Trash/Arslan undo notes.md" } }] } }));
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    const line = await screen.findByTestId("undo-not-back");
    expect(line.textContent).toContain('notes.md (process.undoInTrash:{\\"name\\":\\"Arslan undo notes.md\\"})');
  });

  it("#1161: a path whose Trash item isn't the version checked, and one on a disk with no Trash, each say why", async () => {
    undoTurn.mockRejectedValue(new ApiError("refused", 409, { code: "files_failed", files: { runs: [{
      failed: ["notes.md", "share/a.txt"], git: "failed",
      unconfirmed: { "notes.md": "/synthetic/home/.Trash/Arslan undo notes.md", ".git": "/synthetic/home/.Trash/Arslan undo .git" },
      no_trash: ["share/a.txt"] }] } }));
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    const line = await screen.findByTestId("undo-not-back");
    expect(line.textContent).toContain('notes.md (process.undoUnconfirmed:{\\"name\\":\\"Arslan undo notes.md\\"})');
    expect(line.textContent).toContain('.git (process.undoUnconfirmed:{\\"name\\":\\"Arslan undo .git\\"})');
    expect(line.textContent).toContain("share/a.txt (process.undoNoTrash)");
    expect(line.textContent).not.toContain("process.undoInTrash");
  });

  it("an old run says its undo takes everything, with nothing to untick", () => {
    render(<UndoTurnSheet runId={7} info={{ ...BOX, legacy: true, listed: undefined, counts: undefined }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-legacy").textContent).toBe("process.undoLegacy");
    expect(screen.queryByTestId("undo-tick")).toBeNull();
  });
});

describe("the changes lists' pieces", () => {
  it("the second heading says when a file changed, never who changed it", () => {
    const p = processMessages.en as Record<string, string>;
    const w = workbenchMessages.en as Record<string, string>;
    for (const text of [w.changedH, w.by_changed, p.undoGroup_changed]) {
      expect(text).toContain("while this turn ran");
      expect(text).not.toMatch(/Arslan|wrote|this turn changed|by this turn/i);
    }
    // These lists hold files a command changed too, so neither says who wrote them.
    for (const text of [w.certainH, p.undoGroup_certain]) expect(text).not.toMatch(/certain|wrote|written/i);
  });

  it("sorts every reason into its group; an old run's paths count as before", () => {
    expect(["wrote", "named", undefined].map((by) => groupOf({ by: by as never }))).toEqual(["certain", "certain", "certain"]);
    expect(["changed", "sent"].map((by) => groupOf({ by: by as never }))).toEqual(["changed", "changed"]);   // only these two
    expect(groupOf({ by: "changed", group: "certain" })).toBe("certain");        // the server's word wins
  });

  it("gives every row its reason, none for an old run, and heads each group once", () => {
    const paths = [{ by: "named" as const }, { by: "wrote" as const }, { by: "changed" as const }, { by: "changed" as const }];
    expect(paths.map((_, i) => startsGroup(paths, i))).toEqual([true, false, true, false]);
    expect(startsGroup([{}], 0)).toBe(false);
    render(<ul><li><TieChip by="named" /><TieChip by="changed" /><TieChip /></li>
      <GroupHeading group="certain" /><GroupHeading group="changed" /><GroupHeading group="new" /></ul>);
    expect(screen.getAllByTestId("change-by").map((chip) => chip.textContent))
      .toEqual(["workbench.by_named", "workbench.by_changed"]);
    expect(screen.getByTestId("changes-group-certain").textContent).toBe("workbench.certainH");
    expect(screen.getByTestId("changes-group-changed").textContent).toContain("workbench.changedNote");
    // A new file an undo leaves has no box in the sheet, so nothing here says to tick one.
    expect(screen.getByTestId("changes-group-new").textContent).toBe("workbench.newHworkbench.newNote");
    expect(startsGroup([{ by: "changed", group: "changed" }, { by: "changed", group: "new" }], 1)).toBe(true);
    cleanup();
    render(<LegacyNote />);
    expect(screen.getByTestId("changes-legacy").textContent).toBe("workbench.legacyNote");
  });

  it.each(Object.keys(processMessages))("%s has every new string", (lang) => {
    const p = (processMessages as Record<string, Record<string, string>>)[lang];
    const w = (workbenchMessages as Record<string, Record<string, string>>)[lang];
    for (const key of ["undoLegacy", "undoReplacedTrash", "undoPartly", "undoInTrash", "undoUnconfirmed", "undoNoTrash",
      "undoRepository", "undoMove",
      "undoUnsorted", "undoGroup_certain", "undoGroup_changed", "undoChangedNote", "undoShowAll", "undoMore", "undoDoneTrash_one", "undoDoneTrash_other",
      "undoTree_other"]) {
      expect(p[key]).toBeTruthy();
    }
    expect(p.undoGroup_changed).toContain("{{count}}");
    expect(p.undoTree_other).toContain("{{count}}");
    for (const key of ["by_wrote", "by_named", "by_changed", "certainH", "changedH", "changedNote", "newH", "newNote", "legacyNote"]) {
      expect(w[key]).toBeTruthy();
    }
    for (const gone of ["by_unknown", "by_made_here", "by_sent", "notTiedH", "includedH"]) expect(w[gone]).toBeUndefined();
    for (const gone of ["undoOtherH", "undoSplit"]) expect(p[gone]).toBeUndefined();
  });
});
