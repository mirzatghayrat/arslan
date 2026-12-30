/**
 * 0.1.59: no ghost reply after a reconnect. Seen recording the promo on v0.1.59-beta.2: after a
 * complete answer, a frozen half copy of it and a "working" row whose timer never stopped; the
 * database held one message. A replay cut by a second socket drop left the live stream set, and
 * `history` did not clear it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { turnWaitingSince } from "../components/LiveActivity";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";

const frame = (f: Record<string, unknown>) => useArslanStore.getState().handleFrame(f as never);
const state = () => useArslanStore.getState();
const ANSWER = "Here's your memo, turned into a to-do list for Pocket Garden: Ask the artist for the sketches.";
const history = (withAnswer: boolean) => frame({ type: "history", messages: [
  { message_id: 14, role: "user", content: "Transcribe the voice memo", spawn_id: null },
  ...(withAnswer ? [{ message_id: 15, role: "arslan", content: ANSWER, spawn_id: null, run_id: 14 }] : []),
] });
const messages = () => state().items.filter((it) => it.kind === "message");

beforeEach(() => useArslanStore.setState(initialArslanState(), true));

describe("a reconnect never leaves a ghost reply", () => {
  it("the reported sequence: a replay cut short, then history — one answer, no stream, no timer", () => {
    history(true);
    // Socket 2 re-attached while the run was still finishing: run_in_progress + a replay…
    frame({ type: "run_in_progress", run_id: 14 });
    frame({ type: "stream_start", source: "arslan", run_id: 14 });
    frame({ type: "stream_chunk", content: "Here's your memo, turned into a to-do list for Pocket Garden: " });
    frame({ type: "stream_chunk", content: "Ask the artist for the" });
    // …cut by a third drop. Socket 3: history only (the run has finished meanwhile).
    history(true);
    expect(messages().map((m) => m.id)).toEqual([14, 15]);
    expect(state().streaming).toBe(false);
    expect(state().streamingText).toBe("");
    expect(state().thinking).toBe(false);
    expect(state().workStartedAt).toBeNull();
  });

  it("a replayed stream_end for an answer already shown adds no second copy", () => {
    history(true);
    frame({ type: "stream_start", source: "arslan", run_id: 14 });
    frame({ type: "stream_chunk", content: ANSWER });
    frame({ type: "stream_end", message_id: 15, run_id: 14 });
    expect(messages().map((m) => m.id)).toEqual([14, 15]);
    expect(state().streaming).toBe(false);
  });

  it("a run still in flight is rebuilt by the replay after history and finishes once", () => {
    frame({ type: "stream_start", source: "arslan", run_id: 14 });
    frame({ type: "stream_chunk", content: "Here's your" });
    history(false);                       // the socket dropped mid-answer; the answer is not saved yet
    frame({ type: "run_in_progress", run_id: 14 });
    frame({ type: "stream_start", source: "arslan", run_id: 14 });
    frame({ type: "stream_chunk", content: ANSWER });
    expect(state().streamingText).toBe(ANSWER);  // rebuilt from the replay, not doubled
    frame({ type: "stream_end", message_id: 15, run_id: 14 });
    expect(messages().map((m) => [m.id, m.content])).toEqual([[14, "Transcribe the voice memo"], [15, ANSWER]]);
  });
});

describe("a window that reloads mid-turn counts from when things began (the server's ages)", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("the turn, the quiet spell, a running step, a finished step's length and the wait on a card", () => {
    // This window's own clock: far from the server's, and it doesn't matter.
    let now = 5_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
    history(false);
    frame({ type: "run_in_progress", run_id: 14, age_ms: 60_000 });
    frame({ type: "stream_start", source: "arslan", run_id: 14, age_ms: 60_000 });
    frame({ type: "tool_call", tool: "read_file", args_summary: "{}", age_ms: 50_000 });
    frame({ type: "tool_result", tool: "read_file", ok: true, summary: "", age_ms: 43_000 });
    frame({ type: "tool_call", tool: "run_command", args_summary: "{}", age_ms: 30_000 });
    expect(state().workStartedAt).toBe(now - 60_000);
    expect(state().lastStepAt).toBe(now - 30_000);
    expect(state().activitySteps[0].ms).toBe(7_000);
    expect(state().activitySteps[1].startedAt).toBe(now - 30_000);
    frame({ type: "propose_run_command", call_id: "aged-1", command: "ls", age_ms: 20_000 });
    expect(turnWaitingSince(state())).toBe(now - 20_000);
    now += 5_000;                                             // what comes live has no age
    frame({ type: "tool_result", tool: "run_command", ok: true, summary: "" });
    expect(state().activitySteps[1].ms).toBe(35_000);
    frame({ type: "stream_chunk", content: ANSWER });
    frame({ type: "stream_end", message_id: 15, run_id: 14 });
    expect(messages().at(-1)!.elapsedMs).toBe(65_000);
  });

  it("the quiet spell counts from the turn's last step, not from an older card or a background job's news", () => {
    const now = 5_000_000;
    vi.spyOn(Date, "now").mockReturnValue(now);
    history(false);
    frame({ type: "run_in_progress", run_id: 14, age_ms: 5_000 });
    frame({ type: "stream_start", source: "arslan", run_id: 14, age_ms: 5_000 });
    frame({ type: "propose_schedule", call_id: "old-1", name: "n", when: "daily", prompt: "p", age_ms: 600_000 });
    expect(state().lastStepAt).toBe(now - 5_000);
    frame({ type: "job_update", job_id: "j", goal: "g", phase: "working", step: "", outcome: null, detail: "", criteria: [] });
    frame({ type: "propose_run_command", call_id: "job-1", command: "ls", background: true });
    expect(state().lastStepAt).toBe(now - 5_000);
  });
});
