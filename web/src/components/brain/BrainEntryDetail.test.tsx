import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../api/client", () => {
  class ApiError extends Error {
    status: number;
    constructor(m: string, s: number) { super(m); this.status = s; }
  }
  return { ApiError, api: { getBrainEntry: vi.fn() } };
});

import BrainEntryDetail from "./BrainEntryDetail";
import { api } from "../../api/client";

const m = api as unknown as Record<string, ReturnType<typeof vi.fn>>;

const LEAF = (kind: string, ref: string) => ({
  kind, ref, label: "notes.md", provenance: null, confidence: null,
  usage_count: 0, last_used_at: null, last_used_ref: null, value: 1,
}) as never;

const ENTRY = (over: Record<string, unknown> = {}) => ({
  kind: "material", ref: "material:coll:1:notes.md", label: "notes.md", provenance: "fed",
  confidence: null, excerpt: "住在北京", usage_count: 3, last_used_at: null,
  last_used_ref: null, valid_from: null, superseded_by: null,
  provenance_record: null, ...over,
});

beforeEach(() => { vi.clearAllMocks(); m.getBrainEntry.mockResolvedValue(ENTRY()); });

describe("BrainEntryDetail", () => {
  it("shows a material's excerpt, where it came from and how often it was used", async () => {
    render(<BrainEntryDetail leaf={LEAF("material", "material:coll:1:notes.md")} onClose={() => {}} />);
    expect(await screen.findByText("住在北京")).toBeTruthy();
    expect(m.getBrainEntry).toHaveBeenCalledWith("material", "material:coll:1:notes.md");
    expect(screen.getByText(/^fed/)).toBeTruthy();
  });

  it("v0.1.66: the memory-only parts left with the graph (no undo supersede, no superseded line)", async () => {
    m.getBrainEntry.mockResolvedValue(ENTRY({ superseded_by: 9, provenance_record: { stale: true }, sensitive: true }));
    render(<BrainEntryDetail leaf={LEAF("material", "material:coll:1:notes.md")} onClose={() => {}} />);
    await screen.findByText("住在北京");
    for (const id of ["undo-supersede", "entry-superseded", "stale-note", "entry-sensitive", "provenance-record"]) {
      expect(screen.queryByTestId(id)).toBeNull();
    }
  });

  it("🔴 a deleted material says so instead of loading forever", async () => {
    // Before this, both "still loading" and "gone" were the same null state and the panel showed loading… forever.
    const { ApiError } = await import("../../api/client");
    m.getBrainEntry.mockRejectedValue(
      new (ApiError as unknown as new (m: string, s: number) => Error)("not found", 404));
    render(<BrainEntryDetail leaf={LEAF("material", "material:coll:1:gone.md")} onClose={() => {}} />);
    expect((await screen.findByTestId("entry-load-error")).textContent).toContain("brain.entry_gone");
  });
});
