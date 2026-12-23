/**
 * How a message came in (server: 0114, `arslan_messages.came_in`): the composer says "typed" only when all of the text
 * came from the keyboard, "pasted" when any of it was pasted or dropped, and nothing when that isn't known. The browser
 * says how each change was made in the input event's `inputType`; what the app puts in the box fires no such event.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { conv, talk, ws } = vi.hoisted(() => ({
  conv: { get: vi.fn(), set: vi.fn(), clear: vi.fn() },
  talk: { partial: undefined as undefined | ((text: string) => void), final: undefined as undefined | ((text: string) => void) },
  ws: { sent: [] as unknown[] },
}));
vi.mock("../api/conversationModel", () => ({ conversationModelApi: conv }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), fetchProviderModels: vi.fn(async () => ({ models: [] })) }));
vi.mock("../components/PushToTalk", () => ({
  default: (p: { onPartial: (text: string) => void }) => { talk.partial = p.onPartial; return null; },
}));
vi.mock("../hooks/useConversationMode", () => ({
  useConversationMode: (o: { onFinal: (text: string) => void }) => { talk.final = o.onFinal; return { phase: "idle", partial: "" }; },
}));
vi.mock("../hooks/useWebSocket", () => ({
  useWebSocket: () => ({ send: (frame: unknown) => ws.sent.push(frame), reconnecting: false, setLastMessageId: () => {} }),
}));

import type { SideChat } from "../api/sideChats";
import type { ProviderConfig } from "../api/client.types";
import type { Message } from "../types";
import OrchestratorChat from "../components/OrchestratorChat";
import SideChatTab from "../components/workbench/SideChatTab";
import { COMPOSER_INSERT_EVENT } from "../components/workbench/Reader";
import { cameInField, forgetCameIn, noteInput, takeCameIn } from "../lib/cameIn";
import { composerDrafts, discardComposerDraft } from "../lib/composerDrafts";
import { quoteIntoMain } from "../lib/quote";
import { useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });

/** One change of the text: how it was made, and what the box holds after it. */
type Step = [how: string | undefined, text: string];

