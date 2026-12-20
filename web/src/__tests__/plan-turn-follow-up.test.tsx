/**
 * Follow-up to the one-line turn (#1419): a running plan turn shows Arslan's latest words as one line, and a reloaded plan
 * reply reads its "plan 4 of 8" only once its row is in view (not all at once when a long conversation opens).
 */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { runProcess, listMcpServers } = vi.hoisted(() => ({ runProcess: vi.fn(), listMcpServers: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { ...((await orig<{ api: object }>()).api), runProcess, listMcpServers } }));

import LiveActivity from "../components/LiveActivity";
import { _resetMcpLabels, _resetProcessCache } from "../components/reply/ProcessList";
import ReplyFooter from "../components/reply/ReplyFooter";
import { summarize } from "../lib/process";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { useCardRecords } from "../stores/cardRecords";
import { RUN, longTurn, runningSteps } from "./helpers/longTurn";
import type { ToolStep } from "../api/client.types";

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true); useCardRecords.getState().reset();
  _resetProcessCache(); _resetMcpLabels(); runProcess.mockReset(); listMcpServers.mockReset().mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const note = (text: string): ToolStep => ({ kind: "note", text, tool: "", argsSummary: "", status: "ok" });
const withNotes = (...texts: string[]) => [...runningSteps().filter((s) => s.kind !== "note"), ...texts.map(note)];

describe("a running plan turn: Arslan's latest words, one line", () => {
  it("shows only the latest note; a new one replaces the old", () => {
    const view = render(<LiveActivity steps={withNotes("First thought.", "Second thought.")} startedAt={0} runId={RUN} />);
    expect(screen.getAllByTestId("live-note")).toHaveLength(1);
    expect(screen.getByTestId("live-note")).toHaveTextContent("Second thought.");
    view.rerender(<LiveActivity steps={withNotes("First thought.", "Second thought.", "Third.")} startedAt={0} runId={RUN} />);
    expect(screen.getAllByTestId("live-note")).toHaveLength(1);
    expect(screen.getByTestId("live-note")).toHaveTextContent("Third.");
  });

  it("draws nothing when there is no note yet", () => {
    render(<LiveActivity steps={withNotes()} startedAt={0} runId={RUN} />);
    expect(screen.queryByTestId("live-note")).toBeNull();
    expect(screen.getAllByTestId("process-step")).toHaveLength(1);      // the running step is still there
  });

  it("shortens a long note to one line and keeps the whole text on hover", () => {
    const long = "word ".repeat(200).trim();
    render(<LiveActivity steps={withNotes(long)} startedAt={0} runId={RUN} />);
    const line = screen.getByTestId("live-note");
    expect(line.textContent!.length).toBeLessThan(long.length);
    expect(line.textContent!.endsWith("…")).toBe(true);
    expect(line).toHaveAttribute("title", long);
    expect(line.className).toContain("truncate");
  });

  it("is plain text: markup and markdown in the note are shown as typed", () => {
    render(<LiveActivity steps={withNotes("**bold** <img src=x onerror=alert(1)> [a](http://x)")} startedAt={0} runId={RUN} />);
    const line = screen.getByTestId("live-note");
    expect(line.querySelector("img, strong, a, b")).toBeNull();
    expect(line.textContent).toBe("**bold** <img src=x onerror=alert(1)> [a](http://x)");
  });

  it("a waiting card keeps its step row beside the note", () => {
    useCardRecords.setState({ records: { w1: { callId: "w1", seq: 1, stepKey: `${RUN}/call:99`, conversationId: "c1", title: "Run", placedAt: "step", turn: 0 } as never } });
    render(<LiveActivity steps={withNotes("Waiting on you.")} startedAt={0} runId={RUN} />);
    expect(screen.getByTestId("live-note")).toBeTruthy();
    expect(document.querySelector(`[data-testid="process-step"][data-step-key="${RUN}/call:99"]`)).not.toBeNull();
  });
});

describe("a reloaded plan reply reads its progress when its row is in view", () => {
  let observers: { cb: (h: { isIntersecting: boolean }[]) => void; disconnected: boolean }[];
  const stubObserver = () => {
    observers = [];
    vi.stubGlobal("IntersectionObserver", class {
      rec: (typeof observers)[number];
      constructor(cb: never) { this.rec = { cb, disconnected: false }; observers.push(this.rec); }
      observe() {} unobserve() {} takeRecords() { return []; }
      disconnect() { this.rec.disconnected = true; }
    });
  };
  const recorded = () => ({ run_id: RUN, status: "recorded", ended: "done", entries: longTurn().map((e) => e.kind === "note"
    ? { kind: "note", text: e.text } : { kind: "tool", tool: e.tool, ok: e.status === "ok", call: e.call,
      ...(e.plan ? { detail: { view: "plan", items: e.plan } } : {}) }) });
  const reply = (runId: number, plan = true) => <ReplyFooter key={runId} text="done" latest
    process={{ runId, entries: [], summary: { ...summarize(longTurn(), 1000), plan } }} />;
  const flush = () => act(async () => { await Promise.resolve(); await Promise.resolve(); });

  it("fetches nothing until the row is in view, then once", async () => {
    stubObserver(); runProcess.mockResolvedValue(recorded());
    render(reply(RUN));
    await flush();
    expect(runProcess).not.toHaveBeenCalled();
    await act(async () => { observers[0].cb([{ isIntersecting: false }]); });
    expect(runProcess).not.toHaveBeenCalled();
    await act(async () => { observers[0].cb([{ isIntersecting: true }]); });
    await flush();
    expect(runProcess).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":4,"total":8}');
  });

  it("20 plan replies open with no request; only the ones scrolled to are fetched", async () => {
    stubObserver(); runProcess.mockResolvedValue(recorded());
    render(<>{Array.from({ length: 20 }, (_, i) => reply(100 + i))}</>);
    await flush();
    expect(runProcess).not.toHaveBeenCalled();
    await act(async () => { observers[3].cb([{ isIntersecting: true }]); });
    await flush();
    expect(runProcess).toHaveBeenCalledTimes(1);
  });

  it("without IntersectionObserver it reads at once, as before", async () => {
    vi.stubGlobal("IntersectionObserver", undefined); runProcess.mockResolvedValue(recorded());
    render(reply(RUN));
    await flush();
    expect(runProcess).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("pill-plan")).toBeTruthy();
  });

  it("a failed read shows no plan words and no error", async () => {
    vi.stubGlobal("IntersectionObserver", undefined); runProcess.mockRejectedValue(new Error("down"));
    render(reply(RUN));
    await flush();
    expect(screen.queryByTestId("pill-plan")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("reply-footer")).toBeTruthy();
  });

  it("a reply without a plan makes no request, in view or not", async () => {
    stubObserver(); runProcess.mockResolvedValue(recorded());
    render(reply(RUN, false));
    await flush();
    expect(observers).toHaveLength(0);
    expect(runProcess).not.toHaveBeenCalled();
  });

  it("a reply still in memory uses its own steps and asks for nothing", async () => {
    stubObserver();
    const entries = longTurn();
    render(<ReplyFooter text="done" latest process={{ runId: RUN, entries, summary: summarize(entries, 1000) }} />);
    await flush();
    expect(screen.getByTestId("pill-plan")).toHaveTextContent('process.planOf:{"done":4,"total":8}');
    expect(runProcess).not.toHaveBeenCalled();
    expect(observers).toHaveLength(0);
  });
});
