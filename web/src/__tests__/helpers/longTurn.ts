/**
 * A fixed sample shaped like a long turn, for the conversation-steps tests and the scratch page that draws them: 30 steps,
 * 4 that did not work, 6 cards answered at their steps, a plan with 4 of its 8 items done, and one MCP step.
 * `RUN` is the turn's run id; each step carries its own `call` serial, so a step's row key is `${RUN}/call:${n}`.
 */
import type { ProcessEntry } from "../../lib/process";
import type { CardOutcome, CardRecord } from "../../stores/cardRecords";
import type { ToolStep } from "../../api/client.types";

export const RUN = 12;
export const ITEMS = ["Read the report code", "Find the bug", "Fix the total", "Add a test", "Run the tests",
  "Check the export", "Update the notes", "Tidy the branch"];

type Status = "pending" | "in_progress" | "done";
const list = (doneCount: number, active: boolean) => ITEMS.map((text, i) => ({
  text, status: (i < doneCount ? "done" : i === doneCount && active ? "in_progress" : "pending") as Status }));

let call = 0;
const tool = (name: string, args: Record<string, unknown>, extra: Partial<ProcessEntry> = {}): ProcessEntry =>
  ({ kind: "tool", tool: name, status: "ok", ms: 400, call: ++call, argsSummary: JSON.stringify(args), ...extra });
const plan = (done: number): ProcessEntry => tool("update_plan", {}, { plan: list(done, true), ms: 5 });

/** The calls (by serial) that waited for the user and how: [call, outcome, by, scope words, waited ms]. */
export const ANSWERED: [number, CardOutcome, string | undefined, string | undefined, number][] = [
  [6, "approved", undefined, "once", 7200], [11, "declined", undefined, undefined, 4100], [15, "approved", "phone", undefined, 22000],
  [19, "approved", undefined, "this conversation", 3300], [25, "expired", undefined, undefined, 60000], [28, "approved", undefined, "once", 1500],
];

export function longTurn(): ProcessEntry[] {
  call = 0;
  const out: ProcessEntry[] = [
    { kind: "note", text: "I'll go through this in eight parts.", status: "ok" },
    plan(0),                                                                            // 1
    tool("read_file", { path: "tally/report.py" }), tool("read_file", { path: "tests/test_report.py" }),     // 2 3
    tool("search_files", { query: "total" }), plan(1),                                  // 4 5
    tool("run_command", { command: "python3 -m pytest -x" }, { waitMs: 7200, runMs: 2600, ms: 9800, exitCode: 1, status: "error" }), // 6
    tool("read_file", { path: "tally/totals.py" }), tool("web_search", { query: "csv header row python" }),   // 7 8
    tool("web_extract", { url: "https://docs.python.org/3/library/csv.html" }),          // 9
    plan(2),                                                                            // 10
    tool("run_command", { command: "git stash" }, { waitMs: 4100, ms: 4200, status: "error", refused: "declined" }),   // 11
    { kind: "note", text: "The header row was counted.", status: "ok" },
    tool("edit_file", { path: "tally/report.py" }), tool("edit_file", { path: "tally/totals.py" }),           // 12 13
    plan(3),                                                                            // 14
    tool("run_command", { command: "pip install -r requirements.txt" }, { waitMs: 22000, runMs: 3000, ms: 25000, exitCode: 0 }), // 15
    tool("write_file", { path: "tests/test_header.py" }), tool("read_file", { path: "tests/test_header.py" }),    // 16 17
    plan(4),                                                                            // 18
    tool("run_command", { command: "python3 -m pytest" }, { waitMs: 3300, runMs: 2100, ms: 5400, exitCode: 0 }),   // 19
    tool("read_file", { path: "out/summary.csv" }, { status: "error" }),                // 20
    tool("mcp_3__read_data", { id: "42" }),                                             // 21
    tool("read_file", { path: "README.md" }), tool("search_files", { query: "export" }), tool("read_file", { path: "tally/export.py" }), // 22 23 24
  ];
  out.push(tool("run_command", { command: "curl -s https://example.org" }, { waitMs: 60000, ms: 60100, status: "error" }));   // 25
  out.push(tool("read_file", { path: "tally/cli.py" }), tool("run_command", { command: "ls out" }, { exitCode: 0 }));        // 26 27
  out.push(tool("run_command", { command: "git add -A" }, { waitMs: 1500, runMs: 300, ms: 1900, exitCode: 0 }));             // 28
  out.push(tool("read_file", { path: "notes.md" }), tool("edit_file", { path: "notes.md" }));                                  // 29 30
  return out;
}

/** The card records of the sample's answered cards (what the window remembers while it is open), keyed by call id. */
export function answeredRecords(entries = longTurn()): Record<string, CardRecord> {
  const rec: Record<string, CardRecord> = {};
  ANSWERED.forEach(([n, outcome, by, scopeText], k) => {
    const callId = `card-${n}`;
    rec[callId] = { callId, seq: k + 1, stepKey: `${RUN}/call:${entries.find((e) => e.call === n)?.call}`, conversationId: "c1",
      title: "Run a command", outcome, ...(by ? { by } : {}), ...(scopeText ? { scopeText } : {}), placedAt: "step", turn: 0 };
  });
  return rec;
}

/** The running variant: the first part of the turn as the store holds it, a command at `call` waiting for a card. */
export function runningSteps(upTo = 16): ToolStep[] {
  const entries = longTurn().slice(0, upTo);
  const steps: ToolStep[] = entries.map((e) => e.kind === "note" ? { kind: "note", text: e.text, tool: "", argsSummary: "", status: "ok" }
    : { tool: e.tool!, argsSummary: e.argsSummary ?? "", status: e.status, ms: e.ms ?? undefined, call: e.call, ...(e.plan ? { plan: e.plan } : {}),
        ...(typeof e.exitCode === "number" ? { exitCode: e.exitCode } : {}) });
  steps.push({ tool: "run_command", argsSummary: '{"command":"npm test"}', status: "running", call: 99 });
  return steps;
}

/** The sample as GET /runs/{id}/process returns it (a reloaded or opened turn): waits are recorded, cards are not. */
export function recordedRun(entries = longTurn()) {
  return { run_id: RUN, status: "recorded", ended: "done", entries: entries.map((e) => e.kind === "note" ? { kind: "note", text: e.text }
    : { kind: "tool", tool: e.tool, ok: e.status === "ok", call: e.call, args_summary: e.argsSummary, ms: e.ms,
        ...(e.refused ? { refused: e.refused } : {}),
        ...(typeof e.waitMs === "number" ? { wait_ms: e.waitMs } : {}), ...(typeof e.runMs === "number" ? { run_ms: e.runMs } : {}),
        ...(e.plan ? { detail: { view: "plan", items: e.plan } }
          : e.tool === "run_command" ? { detail: { view: "command", command: String(JSON.parse(e.argsSummary ?? "{}").command ?? ""), ...(typeof e.exitCode === "number" ? { exit_code: e.exitCode } : {}) } } : {}) }) };
}
