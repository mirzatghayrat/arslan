/**
 * What a reply did, as one list (0.1.58 §1). Live turns build it from the store's steps
 * (tool calls and Arslan's narration); a finished reply fetches the same list from
 * GET /runs/{id}/process, so the live view and a reloaded one read the same.
 * Words come from i18n (process.*), keyed by lib/toolWords.json — never the tool's key.
 */
import type { ProcessSummary, StreamUsage, ToolStep } from "../api/client.types";
import toolWords from "./toolWords.json";
import { humanizeStep } from "./toolHumanize";
import { purposeText, type Purpose } from "./commandRisk";
import { sandboxStopped, toolsOf } from "./stepKinds";

export type Family = "read" | "search" | "web" | "write" | "command" | "code" | "memory" | "hands" | "plan"
  | "capability" | "mcp" | "other";

/** A step's own view, as the server built it (server/services/run_process.py `plain`). */
export interface StepDetail {
  view: string;
  error?: string | null;
  [key: string]: unknown;
}

export interface ProcessEntry {
  kind: "note" | "tool";
  text?: string;
  tool?: string;
  status: "running" | "ok" | "error";
  ms?: number | null;
  argsSummary?: string;
  summary?: string;
  detail?: StepDetail;
  raw?: { args: string; result: string };
  /** RL1: refused before it ran (its arguments, a gate), with the refusal's code; never "ran and failed". */
  refused?: string;
  /** v0.1.66: an update_plan step's list (live: its frame; recorded: its detail's `items`). */
  plan?: ToolStep["plan"];
  /** v0.1.66: the command's own run time, and the rest of the step's span (waiting for the user's click). */
  runMs?: number;
  waitMs?: number;
  /** v0.1.66 reply area: Arslan's serial for this call (the row's key), the sandbox stopped it (live frame), and a
   *  card for it was answered yes (live; a recorded step reads its measured wait). */
  call?: number;
  sandboxDenied?: boolean;
  confirmed?: boolean;
  /** v0.1.66 reply area: a live command's exit code (a recorded one has it in `detail`): it ran. */
  exitCode?: number;
}

export type ProcessItem = ProcessEntry | { kind: "group"; family: Family; entries: ProcessEntry[] };

type Word = { family?: Family; arg?: string; host?: boolean };
const WORDS = toolWords as unknown as Record<string, Word>;

/** Families whose consecutive steps fold into one line ("看了 4 项"). v0.1.66: a web search and the pages it opened
 * fold together, as Claude Code's transcript does ("搜了 1 次，看了 2 个网页"); local reads (files, folders, a file
 * search) fold on their own. */
const MERGED: Family[] = ["read", "search", "web"];
const FOLD: Record<string, string> = { read: "local", search: "web", web: "web" };

export function familyOf(tool: string | undefined): Family {
  if (!tool) return "other";
  if (tool.startsWith("mcp_")) return "mcp";
  return WORDS[tool]?.family ?? "other";
}

function argValue(argsSummary: string | undefined, key: string): string {
  if (!argsSummary) return "";
  try {
    const v = JSON.parse(argsSummary)?.[key];
    if (typeof v === "string") return v;
  } catch {
    // args_summary is cut at 200 characters: read the one value straight from the text.
    const m = new RegExp(`"${key}"\\s*:\\s*"((?:[^"\\\\]|\\\\.)*)`).exec(argsSummary);
    if (m) return unescapeJson(m[1]);
  }
  return "";
}

/** A JSON string's body as text: `\n`, `\t`, `\"`, `\\` and `\uXXXX` become what they stand for (v0.1.66: a cut
 * args_summary showed a literal "\n" in a step's title). A trailing half escape, where the cut fell, is dropped. */
