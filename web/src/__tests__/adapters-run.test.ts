import { describe, expect, it } from "vitest";
import { toUiRun } from "../api/adapters";

// Test-env t stub: echoes the key plus interpolated values (i18n is not initialized
// in tests — assertions expect key strings; see no-hardcoded-cjk.test.ts rationale).
const t = (k: string, o?: Record<string, unknown>) =>
  [k, ...Object.values(o ?? {}).map(String)].join(" ").trim();
import type { RunDetailDto } from "../api/client.types";

const base: RunDetailDto = {
  run: {
    id: 7, conversation_id: "c1", spawn_name: "Mermer",
    user_message: "查天气", total_ms: 1500, task_tokens: 42,
    status: "scored",
    model: null, provider: null, tokens_in: null, tokens_out: null,
    tokens_estimated: false, error_kind: null, error_text: null,
    system_prompt: null, injected_kb: null, injected_kb_sources: null,
    final_output: null,
  },
  steps: [
    { seq: 0, kind: "route", ref: { spawn_name: "Mermer" }, detail: {}, duration_ms: 80 },
    { seq: 1, kind: "dispatch", ref: { spawn_name: "Mermer" }, detail: {}, duration_ms: 1200 },
    { seq: 2, kind: "tool_call", ref: { tool: "web_search", ok: true }, detail: {}, duration_ms: 300 },
  ],
};

describe("toUiRun", () => {
  it("translates step kinds to human labels", () => {
    const ui = toUiRun(base, t);
    expect(ui.steps[0].label).toContain("Mermer");      // route → replay.step_route + spawn
    expect(ui.steps[1].label).toContain("Mermer");      // dispatch → replay.step_dispatch + spawn
    expect(ui.steps[2].label).toBe("replay.tool_web_search"); // web_search → its label key
  });

  it("RL1: a call refused before it ran says so, not that the tool was used", () => {
    const refused = { ...base, steps: [{ seq: 0, kind: "tool_call", detail: {}, duration_ms: 0,
      ref: { tool: "list_dir", ok: false, refused: "invalid_arguments_json" } }] };
    const [step] = toUiRun(refused, t).steps;
    expect(step.label).toBe("replay.step_refused list_dir");
    expect(step.ok).toBe(false);
  });

  it("marks the slowest step", () => {
    const ui = toUiRun(base, t);
    expect(ui.steps.find((s) => s.isSlowest)?.kind).toBe("dispatch");
  });

  it("carries no score, even for a run stored as scored before C7c-5a (v0.1.67)", () => {
    const ui = toUiRun(base, t) as unknown as Record<string, unknown>;
    for (const key of ["scored", "overallScore", "overallBadge", "dimensions", "spawnId"]) expect(ui).not.toHaveProperty(key);
  });

  it("exposes userMessage", () => {
    expect(toUiRun(base, t).userMessage).toBe("查天气");
  });
});
