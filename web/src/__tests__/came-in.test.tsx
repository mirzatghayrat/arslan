/**
 * How a message came in (server: 0114, `arslan_messages.came_in` and `pasted_at`): the composer says "typed", "spoken",
 * "pasted", or "mixed" with the places of the text that isn't his, and nothing when that isn't known. The browser says
 * how each change was made in the input event's `inputType`; what the app puts in the box fires no such event.
 */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { conv, talk, ws } = vi.hoisted(() => ({
  conv: { get: vi.fn(), set: vi.fn(), clear: vi.fn() },
  talk: { partial: undefined as undefined | ((text: string) => void), settled: undefined as undefined | ((text: string) => void), final: undefined as undefined | ((text: string) => void) },
  ws: { sent: [] as unknown[] },
}));
vi.mock("../api/conversationModel", () => ({ conversationModelApi: conv }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), fetchProviderModels: vi.fn(async () => ({ models: [] })) }));
vi.mock("../components/PushToTalk", () => ({
  default: (p: { onPartial: (text: string) => void; onFinal: (text: string) => void }) => {
    talk.partial = p.onPartial;
    talk.settled = p.onFinal;
    return null;
  },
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
import { forgetCameIn, noteInput, noteSpoken, takeCameIn } from "../lib/cameIn";
import { composerDrafts, discardComposerDraft } from "../lib/composerDrafts";
import { quoteIntoMain } from "../lib/quote";
import { useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });

/** One change of the text: how it was made, and what the box holds after it. */
type Step = [how: string | undefined, text: string];

const EMOJI = "\u{1F600}", RARE = "\u{20BB7}";

describe("what a composer's changes say", () => {
  beforeEach(() => forgetCameIn("k"));
  const change = (inputType: string | undefined, before: string, value: string) =>
    noteInput("k", before, { target: { value }, nativeEvent: new InputEvent("input", { inputType }) });
  /** The changes one after another, from `from`; then what a send of the last text says: the value, or for "mixed" the
   * text with each place in brackets, cut as the server does it, by code points. */
  const after = (steps: Step[], from = "") => {
    let text = from;
    for (const [inputType, next] of steps) {
      change(inputType, text, next);
      text = next;
    }
    return shown(text);
  };
  const shown = (text: string) => {
    const got = takeCameIn("k", text);
    if (got?.came_in !== "mixed") {
      expect(got?.pasted_at).toBeUndefined();
      return got?.came_in;
    }
    const points = [...text.trim()];
    let out = "", last = 0;
    for (const [start, end] of got.pasted_at!) {
      expect(start >= last && end > start && end <= points.length).toBe(true);
      out += `${points.slice(last, start).join("")}[${points.slice(start, end).join("")}]`;
      last = end;
    }
    return out + points.slice(last).join("");
  };

  it.each<[string, Step[]]>([
    ["keys", [["insertText", "a"], ["insertText", "ab"]]],
    ["new lines", [["insertText", "a"], ["insertLineBreak", "a\n"], ["insertParagraph", "a\n\n"]]],
    ["a composition (Chinese, Japanese)", [["insertCompositionText", "n"], ["insertCompositionText", "ni"], ["insertText", "NI"]]],
    ["a composition as WebKit ends one", [["insertText", "a"], ["insertCompositionText", "ani"], ["deleteCompositionText", "a"],
      ["insertFromComposition", "aNI"]]],
    ["autocorrection", [["insertText", "teh"], ["insertReplacementText", "the"]]],
    ["deleting, cutting, dragging out", [["insertText", "abc"], ["deleteContentBackward", "ab"], ["deleteByCut", "a"]]],
    ["an undo that only takes back", [["insertText", "ab"], ["historyUndo", "a"]]],
    ["a pasted space", [["insertText", "a"], ["insertFromPaste", "a "], ["insertText", "a b"]]],
  ])("typed: %s", (_name, steps) => expect(after(steps)).toBe("typed"));

  it.each<[string, Step[]]>([
    ["a paste", [["insertFromPaste", "X"]]],
    ["a drop", [["insertFromDrop", "X"]]],
    ["a paste with only spaces of his around it", [["insertText", "  "], ["insertFromPaste", "  X"], ["insertText", "  X \n"]]],
    ["two pastes with only a space of his between", [["insertFromPaste", "X"], ["insertText", "X "], ["insertFromPaste", "X Y"]]],
    ["a paste of what he had typed, right beside it", [["insertText", "one"], ["insertFromPaste", "oneone"]]],
    ["a paste he edited inside", [["insertText", "fix "], ["insertFromPaste", "fix one two"], ["insertText", "fix one, two"]]],
    ["a paste he deleted", [["insertText", "fix "], ["insertFromPaste", "fix X"], ["deleteContentBackward", "fix "]]],
    ["a line pasted twice, one copy edited", [["insertText", "a "], ["insertFromPaste", "a one two"], ["insertText", "a one two b "],
      ["insertFromPaste", "a one two b one two"], ["deleteContentBackward", "a one two b one tw"]]],
    ["a short piece edited, whole only inside a longer one", [["insertText", "a "], ["insertFromPaste", "a cat"], ["insertText", "a cat, "],
      ["insertFromPaste", "a cat, the cat sat"], ["deleteContentForward", "a at, the cat sat"]]],
    ["a paste undone and redone among his words: two pieces, one place", [["insertText", "a "], ["insertFromPaste", "a X"], ["historyUndo", "a "],
      ["historyRedo", "a X"]]],
  ])("pasted: %s", (_name, steps) => expect(after(steps)).toBe("pasted"));

  it.each<[string, Step[]]>([
    ["no inputType", [[undefined, "a"]]],
    ["a kind it does not know", [["insertFromYank", "X"]]],
    ["a kind that only begins like a known one", [["insertTextFromElsewhere", "a"]]],
    ["a paste undone and redone in an emptied box", [["insertFromPaste", "X"], ["historyUndo", ""], ["historyRedo", "X"]]],
    ["a paste deleted, typed over, then brought back by one undo", [["insertFromPaste", "X"], ["deleteContentBackward", ""],
      ["insertText", "a"], ["historyUndo", "X"]]],
  ])("not known: %s", (_name, steps) => expect(after(steps)).toBeUndefined());

  it.each<[string, Step[], string]>([
    ["in the middle of typed text", [["insertText", "fix  please"], ["insertFromPaste", "fix a.b please"]], "fix [a.b] please"],
    ["a drop", [["insertText", "fix "], ["insertFromDrop", "fix X"]], "fix [X]"],
    ["over a selection", [["insertText", "fix this now"], ["insertFromPaste", "fix X=1 now"]], "fix [X=1] now"],
    ["typed around it afterwards", [["insertFromPaste", "X"], ["insertText", "X b"], ["insertText", "a X b"]], "a [X] b"],
    ["a line pasted twice", [["insertText", "a "], ["insertFromPaste", "a one"], ["insertText", "a one b "], ["insertFromPaste", "a one b one"]],
      "a [one] b [one]"],
    ["a short piece after a longer one that holds it", [["insertFromPaste", "the cat sat"], ["insertText", "the cat sat on "],
      ["insertFromPaste", "the cat sat on cat"]], "[the cat sat] on [cat]"],
    ["the same words typed elsewhere are marked too", [["insertText", "one b "], ["insertFromPaste", "one b one"]], "[one] b [one]"],
    ["two pieces side by side are one place", [["insertText", "a "], ["insertFromPaste", "a X"], ["insertFromPaste", "a XY"]], "a [XY]"],
    ["characters of two units before it", [["insertText", `${EMOJI}${RARE} `], ["insertFromPaste", `${EMOJI}${RARE} X`], ["insertText", `${EMOJI}${RARE} X b`]],
      `${EMOJI}${RARE} [X] b`],
    ["an emoji beside one that shares its first half", [["insertText", `a ${EMOJI}`], ["insertFromPaste", `a \u{1F601}${EMOJI}`]], `a [\u{1F601}]${EMOJI}`],
    ["an emoji in it", [["insertText", "a "], ["insertFromPaste", `a ${EMOJI}X`], ["insertText", `a ${EMOJI}X b`]], `a [${EMOJI}X] b`],
    ["a composition around it", [["insertCompositionText", "ni"], ["insertFromComposition", RARE], ["insertFromPaste", `${RARE}X`],
      ["insertCompositionText", `${RARE}Xhao`], ["deleteCompositionText", `${RARE}X`], ["insertFromComposition", `${RARE}X${RARE}`]], `${RARE}[X]${RARE}`],
    ["lines ended as Windows does", [["insertText", "a "], ["insertFromPaste", "a one\r\ntwo\r\n"], ["insertText", "a one\r\ntwo\r\nb"]], "a [one\r\ntwo]\r\nb"],
    ["spaces at both ends of the message and of the paste", [["insertText", "  a "], ["insertFromPaste", "  a  X  "], ["insertText", "  a  X   b  "]], "a  [X]   b"],
    ["what an undo brings back", [["insertText", "a X"], ["deleteContentBackward", "a "], ["historyUndo", "a X"]], "a [X]"],
    ["an undo beside a paste", [["insertText", "a "], ["insertFromPaste", "a X"], ["insertText", "a X b"], ["historyUndo", "a X"], ["historyRedo", "a X b"]], "a [X] [b]"],
    ["an input of a kind it does not know", [["insertText", "a "], ["insertFromYank", "a X"]], "a [X]"],
  ])("mixed: %s", (_name, steps, expected) => expect(after(steps)).toBe(expected));

  it("says pasted, not mixed, with more places than the server takes", () => {
    const text = (n: number) => "a X ".repeat(n);
    expect(after([["insertText", `${text(200).slice(0, -2)}`], ["insertFromPaste", text(200)]])).toBe(text(200).trim().replaceAll("X", "[X]"));
    expect(after([["insertText", `${text(201).slice(0, -2)}`], ["insertFromPaste", text(201)]])).toBe("pasted");
  });

  it("starts afresh once emptied", () => {
    expect(after([["insertFromPaste", "X"], ["deleteContentBackward", ""], ["insertText", "a"]])).toBe("typed");
    expect(after([[undefined, "?"], ["deleteByCut", ""], ["insertText", "a"]])).toBe("typed");
    change("insertFromPaste", "", "X");
    change("insertText", "", "a");                                            // the app emptied it
    expect(shown("a")).toBe("typed");
    change("insertFromPaste", "", "X");
    change("deleteContentBackward", "X", "");
    expect(shown("a suggestion")).toBeUndefined();                            // the app put it in the emptied box
  });

  it("starts afresh once sent", () => {
    expect(after([["insertFromPaste", "X"]])).toBe("pasted");
    expect(after([["insertText", "a"]])).toBe("typed");
    expect(shown("a")).toBeUndefined();                                       // the app put the same back
  });

  it("a discarded draft (a temporary conversation's) leaves nothing behind", () => {
    change("insertText", "", "a");
    discardComposerDraft("k");
    expect(shown("a")).toBeUndefined();
  });

  it("text the app put there is not known alone, and has a place among his words", () => {
    expect(shown("a suggestion")).toBeUndefined();
    expect(after([["insertText", "a suggestion!"]], "a suggestion")).toBe("[a suggestion]!");
    expect(after([["insertText", "a suggest!ion"]], "a suggestion")).toBeUndefined();
    expect(after([["insertFromPaste", "a suggestionX"]], "a suggestion")).toBe("pasted");
    expect(after([["insertFromPaste", "a suggestionX"], ["insertText", "a suggest!ionX"]], "a suggestion")).toBe("pasted");
  });

  it("speech takes the place of all before it; the keyboard leaves it spoken, a paste makes it mixed", () => {
    change("insertFromPaste", "", "X");
    noteSpoken("k", "call");
    noteSpoken("k", "call home");
    expect(after([["insertText", "call home."], ["deleteContentBackward", "call hom"]], "call home")).toBe("spoken");
    noteSpoken("k", "call");
    expect(after([["insertFromPaste", "call 555"]], "call")).toBe("call [555]");
    noteSpoken("k", "call");
    expect(after([["deleteByCut", ""], ["insertText", "a"]], "call")).toBe("typed");
  });

  it("looks through a long message quickly", () => {
    const long = "a".repeat(60000);
    const began = performance.now();
    expect(after([["insertFromPaste", long], ["insertText", `${long} b `], ["insertFromPaste", `${long} b ${long}`],
      ["deleteContentBackward", `${long} b ${long.slice(1)}`]])).toBe("pasted");
    expect(performance.now() - began).toBeLessThan(2000);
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
const cameIn = () => onSendMessage.mock.calls.at(-1)?.[2]?.cameIn;
const reported = () => cameIn()?.came_in;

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
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["a b c", "mixed"]);
    expect(cameIn().pasted_at).toEqual([[2, 3]]);
    await u.type(box(), "four{Enter}");
    expect(reported()).toBe("typed");
  });

  it.each<[string, () => void]>([
    ["a quoted reply", () => quoteIntoMain("as you said")],
    ["a file's path", () => window.dispatchEvent(new CustomEvent(COMPOSER_INSERT_EVENT, { detail: "`a.md`" }))],
  ])("%s has its place among typed words, and a paste too", async (_name, put) => {
    const u = userEvent.setup();
    mount();
    for (const more of ["", "X"]) {
      act(put);
      const theirs = box().value.trim().length, at = `${box().value} please `.length;
      await u.type(box(), " please ");
      if (more) await u.paste(more);
      await u.keyboard("{Enter}");
      expect(onSendMessage.mock.calls.at(-1)?.[0]).toContain("please");
      expect(cameIn()).toEqual({ came_in: "mixed", pasted_at: more ? [[0, theirs], [at, at + 1]] : [[0, theirs]] });
    }
  });

  it("the speech button makes it spoken, also corrected by keyboard", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    act(() => talk.partial!("call home"));
    await u.type(box(), " now{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], cameIn()]).toEqual(["call home now", { came_in: "spoken" }]);
    act(() => talk.settled!("call home"));
    await u.type(box(), "{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], cameIn()]).toEqual(["call home", { came_in: "spoken" }]);
  });

  it("a suggestion he clicked is not known", async () => {
    const u = userEvent.setup();
    mount([]);
    await u.click(screen.getByText("orchestrator.preset_code_audit"));
    await u.type(box(), "{Enter}");
    expect(onSendMessage).toHaveBeenCalledTimes(1);
    expect(reported()).toBeUndefined();
  });

  it("a draft keeps what is known of it, and one the app wrote has its place", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    cleanup();
    mount();
    await u.type(box(), " done{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], reported()]).toEqual(["half done", "typed"]);
    await u.type(box(), "fix ");
    await u.paste("X");
    cleanup();
    mount();
    await u.type(box(), " now{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], cameIn()]).toEqual(["fix X now", { came_in: "mixed", pasted_at: [[4, 5]] }]);
    cleanup();
    composerDrafts.set("c1", "Start the project");
    mount();
    await u.type(box(), " now{Enter}");
    expect([onSendMessage.mock.calls.at(-1)?.[0], cameIn()]).toEqual(["Start the project now", { came_in: "mixed", pasted_at: [[0, 17]] }]);
  });

  it("a spoken turn of a voice conversation says nothing yet, whatever the box holds", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    act(() => talk.final!("what I said"));
    expect(onSendMessage).toHaveBeenLastCalledWith("what I said", undefined);
  });

  it.each(["typed", "pasted", "mixed", undefined])("a resend on another model says again: %s", async (how) => {
    conv.set.mockResolvedValue({ choice: { config_id: 3, model: "claude-sonnet-5-5" } });
    const u = userEvent.setup();
    mount(said("Plan my week"));
    if (how === "typed") await u.type(box(), "Plan my week");
    else if (how === "pasted") { await u.click(box()); await u.paste("Plan my week"); }
    else if (how === "mixed") { await u.type(box(), "Plan my "); await u.paste("week"); }
    else act(() => window.dispatchEvent(new CustomEvent(COMPOSER_INSERT_EVENT, { detail: "Plan my week" })));
    await u.type(box(), "{Enter}");
    act(() => useArslanStore.getState().handleFrame({ type: "error", code: "LLM_ERROR", message: "Insufficient Balance",
      call: { role: "chat", provider: "deepseek", model: "deepseek-v4-flash" } } as never));
    await act(async () => { fireEvent.click(screen.getByTestId("chat-error-switch")); });
    expect(onSendMessage).toHaveBeenCalledTimes(2);
    expect([onSendMessage.mock.calls[1][0], reported()]).toEqual(["Plan my week", how]);
    expect(cameIn()?.pasted_at).toEqual(how === "mixed" ? [[8, 12]] : undefined);
  });
});

describe("a question card's answers", () => {
  const card = () => mount([{ ...said("")[0], id: "42", sender: "arslan",
    clarifyOptions: { question: "Which one?", options: [{ label: "Short" }, { label: "Long" }] } } as unknown as Message]);
  const own = () => screen.getByTestId("clarify-own");
  afterEach(() => { cleanup(); vi.clearAllMocks(); });

  it("words of his own say how they came in, apart from what the composer holds", async () => {
    const u = userEvent.setup();
    card();
    await u.click(box());
    await u.paste("later");
    await u.type(own(), "both, see ");
    await u.paste("this");
    await u.keyboard("{Enter}");
    expect(onSendMessage.mock.calls).toEqual([["both, see this", undefined, { fromClarify: true, cameIn: { came_in: "mixed", pasted_at: [[10, 14]] } }]]);
    await u.type(box(), "{Enter}");
    expect(reported()).toBe("pasted");
  });

  it("an option is Arslan's text and says nothing", async () => {
    const u = userEvent.setup();
    card();
    await u.type(own(), "bo");
    await u.click(screen.getAllByTestId("clarify-option")[1]!);
    expect(onSendMessage.mock.calls).toEqual([["Long", undefined, { fromClarify: true }]]);
  });
});

describe("a side chat's composer", () => {
  const chat = { conversation_id: "side-1", parent_id: "c1", branch_message_id: 42, outside_at_start: false,
    created_at: "2026-11-15T10:00:00", message_count: 0, last_at: null } as SideChat;
  beforeEach(() => { forgetCameIn("side-1"); ws.sent.length = 0; });
  afterEach(cleanup);

  it.each([[false, "", { came_in: "typed" }], [true, "", { came_in: "mixed", pasted_at: [[0, 13]] }], [false, "X", { came_in: "mixed", pasted_at: [[3, 4]] }],
    [true, "X", { came_in: "mixed", pasted_at: [[0, 13], [18, 19]] }]])(
    "a quote above it: %s, pasted: '%s'", async (quote, paste, expected) => {
      if (quote) useWorkbench.getState().setSideQuote("side-1", "as you said");
      const u = userEvent.setup();
      render(<SideChatTab chat={chat} />);
      await u.type(screen.getByTestId("side-input"), "why");
      if (paste) await u.paste(paste);
      await u.click(screen.getByTestId("side-send"));
      const content = `${quote ? "> as you said\n\n" : ""}why${paste}`;
      expect(ws.sent).toEqual([{ type: "user_message", content, ...expected }]);
    });
});
