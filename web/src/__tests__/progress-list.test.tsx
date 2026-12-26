/** The progress page's list (components/progress/ProgressList.tsx): it says what the server answered and nothing more. All data is made up. */
import { useState } from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ProgressCounts, ProgressDays, ProgressList as Listing, ProgressModel, ProgressRow, ProgressState } from "../api/progress.types";
import ProgressList, { type Only } from "../components/progress/ProgressList";
import { costWords, reasonWords, span } from "../components/progress/parts";
import type { ProgressListView } from "../hooks/useProgress";
import i18n from "../i18n";
import { progressPageMessages } from "../locales/progressPage";

const TODAY = "2026-12-22";
const at = (day: string) => `${day}T09:00:00Z`;
const back = (n: number) => `2026-12-${String(22 - n).padStart(2, "0")}`;
let id = 0;
const row = (over: Partial<ProgressRow> = {}): ProgressRow => ({
  run_id: ++id, conversation_id: "conv-x", title: `Task ${id}`, state: "done", crashed: false, reason: null, origin: "chat", day: TODAY,
  started_at: at(over.day ?? TODAY), ended_at: at(over.day ?? TODAY), duration_ms: 690_000, usd: 0.31, usd_known: 0.31, cost: "known", sub_sessions: 0, ...over,
});
const count = (rows: ProgressRow[]): ProgressCounts => {
  const n = (state: ProgressState) => rows.filter((r) => r.state === state).length;
  return { tasks: rows.length, done: n("done"), stopped: n("stopped"), failed: n("failed"), ended: n("ended"), running: n("running"), waiting: n("waiting"),
    usd: rows.reduce((sum, r) => sum + (r.usd ?? 0), 0), cost_unknown: rows.filter((r) => r.cost === "unknown").length };
};
function listing(rows: ProgressRow[], days: ProgressDays = 7, over: Partial<Listing> = {}): Listing {
  const names = Array.from({ length: days }, (_, i) => new Date(Date.UTC(2026, 11, 22 - (days - 1 - i))).toISOString().slice(0, 10));
  return {
    days, from: names[0], today: TODAY, waiting: [], rows, rows_total: rows.length,
    totals: { ...count(rows), usd_partial: 0, not_in_tasks: { usd: 0, calls: 0, unknown: 0 } },
    by_model: [], by_day: names.map((day) => ({ day, ...count(rows.filter((r) => r.day === day)) })),
    left_out: { side_chats: { usd: 0, calls: 0, unknown: 0, runs: 0 } }, ...over,
  };
}
const onOpenRun = vi.fn(), onOpenConversation = vi.fn(), onDays = vi.fn(), reload = vi.fn();
function show(list: Listing | null, view: Partial<ProgressListView> = {}) {
  const days = list?.days ?? 7;
  const Shown = () => { const [only, onOnly] = useState<Only>("all"); return <ProgressList days={days} onDays={onDays} only={only} onOnly={onOnly} onOpenRun={onOpenRun} onOpenConversation={onOpenConversation}
    view={{ status: list ? "ready" : "loading", list, empty: false, stale: false, error: null, reload, ...view } as ProgressListView} />; };
  return render(<Shown />);
}

beforeEach(async () => {
  vi.useFakeTimers({ now: new Date("2026-12-22T09:06:00Z"), toFake: ["Date"] });
  await i18n.changeLanguage("en");
});
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); });

