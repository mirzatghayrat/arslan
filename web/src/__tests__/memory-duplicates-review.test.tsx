/** #1058 review, round 1: a duplicate or contradiction keeps the reason it would have waited for anyway, and keeping
 *  the user's own waiting write keeps its use policy. */
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) =>
    o && "a" in o ? `${key}(${o.a}|${o.b})` : o && "text" in o ? `${key}:${o.text}|${o.reason}` : key;
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});

import RememberedLine from "../components/RememberedLine";
import MemoryList from "../components/companion/MemoryList";
import { companionApi, type MemoryEntry, type MemoryProposal } from "../api/companion";
import { api } from "../api/client";
import { lessonsApi } from "../api/lessons";
import { loadPendingMemory } from "../lib/pendingMemory";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const entry = (over: Partial<MemoryEntry> = {}) => ({
  id: "e1", content: "Short answers", kind: "preference", status: "active", version: 1, revision_id: "r",
  scope: { kind: "global", id: null }, sensitivity: "normal", use_policy: "local_only", topic: null, confirmed_at: null,
  valid_from: null, review_at: null, expires_at: null, created_at: "2026-11-01T00:00:00Z", updated_at: "2026-11-01T00:00:00Z",
  sources: [], uses_this_week: 0, last_used_at: null, ...over,
}) as MemoryEntry;
const proposal = (over: Partial<MemoryProposal> = {}, candidate: Record<string, unknown> = {}) => ({
  id: 7, target_id: "e1", target_version: 1, reason: "contradicts", waits_because: null, entry: entry(),
  candidate: { content: "Long answers", kind: "preference", scope: { kind: "global", id: null }, sensitivity: "normal",
    use_policy: "local_only", ...candidate },
  ...over,
}) as unknown as MemoryProposal;

describe("the chat line", () => {
  it("says a contradiction waits, and why it would have waited anyway", () => {
    render(<RememberedLine facts={[
      { content: "Long answers", sensitive: false, status: "proposed", proposalId: 7, reason: "contradicts",
        waitsBecause: "external_seen" },
      { content: "Brief replies", sensitive: false, status: "proposed", proposalId: 8, reason: "same_as_existing" },
    ]} />);
    const lines = screen.getAllByTestId("memory-waits").map((line) => line.textContent);
    expect(lines[0]).toContain("chat.memoryWhyBoth(chat.memoryWhy_contradicts|chat.memoryWhy_external_seen)");
    expect(lines[1]).toContain("|chat.memoryWhy_same_as_existing");
  });
});

describe("keeping a waiting write", () => {
  it.each([
    [{ use_policy: "cloud_allowed" }, true],
    [{ use_policy: "local_only" }, false],
    [{ use_policy: "cloud_allowed", sensitivity: "sensitive" }, false],
  ])("the quick Keep keeps the write's own use policy (%o)", async (candidate, cloud) => {
    const sensitive = (candidate as { sensitivity?: string }).sensitivity === "sensitive";
    vi.spyOn(companionApi, "proposals").mockResolvedValue([
      proposal({ entry: entry({ sensitivity: sensitive ? "sensitive" : "normal" }) }, candidate)]);
    const resolve = vi.spyOn(companionApi, "resolveProposal").mockResolvedValue({} as never);
    vi.spyOn(api, "listMemoryProposals").mockResolvedValue([]);
    const [item] = await loadPendingMemory(((key: string) => key) as never);
    await item.accept();
    expect(resolve).toHaveBeenCalledWith(7, true, sensitive, cloud, 1);
  });

  it("the review dialog starts from the write's own use policy and shows INB2's reason on the row", async () => {
    vi.spyOn(companionApi, "memories").mockResolvedValue([entry()]);
    vi.spyOn(companionApi, "projects").mockResolvedValue([]);
    vi.spyOn(companionApi, "noticedEarlier").mockResolvedValue({ count: 0 });
    vi.spyOn(companionApi, "memoryStats").mockResolvedValue(undefined as never);
    vi.spyOn(api, "listMemoryProposals").mockResolvedValue([]);
    vi.spyOn(lessonsApi, "list").mockResolvedValue([]);
    vi.spyOn(companionApi, "proposals").mockResolvedValue([proposal({ waits_because: "external_seen" })]);
    const resolve = vi.spyOn(companionApi, "resolveProposal").mockResolvedValue({} as never);
    render(<MemoryList />);
    const block = await screen.findByTestId("memory-to-sort");
    fireEvent.click(within(block).getByRole("button", { name: /memoryPage\.toSort/ }));
    const row = await within(block).findByTestId("pending-memory-m:7");
    expect(row).toHaveTextContent("chat.memoryWhy_external_seen");
    fireEvent.click(within(row).getByText(/memoryPage\.review/));
    const cloud = (await screen.findByText("companion.cloud")).closest("label")!.querySelector("input")!;
    expect(cloud).not.toBeChecked();                           // local only, as the user wrote it
    fireEvent.click(screen.getByText("companion.confirm"));
    await waitFor(() => expect(resolve).toHaveBeenCalledWith(7, true, false, false));
  });
});
