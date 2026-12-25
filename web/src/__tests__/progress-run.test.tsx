/** One task on the progress page, and the page itself (components/progress/ProgressRun.tsx, ActivityView.tsx). All data is made up. */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { runCheckpoint, runProcess, getRun, list, runOne } = vi.hoisted(() => ({ runCheckpoint: vi.fn(), runProcess: vi.fn(), getRun: vi.fn(), list: vi.fn(), runOne: vi.fn() }));
vi.mock("../api/client", async (original) => {
  const real = await original<typeof import("../api/client")>();
  return { ...real, api: { ...real.api, runCheckpoint, runProcess, getRun, listScheduledTasks: () => Promise.resolve([{ id: 7, name: "Morning mail" }]) } };
});
vi.mock("../api/progress", () => ({ progressApi: { list, run: runOne } }));

import type { ProgressMoment, ProgressRunDetail, ProgressUndo } from "../api/progress.types";
import ActivityView from "../components/ActivityView";
import ProgressRun from "../components/progress/ProgressRun";
import { costWords, reasonOwnWords } from "../components/progress/parts";
import type { ProgressRunView } from "../hooks/useProgress";
import i18n from "../i18n";
import { progressTaskMessages } from "../locales/progressTask";
import { useActivityStore } from "../stores/activityStore";
import { useWorkbench } from "../stores/workbenchStore";

const none = { count: 0, items: [] as never[] };
const undo = (over: Partial<ProgressUndo> = {}): ProgressUndo => ({ run_id: 5, sub_session_id: null, state: "kept", undone: false, kept_until: "2026-12-29T09:00:00Z",
  expired_since: null, excluded: [], skipped: [], ...over });
const change = (path: string, over = {}) => ({ run_id: 5, folder: "/work", path, kind: "edited" as const, ...over });
const task = (over: Partial<ProgressRunDetail> = {}): ProgressRunDetail => ({
  run_id: 5, conversation_id: "conv-a", title: "Sort the invoices", state: "done", crashed: false, reason: null, origin: "chat", day: "2026-12-22",
  started_at: "2026-12-22T09:00:00Z", ended_at: "2026-12-22T09:11:00Z", duration_ms: 660_000, usd: 0.31, usd_known: 0.31, cost: "known", sub_sessions: 0,
  time: { total_ms: 660_000, working_ms: 647_000, waiting_ms: 13_000, waits: [{ from_ms: 60_000, to_ms: 73_000 }], failures: [{ at_ms: 660_000 }] },
  made: { total: 0, items: [] },
  changed: { complete: true, created: none, edited: none, deleted: none, no_copy: none, trashed: none, outside: { ...none, sandbox_off: false } },
  undo: [undo()], moments: [{ kind: "start", at: "2026-12-22T09:00:00Z" }, { kind: "end", at: "2026-12-22T09:11:00Z", state: "done" }], moments_total: 2,
  steps: { recorded: true, total: 16, failed: 1 }, usage: [], usd_helpers: { usd: 0, calls: 0, unknown: 0 }, ...over,
});
const onBack = vi.fn(), onOpenConversation = vi.fn(), onOpenFile = vi.fn(), reload = vi.fn();
const show = (run: ProgressRunDetail | null, view: Partial<ProgressRunView> = {}) => render(<ProgressRun onBack={onBack} onOpenConversation={onOpenConversation} onOpenFile={onOpenFile}
  view={{ status: run ? "ready" : "loading", run, crashed: run?.crashed ?? false, stale: false, error: null, reload, ...view }} />);
const moment = (one: ProgressMoment) => { show(task({ moments: [one], moments_total: 1 })); return screen.getByTestId("progress-moments"); };

beforeEach(async () => {
  vi.useFakeTimers({ now: new Date("2026-12-22T10:00:00Z"), toFake: ["Date"] });
  await i18n.changeLanguage("en");
  useActivityStore.setState({ pickedRunId: null, pickedRun: null, scroll: {} });
  runProcess.mockResolvedValue({ run_id: 5, status: "completed", entries: [] });
});
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); });

