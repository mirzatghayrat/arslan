/**
 * v0.1.66 reply area (spec "0.1.66-final UI", sections B and C, and the data behind them): the collapsed pill with a
 * row of icons (board New-5 variant 4) and the opened list on a rail (board New-7).
 * Every result word ("没成", "被沙盒拦下", "你确认过") comes from the program's record, never the model's text, and colour is
 * never the only signal.
 */
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import ProcessList from "../components/reply/ProcessList";
import ReplyFooter from "../components/reply/ReplyFooter";
import StepPill from "../components/reply/StepPill";
import { StepSlotContext, type StepSlotInfo } from "../components/reply/stepSlot";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import { fromSteps, summarize, type ProcessEntry } from "../lib/process";
import { failReason, iconKindOf, kindsUsed, toolsOf, ICON_KINDS } from "../lib/stepKinds";
import { processMessages } from "../locales/process";
import toolWords from "../lib/toolWords.json";
import type { ToolStep } from "../api/client.types";

const t = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);
const step = (tool: string, status: ToolStep["status"], extra: Partial<ToolStep> = {}): ToolStep =>
  ({ tool, argsSummary: "{}", status, ms: 3000, ...extra });
const done = (n: number) => Array.from({ length: n }, (_, i) => step("read_file", "ok", { argsSummary: `{"path":"r${i}.md"}` }));

function reduceMotion(on: boolean) {
  window.matchMedia = vi.fn().mockImplementation((q: string) => ({ matches: on && q.includes("reduce"), media: q,
    addEventListener: vi.fn(), removeEventListener: vi.fn(), addListener: vi.fn(), removeListener: vi.fn() })) as never;
}

