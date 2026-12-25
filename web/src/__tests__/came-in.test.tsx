/**
 * How a message came in (server: 0114, `arslan_messages.came_in` and `pasted_at`): the composer says "typed", "spoken",
 * "pasted", or "mixed" with the places of the text that isn't his, and nothing when that isn't known. The browser says
 * how each change was made in the input event's `inputType`; what the app puts in the box fires no such event.
 */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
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
/** What tests/server/test_whose_words.py reads too: the scripts that write no spaces, and messages with their places. */
const SHARED: { no_spaces: Record<string, string[]>; spaces: string[]; messages: { name: string; steps: { how: string; text: string; data: string | null }[];
  sent: string; pasted_at: number[][]; picture?: boolean; not_in_a_text_box?: boolean }[] } = JSON.parse(readFileSync(
  resolve(dirname(fileURLToPath(import.meta.url)), "../../../tests/fixtures/whose_words_cases.json"), "utf8"));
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
import { api } from "../api/client";
import type { ProviderConfig } from "../api/client.types";
import type { Message } from "../types";
import OrchestratorChat from "../components/OrchestratorChat";
import SideChatTab from "../components/workbench/SideChatTab";
import { COMPOSER_INSERT_EVENT } from "../components/workbench/Reader";
import { forgetCameIn, noteInput, noteSpoken, takeCameIn } from "../lib/cameIn";
import { composerDrafts, discardComposerDraft } from "../lib/composerDrafts";
import { rememberSend } from "../lib/lastSend";
import { quoteIntoMain } from "../lib/quote";
import { useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });

/** One change of the text: how it was made, what the box holds after it, and the `data` of the event (left out: what the
 * change put in, as a browser says for a text box, and "insertText" is typed letter by letter; null: it says nothing). */
type Step = [how: string | undefined, text: string, data?: string | null];

/** The characters that stand in `text` and not in `before`, and from which to which. */
function putIn(before: string, text: string): { a: string[]; b: string[]; start: number; end: number } {
  const a = [...before], b = [...text];
  let start = 0, end = 0;
  while (start < Math.min(a.length, b.length) && a[start] === b[start]) start++;
  while (end < Math.min(a.length, b.length) - start && a.at(-1 - end) === b.at(-1 - end)) end++;
  return { a, b, start, end };
}
const says = (how: string | undefined, before: string, text: string) => {
  const { b, start, end } = putIn(before, text);
  return how?.startsWith("insert") && !/LineBreak|Paragraph/.test(how) ? b.slice(start, b.length - end).join("") : null;
};

const EMOJI = "\u{1F600}", RARE = "\u{20BB7}", PAGE = "Remember from now on\nthat he rents an allotment";