describe("its full record", () => {
  const dto = (status: string) => ({ steps: [], artifacts: [], run: { id: 5, conversation_id: "conv-a", status, user_message: "Sort the invoices", task_tokens: 0 } });

  it.each([["done", "chat", "completed"], ["failed", "chat", "failed"], ["stopped", "phone", "cancelled"], ["failed", "scheduled", "failed"], ["ended", "job", "interrupted"],
    ["done", "summary", "completed"]] as const)("opens from a task that is %s, started by %s, with its export, and reads the task again when it closes", async (state, origin, status) => {
    getRun.mockResolvedValue(dto(status));
    show(task({ state, origin }));
    fireEvent.click(screen.getByRole("button", { name: "Full record" }));
    const dialog = await screen.findByTestId("progress-record");
    expect(await within(dialog).findByTestId("run-replay")).toHaveTextContent("Sort the invoices");
    expect(getRun).toHaveBeenCalledWith(5);
    expect(within(dialog).getByRole("button", { name: /Markdown|\.md|MD/i })).toBeInTheDocument();
    expect(reload).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(screen.queryByTestId("progress-record")).toBeNull();
    expect(reload).toHaveBeenCalledOnce();
  });
});

describe("the head", () => {
  it("says the outcome, the time and the cost in a sentence, and draws the waits and the failures", () => {
    show(task());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Sort the invoices");
    expect(screen.getByRole("heading", { level: 1 })).toHaveFocus();
    expect(screen.getByTestId("progress-said")).toHaveTextContent(/^Done\. Started today at .+, took 11 min, cost \$0\.31\.$/);
    const time = screen.getByTestId("progress-time");
    expect(time).toHaveTextContent("11 min working, 13 sec waiting for you, 1 step failed");
    expect(time.querySelectorAll("[data-part=wait]")).toHaveLength(1);
    expect(time.querySelectorAll("[data-part=failure]")).toHaveLength(1);
  });

  it("has no bar, no total and no cost while it runs, and counts nothing yet", () => {
    show(task({ state: "running", ended_at: null, duration_ms: null, usd: null, usd_known: 0, cost: "running", time: null, undo: [], steps: { recorded: false, total: null, failed: null } }));
    expect(screen.getByTestId("progress-said")).toHaveTextContent("Working on it");
    expect(screen.getByTestId("progress-said")).toHaveTextContent("the cost is added up when it ends");
    expect(screen.queryByTestId("progress-time")).toBeNull();
    expect(screen.queryByTestId("progress-count-created")).toBeNull();
    expect(document.body.textContent).not.toContain("$");
  });

  it("says a crash can't be told from a quit, with no duration, no zero and no steps", () => {
    const unknown = { count: null, items: [] as never[] };
    show(task({ state: "stopped", crashed: true, reason: { code: "interrupted", detail: null, text: null }, ended_at: null, duration_ms: null, usd: null, usd_known: 0, cost: "unknown",
      time: null, steps: { recorded: false, total: null, failed: null }, undo: [undo({ state: "interrupted", kept_until: null })],
      changed: { complete: false, created: unknown, edited: unknown, deleted: unknown, no_copy: unknown, trashed: none, outside: { ...unknown, sandbox_off: null } } }));
    expect(screen.getByTestId("progress-said")).toHaveTextContent("Stopped, Arslan quit or crashed. Which of the two, and when, was not recorded.");
    expect(screen.getByTestId("progress-said")).toHaveTextContent("price unknown");
    for (const name of ["created", "edited", "deleted", "outside"]) expect(screen.getByTestId(`progress-count-${name}`)).toHaveTextContent("not known");
    expect(screen.getByTestId("progress-undo")).toHaveTextContent("No details of this task were saved, so it can’t be undone from here.");
    fireEvent.click(screen.getByRole("button", { name: "Usage" }));
    expect(screen.getByTestId("progress-steps")).toHaveTextContent("The steps of this task were not saved.");
    expect(runProcess).not.toHaveBeenCalled();
  });

  it("gives a reason's own words, never a bare code", () => {
    expect(reasonOwnWords({ code: "blocked", detail: "The folder is missing", text: null })).toBe("The folder is missing");
    expect(reasonOwnWords({ code: "blocked", detail: "goal_changed", text: null })).toBeNull();
    expect(reasonOwnWords({ code: "provider", detail: "rate", text: "Wait before retrying." })).toBeNull();
    expect(reasonOwnWords(null)).toBeNull();
  });

  it("says at least what is known when a part has no price", () => {
    const w = (key: string, values?: Record<string, unknown>) => `${key} ${values?.usd ?? ""}`.trim();
    expect(costWords({ cost: "unknown", usd: null, usd_known: 0.2 }, w)).toBe("atLeast $0.20");
    expect(costWords({ cost: "unknown", usd: null, usd_known: 0 }, w)).toBe("priceUnknown");
    expect(costWords({ cost: "running", usd: null, usd_known: 0.2 }, w)).toBe("");
  });
});