beforeEach(() => { reduceMotion(false); useArslanStore.setState(initialArslanState(), true); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const run = (command: string, extra: Partial<ProcessEntry> = {}, detail: Record<string, unknown> = {}): ProcessEntry => ({
  kind: "tool", tool: "run_command", status: "ok", ms: 1000, argsSummary: JSON.stringify({ command }),
  detail: { view: "command", command, exit_code: 0, ...detail }, ...extra,
});

describe("the opened list (New-7)", () => {
  it("one row per step on a rail, notes as grey lines whole, no per-step time, the full trace link stays", () => {
    render(<ProcessList runId={null} live={[run("ls"), { kind: "note", status: "ok", text: "pandoc 没装。\n我改用系统自带的工具。" },
      run("ls -la"), run("cat a")]} />);
    expect(screen.getAllByTestId("process-step")).toHaveLength(3);                      // never folded into a group
    expect(screen.queryByTestId("process-group")).toBeNull();
    const note = screen.getByTestId("process-note");
    expect(note).toHaveClass("text-muted-foreground");
    expect(note.textContent).toBe("pandoc 没装。\n我改用系统自带的工具。");
    expect(note.querySelector("[data-dot=say]")).not.toBeNull();
    expect(screen.queryAllByTestId("step-time")).toHaveLength(0);
    expect(screen.getAllByTestId("process-step").map((s) => s.getAttribute("data-state"))).toEqual(["ok", "ok", "ok"]);
  });

  it("a failed step: red dot, 没成, and a reason line from the record (program not found)", () => {
    render(<ProcessList live={[run("pandoc a.md -o a.pdf", { status: "error" }, { exit_code: 127,
      said: "zsh: command not found: pandoc", error: "exit code 127" })]} />);
    const row = screen.getByTestId("process-step");
    expect(row).toHaveAttribute("data-state", "error");
    expect(within(row).getByTestId("step-tag")).toHaveTextContent("process.ra_tagFailed");
    expect(within(row).getByTestId("step-tag").firstChild).toHaveClass("text-danger");
    expect(within(row).getByTestId("step-reason")).toHaveTextContent('process.ra_reasonNotFound:{"program":"pandoc"}');
  });

  it("a sandbox-stopped step: amber dot and 被沙盒拦下, no failure words", () => {
    render(<ProcessList live={[run("cp a.pdf ~/Shared/", { status: "error" }, { exit_code: 1, sandbox_denied: true,
      said: "cp: Operation not permitted" })]} />);
    const row = screen.getByTestId("process-step");
    expect(row).toHaveAttribute("data-state", "sandbox");
    expect(row.querySelector("[data-dot]")).toHaveClass("bg-warning");
    expect(within(row).getByTestId("step-tag")).toHaveTextContent("process.ra_tagSandbox");
    expect(within(row).queryByTestId("step-reason")).toBeNull();
  });

  it.each(["verify", "run_python", "mcp_x_y"])("a %s step the sandbox stopped reads 被沙盒拦下 reloaded too, as the pill counts it", (tool) => {
    const entry: ProcessEntry = { kind: "tool", tool, status: "error", ms: 1000, argsSummary: "{}",
      detail: { view: "generic", sandbox_denied: true, error: "the sandbox stopped it" } };
    render(<ProcessList live={[entry]} />);
    const row = screen.getByTestId("process-step");
    expect(row).toHaveAttribute("data-state", "sandbox");
    expect(within(row).getByTestId("step-tag")).toHaveTextContent("process.ra_tagSandbox");
    expect(toolsOf([entry])[0]).toMatchObject({ tool, sandbox: true });
  });

  it("a click opens a monospace box with the command as run and its exit code", () => {
    render(<ProcessList live={[run("pandoc a.md -o a.pdf", { status: "error" }, { exit_code: 127,
      said: "command not found: pandoc", head: { lines: ["x"], more: 0 } })]} />);
    expect(screen.queryByTestId("step-box")).toBeNull();
    fireEvent.click(within(screen.getByTestId("process-step")).getByRole("button"));
    const box = screen.getByTestId("step-box");
    expect(box).toHaveClass("font-mono");
    expect(within(box).getByTestId("step-command")).toHaveTextContent("pandoc a.md -o a.pdf");
    expect(within(box).getByTestId("step-exit")).toHaveTextContent('process.ra_exit:{"code":127} · command not found: pandoc');
  });

  it("gives every row a stable key: the call serial when there is one, else its place", () => {
    render(<ProcessList live={[run("a", { call: 7 }), { kind: "note", status: "ok", text: "n" }, run("b")]} />);
    expect(screen.getAllByTestId("process-step").map((s) => s.getAttribute("data-step-key"))).toEqual([expect.stringMatching(/^reply.+\/call:7$/), expect.stringMatching(/^reply.+\/i:1$/)]);
  });

  it("the full trace link stays at the bottom", () => {
    render(<ProcessList runId={9} live={[run("ls")]} onReplay={vi.fn()} />);
    expect(screen.getByTestId("process-replay")).toHaveTextContent("process.viewProcess ›");
  });
});

describe("failure reasons are fixed words from the record, else the program's own", () => {
  const failed = (detail: Record<string, unknown>) => run("x y", { status: "error" }, detail);
  it.each([
    [{ exit_code: 127, said: "" }, 'process.ra_reasonNotFound:{"program":"x"}'],
    [{ exit_code: 1, said: "bash: rg: command not found" }, 'process.ra_reasonNotFound:{"program":"rg"}'],
    [{ exit_code: 126, said: "" }, "process.ra_reasonNoPermission"],
    [{ exit_code: 1, said: "open: Permission denied" }, "process.ra_reasonNoPermission"],
    [{ exit_code: 1, said: "cat: a.txt: No such file or directory" }, "process.ra_reasonNoFile"],
    [{ exit_code: -9, time_limit: true, error: "stopped after 600 s" }, "process.ra_reasonTimeLimit"],
    [{ exit_code: 1, said: "fatal: not a git repository" }, "fatal: not a git repository"],
    [{ exit_code: 2, error: "exit code 2" }, null],
  ])("%j → %s", (detail, want) => expect(failReason(failed(detail), t)).toBe(want));
  it.each([
    ["sudo pandoc a.md", "pandoc"], ["env LANG=C nice -n 5 pandoc a.md", "pandoc"], ["timeout 30 /opt/bin/pandoc a", "pandoc"],
    ["FOO=1 command -p pandoc", "pandoc"], ["cd docs && time xargs -0 pandoc", "pandoc"], ["git status", "git"],
    // Delta review: each wrapper has its own options that take a value; sudo's -n/-E/-k/-P/-s are switches.
    ["sudo -n pandoc a.md", "pandoc"], ["sudo -E -k pandoc a.md", "pandoc"], ["sudo -s -P pandoc a.md", "pandoc"],
    ["sudo -u bob pandoc a.md", "pandoc"], ["xargs -n 1 pandoc", "pandoc"], ["timeout -s KILL 30 pandoc a", "pandoc"],
    ['FOO="a b" pandoc a.md', "pandoc"], ["LANG='en US' env pandoc a.md", "pandoc"], ['"/opt/my bin/pandoc" a.md', "pandoc"],
  ])("names the program a wrapper runs: %s", (command, program) => {
    expect(failReason(run(command, { status: "error" }, { exit_code: 127 }), t)).toBe(`process.ra_reasonNotFound:{"program":"${program}"}`);
  });

  it("a step that worked or the sandbox stopped has no reason line", () => {
    expect(failReason(run("ls"), t)).toBeNull();
    expect(failReason(failed({ sandbox_denied: true, said: "Operation not permitted" }), t)).toBeNull();
  });
});

describe("the collapsed pill (New-5, variant 4)", () => {
  const summary = { steps: 5, failed: 0, ms: 41_000, usage: null };
  const tools = (...names: [string, boolean?, boolean?][]) => names.map(([tool, failed = false, sandbox = false]) => ({ tool, failed, sandbox }));

  it("one icon per kind, in order of first use, three at most then +N, then 5 步 · 41 秒", () => {
    render(<StepPill summary={summary} open={false} onToggle={vi.fn()}
      tools={tools(["list_dir"], ["read_file"], ["search_files"], ["run_command"], ["web_search"])} />);
    const icons = [...screen.getByTestId("pill-icons").querySelectorAll("[data-kind]")].map((i) => i.getAttribute("data-kind"));
    expect(icons).toEqual(["folder", "file", "command"]);
    expect(screen.getByTestId("pill-more")).toHaveTextContent("+1");
    expect(screen.getByTestId("pill-text")).toHaveTextContent('process.steps:{"count":5} · process.ra_sec:{"s":41}');
    expect(screen.getByTestId("reply-steps").className).toContain("min-h-11");          // 44 px high
  });

  it("#1361: a failed step is counted in neutral grey, with no red ring; opened, that step is still marked red", () => {
    render(<StepPill summary={{ ...summary, failed: 1 }} open={false} onToggle={vi.fn()}
      tools={tools(["list_dir"], ["read_file"], ["run_command", true])} />);
    const cmd = screen.getByTestId("pill-icons").querySelector("[data-kind=command]")!;
    const ok = screen.getByTestId("pill-icons").querySelector("[data-kind=file]")!;
    expect(cmd).toHaveAttribute("data-mark", "failed");                // the words still say which kind failed
    expect(cmd.className).not.toMatch(/danger/);
    expect(cmd.className).toBe(ok.className);                          // drawn like a kind that worked
    const count = screen.getByTestId("pill-failed");
    expect(count).toHaveTextContent('process.failed:{"count":1}');
    expect(count.className).not.toMatch(/danger|warning/);
    expect(count).toHaveClass("text-foreground/80");
    expect(screen.getByTestId("pill-text")).toHaveTextContent('process.steps:{"count":5} · process.failed:{"count":1} · process.ra_sec:{"s":41}');
    cleanup();
    render(<ProcessList live={[run("ls"), run("pandoc a.md", { status: "error" }, { exit_code: 127, error: "exit code 127" })]} />);
    const failedRow = screen.getAllByTestId("process-step")[1];
    expect(failedRow.querySelector("[data-dot]")).toHaveClass("bg-danger");
    expect(within(failedRow).getByTestId("step-tag").firstChild).toHaveClass("text-danger");
  });

  it("a sandbox-stopped step rings its kind amber and says 1 步被沙盒拦下 in amber, not 没成", () => {
    render(<StepPill summary={{ ...summary, failed: 1, sandboxed: 1 }} open={false} onToggle={vi.fn()}
      tools={tools(["list_dir"], ["run_command", false, true])} />);
    expect(screen.getByTestId("pill-icons").querySelector("[data-kind=command]")).toHaveAttribute("data-mark", "sandbox");
    expect(screen.getByTestId("pill-sandboxed")).toHaveTextContent('process.ra_sandboxed:{"count":1}');
    expect(screen.getByTestId("pill-sandboxed")).toHaveClass("text-warning");
    expect(screen.queryByTestId("pill-failed")).toBeNull();
  });

  it("names which kind failed or was stopped, so the ring is never colour alone", () => {
    render(<StepPill summary={{ ...summary, failed: 2, sandboxed: 1 }} open={false} onToggle={vi.fn()}
      tools={tools(["list_dir"], ["run_command", true], ["web_search", false, true])} />);
    expect(screen.getByTestId("pill-icons")).toHaveAttribute("aria-label", 'process.ra_used:{"list":"process.ra_kind_folder'
      + 'process.group_joinprocess.ra_kind_command · process.ra_tagFailedprocess.group_joinprocess.ra_kind_web · process.ra_tagSandbox"}');
  });

  it("names the icons for a screen reader, so the row is never pictures alone", () => {
    render(<StepPill summary={summary} open={false} onToggle={vi.fn()} tools={tools(["list_dir"], ["run_command"])} />);
    expect(screen.getByTestId("pill-icons")).toHaveAttribute("aria-label",
      'process.ra_used:{"list":"process.ra_kind_folderprocess.group_joinprocess.ra_kind_command"}');
  });

  it("the model name stays at the row's right, after the pill", () => {
    render(<ReplyFooter text="Done." latest process={{ runId: 3, entries: [], summary: { ...summary,
      tools: tools(["read_file"]), usage: { tokens_in: 1, tokens_out: 1, tokens_total: 2, estimated: false, usd: 0,
        models: [{ model: "deepseek-v4-flash", provider: "deepseek" }] } } }} />);
    const pill = screen.getByTestId("reply-steps"), model = screen.getByTestId("reply-model");
    expect(pill.compareDocumentPosition(model) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(model).toHaveTextContent("deepseek-v4-flash");
  });
});

describe("the data behind it", () => {
  it("the store keys steps by the frame's call and keeps the sandbox stop", () => {
    const s = useArslanStore.getState();
    act(() => {
      s.handleFrame({ type: "stream_start", source: "arslan", run_id: 1 } as never);
      s.handleFrame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 5 } as never);
      s.handleFrame({ type: "tool_call", tool: "run_command", args_summary: "{}", call: 6 } as never);
      s.handleFrame({ type: "tool_result", tool: "run_command", ok: false, summary: "x", call: 5, sandbox_denied: true } as never);
    });
    const steps = useArslanStore.getState().activitySteps;
    expect(steps.map((x) => [x.call, x.status, !!x.sandboxDenied])).toEqual([[5, "error", true], [6, "running", false]]);
    const sum = summarize(fromSteps(steps), 1000);
    expect(sum.sandboxed).toBe(1);
    expect(sum.tools).toEqual([{ tool: "run_command", failed: false, sandbox: true }]);
  });

  it("every built-in tool has an icon kind, and every kind is drawn", () => {
    const tools = Object.keys(toolWords).filter((k) => k !== "_comment");
    const kinds = new Set(tools.map(iconKindOf));
    expect([...kinds].every((k) => ICON_KINDS.includes(k))).toBe(true);
    expect(iconKindOf("mcp_3_read_data")).toBe("mcp");
    expect(kindsUsed(toolsOf([run("a"), { kind: "tool", tool: "read_file", status: "ok" }, run("b", { status: "error" })])))
      .toEqual([{ kind: "command", failed: true, sandbox: false }, { kind: "file", failed: false, sandbox: false }]);
  });

  it("every new string is in all six languages", () => {
    const zh = Object.keys(processMessages.zh).filter((k) => k.startsWith("ra_"));
    expect(zh.length).toBeGreaterThan(20);
    for (const lang of ["en", "ja", "es", "de", "fr"] as const) {
      expect(Object.keys(processMessages[lang]).filter((k) => k.startsWith("ra_")).sort()).toEqual([...zh].sort());
    }
    expect(processMessages.zh.ra_tagSandbox).toBe("被沙盒拦下");
    expect(processMessages.zh.ra_waiting).toBe("等你确认");
  });
});
