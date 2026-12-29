/** The Memory page's search, order and numbers cover every entry, not the newest hundred. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) => (o && "count" in o ? `${key}:${o.count}` : key);
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});

import MemoryList from "../components/companion/MemoryList";
import { companionApi, type MemoryEntry } from "../api/companion";
import { lessonsApi } from "../api/lessons";

const entry = (id: string, over: Partial<MemoryEntry> = {}): MemoryEntry => ({
  id, content: `Note ${id}`, kind: "preference", status: "active", version: 1, revision_id: "r", scope: { kind: "global", id: null },
  sensitivity: "normal", use_policy: "cloud_allowed", topic: null, confirmed_at: null, valid_from: null, review_at: null, expires_at: null,
  created_at: "2026-10-01T00:00:00Z", updated_at: "2026-10-01T00:00:00Z", sources: [], uses_this_week: 0, last_used_at: null, ...over,
} as MemoryEntry);

let stored: MemoryEntry[];
let broken: number | null;
beforeEach(() => {
  broken = null;
  stored = Array.from({ length: 250 }, (_, i) => entry(String(i)));
  stored[240] = entry("tea", { content: "Weak tea, please", last_used_at: "2026-12-01T00:00:00Z" });
  stored[245] = entry("gone", { status: "superseded" as MemoryEntry["status"] });
  vi.spyOn(companionApi, "memories").mockImplementation(async (offset = 0) => {
    if (offset === broken) throw new Error("offline");
    return stored.slice(offset, offset + 100);
  });
  vi.spyOn(companionApi, "projects").mockResolvedValue([]);
  vi.spyOn(companionApi, "proposals").mockResolvedValue([]);
  vi.spyOn(companionApi, "broughtBack").mockResolvedValue([]);
  vi.spyOn(companionApi, "inView").mockResolvedValue([]);
  vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
  vi.spyOn(companionApi, "memoryStats").mockRejectedValue(new Error("not asked here"));
  vi.spyOn(lessonsApi, "list").mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const rows = () => within(screen.getByTestId("memory-about")).queryAllByText(/^(Note|Weak)/).map((el) => el.textContent);
const search = (text: string) => fireEvent.change(screen.getByRole("searchbox"), { target: { value: text } });

describe("the whole memory list", () => {
  it("counts every entry, and puts the last used first however old it is", async () => {
    render(<MemoryList />);
    expect(await screen.findByText(/memoryPage\.showAll:249 /)).toBeInTheDocument();
    expect(screen.getByText("memoryPage.notInUse:1")).toBeInTheDocument();
    expect(rows()[0]).toBe("Weak tea, please");
    expect(screen.queryByText("companion.loadMore")).toBeNull();
    // Each part starts with the last entry of the one before; the first is read once more to see that nothing moved.
    expect(vi.mocked(companionApi.memories).mock.calls).toEqual([[], [99], [198], []]);
  });

  it("finds an entry older than the newest hundred", async () => {
    stored[240].last_used_at = null;
    render(<MemoryList />);
    await screen.findByText(/memoryPage\.showAll:249 /);
    expect(rows()).not.toContain("Weak tea, please");
    search("weak TEA");
    expect(rows()).toEqual(["Weak tea, please"]);
  });

  const DURING: [string, () => void][] = [
    ["edited in a part not read yet", () => { const [row] = stored.splice(230, 1); stored.unshift({ ...row, version: 2 }); }],
    ["added", () => { stored.unshift(entry("added")); }],
    ["forgotten in a part already read", () => { stored.splice(50, 1); }],
    ["added while another is forgotten", () => { stored.splice(50, 1); stored.unshift(entry("added")); }],
  ];
  it.each(DURING)("holds each entry once when one is %s while the list is being read", async (_name, happens) => {
    const read = vi.mocked(companionApi.memories).getMockImplementation()!;
    let asked = 0;
    vi.mocked(companionApi.memories).mockImplementation(async (offset) => { if (++asked === 3) happens(); return read(offset); });
    render(<MemoryList />);
    fireEvent.click(await screen.findByText(/memoryPage\.showAll:/));
    const live = stored.filter((row) => row.status === "active").map((row) => row.content).sort();
    expect(rows().sort()).toEqual(live);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("gives no total for a list that never holds still", async () => {
    let n = 0;
    vi.mocked(companionApi.memories).mockImplementation(async (offset = 0) => {
      stored.unshift(entry(`busy-${n++}`));
      return stored.slice(offset, offset + 100);
    });
    render(<MemoryList />);
    expect(await screen.findByText(/memoryPage\.showAll:\d+\+ /)).toBeInTheDocument();
    expect(n).toBeLessThan(12);
  });

  it("says nothing is found only once the whole list is there", async () => {
    let go = () => {};
    const read = vi.mocked(companionApi.memories).getMockImplementation()!;
    vi.mocked(companionApi.memories).mockImplementation(async (offset) => {
      if (offset === 198) await new Promise<void>((done) => { go = done; });
      return read(offset);
    });
    render(<MemoryList />);
    await waitFor(() => expect(companionApi.memories).toHaveBeenCalledWith(198));
    search("weak tea");
    expect(screen.getByText("companion.loading")).toBeInTheDocument();
    expect(screen.queryByText("memoryPage.noMatches")).toBeNull();
    go();
    await waitFor(() => expect(rows()).toEqual(["Weak tea, please"]));
  });

  it("says so when a part can't be read, keeps what it has, and reads the rest when asked", async () => {
    broken = 198;
    render(<MemoryList />);
    expect(await screen.findByRole("alert")).toHaveTextContent("brain.read_failed");
    expect(screen.getByText(/memoryPage\.showAll:199\+ /)).toBeInTheDocument();                // not a total it doesn't know
    search("weak tea");
    expect(rows()).toEqual([]);
    expect(screen.getByText("companion.loadedSearch")).toBeInTheDocument();
    broken = null;
    fireEvent.click(screen.getByText("companion.loadMore"));
    await waitFor(() => expect(rows()).toEqual(["Weak tea, please"]));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText("companion.loadMore")).toBeNull();
  });
});