describe("what a composer's changes say", () => {
  beforeEach(() => forgetCameIn("k"));
  /** The changes one after another, from `from`; then what a send of the last text says. */
  const after = (steps: Step[], from = "") => {
    let text = from;
    for (const [inputType, next] of steps) {
      noteInput("k", text, { target: { value: next }, nativeEvent: new InputEvent("input", { inputType }) });
      text = next;
    }
    return takeCameIn("k", text);
  };

  it.each<[string, Step[]]>([
    ["keys", [["insertText", "a"], ["insertText", "ab"]]],
    ["new lines", [["insertText", "a"], ["insertLineBreak", "a\n"], ["insertParagraph", "a\n\n"]]],
    ["a composition (Chinese, Japanese)", [["insertCompositionText", "n"], ["insertCompositionText", "ni"], ["insertText", "NI"]]],
    ["a composition as WebKit ends one", [["insertText", "a"], ["insertCompositionText", "ani"], ["deleteCompositionText", "a"],
      ["insertFromComposition", "aNI"]]],
    ["autocorrection", [["insertText", "teh"], ["insertReplacementText", "the"]]],
    ["deleting, cutting, dragging out", [["insertText", "abc"], ["deleteContentBackward", "ab"], ["deleteByCut", "a"]]],
    ["undo and redo of what was typed", [["insertText", "ab"], ["historyUndo", "a"], ["historyRedo", "ab"]]],
  ])("typed: %s", (_name, steps) => expect(after(steps)).toBe("typed"));

  it.each<[string, Step[]]>([
    ["a paste", [["insertFromPaste", "X"]]],
    ["a drop", [["insertFromDrop", "X"]]],
    ["typed around a paste", [["insertText", "a"], ["insertFromPaste", "aX"], ["insertText", "aXb"], ["deleteContentBackward", "aX"]]],
    ["a paste after text not known", [[undefined, "?"], ["insertFromPaste", "?X"], ["insertText", "?Xa"]]],
    ["a paste undone and redone in an emptied box", [["insertFromPaste", "X"], ["historyUndo", ""], ["historyRedo", "X"]]],
    ["a paste deleted, typed over, then brought back by one undo", [["insertFromPaste", "X"], ["deleteContentBackward", ""],
      ["insertText", "a"], ["historyUndo", "X"]]],
  ])("pasted: %s", (_name, steps) => expect(after(steps)).toBe("pasted"));

  it.each<[string, Step[]]>([
    ["no inputType", [[undefined, "a"], ["insertText", "ab"]]],
    ["a kind it does not know", [["insertText", "a"], ["insertFromYank", "aX"]]],
    ["a kind that only begins like a known one", [["insertTextFromElsewhere", "a"]]],
  ])("not known: %s", (_name, steps) => expect(after(steps)).toBeUndefined());

  it("starts afresh once emptied", () => {
    expect(after([["insertFromPaste", "X"], ["deleteContentBackward", ""], ["insertText", "a"]])).toBe("typed");
    expect(after([[undefined, "?"], ["deleteByCut", ""], ["insertText", "a"]])).toBe("typed");
  });

  it("starts afresh when emptied before the app puts a text there, and when the app emptied it", () => {
    after([["insertText", "a"]]);
    noteInput("k", "", { target: { value: "X" }, nativeEvent: new InputEvent("input", { inputType: "insertFromPaste" }) });
    noteInput("k", "X", { target: { value: "" }, nativeEvent: new InputEvent("input", { inputType: "deleteByCut" }) });
    expect(takeCameIn("k", "a suggestion")).toBeUndefined();
    noteInput("k", "", { target: { value: "X" }, nativeEvent: new InputEvent("input", { inputType: "insertFromPaste" }) });
    expect(after([["insertText", "a"]])).toBe("typed");
  });

  it("a discarded draft (a temporary conversation's) leaves nothing behind", () => {
    noteInput("k", "", { target: { value: "a" }, nativeEvent: new InputEvent("input", { inputType: "insertText" }) });
    discardComposerDraft("k");
    expect(takeCameIn("k", "a")).toBeUndefined();
  });

  it("starts afresh once sent, but an undo can bring the pasted text back", () => {
    expect(after([["insertFromPaste", "X"]])).toBe("pasted");
    expect(after([["insertText", "a"]])).toBe("typed");
    expect(after([["insertText", "a"], ["historyUndo", "X"]])).toBe("pasted");
  });

  it("text the app put there is not known, also typed around, and also when the same was typed and sent before", () => {
    expect(takeCameIn("k", "a suggestion")).toBeUndefined();
    expect(after([["insertText", "a suggestion!"]], "a suggestion")).toBeUndefined();
    expect(after([["insertText", "again"]])).toBe("typed");
    expect(takeCameIn("k", "again")).toBeUndefined();
    expect(after([["insertFromPaste", "a suggestion X"]], "a suggestion")).toBe("pasted");
  });

  it("text the app put there and he emptied does not come back typed", () => {
    expect(after([["deleteContentBackward", ""], ["historyUndo", "a suggestion"]], "a suggestion")).toBeUndefined();
  });

  it("is a field of the frame only when known", () => {
    expect([cameInField("typed"), cameInField("pasted"), cameInField(undefined)]).toEqual([{ came_in: "typed" }, { came_in: "pasted" }, {}]);
  });
});

const onSendMessage = vi.fn();
const configs = [
  { id: 1, label: "DeepSeek", provider: "deepseek", model: "deepseek-v4-flash", is_primary: true },
  { id: 3, label: "Anthropic", provider: "anthropic", model: "claude-sonnet-5-5", is_primary: false },
] as ProviderConfig[];
const said = (text: string): Message[] => [{ id: "41", sender: "user", senderName: "You", senderAvatar: "", text, timestamp: "10:00" }];
const mount = (chatHistory: Message[] = said("hi"), activeThread: unknown = null) => render(<OrchestratorChat chatHistory={chatHistory}
  setChatHistory={vi.fn()} spawns={[]} currentStyle="quartz" setCurrentStyle={vi.fn()} activeThread={activeThread as never}
  conversationId="c1" onSendMessage={onSendMessage} providerConfigs={configs} />);
const box = () => (document.getElementById("chat-message-input") ?? document.getElementById("landing-message-input")) as HTMLTextAreaElement;
/** What the last send said of how its text came in. */
const reported = () => onSendMessage.mock.calls.at(-1)?.[2]?.cameIn;

