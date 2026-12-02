/**
 * v0.1.66 (the user's decision of 2026-12-02): "Undo this turn" puts back everything that changed while the turn ran.
 * The box names both groups before the click: what the turn certainly wrote, and what else changed in the work folder
 * while it ran, every row ticked. The user can untick any; a move or `.git` is one tick. The versions an undo replaces
 * go to the Trash, and the box says so. A turn recorded before v0.1.66 lists nothing to untick. Synthetic paths only.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { undoTurn, toast } = vi.hoisted(() => ({ undoTurn: vi.fn(), toast: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { undoTurn } }));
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
  it("names both groups before the click, every row ticked, and says the replaced versions go to the Trash", () => {
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    expect(screen.getByTestId("undo-group-certain").textContent).toContain('process.undoGroup_certain:{"count":1}');
    expect(screen.getByTestId("undo-group-changed").textContent).toContain('process.undoGroup_changed:{"count":3}');
    expect(screen.getByTestId("undo-list-changed").textContent).toContain("sub/sync.log");
    expect(screen.getByTestId("undo-changed-note").textContent).toBe("process.undoChangedNote");
    expect(screen.getByTestId("undo-replaced-trash").textContent).toBe("process.undoReplacedTrash");
    expect(screen.getAllByTestId("undo-tick").every((box) => (box as HTMLInputElement).checked)).toBe(true);
  });

  it("with nothing unticked, sends nothing to keep: everything goes back", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, []));
  });

  it("sends what the user unticked, in either group", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    const ticks = screen.getAllByTestId("undo-tick");
    fireEvent.click(ticks[0]);                                       // the report
    fireEvent.click(ticks[2]);                                       // sub/sync.log
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined,
      [{ folder: "/w", path: "Reports/weekly.md" }, { folder: "/w", path: "sub/sync.log" }]));
  });

  it("a move and .git are one tick each, and unticking one keeps all of it", async () => {
    undoTurn.mockResolvedValue({});
    const moved: RunCheckpoint = { ...BOX, counts: { certain: 0, changed: 2 }, listed: { certain: [], changed: [
      { folder: "/w", path: "draft.txt", kind: "deleted", by: "changed", unit: "0:0", unit_kind: "move" },
      { folder: "/w", path: "final.txt", kind: "made", by: "changed", unit: "0:0", unit_kind: "move" }] } };
    render(<UndoTurnSheet runId={7} info={moved} onClose={() => {}} />);
    const [box] = screen.getAllByTestId("undo-tick");
    expect(screen.getAllByTestId("undo-tick")).toHaveLength(1);
    expect(box.closest("label")!.textContent).toContain("draft.txt → final.txt");
    fireEvent.click(box);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined,
      [{ folder: "/w", path: "draft.txt" }, { folder: "/w", path: "final.txt" }]));
    cleanup();
    render(<UndoTurnSheet runId={7} info={BOX} onClose={() => {}} />);
    const git = screen.getAllByTestId("undo-tick").find((tick) => tick.dataset.unit === "repository")!;
    expect(git.closest("label")!.textContent).toContain("process.undoRepository");
  });

  it("folds a long group and counts what the server didn't name", () => {
    const many = Array.from({ length: 12 }, (_, i) => ({ folder: "/w", path: `logs/r${i}.log`, kind: "edited" as const,
      by: "changed" as const }));
    render(<UndoTurnSheet runId={7} info={{ ...BOX, listed: { certain: [], changed: many }, counts: { certain: 0, changed: 230 } }}
      onClose={() => {}} />);
    expect(screen.getByTestId("undo-fold-changed").textContent).toContain('process.undoShowAll:{"count":230}');
    expect(screen.getByTestId("undo-list-changed").textContent).toContain('workbench.morePaths:{"count":218}');
    expect(screen.queryByTestId("undo-group-certain")).toBeNull();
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

  it("an old run says its undo takes everything, with nothing to untick", () => {
    render(<UndoTurnSheet runId={7} info={{ ...BOX, legacy: true, listed: undefined, counts: undefined }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-legacy").textContent).toBe("process.undoLegacy");
    expect(screen.queryByTestId("undo-tick")).toBeNull();
  });
});

describe("the changes lists' pieces", () => {
  it("sorts every reason into its group; an old run's paths count as before", () => {
    expect(["wrote", "named", "sent", undefined].map((by) => groupOf({ by: by as never }))).toEqual(
      ["certain", "certain", "certain", "certain"]);
    expect(groupOf({ by: "changed" })).toBe("changed");
    expect(groupOf({ by: "changed", group: "certain" })).toBe("certain");        // the server's word wins
  });

  it("gives every row its reason, none for an old run, and heads each group once", () => {
    const paths = [{ by: "named" as const }, { by: "wrote" as const }, { by: "changed" as const }, { by: "changed" as const }];
    expect(paths.map((_, i) => startsGroup(paths, i))).toEqual([true, false, true, false]);
    expect(startsGroup([{}], 0)).toBe(false);
    render(<ul><li><TieChip by="named" /><TieChip by="changed" /><TieChip /></li>
      <GroupHeading group="certain" /><GroupHeading group="changed" /></ul>);
    expect(screen.getAllByTestId("change-by").map((chip) => chip.textContent))
      .toEqual(["workbench.by_named", "workbench.by_changed"]);
    expect(screen.getByTestId("changes-group-certain").textContent).toBe("workbench.certainH");
    expect(screen.getByTestId("changes-group-changed").textContent).toContain("workbench.changedNote");
    cleanup();
    render(<LegacyNote />);
    expect(screen.getByTestId("changes-legacy").textContent).toBe("workbench.legacyNote");
  });

  it.each(Object.keys(processMessages))("%s has every new string", (lang) => {
    const p = (processMessages as Record<string, Record<string, string>>)[lang];
    const w = (workbenchMessages as Record<string, Record<string, string>>)[lang];
    for (const key of ["undoLegacy", "undoReplacedTrash", "undoPartly", "undoInTrash", "undoRepository", "undoMove",
      "undoUnsorted", "undoGroup_certain", "undoGroup_changed", "undoChangedNote", "undoShowAll"]) {
      expect(p[key]).toBeTruthy();
    }
    expect(p.undoGroup_changed).toContain("{{count}}");
    for (const key of ["by_wrote", "by_named", "by_sent", "by_changed", "certainH", "changedH", "changedNote", "legacyNote"]) {
      expect(w[key]).toBeTruthy();
    }
    for (const gone of ["by_unknown", "by_made_here", "notTiedH", "includedH"]) expect(w[gone]).toBeUndefined();
    for (const gone of ["undoOtherH", "undoSplit"]) expect(p[gone]).toBeUndefined();
  });
});
