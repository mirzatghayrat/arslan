/**
 * #1194's minimum (the mock approved 2026-12-06): a command step that left a process running says so in its title, and
 * its detail says plainly what the user can do: leave it, or end it in Activity Monitor (Arslan stops nothing). A step
 * whose check couldn't be made says that, never "nothing left".
 */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import { StepDetailView } from "../components/reply/ProcessList";
import { stepWords, type ProcessEntry } from "../lib/process";
import { processMessages } from "../locales/process";

afterEach(() => cleanup());

const t = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);
const cmd = (detail: Record<string, unknown>): ProcessEntry =>
  ({ kind: "tool", tool: "run_command", status: "ok", argsSummary: JSON.stringify({ command: "npm run dev &" }),
     detail: { view: "command", command: "npm run dev &", exit_code: 0, ...detail } });

describe("a command that left a process running", () => {
  it("says so in the step's title, with the first process's command", () => {
    const title = stepWords(cmd({ left_running: [{ pid: 4123, command: "node server.js" }] }), t);
    expect(title).toContain('process.leftRunning:{"count":1,"first":"node server.js","pid":4123}');
  });

  it("counts the ones not listed", () => {
    const title = stepWords(cmd({ left_running: [{ pid: 1, command: "a" }, { pid: 2, command: "b" }], left_running_more: 3 }), t);
    expect(title).toContain('"count":5');
  });

  it("says nothing when nothing was left, and nothing extra in the title when the check couldn't be made", () => {
    expect(stepWords(cmd({}), t)).not.toContain("leftRunning");
    expect(stepWords(cmd({ left_check: "unreadable" }), t)).not.toContain("leftRunning");
  });

  it("tells the user what they can do, naming the program as Activity Monitor lists it", () => {
    render(<StepDetailView detail={{ view: "command", command: "npm run dev &", exit_code: 0,
      left_running: [{ pid: 4123, command: "/usr/local/bin/node server.js" }] }} />);
    const line = screen.getByTestId("step-left-running");
    expect(line).toHaveTextContent("process.leftRunningDetail");
    expect(line).toHaveTextContent('"name":"node"');
    expect(line).toHaveTextContent('"pid":4123');
    expect(line).toHaveTextContent("/usr/local/bin/node server.js (pid 4123)");
  });

  it("says Arslan couldn't check, never that nothing was left", () => {
    render(<StepDetailView detail={{ view: "command", command: "true", exit_code: 0, left_check: "unreadable" }} />);
    expect(screen.getByTestId("step-left-unchecked")).toHaveTextContent("process.leftUnchecked");
    expect(screen.queryByTestId("step-left-running")).toBeNull();
  });

  it("has its words in every language, with both choices and the program's name", () => {
    for (const [lang, all] of Object.entries(processMessages)) {
      const m = all as Record<string, string>;
      for (const key of ["leftRunning_one", "leftRunning_other", "leftRunningDetail", "leftUnchecked"]) {
        expect(m[key], `${lang} ${key}`).toBeTruthy();
      }
      expect(m.leftRunningDetail, lang).toContain("{{name}}");
      expect(m.leftRunningDetail, lang).toContain("{{pid}}");
      expect(m.leftRunningDetail, lang).toContain("{{list}}");
      expect(m.leftRunning_other, lang).toContain("{{first}}");
    }
  });
});