describe("what each model took", () => {
  const model = (name: string, over: Partial<ProgressModel> = {}): ProgressModel => ({ provider: "acme", model: name, tokens: 1_200_000, estimated: false, usd: 3.1, unknown: 0, ...over });
  const withModels = (models: ProgressModel[]) => show(listing([row()], 7, { by_model: models }));
  const line = () => within(screen.getByTestId("progress-models")).getAllByRole("listitem").map((li) => [...li.children].map((x) => x.textContent).join(" "));

  it("says its tokens and its cost, as sure as they are, in the server's order", () => {
    withModels([model("large"), model("small", { tokens: 900, estimated: true, usd: 0.02, unknown: 2 }), model("own", { tokens: 50_000, usd: 0, unknown: 4 })]);
    expect(line()).toEqual(["large 1.2M tokens $3.10", "small about 900 tokens at least $0.02", "own 50k tokens Price unknown"]);
  });

  it("a free model costs $0, and one name from two providers says which", () => {
    withModels([model("twin", { usd: 1 }), model("twin", { provider: "local", usd: 0 })]);
    expect(line()).toEqual(["twin (acme) 1.2M tokens $1.00", "twin (local) 1.2M tokens $0"]);
  });

  it("a model that wasn't recorded is said so, with its cost still in the line", () => {
    withModels([model("large"), model("", { provider: null, model: null, usd: 0, unknown: 1 }), model("", { model: null, usd: 0.1 })]);
    expect(line().slice(1)).toEqual(["Model not recorded 1.2M tokens Price unknown", "Model not recorded (acme) 1.2M tokens $0.10"]);
  });

  it("keeps to three, the rest behind the end of the line", () => {
    const { unmount } = withModels(["a", "b", "c", "d"].map((name) => model(name)));
    expect(line().map((x) => x[0]), "one more is as short as saying so").toEqual(["a", "b", "c", "d"]);
    unmount();
    withModels(["a", "b", "c", "d", "e"].map((name) => model(name)));
    expect(line()).toHaveLength(4);
    fireEvent.click(screen.getByRole("button", { name: "2 more models" }));
    expect(line().map((x) => x[0])).toEqual(["a", "b", "c", "d", "e"]);
  });

  it("isn't there while the server doesn't say, or has none", () => {
    const { unmount } = show(listing([row()]));
    expect(screen.queryByTestId("progress-models")).toBeNull();
    unmount();
    withModels([]);
    expect(screen.queryByTestId("progress-models")).toBeNull();
  });
});

describe("which tasks", () => {
  const names = () => screen.queryAllByTestId(/^progress-row-/).map((r) => r.querySelector(".truncate")!.textContent);
  const press = (name: RegExp) => fireEvent.click(within(screen.getByTestId("progress-only")).getByRole("button", { name }));

  it("shows the failed ones or the scheduled ones, older ones unfolded under their day, and all again", () => {
    show(listing([row({ title: "Fine" }), row({ title: "Broke", state: "failed" }), row({ title: "Mail", origin: "scheduled", day: back(1) }),
      row({ title: "Broke before", state: "failed", origin: "scheduled", day: back(4) })]));
    const squares = screen.getByTestId("progress-chart").innerHTML;
    press(/^Failed\s*2$/);
    expect(names()).toEqual(["Broke", "Broke before"]);
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Today", "Fri, Dec 18"]);
    expect(screen.getByTestId("progress-chart").innerHTML).toBe(squares);
    expect(screen.getByTestId("progress-totals")).toHaveTextContent(/^4\s*tasks/);
    press(/^Scheduled\s*2$/);
    expect(names()).toEqual(["Mail", "Broke before"]);
    press(/^All$/);
    expect(names()).toEqual(["Fine", "Broke", "Mail"]);
  });

  it("offers only what there is, and nothing when neither is there", () => {
    const { unmount } = show(listing([row(), row({ origin: "scheduled" })]));
    expect(within(screen.getByTestId("progress-only")).getAllByRole("button").map((b) => b.textContent)).toEqual(["All", "Scheduled1"]);
    unmount();
    show(listing([row(), row({ state: "stopped" })]));
    expect(screen.queryByTestId("progress-only")).toBeNull();
  });
});