describe("what it changed", () => {
  it("opens a count's list, marks what merely changed, and says at least when not all is known", () => {
    show(task({ changed: { ...task().changed, complete: false, edited: { count: 3, items: [change("a/list.csv", { by: "changed" }), change("b.md", { by: "wrote" }), change("c.md", { by: "changed", group: "new" })] },
      deleted: { count: 1, items: [{ ...change("old.txt"), copy: false }] }, no_copy: { count: 1, items: [{ run_id: 5, folder: "/work", path: "old.txt" }] } } }));
    const edited = screen.getByTestId("progress-count-edited");
    expect(edited).toHaveTextContent("Files changed at least 3");
    fireEvent.click(edited);
    const rows = within(screen.getByTestId("progress-count-list")).getAllByRole("listitem");
    expect(rows[0]).toHaveTextContent("changed while it ran");
    expect(rows[1]).not.toHaveTextContent("changed while it ran");
    expect(rows[2]).toHaveTextContent("changed while it ran");
    fireEvent.click(screen.getByTestId("progress-count-deleted"));
    expect(screen.getByTestId("progress-count-list")).toHaveTextContent("old.txtno copy");
    expect(document.body).toHaveTextContent("1 file was changed or deleted and no copy could be made. Undo cannot bring it back.");
  });

  it("lists what went to the Trash with where it was, and what is no longer there", () => {
    show(task({ changed: { ...task().changed, trashed: { count: 2, items: [
      { run_id: 5, path: "/work/old/", in_trash: "there" }, { run_id: 5, path: "/work/a/b.txt", in_trash: "gone" }] } } }));
    expect(screen.getByTestId("progress-count-trashed")).toHaveTextContent("Moved to the Trash 2");
    fireEvent.click(screen.getByTestId("progress-count-trashed"));
    const [folder, file] = within(screen.getByTestId("progress-count-list")).getAllByRole("listitem");
    expect(folder).toHaveTextContent(/^old\/\/work$/);
    expect(folder.title).toBe("/work/old/");
    expect(file).toHaveTextContent(/^b\.txt\/work\/ano longer in the Trash$/);
  });

  it("has no line for deleted files when there are none", () => {
    show(task());
    expect(screen.queryByTestId("progress-count-deleted")).toBeNull();
    expect(screen.getByTestId("progress-count-created")).toHaveTextContent("Files created 0");
  });

  it("lists the commands outside the sandbox with who allowed them, what is hidden, and what is not counted", () => {
    const command = { run_id: 5, at: null, tool: "run_command", cut: false, hidden: null };
    show(task({ changed: { ...task().changed, outside: { sandbox_off: true, count: 3, items: [
      { ...command, how: "allowed", command: "brew install jq", permission: { by: "user", scope: "once", at: "2026-12-22T09:01:00Z" } },
      { ...command, how: "sandbox_off", command: null, hidden: "secret", permission: null },
      { ...command, how: "allowed", command: "make", permission: { by: "something_new", scope: null, at: "2026-12-22T09:01:00Z" } }] } } }));
    expect(document.body).toHaveTextContent("The sandbox was off for at least one of these commands.");
    fireEvent.click(screen.getByTestId("progress-count-outside"));
    const box = screen.getByTestId("progress-count-list");
    expect(box).toHaveTextContent("brew install jqyou said yes");
    expect(box).toHaveTextContent("Not shown: it may contain a key or password.");
    expect(box).toHaveTextContent("Not counted: what a connected server or screen control did.");
    expect(box).not.toHaveTextContent("something_new");
  });
});

