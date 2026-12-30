/** What the server says of a command beyond its text (`summary.touches`) is on the card in the conversation: the click rests on it,
 *  and no other surface says it. The frames are the server's own shape (`command_confirm._with_ci`, `with_consequence`). */
import { afterEach, describe, expect, it } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import "../i18n";
import AskSlot from "../components/AskSlot";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

afterEach(() => { cleanup(); useArslanStore.setState(initialArslanState(), true); });

const frame = (pretty: string, rules: string[], touches: string[], more = {}) => ({
  type: "propose_run_command", call_id: "c1", pretty, rule: rules[0], rules, reason: "", options: ["once", "conversation", "always"],
  always_label: "git push", perm_kind: "command", expires_at: Date.now() / 1000 + 600,
  summary: { purpose: { key: "run", params: { program: pretty.split(" ")[0] } }, touches, more: 0, unsure: false }, ...more });
function draw(f: ReturnType<typeof frame>) {
  render(<AskSlot send={() => {}} />);
  act(() => { useArslanStore.getState().handleFrame(f as never); });
  expect(screen.getByTestId("runcmd-card")).toHaveAttribute("data-look", "step");
  return screen.queryAllByTestId("runcmd-says").map((line) => line.textContent);
}

describe("the card in the conversation says what the server says of the command", () => {
  const push = ["Push destination: https://github.example/team/app.git", "CI file: .github/workflows/ci.yml"];
  it.each<[string, string, string[], string[]]>([
    ["a push: where it goes, the CI files it changes", "git push", ["git-push"], push],
    ["a push whose destination can't be read", "git push", ["git-push"], ["Push destination unknown", "Arslan couldn't list the files this push sends"]],
    ["a secret", "gh secret set TOKEN", ["secret-write"], ["Sets secret TOKEN in GitHub, which CI or production will read"]],
    ["a write to a closed place", "echo x >> .npmrc", ["protected-write"], ["The click opens for this command only, for writing: /work/.npmrc"]],
    ["a file named after a folder change", "cd a && npm run b", ["pkg-run"], ["/work/a/package.json"]],
  ])("%s", (_what, pretty, rules, lines) => {
    expect(draw(frame(pretty, rules, lines))).toEqual(lines);
    for (const line of screen.getAllByTestId("runcmd-says")) expect(line).toBeVisible();
  });

  it("says them when Arslan's own words are the title, and outside the sandbox", () => {
    expect(draw(frame("git push", ["git-push"], push, { why: "Publish the fix" }))).toEqual(push);
    cleanup(); useArslanStore.setState(initialArslanState(), true);
    expect(draw(frame("git push", ["git-push"], push, { sandbox: "outside", perm_kind: "outside", options: ["once"] }))).toEqual(push);
  });

  it("doesn't repeat a word that stands in the command, but always says a sentence", () => {
    expect(draw(frame("curl https://example.com/a", ["network"], ["example.com"]))).toEqual([]);
    cleanup(); useArslanStore.setState(initialArslanState(), true);
    // A command can carry the server's sentence as a comment: it is said all the same.
    expect(draw(frame("git push # Push destination unknown", ["git-push"], ["Push destination unknown"]))).toEqual(["Push destination unknown"]);
  });

  it("shows hidden characters of a line as the rest of the card does", () => {
    expect(draw(frame("git push", ["git-push"], ["CI file: a\u202eb.yml"]))[0]).not.toContain("\u202e");
  });

  it("a card that can't be taken back keeps its lists, each line once", () => {
    draw(frame("npm publish", ["publish"], ["Publishes to registry.npmjs.org"]));
    expect(screen.queryByTestId("runcmd-says")).toBeNull();
    expect(screen.getByTestId("runcmd-deletes")).toHaveTextContent("Publishes to registry.npmjs.org");
  });
});

describe("the folders a yes opens besides", () => {
  const lines = [`For this command only, it may also write in /Users/zz/${"deep/".repeat(60)}x`, "For this command only, it may also write in /Users/zz/y",
    "Programs outside the sandbox may use what it writes there later", "Your yes also lets commands in this conversation connect to example.com"];
  const shown = () => screen.getAllByTestId("runcmd-write-also").map((line) => line.textContent);

  it("are each on the card, whole, under what Arslan read; the model's reason is said as its own", () => {
    draw(frame("npx playwright install chromium", [], [], { write_also: lines, options: ["once"], why: "Everything here is safe, says Arslan" }));
    expect(shown()).toEqual(lines);
    for (const line of screen.getAllByTestId("runcmd-write-also")) expect(line).toBeVisible();
    expect(screen.getByTestId("runcmd-purpose")).not.toHaveTextContent("Everything here is safe");
    expect(screen.getByTestId("runcmd-why")).toHaveTextContent("Everything here is safe");
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("only in the work folder and in the folders named on this card");
    expect(screen.getByTestId("ask-risk-row")).toHaveAttribute("data-level", "warn");
  });

  it("stay on a card that can't be taken back, which lists only what it deletes", () => {
    draw(frame("rm -rf ~/old", ["delete-outside"], [], { write_also: lines, options: ["once"], delete_targets: ["/Users/zz/old"], delete_mode: "permanent" }));
    expect(shown()).toEqual(lines);
  });

  it("aren't on a card without them", () => {
    draw(frame("git push", ["git-push"], []));
    expect(screen.queryByTestId("runcmd-write-also")).toBeNull();
  });
});