describe("a row", () => {
  it("says why it stopped or failed, how long it took and what it cost, and opens its task", () => {
    const failed = row({ title: "Rename photos", state: "failed", reason: { code: "provider", detail: "rate", text: "raw words" }, usd: 0.09 });
    show(listing([failed]));
    const button = screen.getByTestId(`progress-row-${failed.run_id}`);
    expect(button).toHaveTextContent("Rename photos");
    expect(button).toHaveTextContent("The model provider is limiting requests");
    expect(button).not.toHaveTextContent("raw words");
    expect(button).toHaveTextContent("$0.09");
    fireEvent.click(button);
    expect(onOpenRun).toHaveBeenCalledWith(failed.run_id);
  });

  it("shows time so far and no cost while it runs", () => {
    const running = row({ state: "running", ended_at: null, duration_ms: null, usd: null, usd_known: 0, cost: "running" });
    show(listing([running]));
    const button = screen.getByTestId(`progress-row-${running.run_id}`);
    expect(button).toHaveTextContent("6 min so far");
    expect(button.textContent).not.toMatch(/\$|unknown/i);
  });

  it("never shows an unknown price as zero, nor a missing title as an empty line", () => {
    const hidden = row({ title: null, usd: null, usd_known: 0, cost: "unknown", duration_ms: null });
    show(listing([hidden]));
    const button = screen.getByTestId(`progress-row-${hidden.run_id}`);
    expect(button).toHaveTextContent("Title not shown");
    expect(button).toHaveTextContent("Price unknown");
    expect(button.textContent).not.toContain("$0");
  });

  it("falls back to the kind of reason when it has no words for the detail", () => {
    const w = (key: string) => (progressPageMessages.en as Record<string, string>)[key] ?? `MISSING ${key}`;
    expect(reasonWords({ state: "stopped", reason: { code: "limit", detail: "new_limit", text: null } }, w)).toBe("It reached its limit");
    expect(reasonWords({ state: "failed", reason: { code: "provider", detail: "new_kind", text: null } }, w)).toBe("The model provider had an error");
    expect(reasonWords({ state: "ended", reason: null }, w)).toBe("How it ended was not recorded");
    for (const code of ["user", "interrupted", "blocked", "broke_off", "error"] as const) {
      expect(reasonWords({ state: "stopped", reason: { code, detail: null, text: null } }, w)).not.toContain("MISSING");
    }
    expect(costWords({ cost: "known", usd: 0, usd_known: 0 }, w)).toBe("$0");
  });
});

describe("what waits", () => {
  it("names the question and only leads to its conversation", () => {
    show(listing([row()], 7, { waiting: [{ call_id: "c1", run_id: 9, conversation_id: "conv-c", sub_session_id: null, title: "Clean up", ask: "Delete 14 files",
      ask_kind: "destructive", since: "2026-12-22T09:02:00Z", expires_at: null, more: 1, day: TODAY }] }));
    const block = screen.getByTestId("progress-waiting");
    expect(block).toHaveTextContent("Delete 14 files, 1 more question after it, waiting for 4 min");
    const buttons = within(block).getAllByRole("button");
    expect(buttons).toHaveLength(1);
    fireEvent.click(buttons[0]);
    expect(onOpenConversation).toHaveBeenCalledWith("conv-c");
  });

  it("is not there when nothing waits", () => {
    show(listing([row()]));
    expect(screen.queryByTestId("progress-waiting")).toBeNull();
  });
});

describe("the totals", () => {
  it("say at least when a price is unknown, and count each kind of ending", () => {
    const rows = [row(), row({ state: "stopped", reason: { code: "user", detail: null, text: null }, usd: null, usd_known: 0.12, cost: "unknown" }), row({ state: "ended" })];
    const list = listing(rows);
    list.totals.usd_partial = 0.12;
    show(list);
    const totals = screen.getByTestId("progress-totals");
    expect(totals).toHaveTextContent("3tasks");
    expect(totals).toHaveTextContent("1 stopped");
    expect(totals).toHaveTextContent("1 ended, outcome not recorded");
    expect(totals).not.toHaveTextContent("failed");
    expect(totals).toHaveTextContent("At least $0.74, 1 with no known price");
  });

  it("mention what is left out only when there is some", () => {
    const { unmount } = show(listing([row()]));
    expect(screen.queryByText(/Side chats/)).toBeNull();
    unmount();
    const list = listing([row()], 7, { left_out: { side_chats: { usd: 0.05, calls: 3, unknown: 1, runs: 3 } } });
    list.totals.not_in_tasks = { usd: 0.02, calls: 1, unknown: 0 };
    show(list);
    expect(screen.getByText("Side chats are not listed: 3, at least $0.05")).toBeInTheDocument();
    expect(screen.getByText("1 model call belongs to no task here: $0.02")).toBeInTheDocument();
  });
});

