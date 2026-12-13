/**
 * v0.1.66 reply area (spec "0.1.66-final UI", boards New-4 / New-5 variant 4 / New-7): what kind of thing each step was
 * (its icon on the pill), what went wrong on it (from the program's record only, never the model's text), and the
 * key of its row (where a confirmation card is drawn at its step).
 */
import type { ProcessSummary } from "../api/client.types";
import { familyOf, type ProcessEntry } from "./process";

/** The pill's icons: one per kind of thing a turn used (the mock drew folder, file and command; the rest follow
 * their style). */
export type IconKind = "folder" | "file" | "edit" | "command" | "code" | "web" | "hands" | "memory" | "plan"
  | "capability" | "mcp" | "other";

export const ICON_KINDS: IconKind[] = ["folder", "file", "edit", "command", "code", "web", "hands", "memory", "plan",
  "capability", "mcp", "other"];

const FOLDER = new Set(["list_dir", "search_files"]);

export function iconKindOf(tool: string | undefined): IconKind {
  if (tool && FOLDER.has(tool)) return "folder";
  switch (familyOf(tool)) {
    case "read": return "file";
    case "write": return "edit";
    case "command": return "command";
    case "code": return "code";
    case "web": case "search": return "web";
    case "hands": return "hands";
    case "memory": return "memory";
    case "plan": return "plan";
    case "capability": return "capability";
    case "mcp": return "mcp";
    default: return "other";
  }
}

export type ToolUse = NonNullable<ProcessSummary["tools"]>[number];
export interface KindUse { kind: IconKind; failed: boolean; sandbox: boolean }

/** The sandbox stopped this step (terminal_exec's `sandbox_denied`: the live frame's, or the recorded detail's). */
export function sandboxStopped(entry: Pick<ProcessEntry, "sandboxDenied" | "detail">): boolean {
  return !!entry.sandboxDenied || !!(entry.detail as Record<string, unknown> | undefined)?.sandbox_denied;
}

/** Each tool a turn used, once, in order of first use (what the server's summary gives a reloaded reply). */
export function toolsOf(entries: ProcessEntry[]): ToolUse[] {
  const out = new Map<string, ToolUse>();
  for (const e of entries) {
    if (e.kind !== "tool" || !e.tool) continue;
    const row = out.get(e.tool) ?? { tool: e.tool, failed: false, sandbox: false };
    if (sandboxStopped(e)) row.sandbox = true;
    else if (e.status === "error") row.failed = true;
    out.set(e.tool, row);
  }
  return [...out.values()];
}

/** The pill's row: one icon per kind, in order of first use, marked when one of its steps failed or was stopped. */
export function kindsUsed(tools: ToolUse[]): KindUse[] {
  const out = new Map<IconKind, KindUse>();
  for (const t of tools) {
    const kind = iconKindOf(t.tool);
    const row = out.get(kind) ?? { kind, failed: false, sandbox: false };
    row.failed ||= t.failed;
    row.sandbox ||= t.sandbox;
    out.set(kind, row);
  }
  return [...out.values()];
}

type T = (k: string, o?: Record<string, unknown>) => string;

/** Words that run the program after them (a reason line names that program: "sudo pandoc" → pandoc), each with its
 *  options that take a value ("nice -n 5", "sudo -u x"); every other option of it is a switch ("sudo -n"). */
const WRAPPERS: Record<string, Set<string>> = {
  sudo: new Set(["-u", "-g", "-C", "-h", "-p", "-U", "-r", "-t", "-D", "-R", "-T"]),
  env: new Set(["-u", "-C", "-P", "-S"]),
  nice: new Set(["-n"]),
  command: new Set(),
  time: new Set(["-f", "-o"]),
  xargs: new Set(["-I", "-L", "-n", "-P", "-s", "-E", "-d", "-a", "-J", "-R"]),
  nohup: new Set(),
  exec: new Set(["-a"]),
  timeout: new Set(["-s", "-k"]),
  caffeinate: new Set(["-t", "-w"]),
  arch: new Set(["-arch"]),
};