export function unescapeJson(body: string): string {
  try { return JSON.parse(`"${body}"`) as string; } catch { /* cut mid-escape */ }
  return body.replace(/\\(u[0-9a-fA-F]{4}|.)?$/, "").replace(/\\(u[0-9a-fA-F]{4}|["\\/bfnrt])/g, (_, e: string) =>
    e[0] === "u" ? String.fromCharCode(parseInt(e.slice(1), 16))
      : ({ b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" } as Record<string, string>)[e] ?? e);
}

function isPurpose(v: unknown): v is Purpose {
  const p = v as Purpose | null;
  return !!p && typeof p === "object" && typeof p.key === "string" && !!p.params && typeof p.params === "object";
}

/** A live step's command line as it ran: a legacy {command, argv} call joined the way the server's as_shell joins it
 * (#1093 review), so its title names what ran; an args_summary cut at 200 gives its command alone. */
function liveCommand(argsSummary: string | undefined): string {
  try {
    const args = JSON.parse(argsSummary ?? "") as { command?: unknown; argv?: unknown };
    if (typeof args.command === "string") {
      const argv = Array.isArray(args.argv) ? args.argv.map(String) : [];
      if (!argv.length) return args.command;                         // as_shell: a plain line stays as written
      return [args.command, ...argv].map((w) => (/^[A-Za-z0-9_@%+=:,./-]+$/.test(w) ? w : `'${w.replace(/'/g, "'\\''")}'`)).join(" ");
    }
  } catch { /* cut at 200: the command alone */ }
  return argValue(argsSummary, "command");
}

/** The program a command line starts with ("python3" for "cd x && python3 -m pytest"), for a title with no reading. */
function programOf(command: string): string {
  const parts = command.split(/&&|\|\||;|\n/).map((part) => part.trim()).filter(Boolean);
  const first = parts.find((part) => !/^cd(\s|$)/.test(part)) ?? parts[0] ?? "";
  const word = first.split(/\s+/).find((w) => w && !/^[A-Z_]+=/.test(w)) ?? "";
  return word.slice(word.lastIndexOf("/") + 1);
}

/** The words for a step that never ran, by the refusal's code: its title and its tag. Nobody answering its card (`no_answer`)
 * is not a refusal. */
export const neverRanWords = (code: string) => code === "no_answer" ? { title: "ui.stepNotRunX", tag: "ui.stepNotRun" }
  : { title: "process.refused_x", tag: "process.stepRefused" };

/**
 * v0.1.66 (user, 2026-12-02): a command step reads as what it did, the exact command one click away. A finished step
 * may be titled by Arslan's own `why` (the model's words, the command open under it); a failed or refused one is
 * titled by the code's reading of the command (card_purpose's `purpose`, else "Run <program>"), never by what the
 * model said it would do.
 */
function commandWords(entry: Pick<ProcessEntry, "argsSummary" | "status" | "refused" | "detail" | "summary">, t: T): string {
  return commandTitle(entry, t) + leftSuffix(entry.detail, t);
}

/** #1194: a command that left a process running says so in its title, plainly: "· left 1 process running (node …)". */
export function leftRunning(detail: StepDetail | undefined): { pid: number; command: string }[] {
  const left = (detail as Record<string, unknown> | undefined)?.left_running;
  return Array.isArray(left) ? left.filter((p): p is { pid: number; command: string } =>
    !!p && typeof p === "object" && typeof (p as { pid?: unknown }).pid === "number"
    && typeof (p as { command?: unknown }).command === "string") : [];
}

function leftSuffix(detail: StepDetail | undefined, t: T): string {
  const left = leftRunning(detail);
  if (!left.length) return "";
  const more = Number((detail as Record<string, unknown>).left_running_more) || 0;
  const first = left[0].command.length > 40 ? `${left[0].command.slice(0, 37)}…` : left[0].command;
  return ` · ${t("process.leftRunning", { count: left.length + more, first, pid: left[0].pid })}`;
}

function commandTitle(entry: Pick<ProcessEntry, "argsSummary" | "status" | "refused" | "detail" | "summary">, t: T): string {
  const d = (entry.detail ?? {}) as Record<string, unknown>;
  const failed = entry.status === "error" || !!entry.refused;
  // The reason only once the recorded step exists (`detail`, the server's cleaned `why`): then the exact command is
  // one click away. A live step has no detail to open, so it reads as its command line, never the model's words.
  // A step that left the sandbox reads as its card did: the code's reading leads, Arslan's reason sits under it.
  if (!failed && entry.detail && !d.outside && typeof d.why === "string" && d.why) return d.why.split("\n")[0];
  const command = typeof d.command === "string" && d.command ? d.command : liveCommand(entry.argsSummary);
  const reading = isPurpose(d.purpose) ? purposeText(t, d.purpose)
    : command ? purposeText(t, { key: "run", params: { program: programOf(command) } }) : "";
  if (!failed && d.outside && reading) return reading;
  if (!failed) {   // no reason given: the command itself, as before (one line, cut), its escapes undone
    const line = command.split("\n")[0];
    return line ? t("process.t_run_command_x", { x: line.length > 60 ? `${line.slice(0, 57)}…` : line }) : t("process.t_run_command");
  }
  if (entry.refused) return t(neverRanWords(entry.refused).title, { x: reading || "run_command" });
  // A failed command with no exit code never ran to the end (cancelled, stopped, timed out): say so, never plain.
  const fromSummary = /\bexit (?:code )?(-?\d+)\b/i.exec(entry.summary ?? "");
  const code = typeof d.exit_code === "number" ? d.exit_code : fromSummary ? Number(fromSummary[1]) : null;
  return code !== null && code !== 0 ? `${reading} · ${t("process.exit", { code })}` : `${reading} · ${t("process.notFinished")}`;
}

function hostOf(url: string): string {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch { return url; }
}

/** The capability's own name from an MCP tool key (mcp_<server>_<tool>). */
export function mcpName(tool: string): string {
  return tool.replace(/^mcp_\d*_*/, "") || tool;
}

/** An MCP server's name by its id, as the settings list it; filled by `useMcpLabels` in reply/ProcessList (steps carry only the id). */
const mcpLabels = new Map<number, string>();
export function setMcpLabels(list: { id: number; label: string }[]) {
  mcpLabels.clear();
  for (const s of list) if (s.label) mcpLabels.set(s.id, s.label);
}
/** "server name · tool name" for an MCP step; the tool alone while the server's name is not known. */
export function mcpWords(tool: string): string {
  const id = /^mcp_(\d+)_/.exec(tool);
  const server = id ? mcpLabels.get(Number(id[1])) : undefined;
  return server ? `${server} · ${mcpName(tool)}` : mcpName(tool);
}

type T = (k: string, o?: Record<string, unknown>) => string;

const nameOf = (tool: string) => (tool.startsWith("mcp_") ? mcpName(tool) : tool.replace(/_/g, " "));

/** The one argument a step's words name (lib/toolWords.json), in one short line; "" for none. */
function argOf(entry: Pick<ProcessEntry, "tool" | "argsSummary">): string {
  const word = WORDS[entry.tool ?? ""];
  let x = entry.tool === "run_command" ? liveCommand(entry.argsSummary) : word?.arg ? argValue(entry.argsSummary, word.arg) : "";
  if (!x && entry.tool === "search_files") x = argValue(entry.argsSummary, "glob");      // a search by name
  if (x && word?.host) x = hostOf(x);
  x = x.split("\n")[0];
  return x.length > 60 ? `${x.slice(0, 57)}…` : x;
}

/** One step in words: "读了 notes.md", "搜了「tide tables」", "用了外部能力 read_data". The past tense is for a step that
 * has run: one whose card is open (`waiting`) waits, a running one is in progress. */
export function stepWords(entry: Pick<ProcessEntry, "tool" | "argsSummary" | "status" | "summary" | "refused">
                            & Partial<Pick<ProcessEntry, "detail">>, t: T, waiting = false): string {
  const tool = entry.tool ?? "";
  if (waiting || entry.status === "running") {
    return t(waiting ? "ui.stepWaiting" : "ui.stepRunning", { x: tool.startsWith("mcp_") ? mcpWords(tool) : argOf(entry) || nameOf(tool) });
  }
  if (tool === "run_command") return commandWords(entry, t);
  if (entry.refused) return t(neverRanWords(entry.refused).title, { x: argOf(entry) || nameOf(tool) });
  // A failed search or page read keeps its calm, specific line (rate-limited, quota, a page
  // that would not open) rather than a past tense that did not happen.
  if (entry.status === "error" && (tool === "web_search" || tool === "web_extract")) {
    return humanizeStep({ tool, argsSummary: entry.argsSummary ?? "", resultSummary: entry.summary, status: "error" }, t);
  }
  const word = WORDS[tool];
  const x = argOf(entry);
  // v0.1.66 (#1093 review): a failed step never reads as done ("Read notes.md"): it says it didn't work, and what on.
  if (entry.status === "error") {
    return t("process.failed_x", { x: x || nameOf(tool) });
  }
  if (tool.startsWith("mcp_")) return t("process.mcp", { x: mcpWords(tool) });
  if (tool === "enroll_node") return t("ui.stepAskedToRegister");   // it only shows the card: the user's answer registers
  if (!word) return nameOf(tool);
  return x ? t(`process.t_${tool}_x`, { x }) : t(`process.t_${tool}`);
}

/** Live steps (store) → entries. */
export function fromSteps(steps: ToolStep[] | undefined): ProcessEntry[] {
  return (steps ?? []).map((s) => s.kind === "note"
    ? { kind: "note", text: s.text ?? "", status: "ok" }
    : { kind: "tool", tool: s.tool, status: s.status, ms: s.ms ?? null, argsSummary: s.argsSummary, summary: s.resultSummary,
        ...(s.plan ? { plan: s.plan } : {}), ...(typeof s.call === "number" ? { call: s.call } : {}),
        ...(s.sandboxDenied ? { sandboxDenied: true } : {}), ...(s.confirmed ? { confirmed: true } : {}),
        ...(typeof s.exitCode === "number" ? { exitCode: s.exitCode } : {}), ...(s.refused ? { refused: s.refused } : {}) });
}

/** The footer row from entries (live) — the same count the server gives a reloaded reply. */
export function summarize(entries: ProcessEntry[], ms: number | null, usage?: StreamUsage | null): ProcessSummary {
  const tools = entries.filter((e) => e.kind === "tool");
  return { steps: tools.length, failed: tools.filter((e) => e.status === "error").length, ms, usage: usage ?? null,
    plan: tools.some((e) => e.tool === "update_plan" && e.status === "ok"),
    tools: toolsOf(entries), sandboxed: tools.filter(sandboxStopped).length };
}

/** Consecutive finished steps of a reading/searching family fold into one expandable line. */
export function group(entries: ProcessEntry[]): ProcessItem[] {
  const out: ProcessItem[] = [];
  let run: ProcessEntry[] = [];
  const flush = () => {
    if (run.length >= 2) out.push({ kind: "group", family: familyOf(run[0].tool), entries: run });
    else out.push(...run);
    run = [];
  };
  for (const e of entries) {
    // v0.1.66: a failed step never folds away; it stands on its own line, red.
    const fam = e.kind === "tool" && e.status === "ok" ? familyOf(e.tool) : null;
    if (fam && MERGED.includes(fam) && (run.length === 0 || FOLD[familyOf(run[0].tool)] === FOLD[fam])) { run.push(e); continue; }
    flush();
    if (fam && MERGED.includes(fam)) { run.push(e); continue; }
    out.push(e);
  }
  flush();
  return out;
}

/** "48 秒" / "2 分 05 秒" — the chip's time, from the shared formatter. */
export { fmtMs as fmtDuration } from "./usageFormat";