describe("the days", () => {
  it("draw one column a day and one square a task, also for tasks the list was cut before", () => {
    const list = listing([row(), row({ day: back(3) })], 7, { rows_total: 4 });
    list.by_day[0] = { ...list.by_day[0], tasks: 2, done: 2 };
    show(list);
    const columns = screen.getByTestId("progress-chart").children;
    expect(columns).toHaveLength(7);
    expect(columns[0].querySelectorAll("[data-state]")).toHaveLength(2);
    expect(columns[1].querySelectorAll("[data-state]")).toHaveLength(0);
    expect(columns[6].querySelectorAll("[data-state=done]")).toHaveLength(1);
    expect(screen.getByText("The newest 2 of 4 tasks are listed.")).toBeInTheDocument();
  });

  it("keep a crowded day short and say how many more there are", () => {
    show(listing(Array.from({ length: 40 }, () => row())));
    const today = screen.getByTestId("progress-chart").children[6];
    expect(today.querySelectorAll("[data-state]")).toHaveLength(12);
    expect(today).toHaveTextContent("+28");
  });

  it("fold what is older than yesterday behind one line", () => {
    const old = row({ day: back(4), title: "Old one" });
    show(listing([row({ title: "New one" }), row({ day: back(1), title: "Yesterday's" }), old]));
    expect(screen.getByText("New one")).toBeInTheDocument();
    expect(screen.getByText("Yesterday's")).toBeInTheDocument();
    expect(screen.queryByText("Old one")).toBeNull();
    const fold = screen.getByRole("button", { name: "1 earlier task" });
    expect(fold).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(fold);
    expect(screen.getByText("Old one")).toBeInTheDocument();
  });

  it("fold 30 days by week, Monday to Sunday, with each week's own counts", () => {
    // 2026-12-22 is a Tuesday: the 20th is the Sunday before, the 14th that week's Monday.
    show(listing([row({ day: back(2) }), row({ day: back(8), state: "failed", usd: null, cost: "unknown", usd_known: 0.1 }), row({ day: back(9) })], 30));
    const weeks = screen.getAllByRole("button", { expanded: false });
    expect(weeks).toHaveLength(2);
    expect(weeks[0]).toHaveTextContent(/Dec 14\s–\s20/);
    expect(weeks[0]).toHaveTextContent("2 tasks");
    expect(weeks[0]).toHaveTextContent("1 failed");
    expect(weeks[0]).toHaveTextContent("at least $0.41");
    expect(weeks[1]).toHaveTextContent("1 task");
  });
});

describe("the page's other states", () => {
  it("says it is empty, loading, failed or out of date", () => {
    const empty = show(listing([]), { empty: true });
    expect(screen.getByText("Nothing in the last 7 days")).toBeInTheDocument();
    empty.unmount();
    const loading = show(null);
    expect(screen.getByRole("status")).toHaveTextContent("Loading");
    loading.unmount();
    const failed = show(null, { status: "error" } as Partial<ProgressListView>);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reload).toHaveBeenCalledTimes(1);
    failed.unmount();
    show(listing([row({ title: "Still here" })]), { stale: true });
    expect(screen.getByText(/Not up to date/)).toBeInTheDocument();
    expect(screen.getByText("Still here")).toBeInTheDocument();
  });

  it("switches between 7 and 30 days", () => {
    show(listing([row()]));
    expect(screen.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "30 days" }));
    expect(onDays).toHaveBeenCalledWith(30);
  });
});

describe("the words", () => {
  it("are there in all six languages, with the same values to fill in", () => {
    const slots = (text: string) => (text.match(/{{\w+}}/g) ?? []).sort().join();
    for (const [lang, messages] of Object.entries(progressPageMessages)) {
      expect(Object.keys(messages), lang).toEqual(Object.keys(progressPageMessages.en));
      for (const [key, text] of Object.entries(messages)) expect(slots(text), `${lang}.${key}`).toBe(slots(progressPageMessages.en[key]));
    }
  });

  it("write a length of time in the user's language", () => {
    expect(span(41_000, "en")).toBe("41 sec");
    expect(span(690_000, "zh")).toBe("12 分钟");
    expect(span(3_780_000, "en")).toBe("1 hr 3 min");
    expect(span(3_599_000, "en")).toBe("1 hr");
  });
});
