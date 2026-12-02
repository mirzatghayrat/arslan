/**
 * RL1 follow-up (review of #1073): a step refused before it ran (`refused`, the refusal's code) is worded as refused
 * in the conversation's step list and Activity, never as the tool having been used; the string exists in six languages.
 */
import { describe, expect, it } from "vitest";
import { stepWords } from "../lib/process";
import { toEntries } from "../components/reply/ProcessList";
import { processMessages } from "../locales/process";
import { stepText } from "../components/activity/RunsLane";

const t = (k: string, o?: Record<string, unknown>) => [k, ...Object.values(o ?? {}).map(String)].join(" ");

describe("a refused step", () => {
  it("says refused, with the tool", () => {
    expect(stepWords({ tool: "list_dir", status: "error", refused: "invalid_arguments_json" }, t))
      .toBe("process.refused_x list dir");
    expect(stepWords({ tool: "read_file", status: "error" }, t)).not.toContain("refused");
  });

  it("keeps the mark from the server's process list", () => {
    const [entry] = toEntries({ run_id: 1, status: "recorded",
      entries: [{ kind: "tool", tool: "list_dir", ok: false, refused: "invalid_arguments_json" }] });
    expect(entry.refused).toBe("invalid_arguments_json");
  });

  it("is worded refused in Activity's step list and lane", () => {
    expect(stepText({ kind: "tool", tool: "list_dir", ok: false, refused: "invalid_arguments_json" }, t))
      .toBe("process.refused_x list dir");
    expect(stepText({ kind: "tool", tool: "list_dir", ok: false }, t)).not.toContain("refused");
  });

  it.each(Object.entries(processMessages))("%s has the string", (_lang, messages) => {
    expect((messages as Record<string, string>).refused_x).toContain("{{x}}");
  });
});