describe("undo", () => {
  it("opens the conversation's own sheet for each part that kept copies, and says until when and what stays", async () => {
    runCheckpoint.mockResolvedValue({ exists: false, conversation: false, reason: "none" });
    show(task({ undo: [undo({ excluded: ["node_modules"] }), undo({ run_id: 6, sub_session_id: "s", kept_until: "2026-12-28T09:00:00Z" })],
      moments: [{ kind: "sub_session", at: "2026-12-22T09:02:00Z", run_id: 6, sub_session_id: "s", title: "Read the scans", state: "done", reason: null, duration_ms: 1000, usd: null, cost: "unknown", steps: 3, failed_steps: 0 }] }));
    expect(screen.getByTestId("progress-undo")).toHaveTextContent("Can be undone until December 28 at the latest. What is in node_modules does not come back.");
    fireEvent.click(screen.getByRole("button", { name: "Undo the part “Read the scans”…" }));
    await waitFor(() => expect(runCheckpoint).toHaveBeenCalledWith(6));
  });

  it.each([
    [{ state: "expired", expired_since: "2026-12-20T09:00:00Z" }, "have been gone since December 20"],
    [{ state: "expired" }, "The copies for undo are gone"], [{ state: "not_saved" }, "No copy of its folder was made"],
    [{ state: "finishing" }, "still being saved"], [{ undone: true }, "Its changes were undone"],
  ] as [Partial<ProgressUndo>, string][])("has no button for %o and says why", (over, words) => {
    show(task({ undo: [undo({ kept_until: null, ...over })] }));
    expect(screen.getByTestId("progress-undo")).toHaveTextContent(words);
    expect(within(screen.getByTestId("progress-undo")).queryByRole("button")).toBeNull();
  });
});

describe("the moments", () => {
  const card = { kind: "card", at: "2026-12-22T09:01:00Z", answered_at: "2026-12-22T09:01:13Z", wait_ms: 13_000, card_kind: "outside", about: "brew install jq", hidden: null, answer: "allow", scope: "once", sub_session_id: null } as const;
  it("says what a card asked, about what, and the answer with its reach", () => {
    expect(moment(card)).toHaveTextContent("Asked to run a command outside the sandboxbrew install jqYou said yes, just this once.13 sec waiting for you");
  });
  it("has words for a kind it does not know and for an answer nobody gave, and says why a text is hidden", () => {
    const text = moment({ ...card, card_kind: "brand_new", about: null, hidden: "erased", answer: "expired", scope: null });
    expect(text).toHaveTextContent("Asked for your permissionErased.Nobody answered in time.");
    expect(text).not.toHaveTextContent("brand_new");
  });
  it("puts failures in a row into one, with what stopped them and what came next", () => {
    const text = moment({ kind: "failure", at: "2026-12-22T09:02:00Z", tool: "run_command", why: "sandbox", count: 3, text: null, hidden: "not_available", next: { tool: "list_dir", ok: true } });
    expect(text).toHaveTextContent("A command failed, 3 times in a rowThe sandbox refused it.No error text was recorded.The next step worked.");
  });
  it("says a note was changed since instead of showing it", () => {
    expect(moment({ kind: "memory", at: "2026-12-22T09:03:00Z", entry_id: "m", note: null, hidden: "changed", sensitive: false, local_only: false })).toHaveTextContent("The note was changed since");
  });
});

it("shows usage only when opened: absent input tokens are left out, not zero", async () => {
  const part = { run_id: 5, sub_session_id: null, model: "model-x", provider: null, input_tokens: 22_000, output_tokens: 800, estimated: false, usd: 0.2 };
  show(task({ usage: [part, { ...part, run_id: 6, input_tokens: null, usd: null }], usd_helpers: { usd: 0.01, calls: 2, unknown: 1 } }));
  expect(runProcess).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "All 16 steps and usage" }));
  const box = await screen.findByTestId("progress-steps");
  expect(box).toHaveTextContent("This task itself, model-x, 22,000 tokens in, 800 tokens out, $0.20");
  expect(box).toHaveTextContent("Summary, model-x, 800 tokens out, price unknown");
  expect(box).toHaveTextContent("2 helper calls (title, memory, checks): at least $0.01");
});

