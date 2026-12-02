/**
 * v0.1.66 (the user's decision of 2026-12-02): a turn's changes come in two groups, the turn's own and what changed
 * while it ran without being tied to it. The undo sheet puts back only the first unless the user picks paths from the
 * second, one by one or all at once, and says plainly they may be another program's work. A turn recorded before
 * v0.1.66 says its list is everything that changed in the folder. Synthetic paths only.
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
import { isTurns, LegacyNote, NotTiedHeading, TieChip } from "../components/changes/ChangeTie";
import UndoTurnSheet from "../components/reply/UndoTurnSheet";
import { processMessages } from "../locales/process";
import { workbenchMessages } from "../locales/workbench";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const OTHERS: RunCheckpoint = {
  exists: true, changed: 1, created: 1, skipped: [], excluded: [], later: [], running: false, restored_at: null,
  conversation: false, reason: "none", legacy: false, other_count: 2,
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

  it("an old run says its undo takes everything, with nothing to pick", () => {
    render(<UndoTurnSheet runId={7} info={{ ...OTHERS, legacy: true }} onClose={() => {}} />);
    expect(screen.getByTestId("undo-legacy").textContent).toBe("process.undoLegacy");
    expect(screen.queryByTestId("undo-others")).toBeNull();
  });
});

describe("the changes lists' pieces", () => {
  it("tells the turn's own from the rest; an old run's paths count as before", () => {
    expect(["wrote", "named", "made_here", undefined].map((by) => isTurns({ by: by as never }))).toEqual([true, true, true, true]);
    expect(["other_run", "unknown"].map((by) => isTurns({ by: by as never }))).toEqual([false, false]);
  });

  it("gives every row its evidence and how sure it is (the audit's mock), none for an old run, and heads the rest", () => {
    render(<ul><li><TieChip by="named" /><TieChip by="wrote" /><TieChip by="unknown" /><TieChip /></li><NotTiedHeading /></ul>);
    expect(screen.getAllByTestId("change-by").map((chip) => chip.textContent))
      .toEqual(["workbench.by_named", "workbench.by_wrote", "workbench.by_unknown"]);
    expect(screen.getByTestId("changes-not-tied").textContent).toContain("workbench.notTiedH");
    cleanup();
    render(<LegacyNote />);
    expect(screen.getByTestId("changes-legacy").textContent).toBe("workbench.legacyNote");
  });

  it.each(Object.keys(processMessages))("%s has every new string", (lang) => {
    const p = (processMessages as Record<string, Record<string, string>>)[lang];
    const w = (workbenchMessages as Record<string, Record<string, string>>)[lang];
    for (const key of ["undoLegacy", "undoOtherH", "undoOtherNote", "undoOtherAll", "undoOtherNone", "undoReplacedTrash", "undoPartly", "undoInTrash",
      "undoRepository", "undoMove"]) {
      expect(p[key]).toBeTruthy();
    }
    expect(p.undoOtherH).toContain("{{count}}");
    for (const key of ["by_wrote", "by_named", "by_made_here", "by_other_run", "by_unknown", "notTiedH", "notTiedNote",
      "legacyNote"]) expect(w[key]).toBeTruthy();
  });
});
