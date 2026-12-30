/**
 * v0.1.66 step list (the user approved the mock on 2026-12-02, "Build it as shown"): each step is one plain line in
 * Claude Code's shape, with the exact command and its output under it; what Arslan said reads whole before the steps;
 * output shows a few lines and "+N lines"; an edit is a diff; reads and searches fold into one line; code is code.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import { NoteLine, StepDetailView, StepLine, groupWords } from "../components/reply/ProcessList";
import { group, stepWords, unescapeJson, type ProcessEntry } from "../lib/process";
import { processMessages } from "../locales/process";

afterEach(() => cleanup());

const t = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);
const cmd = (over: Partial<ProcessEntry>): ProcessEntry => ({ kind: "tool", tool: "run_command", status: "ok", ...over });

describe("a command step's title", () => {
  const args = JSON.stringify({ command: "python3 -m pytest tests -q", why: "Run the tests to confirm the bug." });
  const detail = { view: "command", command: "python3 -m pytest tests -q", exit_code: 1, why: "Run the tests to confirm the bug.",
    purpose: { key: "run", params: { program: "python3" } } };

  it("is Arslan's reason when the step finished", () => {
    expect(stepWords(cmd({ argsSummary: args, detail: { ...detail, exit_code: 0 } }), t)).toBe("Run the tests to confirm the bug.");
  });

  it("is the code's reading, never the model's words, when the step failed or was refused", () => {
    const failed = stepWords(cmd({ status: "error", argsSummary: args, detail }), t);
    expect(failed).toContain('runcmd.purpose.run:{"program":"python3"}');
    expect(failed).toContain('process.exit:{"code":1}');
    expect(failed).not.toContain("confirm the bug");
    const refused = stepWords(cmd({ status: "error", refused: "gate", argsSummary: args }), t);
    expect(refused).toContain("process.refused_x");
    expect(refused).not.toContain("confirm the bug");
    expect(refused).toContain('"program\\":\\"python3');
  });

  it("reads a step that left the sandbox as its card did: the code's reading, the reason under it", () => {
    const outside = cmd({ argsSummary: args, detail: { ...detail, exit_code: 0, outside: true } });
    expect(stepWords(outside, t)).toBe('runcmd.purpose.run:{"program":"python3"}');
    render(<StepDetailView detail={{ view: "command", command: "python3 -m pytest", outside: true, why: "Run the tests." }} />);
    expect(screen.getByTestId("step-why")).toHaveTextContent("Run the tests.");
  });

  it("never uses the model's words on a live step, which has no command to open yet", () => {
    const live = cmd({ argsSummary: args });                                       // running or done, no detail
    expect(stepWords(live, t)).not.toContain("confirm the bug");
    expect(stepWords(live, t)).toContain("python3 -m pytest tests -q");
    expect(stepWords({ ...live, status: "running" }, t)).not.toContain("confirm the bug");
  });

  it("reads the program past a leading cd, live too (no detail yet)", () => {
    const live = cmd({ status: "error", argsSummary: '{"command": "cd /w/tally && python3 -m pytest"}' });
    expect(stepWords(live, t)).toContain('"program":"python3"');
  });

  it("never shows a literal \\n from a cut args_summary", () => {
    const cut = '{"command": "python3 - <<\'EOF\'\\nimport csv\\nrows = list(csv.reader(open(\\"week.csv\\")))[1:]\\nprint([r[0] for r in rows if not r[1].str';
    const title = stepWords(cmd({ argsSummary: cut }), t);
    expect(title).not.toContain("\\n");
    expect(title).toContain("python3 - <<'EOF'");
  });
});

describe("unescapeJson", () => {
  it("undoes escapes and drops a half escape where the cut fell", () => {
    expect(unescapeJson('a\\nb\\t\\"c\\"')).toBe('a\nb\t"c"');
    expect(unescapeJson("line\\nnext\\")).toBe("line\nnext");
  });
});

type Folded = Extract<ReturnType<typeof group>[number], { kind: "group" }>;

describe("reads and searches fold into one line", () => {
  it("folds a web search with the pages it opened, each kind counted in words", () => {
    const items = group([{ kind: "tool", tool: "web_search", status: "ok" }, { kind: "tool", tool: "web_extract", status: "ok" },
      { kind: "tool", tool: "web_extract", status: "ok" }]);
    expect(items).toHaveLength(1);
    expect(groupWords((items[0] as Folded).entries, t)).toBe(
      'process.group_search:{"count":1}process.group_joinprocess.group_web:{"count":2}');
  });

  it("folds local reads (files, folders, a file search) on their own line", () => {
    const items = group([{ kind: "tool", tool: "read_file", status: "ok" }, { kind: "tool", tool: "search_files", status: "ok" },
      { kind: "tool", tool: "list_dir", status: "ok" }, { kind: "tool", tool: "web_search", status: "ok" },
      { kind: "tool", tool: "web_extract", status: "ok" }]);
    expect(items).toHaveLength(2);
    expect(groupWords((items[0] as Folded).entries, t)).toBe('process.group_read:{"count":3}');
  });

  it("names what a file search looked for, a text or a name", () => {
    const search = (args: object) => stepWords({ tool: "search_files", status: "ok", argsSummary: JSON.stringify(args) }, t);
    expect(search({ glob: "Q3 deck" })).toBe('process.t_search_files_x:{"x":"Q3 deck"}');
    expect(search({ query: "total", glob: "*.py" })).toBe('process.t_search_files_x:{"x":"total"}');
  });

  it("never folds a failed step away", () => {
    const items = group([{ kind: "tool", tool: "read_file", status: "ok" }, { kind: "tool", tool: "read_file", status: "error" },
      { kind: "tool", tool: "read_file", status: "ok" }]);
    expect(items.map((i) => i.kind)).toEqual(["tool", "tool", "tool"]);
  });

  it("has its words in every language", () => {
    for (const [lang, bundle] of Object.entries(processMessages)) {
      const p = bundle as Record<string, string>;
      expect(p.group_join, lang).toBeTypeOf("string");
      for (const key of ["failed_x", "stepFailed", "stepRefused"]) expect(p[key], `${lang} ${key}`).toBeTruthy();
      expect(p.diffCounts, lang).toContain("{{added}}");
    }
  });
});

describe("an opened step", () => {
  it("shows the command and its first lines as code, with real line breaks, then +N lines", () => {
    render(<StepDetailView detail={{ view: "command", command: "python3 -m tally week.csv", exit_code: 0,
      head: { lines: ["item,qty", "    pens,12"], more: 118 } }} />);
    expect(screen.getByTestId("step-command")).toHaveTextContent("$ python3 -m tally week.csv");
    const out = screen.getByTestId("step-output").querySelector("pre")!;
    expect(out.textContent).toBe("item,qty\n    pens,12");
    expect(screen.getByTestId("step-output")).toHaveTextContent('process.moreLines:{"count":118}');
  });

  it("shows an edit as a numbered diff", () => {
    render(<StepDetailView detail={{ view: "edit", path: "tally/report.py", diff: {
      lines: [["-", 13, null, "    try:"], ["+", null, 13, "    return total"]], numbered: true, added: 1, removed: 1, more: 0 } }} />);
    const rows = screen.getByTestId("step-diff").querySelectorAll("[data-op]");
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toBe("13-     try:");
    expect(rows[1].getAttribute("data-op")).toBe("+");
  });

  it("shows raw JSON read, never escaped", () => {
    render(<StepDetailView detail={{ view: "generic" }} raw={{ args: '{"command": "a\\nb"}', result: "plain" }} />);
    fireEvent.click(screen.getByText("process.raw"));
    expect(screen.getByTestId("step-raw").textContent).toContain("command: a\nb");
    expect(screen.getByTestId("step-raw").textContent).not.toContain("\\n");
  });
});

describe("what Arslan said", () => {
  it("shows whole, as its own line, not cut at 400", () => {
    const long = "The total counted the header row. ".repeat(30);
    render(<NoteLine text={long} />);
    expect(screen.getByTestId("process-note").querySelector("p")!.textContent).toBe(long);
  });

  it("tells a failed step apart without colour: a ✕ named for a screen reader, and words that don't claim it ran", () => {
    render(<><StepLine entry={cmd({ argsSummary: '{"command":"ls"}', ms: 1200 })} />
      <StepLine entry={{ kind: "tool", tool: "read_file", status: "error", argsSummary: '{"path":"notes.md"}' }} />
      <StepLine entry={cmd({ status: "error", refused: "gate", argsSummary: '{"command":"ls"}' })} /></>);
    const marks = [...document.querySelectorAll("[data-mark]")];
    expect(marks.map((m) => m.getAttribute("data-mark"))).toEqual(["ok", "error", "error"]);
    expect(marks[1].textContent).toBe("✕");
    expect(screen.getByRole("img", { name: "process.stepFailed" })).toBeTruthy();
    expect(screen.getByRole("img", { name: "process.stepRefused" })).toBeTruthy();
    const titles = screen.getAllByTestId("step-title").map((e) => e.textContent);
    expect(titles[1]).toBe('process.failed_x:{"x":"notes.md"}');               // not "Read notes.md"
    expect(screen.queryAllByTestId("step-time")).toHaveLength(0);               // no time on a step that did not wait for you
  });
});
