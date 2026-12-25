/**
 * INB7-c4c (v0.1.64): Progress keeps its two full records at its foot, what Arslan did in Mac apps and the judgments, each its own
 * collapsed row (the user, 2026-11-02).
 */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../api/client", async (importOriginal) => ({ ...(await importOriginal<typeof import("../api/client")>()), request }));

// The records are at the foot of the new page (v0.1.68); its tasks are progress-run.test.tsx's.
vi.mock("../api/progress", () => ({ progressApi: { list: () => new Promise(() => {}), run: () => new Promise(() => {}) } }));

import ActivityView from "../components/ActivityView";
import { useActivityStore } from "../stores/activityStore";

const iso = (minute: number) => `2026-09-21T10:${String(minute).padStart(2, "0")}:00Z`;
const TRACE = [
  { at: iso(1), app: "Notes", op: "set_value", outcome: "ok", target: "Body", typed_chars: 9, conversation: "chat-a", run_id: 11 },
  { at: iso(2), app: "Notes", op: "click", outcome: "ok", target: "Save", conversation: "chat-a", run_id: 11 },
];
const JUDGMENTS = [
  { id: 1, point: "project.progress", mode: "shadow", verdict: false, probability: 0.2, latency_ms: 400, outcome: "declined",
    conversation_id: "chat-a", created_at: iso(3) },
  { id: 2, point: "memory.worth", mode: "active", verdict: null, probability: null, latency_ms: 2000, outcome: null,
    conversation_id: "chat-a", created_at: iso(4) },
];
const waiting = { count: 0, conversations: [], projects: [], scheduled: [], loaded: true };
beforeEach(async () => {
  await i18n.changeLanguage("en");
  useActivityStore.setState({ pickedRunId: null, scroll: {} });
  request.mockImplementation((path: string) => Promise.resolve(
    path.startsWith("/hands/trace") ? { entries: TRACE } : path.startsWith("/judgments") ? { items: JUDGMENTS } : { items: [], entries: [] }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the two records at the page's foot (the user, 2026-11-02: kept on Progress, each its own collapsed row)", () => {
  const read = () => request.mock.calls.map(([p]) => String(p)).filter((p) => p.startsWith("/hands/trace") || p.startsWith("/judgments"));

  it("are two titled rows, both collapsed, and read nothing until opened", async () => {
    render(<ActivityView waiting={waiting} />);
    await screen.findByTestId("activity-hands-records");
    const hands = screen.getByTestId("activity-hands-records"), judged = screen.getByTestId("activity-judgment-records");
    expect(hands).toHaveTextContent("Mac app actions (last 7 days)");
    expect(judged).toHaveTextContent("Judgment log");
    expect([hands.getAttribute("aria-expanded"), judged.getAttribute("aria-expanded")]).toEqual(["false", "false"]);
    expect(screen.queryByTestId("hands-trace")).toBeNull();
    expect(screen.queryByTestId("judgments-card")).toBeNull();
    expect(read()).toEqual([]);
  });

  it("each opens on its own and reads only its own list", async () => {
    render(<ActivityView waiting={waiting} />);
    await screen.findByTestId("activity-hands-records");
    fireEvent.click(screen.getByTestId("activity-hands-records"));
    expect(await screen.findByTestId("hands-trace")).toBeTruthy();
    expect(screen.queryByTestId("judgments-card")).toBeNull();
    expect(read()).toEqual(["/hands/trace?days=7&limit=100"]);
    expect(within(screen.getByTestId("hands-trace")).queryByRole("heading")).toBeNull();   // the row's title is the one title
    fireEvent.click(screen.getByTestId("activity-judgment-records"));
    expect(await screen.findByTestId("judgments-card")).toBeTruthy();
    expect(read()).toEqual(["/hands/trace?days=7&limit=100", "/judgments?limit=20"]);
    expect(within(screen.getByTestId("judgments-card")).queryByRole("heading")).toBeNull();
    fireEvent.click(screen.getByTestId("activity-hands-records"));                     // folds again; the other stays open
    expect(screen.queryByTestId("hands-trace")).toBeNull();
    expect(screen.getByTestId("judgments-card")).toBeTruthy();
  });

  it("an opened row with nothing recorded says so", async () => {
    request.mockImplementation((path: string) => Promise.resolve(
      path.startsWith("/hands/trace") ? { entries: [] } : path.startsWith("/judgments") ? { items: [] } : { items: [], entries: [] }));
    render(<ActivityView waiting={waiting} />);
    await screen.findByTestId("activity-hands-records");
    fireEvent.click(screen.getByTestId("activity-hands-records"));
    fireEvent.click(screen.getByTestId("activity-judgment-records"));
    expect(await screen.findAllByText("Nothing recorded yet.")).toHaveLength(2);
  });
});
