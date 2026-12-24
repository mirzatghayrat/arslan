/** v0.1.69 (docs/specs/2026-12-23-slow-commands.md, rule 6): under a reply, the app's own line for each command of its
 *  turn that still runs or was stopped before it ended, from what the server stored, live and after a reload. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${Object.values(o).join(",")}` : k),
    i18n: { resolvedLanguage: "en", language: "en" },
  }),
}));
import { toUiMessages } from "../api/adapters";
import type { UnfinishedCommand } from "../api/client.types";
import { endedLine } from "../components/BackgroundProcesses";
import ReplyFooter from "../components/reply/ReplyFooter";
import { runningMessages } from "../locales/running";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

const RUNNING: UnfinishedCommand = { id: "b1", command: "npm run build", state: "running", stopped_by: null, exit_code: null,
  started: 1, ran_s: null };
const LIMIT: UnfinishedCommand = { ...RUNNING, id: "b2", command: "npm test", state: "time_limit", ran_s: 300 };
const store = () => useArslanStore.getState();
const history = (commands?: UnfinishedCommand[]) => act(() => store().handleFrame({ type: "history", messages: [
  { message_id: 1, role: "arslan", content: "All done.", spawn_id: null, run_id: 7,
    process: { steps: 1, failed: 0, ms: 5, ...(commands ? { commands } : {}) } }] } as never));
const send = (commands: UnfinishedCommand[], run_id = 7) =>
  act(() => store().handleFrame({ type: "unfinished_commands", run_id, commands } as never));
const lines = () => screen.queryAllByTestId("reply-unfinished").map((line) => line.textContent);
const show = () => {
  const [message] = toUiMessages(store().items);
  render(<ReplyFooter text={message.text} process={message.process!} latest />);
};

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(cleanup);

describe("the line under a reply", () => {
  it("names each command of the turn, after a reload", () => {
    history([RUNNING, LIMIT]);
    show();
    expect(lines()).toEqual(["npm run build· running.still", "npm test· running.ended.timeLimit:5 min"]);
  });

  it("follows what the server sends while the window is open, and goes when the command ended by itself", () => {
    history();
    show();
    expect(lines()).toEqual([]);
    send([RUNNING]);
    send([LIMIT], 8);
    expect(lines()).toEqual(["npm run build· running.still"]);
    send([]);
    expect(lines()).toEqual([]);
  });

  it("is read from the history again after a reconnect", () => {
    history([RUNNING]);
    send([RUNNING]);
    history();
    show();
    expect(lines()).toEqual([]);
  });

  it("says a capability is being added, not that it runs", () => {
    history([{ ...RUNNING, command: "excel-mcp-server 1.1.2", adding: true }]);
    show();
    expect(lines()).toEqual(["excel-mcp-server 1.1.2· capabilityList.import_adding"]);
  });

  it("says how each one was stopped", () => {
    const t = (key: string) => key;
    const by = (stopped_by: UnfinishedCommand["stopped_by"]) => endedLine({ ...LIMIT, state: "stopped", stopped_by }, t);
    expect([by("user"), by("run_end"), by(null)]).toEqual(
      ["running.ended.stoppedUser", "running.ended.stoppedTurn", "running.ended.stopped"]);
  });

  it("says from when it ran, and no length, where nobody saw the end", () => {
    const t = (key: string, vars?: Record<string, string>) => `${key} ${Object.keys(vars ?? {}).join()}`;
    const by = (stopped_by: UnfinishedCommand["stopped_by"], ran_s: number | null) =>
      endedLine({ ...RUNNING, state: "stopped", stopped_by, ran_s }, t);
    expect([by("app_quit", 9), by("next_start", null), by("app_gone", null)]).toEqual([
      "running.ended.stoppedAppQuit ran", "running.ended.stoppedNextStart since", "running.ended.goneWithApp since"]);
  });

  it("has its words in every language", () => {
    for (const words of Object.values(runningMessages)) {
      expect(words.still).toBeTruthy();
      for (const key of ["stoppedTurn", "stoppedAppQuit"] as const) expect(words.ended[key]).toContain("{{ran}}");
      for (const key of ["stoppedNextStart", "goneWithApp"] as const) expect(words.ended[key]).toContain("{{since}}");
    }
  });

  it("never says that a command nobody saw end was stopped", () => {
    const stopped = { en: "topped", zh: "停止", ja: "停止", es: "etenid", de: "estoppt", fr: "rrêté" };
    for (const [lang, word] of Object.entries(stopped)) {
      const { goneWithApp, stoppedNextStart } = runningMessages[lang as keyof typeof runningMessages].ended;
      expect([lang, stoppedNextStart.includes(word), goneWithApp.includes(word)]).toEqual([lang, true, false]);
    }
  });
});
