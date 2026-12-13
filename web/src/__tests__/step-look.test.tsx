/** 0.1.66-final spec D3–D5, D7 (board "卡 2"): how a card is drawn in the Mac window's conversation (the "step" look). The same card
 *  components, the same rows and the same answers as today; only the look and the words of the rows change. Outside the window's
 *  conversation (the Inbox, the island) a card keeps today's look. */
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import RunCommandCard from "../components/RunCommandCard";
import ActionApprovalCard from "../components/ActionApprovalCard";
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

  it("never flattens a command: every line as sent, wrapped; a long one scrolls in its box; an outside one is whole", () => {
    card({ pretty: "echo done\ngit push --force origin main", summary: { ...unread("echo done"), unsure: false } });
    const box = screen.getByTestId("ask-step-command");
    expect(box.tagName).toBe("PRE");
    expect(box.textContent).toBe("echo done\ngit push --force origin main");      // the newline is kept, not a space
    expect(box.className).toContain("whitespace-pre-wrap");
    expect(box.className).not.toContain("truncate");
    expect(box.className).toContain("overflow-y-auto");
    cleanup();
    card({ sandbox: "outside", permKind: "outside", options: ["once"] });
    expect(screen.getByTestId("ask-step-command")).toHaveAttribute("data-whole", "true");
    expect(screen.getByTestId("ask-step-command").className).not.toContain("overflow-y-auto");
  });

  it("never labels the title as Arslan's words, and draws no grey reading line under it (the owner, 2026-12-14)", () => {
    card({ why: "Publish the fix" });
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Publish the fix");
    expect(screen.queryByText("kit.purposeFromArslan")).toBeNull();
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();
    expect(screen.queryByText(/^runcmd\.purpose\./)).toBeNull();
    expect(screen.getByTestId("ask-step-command")).toHaveTextContent("git push origin main");
  });

  it("keeps a typed note and a ticked row when the card is drawn again elsewhere (same call id)", () => {
    card({}, { ...STEP, callId: "draft-1" });
    fireEvent.change(screen.getByTestId("runcmd-note-input"), { target: { value: "half typed" } });
    fireEvent.click(screen.getByTestId("runcmd-scope-conversation"));
    cleanup();
    card({}, { ...STEP, callId: "draft-1" });
    expect(screen.getByTestId("runcmd-note-input")).toHaveValue("half typed");
    expect((screen.getByTestId("runcmd-scope-conversation") as HTMLInputElement).checked).toBe(true);
    cleanup();
    card({}, { ...STEP, callId: "other" });
    expect(screen.getByTestId("runcmd-note-input")).toHaveValue("");
  });

  it("P1: a key aimed at a card not wholly on screen brings it into view and answers nothing", () => {
    const reveal = vi.fn();
    let seen = false;
    const { onConfirm, onCancel } = card({}, { ...STEP, inView: () => seen, reveal });
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
    expect(reveal).toHaveBeenCalledTimes(2);
    seen = true;
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).toHaveBeenCalledWith("c1", "once");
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

  it("answers ⌘⏎ and esc only when it holds the keys (the oldest waiting card), and shows the key hints only then", () => {
    card();
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("⌘⏎");
    expect(screen.getByTestId("runcmd-cancel")).toHaveTextContent("esc");
    cleanup();
    const { onConfirm, onCancel } = card({}, { ...STEP, keys: false });
    expect(screen.getByTestId("runcmd-run")).not.toHaveTextContent("⌘⏎");
    expect(screen.getByTestId("runcmd-cancel")).not.toHaveTextContent("esc");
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
    expect(screen.getByTestId("ask-step-deletes")).toHaveTextContent("kit.step.list.delete");
    expect(screen.getByTestId("runcmd-cancel")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("kit.step.do.delete");
    expect(screen.getByTestId("runcmd-run").className).toContain("danger");
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c1", "once");                  // this time only: Always is never sent unpicked
  });

  it("an irreversible step that is not a delete (a mail): its button is the action's name, red, with the rest of D7; its list says where it sends", () => {
    const { onConfirm } = card({ pretty: "mail -s hi boss@example.com", rules: ["send-mail"], summary: { ...unread("mail"), touches: ["boss@example.com"], unsure: false } });
    expect(screen.getByTestId("runcmd-card")).toHaveAttribute("data-irreversible", "true");
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("kit.step.do.send");
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.getByTestId("ask-step-deletes")).toHaveTextContent("kit.step.list.sendboss@example.com");
    expect(screen.getByTestId("ask-step-deletes")).not.toHaveTextContent("kit.step.list.delete");
    expect(screen.getByTestId("runcmd-cancel")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("a money command and a red action card (send, pay) are D7 too, each keeping its own button name", () => {
    const { onConfirm } = card({ pretty: "pay 10", rules: [], permKind: "money", options: ["once"] });
    expect(screen.getByTestId("runcmd-card")).toHaveAttribute("data-irreversible", "true");
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("kit.step.do.pay");
    expect(screen.getByTestId("runcmd-cancel")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).not.toHaveBeenCalled();
    cleanup();
    const onAction = vi.fn();
    render(<CardLookScope value={STEP}><ActionApprovalCard kind="app" target="Bank" detail="" title="Pay 10 to Li?"
      options={["once"]} permKind="money" onConfirm={onAction} onCancel={vi.fn()} /></CardLookScope>);
    expect(screen.getByTestId("action-card")).toHaveAttribute("data-irreversible", "true");
    expect(screen.queryAllByRole("radio")).toHaveLength(0);
    expect(screen.getByTestId("action-deny")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onAction).not.toHaveBeenCalled();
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

describe("D7 on another machine", () => {
  it("a remote command that sends: the machine is said apart, the list holds only the action's own targets", () => {
    card({ pretty: "mail -s hi team@example.com", rules: ["send-mail"], remoteHost: "deploy@10.0.0.5", fingerprints: ["SHA256:x"],
           options: ["once"], summary: { ...unread("mail"), touches: ["team@example.com"], unsure: false } });
    expect(screen.getByTestId("ask-step-host")).toHaveTextContent('kit.step.onHost:{"host":"deploy@10.0.0.5"}');
    expect(screen.getByTestId("ask-step-deletes")).toHaveTextContent("kit.step.list.sendteam@example.com");
    expect(screen.getByTestId("ask-step-deletes")).not.toHaveTextContent("deploy@10.0.0.5");
  });
});