it("has every text in six languages, with the same blanks to fill", () => {
  const { en, ...others } = progressTaskMessages as Record<string, Record<string, string>>;
  const blanks = (text: string) => [...text.matchAll(/{{\w+}}/g)].map(String).sort();
  for (const [language, texts] of Object.entries(others)) for (const key of Object.keys(en)) {
    expect(texts[key], `${language} ${key}`).toBeTruthy();
    expect(blanks(texts[key]), `${language} ${key}`).toEqual(blanks(en[key]));
  }
});

describe("the page", () => {
  const waiting = { count: 0, conversations: [], projects: [], scheduled: [], loaded: true };
  const totals = { tasks: 1, done: 1, stopped: 0, failed: 0, ended: 0, running: 0, waiting: 0, usd: 0.31, cost_unknown: 0 };
  const answer = { days: 7, from: "2026-12-16", today: "2026-12-22", waiting: [], rows: [task()], rows_total: 1, by_day: [{ day: "2026-12-22", ...totals }],
    totals: { ...totals, usd_partial: 0, not_in_tasks: { usd: 0, calls: 0, unknown: 0 } }, left_out: { side_chats: { usd: 0, calls: 0, unknown: 0, runs: 0 } } };
  beforeEach(() => { list.mockResolvedValue(answer); runOne.mockResolvedValue(task({ made: { total: 1, items: [{ kind: "file", run_id: 5, filename: "f1", title: "out/report.md", bytes: 10, sha256: "0", media_type: "text/markdown", url: "/x" }] } })); });

  it("shows the list or one task, never both, and gives the keyboard its row back", async () => {
    render(<ActivityView waiting={waiting} />);
    fireEvent.click(await screen.findByTestId("progress-row-5"));
    await screen.findByRole("heading", { name: "Sort the invoices" });
    expect(screen.queryByTestId("progress-list")).toBeNull();
    fireEvent.click(screen.getByTestId("progress-back"));
    expect(await screen.findByTestId("progress-row-5")).toHaveFocus();
    expect(screen.queryByTestId("progress-run")).toBeNull();
  });

  it("opens the task a reply's link picked, and a file it made in its conversation's reader", async () => {
    useActivityStore.getState().showRun(5);
    const open = vi.fn();
    render(<ActivityView waiting={waiting} onOpenConversation={open} />);
    fireEvent.click(await screen.findByRole("button", { name: "Open report.md" }));
    expect(open).toHaveBeenCalledWith("conv-a");
    expect(useWorkbench.getState().reader).toMatchObject({ kind: "artifact", file: { filename: "f1" } });
  });

  it("names what the badge counts and the list has no card for", async () => {
    list.mockResolvedValue({ ...answer, waiting: [{ call_id: "c", run_id: 9, conversation_id: "conv-b", sub_session_id: null, title: "Clean up", ask: "Delete 14 files", ask_kind: null, since: null, expires_at: null, more: 0, day: null }] });
    const open = vi.fn();
    render(<ActivityView waiting={{ ...waiting, count: 3, conversations: ["conv-b", "conv-c"], scheduled: [7] }} threads={[{ id: "conv-c", title: "Trip plan" }]} onOpenConversation={open} />);
    fireEvent.click(await screen.findByRole("button", { name: /Trip plan$/ }));
    expect(open).toHaveBeenCalledWith("conv-c");
    expect(screen.queryByTestId("also-waiting-c-conv-b")).toBeNull();
    expect(await screen.findByTestId("also-waiting-s-7")).toHaveTextContent("Morning mail");
  });

  it("keeps the two records at its foot, read only when opened, and the old page behind a link", async () => {
    render(<ActivityView waiting={waiting} />);
    await screen.findByTestId("progress-row-5");
    expect(screen.getByTestId("activity-hands-records")).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("activity-judgment-records")).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(screen.getByTestId("progress-swap"));
    expect(await screen.findByTestId("usage-card")).toBeInTheDocument();
    expect(screen.queryByTestId("progress-list")).toBeNull();
  });
});
