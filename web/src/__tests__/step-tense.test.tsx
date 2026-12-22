// A step's row is in the past tense only once the step has run. While its card waits it read "Ran mkdir …", with nothing
// run; after a No, or no answer, it says it never ran. Live and in the reopened list, for every tool that can wait.
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import ConversationStage from "../components/conversation/ConversationStage";
import { PlanStepSlots, StepLine, Timeline, toEntries } from "../components/reply/ProcessList";
import { fromSteps, stepWords } from "../lib/process";
import { runKeyOf } from "../lib/stepKinds";
import { uiMessages } from "../locales/ui";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(cleanup);
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
const key = (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k);

/** Every kind of tool that can wait on a card, with what its row names. */
const TOOLS: [string, string, string][] = [
  ["run_command", '{"command":"mkdir demo"}', "mkdir demo"],
  ["ssh_run", '{"command":"uptime"}', "uptime"],
  ["write_file", '{"path":"notes.md"}', "notes.md"],
  ["edit_file", '{"path":"notes.md"}', "notes.md"],
  ["read_file", '{"path":"notes.md"}', "notes.md"],
  ["schedule_task", '{"name":"Weekly"}', "Weekly"],
  ["desktop_click", '{"app":"Notes"}', "Notes"],
  ["browser_click", '{"element":"Send"}', "Send"],
  ["create_skill", '{"name":"Report"}', "Report"],
  ["import_memories", "{}", "import memories"],
  ["propose_capability", "{}", "propose capability"],
  ["verify", '{"folder":"app"}', "app"],
  ["mcp_3_send_mail", "{}", "send_mail"],
];

function Rows({ plan }: { plan: boolean }) {
  const steps = useArslanStore((s) => s.activitySteps);
  const entries = fromSteps(steps);
  return plan ? <PlanStepSlots entries={entries} runKey={runKeyOf(12)} where="live">{entries.map((e, i) => <StepLine key={i} entry={e} />)}</PlanStepSlots>
    : <Timeline entries={entries} runKey={runKeyOf(12)} />;
}
function open(tool: string, args: string, plan = false) {
  useArslanStore.setState({ activeRunId: 12 });
  render(<ConversationStage send={vi.fn()} conversationId="c1" temporary onOpenConversation={vi.fn()} onOpenModelSettings={vi.fn()}>
    {({ footer }) => <div><Rows plan={plan} />{footer}</div>}</ConversationStage>);
  frame({ type: "tool_call", tool, args_summary: args, call: 3 });
}
const card = (id: string) => frame({ type: "propose_run_command", call_id: id, pretty: "mkdir demo", reason: "", rules: [], perm_kind: "command",
  options: ["once"] });
const title = () => screen.getByTestId("step-title").textContent!;

describe("a step whose card is open", () => {
  it.each(TOOLS.flatMap(([tool, args, x]) => [false, true].map((plan) => [tool, args, x, plan] as const)))(
    "%s waits for the user, and is not said to have run", (tool, args, x, plan) => {
      open(tool, args, plan);
      expect(title()).toBe(key("ui.stepRunning", { x }));
      card(`wait-${tool}-${plan}`);
      expect(title()).toBe(key("ui.stepWaiting", { x }));
    });
});

describe("once the card ends", () => {
  it.each(TOOLS.flatMap(([tool, args, x]) => (["declined", "expired"] as const).map((outcome) => [tool, args, x, outcome] as const)))(
    "%s never ran (%s, %s: %s)", (tool, args, x, outcome) => {
      const id = `end-${tool}-${outcome}`;
      open(tool, args);
      card(id);
      frame({ type: "card_resolved", call_id: id, outcome });
      // The server's code for a card nobody answered: not a refusal, so its row says only that it didn't run.
      const [refused, words, tag] = outcome === "expired" ? ["no_answer", "ui.stepNotRunX", "ui.stepNotRun"]
        : ["refused", "process.refused_x", "process.stepRefused"];
      frame({ type: "tool_result", tool, ok: false, summary: "", call: 3, refused });
      // a command by the code's reading of it ("Run mkdir"), as its card has it; anything else by what it works on
      expect(title()).toBe(tool === "run_command" ? stepWords({ tool, argsSummary: args, status: "error", refused }, key)
        : key(words, { x }));
      expect(title().startsWith(`${words}:`)).toBe(true);
      expect(screen.getByTestId("card-mark")).toHaveAttribute("data-outcome", outcome);
      expect(screen.getByTestId("step-tag").textContent).toBe("");               // the mark says why; no "failed" beside it
      const [reopened] = toEntries({ run_id: 12, status: "recorded",
        entries: [{ kind: "tool", tool, ok: false, args_summary: args, call: 3, refused }] });
      expect(stepWords(reopened, key)).toBe(title());                            // reopened: the same words
      cleanup();
      render(<><Timeline entries={[reopened]} runKey="reopened" /><StepLine entry={reopened} /></>);
      expect(screen.getByTestId("step-tag").textContent).toBe(tag);              // no mark there: its tag and its cross say it
      expect(screen.getByRole("img", { name: tag })).toBeTruthy();
    });

  it("a yes: in progress while it runs, in the past once it has", () => {
    open("run_command", '{"command":"mkdir demo"}');
    card("yes");
    frame({ type: "card_resolved", call_id: "yes", outcome: "approved" });
    expect(title()).toBe(key("ui.stepRunning", { x: "mkdir demo" }));
    frame({ type: "tool_result", tool: "run_command", ok: true, summary: "", call: 3, exit_code: 0 });
    expect(title()).toBe(key("process.t_run_command_x", { x: "mkdir demo" }));
  });
});

it("a computer Arslan only asked to register is not said to be registered, while its card waits or after", () => {
  // The tool answers at once: the card is its whole result, and only the user's answer registers anything.
  open("enroll_node", "{}");
  frame({ type: "propose_enroll_node", call_id: "enrol", name: "studio", host: "10.0.0.2", user: "me", fingerprints: [] });
  frame({ type: "tool_result", tool: "enroll_node", ok: true, summary: "", call: 3 });
  expect(title()).toBe(key("ui.stepWaiting", { x: "enroll node" }));
  frame({ type: "card_resolved", call_id: "enrol", outcome: "expired" });
  expect(title()).toBe("ui.stepAskedToRegister");
});

it("has its words in all six languages", () => {
  for (const messages of Object.values(uiMessages) as Record<string, string>[]) {
    expect(messages.stepWaiting).toContain("{{x}}");
    expect(messages.stepRunning).toContain("{{x}}");
    expect(messages.stepAskedToRegister).toBeTruthy();
    expect(messages.stepNotRunX).toBe(`${messages.stepNotRunX.split("{{x}}")[0]}{{x}}`);
    expect(messages.stepNotRun).toBeTruthy();
  }
});
