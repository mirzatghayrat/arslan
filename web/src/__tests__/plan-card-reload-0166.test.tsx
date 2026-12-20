/**
 * v0.1.66 plan card, #1096 review: a reloaded reply reads how its run ended (`ended`), so a stopped turn shows its
 * unfinished items as not done; and a turn that kept a plan stays folded to its pill (2026-12-20).
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { runProcess } = vi.hoisted(() => ({ runProcess: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { runProcess } }));

import ProcessList, { _resetProcessCache } from "../components/reply/ProcessList";
import ReplyFooter from "../components/reply/ReplyFooter";

beforeEach(() => _resetProcessCache());
afterEach(() => { cleanup(); vi.clearAllMocks(); });

const RECORDED = (ended: string) => ({
  run_id: 9, status: "cancelled", ended, steps: 1, failed: 0, ms: 1000,
  entries: [
    { kind: "tool", tool: "update_plan", ok: true, detail: { view: "plan", items: [
      { text: "Look", status: "done" }, { text: "Fix", status: "in_progress" }] } },
    { kind: "tool", tool: "read_file", ok: true, args_summary: '{"path": "a.py"}' },
  ],
});

describe("a reloaded plan card", () => {
  it("reads `ended` from the run: a stopped turn's unfinished items are not done, never spinning", async () => {
    runProcess.mockResolvedValue(RECORDED("stopped"));
    render(<ProcessList runId={9} live={[]} />);
    expect(await screen.findByTestId("plan-stopped")).toHaveTextContent("process.stoppedNoChange");
    expect(screen.getByTestId("plan-unfinished")).toBeTruthy();
    expect(document.querySelector(".animate-spin")).toBeNull();
  });

  it("shows no stopped line for a run that finished", async () => {
    runProcess.mockResolvedValue(RECORDED("done"));
    render(<ProcessList runId={9} live={[]} />);
    await screen.findByTestId("plan-card");
    expect(screen.queryByTestId("plan-stopped")).toBeNull();
  });
});

describe("the reply's footer", () => {
  const footer = (plan: boolean) => (
    <ReplyFooter text="done" latest process={{ runId: null, entries: [
      { kind: "tool", tool: "update_plan", status: "ok", plan: [{ text: "Look", status: "in_progress" }] },
      { kind: "tool", tool: "read_file", status: "ok", argsSummary: '{"path": "a.py"}' }],
      summary: { steps: 2, failed: 0, ms: 1000, plan } }} />);

  // 2026-12-20, overturning v0.1.66's "opens with the plan card showing": a plan turn is folded to its one line too.
  it("stays folded when the turn kept a plan, says how far the plan got, and a click opens it and a second folds it", () => {
    render(footer(true));
    expect(screen.queryByTestId("plan-card")).toBeNull();
    expect(screen.getByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":0,"total":1}');
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.getByTestId("plan-card")).toBeTruthy();
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.queryByTestId("plan-card")).toBeNull();
  });

  it("stays folded for a turn with no plan", () => {
    render(footer(false));
    expect(screen.queryByTestId("process-list")).toBeNull();
  });
});
