/** 0.1.66-final spec D3–D5, D7 (board "卡 2"): how a card is drawn in the Mac window's conversation (the "step" look). The same card
 *  components, the same rows and the same answers as today; only the look and the words of the rows change. Outside the window's
 *  conversation (the Inbox, the island) a card keeps today's look. */
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import RunCommandCard from "../components/RunCommandCard";
import { CardLookScope, type CardLook } from "../components/kit/cardLook";
import { unread } from "../lib/commandRisk";

afterEach(cleanup);
type Props = Partial<Parameters<typeof RunCommandCard>[0]>;
const STEP: CardLook = { look: "step", keys: true };
function card(props: Props = {}, look: CardLook | null = STEP) {
  const onConfirm = vi.fn(); const onCancel = vi.fn();
  const el = <RunCommandCard callId="c1" pretty="git push origin main" rules={["git-push"]} options={["once", "conversation", "always"]}
    alwaysLabel="git push" permKind="command" onConfirm={onConfirm} onCancel={onCancel} {...props} />;
  render(look ? <CardLookScope value={look}>{el}</CardLookScope> : el);
  return { onConfirm, onCancel };
}

describe("D3/D4: the card in the conversation", () => {
  it("shows the command in its box, today's rows in the board's words, once ticked, never Always; a row only selects", () => {
    const noteScope = vi.fn();
    const { onConfirm } = card({}, { ...STEP, noteScope });
    expect(screen.getByTestId("runcmd-card")).toHaveAttribute("data-look", "step");
    expect(screen.getByTestId("ask-step-command")).toHaveTextContent("git push origin main");
    expect(screen.getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual(
      ["kit.step.scope.once", 'kit.step.scope.conversationFor:{"label":"git push"}', 'kit.step.scope.always:{"label":"git push"}']);
    expect((screen.getByTestId("runcmd-scope-once") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByTestId("runcmd-scope-always") as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByTestId("runcmd-scope-conversation"));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(noteScope).toHaveBeenLastCalledWith('kit.step.scope.conversationFor:{"label":"git push"}');   // for the folded row (D6)
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("kit.step.confirm");
    expect(screen.getByTestId("runcmd-cancel")).toHaveTextContent("kit.step.cancel");
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c1", "conversation");
  });

  it("D5: a once-only kind offers no rows, and its buttons are named for the action", () => {
    card({ sandbox: "outside", permKind: "outside", options: ["once"] });
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("runcmd.runOutside");
    expect(screen.getByTestId("runcmd-cancel")).toHaveTextContent("runcmd.cancel");
  });

  it("a long command folds to one line and opens whole on a click; one that runs outside the sandbox is never folded", () => {
    card({ summary: { ...unread("git push origin main"), unsure: false } });   // read by the server: it may fold
    const box = screen.getByTestId("ask-step-command");
    expect(box).not.toHaveAttribute("data-whole");
    fireEvent.click(box);
    expect(screen.getByTestId("ask-step-command")).toHaveAttribute("data-whole", "true");
    cleanup();
    card({ sandbox: "outside", permKind: "outside", options: ["once"] });
    expect(screen.getByTestId("ask-step-command")).toHaveAttribute("data-whole", "true");
  });

  it("the input row: Enter declines with the note, as today's decline note does; it takes no focus by itself", () => {
    const { onCancel } = card();
    const input = screen.getByTestId("runcmd-note-input");
    expect(input).toHaveAttribute("placeholder", "kit.step.notePlaceholder");
    expect(input).not.toHaveFocus();
    fireEvent.change(input, { target: { value: "push to a branch" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onCancel).toHaveBeenCalledWith("c1", "push to a branch");
  });

  it("answers ⌘⏎ and esc only when it holds the keys (the oldest waiting card)", () => {
    const { onConfirm, onCancel } = card({}, { ...STEP, keys: false });
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("a background job's card carries its tag", () => {
    card({ background: true }, { ...STEP, tag: "kit.step.fromJob" });
    expect(screen.getByTestId("ask-step-tag")).toHaveTextContent("kit.step.fromJob");
  });
});

describe("D7: a delete that cannot be taken back", () => {
  const many = ["~/Downloads/a", "~/Downloads/b", "~/Downloads/c", "~/Downloads/d", "~/Downloads/e", "~/Downloads/f"];
  const RM: Props = { pretty: `rm -rf ${many.join(" ")}`, rules: ["delete-outside"], deleteMode: "sandboxed", deleteTargets: many,
                      alwaysLabel: "rm", permKind: "destructive" };

  it("is red, offers no rows, shows the command and every entry whole, starts on Cancel, and ⌘⏎ does nothing", () => {
    const { onConfirm } = card(RM);
    const el = screen.getByTestId("runcmd-card");
    expect(el).toHaveAttribute("data-irreversible", "true");
    expect(el.className).toContain("border-danger");
    expect(screen.getByTestId("ask-risk-row")).toHaveClass("text-danger");
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.getByTestId("ask-step-command")).toHaveAttribute("data-whole", "true");
    expect(screen.getByTestId("ask-step-command")).toHaveTextContent(`rm -rf ${many.join(" ")}`);
    for (const target of many) expect(screen.getByTestId("ask-step-deletes")).toHaveTextContent(target);
    expect(screen.getByTestId("runcmd-cancel")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("kit.step.deleteOnce");
    expect(screen.getByTestId("runcmd-run").className).toContain("danger");
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c1", "once");                  // this time only: Always is never sent unpicked
  });

  it("an irreversible step that is not a delete (a mail) keeps its own button name, red, with the rest of D7", () => {
    card({ pretty: "mail -s hi a@example.com", rules: ["send-mail"] });
    expect(screen.getByTestId("runcmd-card")).toHaveAttribute("data-irreversible", "true");
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("runcmd.run");
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
  });
});

describe("outside the window's conversation a card keeps today's look", () => {
  it("the Inbox's and the island's card: today's words, the note behind its link, the command folded", () => {
    card({}, null);
    expect(screen.getByTestId("runcmd-card")).not.toHaveAttribute("data-look");
    expect(screen.getAllByRole("radio").map((r) => r.closest("label")!.textContent)).toEqual(
      ["kit.scope.once", 'kit.scope.conversationFor:{"label":"git push"}', 'kit.scope.always:{"label":"git push"}']);
    expect(screen.getByTestId("runcmd-note-open")).toBeInTheDocument();
    expect(screen.queryByTestId("ask-step-command")).toBeNull();
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("runcmd.run");
  });
});