describe("the main conversation's composer", () => {
  beforeEach(() => { discardComposerDraft("c1"); conv.get.mockResolvedValue({ choice: null }); });
  afterEach(() => { cleanup(); vi.clearAllMocks(); useArslanStore.getState().clearError(); });

  it.each([["the first message's box", []], ["the conversation's box", said("hi")]])("%s: typed, pasted, typed around a paste", async (_name, history) => {
    const u = userEvent.setup();
    mount(history);
    await u.type(box(), "one{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["one", "typed"]);
    await u.click(box());
    await u.paste("two");
    await u.keyboard("{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["two", "pasted"]);
    await u.type(box(), "a ");
    await u.paste("b");
    await u.keyboard(" c{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["a b c", "pasted"]);
    await u.type(box(), "four{Enter}");
    expect(reported()).toBe("typed");
  });

  it.each<[string, () => void]>([
    ["a quoted reply", () => quoteIntoMain("as you said")],
    ["a file's path", () => window.dispatchEvent(new CustomEvent(COMPOSER_INSERT_EVENT, { detail: "`a.md`" }))],
    ["the speech button", () => talk.partial!("spoken words")],
  ])("%s makes it not known, also with typed words; with a paste too it is pasted", async (_name, put) => {
    const u = userEvent.setup();
    mount();
    for (const [more, expected] of [["", undefined], ["paste", "pasted"]] as const) {
      act(put);
      await u.type(box(), " please");
      if (more) await u.paste(more);
      await u.keyboard("{Enter}");
      expect(onSendMessage.mock.calls.at(-1)?.[0]).toContain("please");
      expect(reported()).toBe(expected);
    }
  });

  it("a suggestion he clicked is not known", async () => {
    const u = userEvent.setup();
    mount([]);
    await u.click(screen.getByText("orchestrator.preset_code_audit"));
    await u.type(box(), "{Enter}");
    expect(onSendMessage).toHaveBeenCalledTimes(1);
    expect(reported()).toBeUndefined();
  });

  it("a draft keeps what is known of it, and one the app wrote is not known", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    cleanup();
    mount();
    await u.type(box(), " done{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["half done", "typed"]);
    cleanup();
    composerDrafts.set("c1", "Start the project");
    mount();
    await u.type(box(), " now{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["Start the project now", undefined]);
  });

  it("a spoken turn of a voice conversation says nothing yet, whatever the box holds", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    act(() => talk.final!("what I said"));
    expect(onSendMessage).toHaveBeenLastCalledWith("what I said", undefined);
  });

  it.each(["typed", "pasted", undefined])("a resend on another model says again: %s", async (how) => {
    conv.set.mockResolvedValue({ choice: { config_id: 3, model: "claude-sonnet-5-5" } });
    const u = userEvent.setup();
    mount(said("Plan my week"));
    if (how === "typed") await u.type(box(), "Plan my week");
    else if (how === "pasted") { await u.click(box()); await u.paste("Plan my week"); }
    else act(() => talk.partial!("Plan my week"));
    await u.type(box(), "{Enter}");
    act(() => useArslanStore.getState().handleFrame({ type: "error", code: "LLM_ERROR", message: "Insufficient Balance",
      call: { role: "chat", provider: "deepseek", model: "deepseek-v4-flash" } } as never));
    await act(async () => { fireEvent.click(screen.getByTestId("chat-error-switch")); });
    expect(onSendMessage).toHaveBeenCalledTimes(2);
    expect([onSendMessage.mock.calls[1][0], reported()]).toEqual(["Plan my week", how]);
  });
});

describe("a side chat's composer", () => {
  const chat = { conversation_id: "side-1", parent_id: "c1", branch_message_id: 42, outside_at_start: false,
    created_at: "2026-11-15T10:00:00", message_count: 0, last_at: null } as SideChat;
  beforeEach(() => { forgetCameIn("side-1"); ws.sent.length = 0; });
  afterEach(cleanup);

  it.each([[false, "", "typed"], [true, "", undefined], [false, "X", "pasted"], [true, "X", "pasted"]])(
    "a quote above it: %s, pasted: '%s'", async (quote, paste, expected) => {
      if (quote) useWorkbench.getState().setSideQuote("side-1", "as you said");
      const u = userEvent.setup();
      render(<SideChatTab chat={chat} />);
      await u.type(screen.getByTestId("side-input"), "why");
      if (paste) await u.paste(paste);
      await u.click(screen.getByTestId("side-send"));
      const [frame] = ws.sent as { type: string; came_in?: string }[];
      expect(frame.type).toBe("user_message");
      expect(frame.came_in).toBe(expected);
    });
});