/** A line's words as the shell splits them: a quoted part stays in its word (`VAR="a b"` is one word). */
function shellWords(line: string): string[] {
  return line.match(/(?:[^\s"']+|"[^"]*"?|'[^']*'?)+/g) ?? [];
}
const unquote = (w: string) => w.replace(/["']/g, "");

export function programOf(command: string): string {
  const parts = command.split(/&&|\|\||;|\n|\|/).map((p) => p.trim()).filter(Boolean);
  const first = parts.find((p) => !/^cd(\s|$)/.test(p)) ?? parts[0] ?? "";
  const words = shellWords(first);
  let i = 0;
  let wrapper: Set<string> | null = null;
  while (i < words.length) {
    const w = words[i];
    const name = unquote(w).slice(unquote(w).lastIndexOf("/") + 1);
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(w)) { i += 1; continue; }                          // VAR=value, quoted or not
    if (Object.hasOwn(WRAPPERS, name)) { wrapper = WRAPPERS[name]; i += 1; continue; }
    if (wrapper && w.startsWith("-")) { i += wrapper.has(w) ? 2 : 1; continue; }            // the wrapper's options
    if (wrapper && /^\d+(\.\d+)?[smhd]?$/.test(w)) { i += 1; continue; }                  // timeout's duration
    break;
  }
  const word = unquote(words[i] ?? "");
  return word.slice(word.lastIndexOf("/") + 1);
}

/**
 * A failed step's second line, from what was recorded (exit code, the error, the program's own last line), never a
 * model call: fixed words for a program not found, no permission, no such file and the time limit; otherwise the
 * program's own words. Null for a step that worked, one the sandbox stopped (its tag says so), or nothing to say.
 */
export function failReason(entry: ProcessEntry, t: T): string | null {
  if (entry.status !== "error" || sandboxStopped(entry)) return null;
  const d = (entry.detail ?? {}) as Record<string, unknown>;
  const said = typeof d.said === "string" ? d.said : "";
  const error = typeof d.error === "string" ? d.error : "";
  const words = `${said}\n${error}`;
  const command = typeof d.command === "string" ? d.command : "";
  if (d.time_limit || /^stopped after \d+ s$/.test(error)) return t("process.ra_reasonTimeLimit");
  // zsh: "command not found: pandoc"; bash: "bash: pandoc: command not found" (the shell's name comes first there)
  const named = /command not found:\s*(\S+)/i.exec(words)?.[1] ?? /([^\s:]+):\s*command not found/i.exec(words)?.[1];
  if (d.exit_code === 127 || named) {
    const program = (named ?? programOf(command)).replace(/^.*\//, "");
    return program ? t("process.ra_reasonNotFound", { program }) : t("process.ra_reasonNotFoundAny");
  }
  if (d.exit_code === 126 || /permission denied|operation not permitted|EACCES|EPERM/i.test(words)) {
    return t("process.ra_reasonNoPermission");
  }
  if (/no such file or directory|ENOENT/i.test(words)) return t("process.ra_reasonNoFile");
  if (said) return said;
  // A command's error is the code's own "exit code N", which the opened box already shows: nothing to add.
  if (error && !/^exit code -?\d+$/.test(error)) return error;
  return null;
}

/** Which run a list of steps belongs to, as the first part of its step keys: the run's id, or "live" for the running turn
 *  before the server has named its run. A reply with no run id (a temporary conversation) passes a key of its own instead,
 *  so its rows never share a key with the live turn's. */
export function runKeyOf(runId: number | null | undefined): string {
  return runId != null ? String(runId) : "live";
}

/** THE step key (one builder for every row and for the cards, lane U2): the run, then Arslan's call serial when the step
 *  has one (live frame or recorded run), else its place among the turn's tool steps (notes are not counted). The run in
 *  the key keeps an older reply's first step from taking a card of the live turn, and a serial that starts again (a
 *  server restart) is another run. A card is drawn at the row with this key (StepSlotContext). */
export function stepKeyOf(entry: Pick<ProcessEntry, "call">, toolIndex: number, runKey: string): string {
  return typeof entry.call === "number" ? `${runKey}/call:${entry.call}` : `${runKey}/i:${toolIndex}`;
}

/** Every row key of a turn's list, in order (null for a note): the tool index counts over this whole list, so a caller must
 *  pass the turn's whole list (never a plan item's slice), the same one the cards count over (`ToolStep`s 1:1, `fromSteps`). */
export function rowKeys(entries: Pick<ProcessEntry, "kind" | "call">[], runKey: string): (string | null)[] {
  let toolIndex = -1;
  return entries.map((e) => (e.kind === "note" ? null : stepKeyOf(e, ++toolIndex, runKey)));
}

/** "41 秒" / "1 分 31 秒": the reply area's own times, in the user's language (the mock's words). */
export function fmtSpan(ms: number, t: T): string {
  const s = ms > 0 ? Math.max(1, Math.round(ms / 1000)) : 0;      // a step under half a second still took time
  if (s < 60) return t("process.ra_sec", { s });
  const m = Math.floor(s / 60);
  if (m < 60) return s % 60 ? t("process.ra_minSec", { m, s: s % 60 }) : t("process.ra_min", { m });
  return t("process.ra_hourMin", { h: Math.floor(m / 60), m: m % 60 });
}
