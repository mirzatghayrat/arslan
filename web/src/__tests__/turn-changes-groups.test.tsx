/**
 * v0.1.66 (the user's rule of 2026-12-02, #1094 design v5.1): a turn's changes come in three groups, kept apart in
 * words: certainly written by the turn, included because they changed where its commands worked, and not tied to it.
 * The undo sheet puts back the first two, names each included file before the click, and takes the third only when
 * the user picks paths, one by one or all at once, saying plainly they may be another program's work. A turn recorded
 * before v0.1.66 says its list is everything that changed in the folder. Synthetic paths only.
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
import { GroupHeading, groupOf, isTurns, LegacyNote, startsGroup, TieChip } from "../components/changes/ChangeTie";
import UndoTurnSheet from "../components/reply/UndoTurnSheet";
import { processMessages } from "../locales/process";
import { workbenchMessages } from "../locales/workbench";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const OTHERS: RunCheckpoint = {
  exists: true, changed: 1, created: 1, skipped: [], excluded: [], later: [], running: false, restored_at: null,
  conversation: false, reason: "none", legacy: false, other_count: 2, certain: 1, included_count: 1,
  included: [{ folder: "/w", path: "Reports/daily.log", kind: "edited", by: "in_command_folder" }],
  other: [{ folder: "/w", path: "logs/history.log", kind: "edited", by: "unknown" },
          { folder: "/w", path: "snap.json", kind: "edited", by: "other_run" }],
};

describe("the undo sheet", () => {
  it("puts back the turn's own by default and says plainly what the other group may be", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={OTHERS} onClose={() => {}} />);
    expect(screen.getByTestId("undo-others-risk").textContent).toBe("process.undoOtherNote");
    expect(screen.getByTestId("undo-replaced-trash").textContent).toBe("process.undoReplacedTrash");
    expect(screen.getAllByTestId("undo-other").every((box) => !(box as HTMLInputElement).checked)).toBe(true);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, []));
  });

  it("sends the paths the user picked, one by one or all", async () => {
    undoTurn.mockResolvedValue({});
    render(<UndoTurnSheet runId={7} info={OTHERS} onClose={() => {}} />);
    fireEvent.click(screen.getAllByTestId("undo-other")[1]);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined, [{ folder: "/w", path: "snap.json" }]));
    cleanup();
    render(<UndoTurnSheet runId={7} info={OTHERS} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-others-all"));
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenLastCalledWith(7, "files", undefined,
      [{ folder: "/w", path: "logs/history.log" }, { folder: "/w", path: "snap.json" }]));
  });

  it("a turn an earlier undo left paths of says so, and stays undoable", () => {
    render(<UndoTurnSheet runId={7} info={{ ...OTHERS, partly: true, changed: 0, created: 0 }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-partly").textContent).toBe("process.undoPartly");
    expect(screen.getByTestId("undo-files")).toBeTruthy();
  });

  it("a path whose replaced version couldn't come back names where it is in the Trash", async () => {
    undoTurn.mockRejectedValue(new ApiError("refused", 409, { code: "files_failed", files: { runs: [{ failed: ["notes.md"],
      in_trash: { "notes.md": "/synthetic/home/.Trash/Arslan undo notes.md" } }] } }));
    render(<UndoTurnSheet runId={7} info={OTHERS} onClose={() => {}} />);
    fireEvent.click(screen.getByTestId("undo-files"));
    const line = await screen.findByTestId("undo-not-back");
    expect(line.textContent).toContain('notes.md (process.undoInTrash:{\\"name\\":\\"Arslan undo notes.md\\"})');
  });

  it("a change of several paths is one tick and sends all of them", async () => {
    undoTurn.mockResolvedValue({});
    const moved: RunCheckpoint = { ...OTHERS, other_count: 2, other: [
      { folder: "/w", path: "draft.txt", kind: "deleted", by: "unknown", unit: "0:0", unit_kind: "move" },
      { folder: "/w", path: "final.txt", kind: "made", by: "unknown", unit: "0:0", unit_kind: "move" }] };
    render(<UndoTurnSheet runId={7} info={moved} onClose={() => {}} />);
    const [box] = screen.getAllByTestId("undo-other");
    expect(screen.getAllByTestId("undo-other")).toHaveLength(1);
    expect(box.closest("label")!.textContent).toContain("draft.txt → final.txt");
    fireEvent.click(box);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(undoTurn).toHaveBeenCalledWith(7, "files", undefined,
      [{ folder: "/w", path: "draft.txt" }, { folder: "/w", path: "final.txt" }]));
  });

  it("names each included file and its reason before the click, folded when long", () => {
    render(<UndoTurnSheet runId={7} info={OTHERS} onClose={() => {}} />);
    expect(screen.getByTestId("undo-split").textContent).toBe('process.undoSplit:{"certain":1,"count":1}');
    expect(screen.getByTestId("undo-included").textContent).toContain("Reports/daily.log");
    expect(screen.getByTestId("undo-included-by").dataset.by).toBe("in_command_folder");
    expect(screen.queryByTestId("undo-included-fold")).toBeNull();
    expect(screen.getByTestId("undo-included-note").textContent).toBe("process.undoIncludedNote");
    cleanup();
    const many = Array.from({ length: 12 }, (_, i) => ({ folder: "/w", path: `Reports/r${i}.csv`, kind: "edited" as const,
      by: "in_command_folder" as const }));
    render(<UndoTurnSheet runId={7} info={{ ...OTHERS, included: many, included_count: 230 }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-included-fold").textContent).toContain('process.undoIncludedShow:{"count":230}');
    expect(screen.getAllByTestId("undo-included-by")).toHaveLength(12);
    cleanup();
    render(<UndoTurnSheet runId={7} info={{ ...OTHERS, included: [], included_count: 0 }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-split").textContent).toBe('process.undoSplitCertain:{"certain":1}');
  });

  it("a folder that couldn't be sorted is one tick, named so", () => {
    const unsorted: RunCheckpoint = { ...OTHERS, other_count: 2, other: [
      { folder: "/w", path: ".git/index", kind: "edited", by: "unsorted", unit: "0:0", unit_kind: "unsorted" },
      { folder: "/w", path: "notes.md", kind: "edited", by: "unsorted", unit: "0:0", unit_kind: "unsorted" }] };
    render(<UndoTurnSheet runId={7} info={unsorted} onClose={() => {}} />);
    const [box] = screen.getAllByTestId("undo-other");
    expect(screen.getAllByTestId("undo-other")).toHaveLength(1);
    expect(box.closest("label")!.textContent).toContain("process.undoUnsorted");
    expect(box.closest("label")!.textContent).toContain(".git, notes.md");
  });

  it("an old run says its undo takes everything, with nothing to pick", () => {
    render(<UndoTurnSheet runId={7} info={{ ...OTHERS, legacy: true }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-legacy").textContent).toBe("process.undoLegacy");
    expect(screen.queryByTestId("undo-others")).toBeNull();
    expect(screen.queryByTestId("undo-split")).toBeNull();
  });
});

describe("the changes lists' pieces", () => {
  it("sorts every reason into its group; an old run's paths count as before", () => {
    expect(["wrote", "named", "sent", undefined].map((by) => groupOf({ by: by as never }))).toEqual(
      ["certain", "certain", "certain", "certain"]);
    expect(["in_command_folder", "in_named_folder", "named_maybe", "extracted", "made_during", "move", "repository",
      "in_repository_folder"].map((by) => groupOf({ by: by as never }))).toEqual(Array(8).fill("included"));
    expect(["other_run", "unknown", "unsorted"].map((by) => isTurns({ by: by as never }))).toEqual([false, false, false]);
    expect(groupOf({ by: "unknown", group: "included" })).toBe("included");          // the server's word wins
  });

  it("gives every row its reason, none for an old run, and heads each group once", () => {
    const paths = [{ by: "named" as const }, { by: "wrote" as const }, { by: "in_command_folder" as const },
      { by: "unknown" as const }];
    expect(paths.map((_, i) => startsGroup(paths, i))).toEqual([true, false, true, true]);
    expect(startsGroup([{}], 0)).toBe(false);
    render(<ul><li><TieChip by="named" /><TieChip by="in_command_folder" /><TieChip by="unknown" /><TieChip /></li>
      <GroupHeading group="certain" /><GroupHeading group="included" /><GroupHeading group="unrelated" /></ul>);
    expect(screen.getAllByTestId("change-by").map((chip) => chip.textContent))
      .toEqual(["workbench.by_named", "workbench.by_in_command_folder", "workbench.by_unknown"]);
    expect(screen.getByTestId("changes-group-certain").textContent).toBe("workbench.certainH");
    expect(screen.getByTestId("changes-group-included").textContent).toContain("workbench.includedNote");
    expect(screen.getByTestId("changes-group-unrelated").textContent).toContain("workbench.notTiedH");
    cleanup();
    render(<LegacyNote />);
    expect(screen.getByTestId("changes-legacy").textContent).toBe("workbench.legacyNote");
  });

  it.each(Object.keys(processMessages))("%s has every new string", (lang) => {
    const p = (processMessages as Record<string, Record<string, string>>)[lang];
    const w = (workbenchMessages as Record<string, Record<string, string>>)[lang];
    for (const key of ["undoLegacy", "undoOtherH", "undoOtherNote", "undoOtherAll", "undoOtherNone", "undoReplacedTrash", "undoPartly", "undoInTrash",
      "undoRepository", "undoMove", "undoSplit", "undoSplitCertain", "undoIncludedShow", "undoIncludedNote", "undoUnsorted"]) {
      expect(p[key]).toBeTruthy();
    }
    expect(p.undoOtherH).toContain("{{count}}");
    expect(p.undoSplit).toContain("{{certain}}");
    expect(p.undoSplit).toContain("{{count}}");
    for (const by of ["wrote", "named", "sent", "in_command_folder", "in_named_folder", "named_maybe", "extracted",
      "made_during", "move", "repository", "in_repository_folder", "other_run", "unknown", "unsorted"]) {
      expect(w[`by_${by}`]).toBeTruthy();
    }
    for (const key of ["certainH", "includedH", "includedNote", "notTiedH", "notTiedNote", "legacyNote"]) expect(w[key]).toBeTruthy();
    expect(w.by_made_here).toBeUndefined();
  });
});