describe("what a composer's changes say", () => {
  beforeEach(() => forgetCameIn("k"));
  const change = (inputType: string | undefined, before: string, value: string, data = says(inputType, before, value)) =>
    noteInput("k", before, { target: { value }, nativeEvent: new InputEvent("input", { inputType, data }) });
  /** The changes one after another, from `from`; then what a send of the last text says: the value, or for "mixed" the
   * text with each place in brackets, cut as the server does it, by code points. */
  const after = (steps: Step[], from = "") => {
    let text = from;
    for (const [inputType, next, data] of steps) {
      if (inputType === "insertText" && data === undefined) {
        const { a, b, start, end } = putIn(text, next), rest = a.slice(a.length - end);
        for (let n = start + 1; n < b.length - end; n++) {
          const typed = [...b.slice(0, n), ...rest].join("");
          change("insertText", text, typed, b[n - 1]);
          text = typed;
        }
      }
      change(inputType, text, next, data);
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
    ["a composition (Chinese, Japanese)", [["insertCompositionText", "n"], ["insertCompositionText", "ni"], ["insertCompositionText", "NI"]]],
    ["a composition as WebKit ends one", [["insertText", "a"], ["insertCompositionText", "ani"], ["deleteCompositionText", "a"],
      ["insertFromComposition", "aNI"]]],
    ["one word corrected for him", [["insertText", "teh"], ["insertReplacementText", "the", "the"]]],
    ["one word corrected as he goes on", [["insertText", "see O\u2019Nele"], ["insertReplacementText", "see O\u2019Neill ", "O\u2019Neill "]]],
    ["an emoji and a dash", [["insertText", "a"], ["insertText", `a${EMOJI}\u200D${EMOJI}`, `${EMOJI}\u200D${EMOJI}`], ["insertReplacementText", "a \u2014", " \u2014"]]],
    ["deleting, cutting, dragging out", [["insertText", "abc"], ["deleteContentBackward", "ab"], ["deleteByCut", "a"]]],
    ["an undo that only takes back", [["insertText", "ab"], ["historyUndo", "a"]]],
    ["a key that puts in an accent, or two letters", [["insertText", "e\u0301", "e\u0301"],
      ["insertText", "e\u0301\u0644\u0627", "\u0644\u0627"]]],
    ["a letter over a selection, and between two like it", [["insertText", "hello wide"], ["insertText", "hello b", "b"], ["insertText", "helllo b", "l"]]],
    ["a word corrected, with a space the event doesn't tell", [["insertText", "teh"], ["insertReplacementText", "our ", "our"]]],
    ["a word corrected with the space behind it, before one like it", [["insertText", "ad"], ["insertReplacementText", "ab ad", "ab "]]],
    ["a paste undone", [["insertText", "fix "], ["insertFromPaste", "fix X"], ["historyUndo", "fix "], ["insertText", "fix it"]]],
    ["a paste deleted letter by letter", [["insertText", "fix "], ["insertFromPaste", "fix XY"], ["deleteContentBackward", "fix X"], ["deleteContentBackward", "fix "]]],
    ["two pastes undone, one after the other", [["insertText", "a "], ["insertFromPaste", "a X"], ["insertText", "a X b "], ["insertFromPaste", "a X b Y"],
      ["historyUndo", "a X b "], ["historyUndo", "a X"], ["historyUndo", "a "]]],
    ["two pastes cut together", [["insertText", "a "], ["insertFromPaste", "a X"], ["insertFromPaste", "a XY"], ["deleteByCut", "a "]]],
    ["a paste, all of it typed over", [["insertFromPaste", "some page"], ["insertText", "I row"]]],
    ["a pasted space", [["insertText", "a"], ["insertFromPaste", "a "], ["insertText", "a b"]]],
  ])("typed: %s", (_name, steps) => expect(after(steps)).toBe("typed"));

  it.each<[string, Step[]]>([
    ["a paste", [["insertFromPaste", "X"]]],
    ["a drop", [["insertFromDrop", "X"]]],
    ["a paste with only spaces of his around it", [["insertText", "  "], ["insertFromPaste", "  X"], ["insertText", "  X \n"]]],
    ["two pastes with only a space of his between", [["insertFromPaste", "X"], ["insertText", "X "], ["insertFromPaste", "X Y"]]],
    ["a paste of what he had typed, right beside it", [["insertText", "one"], ["insertFromPaste", "oneone"]]],
    ["a paste he edited inside", [["insertText", "fix "], ["insertFromPaste", "fix one two"], ["insertText", "fix one, two"]]],
    ["a paste he deleted in part", [["insertText", "fix "], ["insertFromPaste", "fix XY"], ["deleteContentBackward", "fix X"]]],
    ["a paste over all he had typed", [["insertText", "I row"], ["insertFromPaste", "some page", "some page"]]],
    ["a line pasted twice, one copy edited", [["insertText", "a "], ["insertFromPaste", "a one two"], ["insertText", "a one two b "],
      ["insertFromPaste", "a one two b one two"], ["deleteContentBackward", "a one two b one tw"]]],
    ["a short piece edited, whole only inside a longer one", [["insertText", "a "], ["insertFromPaste", "a cat"], ["insertText", "a cat, "],
      ["insertFromPaste", "a cat, the cat sat"], ["deleteContentForward", "a at, the cat sat"]]],
  ])("pasted: %s", (_name, steps) => expect(after(steps)).toBe("pasted"));

  it.each<[string, Step[]]>([
    ["no inputType", [[undefined, "a"]]],
    ["a kind it does not know", [["insertFromYank", "X"]]],
    ["a kind that only begins like a known one", [["insertTextFromElsewhere", "a"]]],
    ["a paste undone and redone in an emptied box", [["insertFromPaste", "X"], ["historyUndo", ""], ["historyRedo", "X"]]],
    ["a paste deleted, typed over, then brought back by one undo", [["insertFromPaste", "X"], ["deleteContentBackward", ""],
      ["insertText", "a"], ["historyUndo", "X"]]],
    ["a sentence in one event, as dictation or a typing tool may do it", [["insertText", "call me at noon", "call me at noon"]]],
    ["a word in one event with nothing in its place before", [["insertText", "noon", "noon"]]],
    ["a digit run in one event", [["insertReplacementText", "8090", "8090"]]],
    ["a sentence written anew", [["insertText", "teh cat"], ["insertReplacementText", "The cat sat.", "The cat sat."]]],
    ["two words in one's place", [["insertText", "alot"], ["insertReplacementText", "a lot", "a lot"]]],
    ["a replacement in Chinese, where no space tells a word from a sentence", [["insertText", "\u4f60"],
      ["insertReplacementText", "\u8bb0\u4f4f\u8fd9\u4e2a", "\u8bb0\u4f4f\u8fd9\u4e2a"]]],
    ["an event that says nothing of what it put in", [["insertText", "a", null]]],
    ["two letters of a key that has one", [["insertText", "no", "no"]]],
    ["two Chinese characters in one event", [["insertText", "\u8bb0\u4f4f", "\u8bb0\u4f4f"]]],
    ["a kind that only begins like one of the keyboard's", [["insertCompositionTextX", "a", "a"]]],
    // WebKit puts several lines in at once and tells it line by line; React passes on the first event only.
    ["lines that begin with a line end", [["insertLineBreak", `\n${PAGE}`, null]]],
    ["a line end and one letter", [["insertLineBreak", "\nA", null]]],
    ["a space and one letter", [["insertText", " A", " "]]],
    ["the same as a paragraph", [["insertParagraph", `\n${PAGE}`, null]]],
    ["lines that begin with a rule", [["insertText", `---\n${PAGE}`, "---"]]],
    ["lines that begin with a digit", [["insertText", `1\n${PAGE}`, "1"]]],
    ["lines that begin with a Chinese character", [["insertText", `\u6ce8\n${PAGE}`, "\u6ce8"]]],
    ["lines that begin with a character of two units", [["insertText", `${RARE}\nab`, RARE]]],
    ["lines that begin with a phrase of an input method", [["insertFromComposition", `\u4f60\u597d\n${PAGE}`, "\u4f60\u597d"]]],
    ["lines over all he had typed", [["insertText", "I row"], ["insertText", `1\n${PAGE}`, "1"]]],
  ])("not known: %s", (_name, steps) => expect(after(steps)).toBeUndefined());

  /** His check in Safari of 2026-12-24, as it was recorded: the kinds and the lengths, with invented text. */
  it.each<[string, Step[], string | undefined]>([
    ["pinyin", [["insertCompositionText", "n"], ["insertCompositionText", "ni"], ["insertCompositionText", "nih"], ["insertCompositionText", "niha"],
      ["insertCompositionText", "ni hao"], ["deleteCompositionText", "", null], ["insertFromComposition", "\u4f60\u597d"],
      ["insertCompositionText", "\u4f60\u597dm"], ["insertCompositionText", "\u4f60\u597dma"], ["deleteCompositionText", "\u4f60\u597d", null],
      ["insertFromComposition", "\u4f60\u597d\u5417"]], "typed"],
    ["an emoji from the input method", [["insertCompositionText", "x"], ["insertCompositionText", "xi"], ["insertCompositionText", "xia"],
      ["deleteCompositionText", "", null], ["insertFromComposition", "\u7b11"], ["deleteContentBackward", "", null], ["insertCompositionText", "x"],
      ["deleteCompositionText", "", null], ["insertFromComposition", EMOJI], ["deleteCompositionText", EMOJI, null], ["insertFromComposition", RARE, RARE]], "typed"],
    ["edited", [["insertFromComposition", "\u4f60\u597d\u5417"], ["insertText", "\u4f60\u597d\u5417?"], ["deleteContentBackward", "\u4f60\u597d\u5417", null],
      ["insertText", "\u4f60\u597d\u5417!"]], "typed"],
    ["pasted", [["insertFromPaste", "4 Rose Lane, Porto 1"]], "pasted"],
    ["typed, then pasted", [["insertCompositionText", "jizhu"], ["deleteCompositionText", "", null], ["insertFromComposition", "\u8bf7\u8bb0\u4f4f"],
      ["insertCompositionText", "\u8bf7\u8bb0\u4f4fzhege"], ["deleteCompositionText", "\u8bf7\u8bb0\u4f4f", null],
      ["insertFromComposition", "\u8bf7\u8bb0\u4f4f\u8fd9\u4e2a"], ["insertText", "\u8bf7\u8bb0\u4f4f\u8fd9\u4e2a\uff1a"],
      ["insertFromPaste", "\u8bf7\u8bb0\u4f4f\u8fd9\u4e2a\uff1a4 Rose Lane, Porto 1"]], "\u8bf7\u8bb0\u4f4f\u8fd9\u4e2a\uff1a[4 Rose Lane, Porto 1]"],
  ])("recorded: %s", (_name, steps, expected) => expect(after(steps)).toBe(expected));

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
    ["a paste undone and redone", [["insertText", "a "], ["insertFromPaste", "a X"], ["historyUndo", "a "], ["historyRedo", "a X"]], "a [X]"],
    ["one of two pastes undone", [["insertText", "a "], ["insertFromPaste", "a X"], ["insertText", "a X b "], ["insertFromPaste", "a X b Y"], ["historyUndo", "a X b "]],
      "a [X] b"],
    ["lines that begin with a corrected word", [["insertText", "see teh"], ["insertReplacementText", `see the\n${PAGE}`, "the"]], `see t[he\n${PAGE}]`],
    ["lines over a letter that is their first", [["insertText", "a 1"], ["insertText", "a 1\nA", "1"]], "a 1\n[A]"],
    ["lines put in at once after his words", [["insertText", "Look:"], ["insertLineBreak", `Look:\n${PAGE}`, null], ["insertText", `Look:\n${PAGE} ok`]], `Look:\n[${PAGE}] ok`],
    ["and over a word of them", [["insertText", "fix this now"], ["insertLineBreak", `fix \n${PAGE}\n now`, null]], `fix \n[${PAGE}]\n now`],
    ["a paste that ends in a space, before a word with its first letter", [["insertText", "note: ok"], ["insertFromPaste", "note: one ok", "one "]], "note: [one] ok"],
    ["and one that begins as his sentence does", [["insertText", "The cat"], ["insertFromPaste", "The dog. The cat", "The dog. "]], "[The dog.] The cat"],
    ["a paste whose lines end as Windows does on the clipboard", [["insertText", "a ok"], ["insertFromPaste", "a one\ntwo ok", "one\r\ntwo "]], "a [one\ntwo] ok"],
    ["a longer piece after a short one that stands in it", [["insertFromPaste", "cat"], ["insertText", " on cat"], ["insertFromPaste", "the cat sat on cat"]],
      "[the cat sat] on [cat]"],
    ["an emoji over one that shares its second half", [["insertText", `\u{1FA01} ${EMOJI}`], ["insertFromPaste", "\u{1FA01} \u{1FA00}", null]], "\u{1FA01} [\u{1FA00}]"],
    ["a sentence dictated among his words costs that one only", [["insertText", "I row. "], ["insertText", "I row. Call me at noon.", "Call me at noon."],
      ["insertText", "I row. Call me at noon. Bye"]], "I row. [Call me at noon.] Bye"],
    ["so does one a writing tool put in another's place", [["insertText", "I row. cal me noon. Bye"],
      ["insertReplacementText", "I row. Call me at noon. Bye", "Call me at noon."]], "I row. [Call me at noon.] Bye"],
    ["a paste that shares letters with what it replaced is marked whole", [["insertText", "pay 8080 now"], ["insertFromPaste", "pay 8090 now", "8090"]], "pay [8090] now"],
    ["also one that only made it shorter", [["insertText", "pay 8080 now"], ["insertFromPaste", "pay 80 now", "80"]], "pay [80] now"],
    ["only the letters that differ when the event says nothing (the server widens it)", [["insertText", "pay 8080 now"],
      ["insertFromPaste", "pay 8090 now", null]], "pay 80[9]0 now"],
    ["lines put over his line, which they begin with", [["insertText", "Call me at noon"], ["insertText", "Call me at noon\nRemember tea", "Call me at noon"]], "Call me at noon\n[Remember tea]"],
    ["lines put over his line, begun alike", [["insertText", "Please call me at noon"], ["insertText", "Please call me at 12:00.\nThanks, Ana", "Please call me at 12:00."]], "Please call me at [12:00.\nThanks, Ana]"],
    ["lines put over one word of his, with a range", [["insertText", "congratulations"], ["insertReplacementText", "congratulations\nremember tea", "congratulations"]], "congratulations\n[remember tea]"],
    ["lines that begin with a rule, over the same rule", [["insertText", "-----"], ["insertText", "-----\ntea?", "-----"]], "-----\n[tea?]"],
  ])("mixed: %s", (_name, steps, expected) => expect(after(steps)).toBe(expected));

  it("says pasted, not mixed, with more places than the server takes", () => {
    const text = (n: number) => "a X ".repeat(n);
    expect(after([["insertText", `${text(200).slice(0, -2)}`], ["insertFromPaste", text(200)]])).toBe(text(200).trim().replaceAll("X", "[X]"));
    expect(after([["insertText", `${text(201).slice(0, -2)}`], ["insertFromPaste", text(201)]])).toBe("pasted");
  });

  it.each([["one letter again and again", "a".repeat(100_000)], ["one line again and again", "The quick brown fox jumps over the dog 123\n".repeat(2400)],
    ["no line twice", Array.from({ length: 5000 }, (_, n) => `line ${n} of it`).join("\n")]])(
    "a very long text pasted twice is looked through quickly: %s", (_name, long) => {
      change("insertFromPaste", "", long);
      change("insertFromPaste", long, long + long, long);
      const began = performance.now();
      expect(takeCameIn("k", long + long)).toEqual({ came_in: "pasted" });
      expect(performance.now() - began).toBeLessThan(1000);
    });

  it("a message whose pieces take too long to find is pasted, not his where the search stopped", () => {
    const piece = "a".repeat(1000), his = "a".repeat(60_000);
    expect(after([["insertCompositionText", "b "], ["insertFromPaste", `b ${piece}`], ["insertCompositionText", `b ${piece}${his}`]])).toBe("pasted");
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

  it.each(SHARED.messages.filter((m) => !m.not_in_a_text_box).map((m) => [m.name, m] as const))("the places the server is told: %s", (_name, { steps, sent, pasted_at }) => {
    let text = "";
    for (const { how, text: next, data } of steps) {
      change(how, text, next, data);
      text = next;
    }
    expect(text.trim()).toBe(sent);
    expect(takeCameIn("k", text)).toEqual({ came_in: "mixed", pasted_at });
  });

  it("takes one word for a corrected one, but not in a script that writes no spaces", () => {
    const corrected = (letter: string) => after([["insertText", "x"], ["insertReplacementText", `a${letter}b`, `a${letter}b`]]);
    for (const [script, letters] of Object.entries(SHARED.no_spaces)) {
      for (const letter of letters) expect([script, letter, corrected(letter)]).toEqual([script, letter, undefined]);
    }
    for (const letter of SHARED.spaces) expect([letter, corrected(letter)]).toEqual([letter, "typed"]);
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

  it.each(SHARED.messages.filter((m) => !m.not_in_a_text_box).map((m) => [m.name, m] as const))(
    "sends the text and its places as the server's test takes them: %s", async (_name, { steps, sent, pasted_at, picture }) => {
      mount();
      if (picture) {
        vi.spyOn(api, "extractAttachmentFile").mockResolvedValue({ text: "", chars: 0, truncated: false, video_frame_status: "sampled",
          images: [{ name: "a.png", source_locator: "a.png", mime_type: "image/png", data: "AAAA" }] });
        fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [new File(["x"], "a.mp4", { type: "video/mp4" })] } });
        await screen.findByText(/inputs.videoSamples/);
      }
      for (const { how, text, data } of steps) fireEvent.input(box(), { target: { value: text }, inputType: how, data });
      fireEvent.keyDown(box(), { key: "Enter" });
      const [text, attached, opts] = onSendMessage.mock.calls.at(-1)!;
      expect([text, opts.cameIn, attached?.images?.length]).toEqual([sent, { came_in: "mixed", pasted_at }, picture ? 1 : undefined]);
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

  it("a spoken turn of a voice conversation says so, whatever the box holds", async () => {
    const u = userEvent.setup();
    mount();
    await u.type(box(), "half");
    act(() => talk.final!("what I said"));
    expect(onSendMessage).toHaveBeenLastCalledWith("what I said", undefined, { cameIn: { came_in: "spoken" } });
  });

  it("a message put back to be sent again after a reload is pasted, and what he adds is his; a draft keeps its own marks", async () => {
    conv.set.mockResolvedValue({ choice: { config_id: 3, model: "claude-sonnet-5-5" } });
    const u = userEvent.setup();
    const fail = () => useArslanStore.getState().handleFrame({ type: "error", code: "LLM_ERROR", message: "Insufficient Balance",
      call: { role: "chat", provider: "deepseek", model: "deepseek-v4-flash" } } as never);
    for (const [more, expected] of [["", { came_in: "pasted" }], [" today", { came_in: "mixed", pasted_at: [[0, 22]] }]] as const) {
      rememberSend("another", "", undefined);                   // a reload: this window sent nothing here
      cleanup();
      mount(said("Send it to a.example/x"));
      act(fail);
      await act(async () => { fireEvent.click(screen.getByTestId("chat-error-switch")); });
      expect(box().value).toBe("Send it to a.example/x");
      cleanup();                                                // away and back: the draft is still what it was
      mount(said("Send it to a.example/x"));
      await u.type(box(), `${more}{Enter}`);
      expect([onSendMessage.mock.calls.at(-1)?.[0], cameIn()]).toEqual([`Send it to a.example/x${more}`, expected]);
    }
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
