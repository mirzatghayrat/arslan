/** What a call is, from the lines it gets: the window only shows this (docs/specs/2026-12-23-voice.md, 5 to 6a). */
import { describe, expect, it } from "vitest";
import { AWAIT_SPEECH_MS, begun, isGoodbye, modeOf, onLine, onTick, unspoken, type Call, type Step } from "../call/machine";
import type { Line } from "../lib/voiceLine";

const T0 = 1_000_000;
const REST = { working: false, waiting: false };
/** The call after these lines; every line at `at`. */
function after(lines: Line[], from: Call = begun("c", T0), at = T0): Call {
  return lines.reduce((call, line) => {
    const step = onLine(call, line, at);
    if ("end" in step) throw new Error(`ended: ${step.end}`);
    return step.call;
  }, from);
}
const open = after([{ t: "ready" }]);
const last = (call: Call, line: Line): Step => onLine(call, line, T0);

describe("his words", () => {
  it("they stay on the screen while the final text of the sentence is still to come", () => {
    const said = after([{ t: "partial", text: "is the bill done" }], open);
    expect(after([{ t: "ready", still: true }], said).partial).toBe("is the bill done");
    expect(after([{ t: "ready", still: true }, { t: "final", text: "Is the build done?" }], said)).toMatchObject({ partial: "", his: [{ text: "Is the build done?" }] });
    expect(after([{ t: "ready" }], said).partial).toBe("");
  });
  it("a final is sent, and what he is still saying is only shown", () => {
    expect(last(open, { t: "partial", text: "look at" })).toMatchObject({ call: { partial: "look at" } });
    expect(last(open, { t: "partial", text: "look at" })).not.toHaveProperty("send");
    expect(last(open, { t: "final", text: " look at the log " })).toMatchObject({ send: { text: "look at the log" }, call: { his: [{ text: "look at the log" }], partial: "" } });
    expect(last(open, { t: "final", text: "  " })).not.toHaveProperty("send");
  });
  it("a goodbye is answered and not sent, and nothing is sent after it", () => {
    const step = last(open, { t: "final", text: "好的，那先挂了吧。" }) as Extract<Step, { call: Call }>;
    expect(step).toMatchObject({ bye: true, call: { bye: "his" } });
    expect(step).not.toHaveProperty("send");
    expect(last(step.call, { t: "final", text: "delete it" })).not.toHaveProperty("send");
    expect(last(step.call, { t: "quiet" })).toEqual({ end: null });
  });
  it.each(["我挂了", "先挂了", "先挂了啊", "那我先挂了", "拜拜，挂了", "挂了啊，拜拜", "好，拜拜", "谢谢，再见！", "那就先这样，回头聊", "OK bye", "Okay, thanks, bye bye.", "Goodbye, Arslan", "tschüss", "Au revoir", "挂了吧", "没事了，挂了吧", "挂了挂了", "晚安", "good night", "See you tomorrow!", "You can hang up now", "That's all, bye",
    "Auf Wiedersehen", "Bis später", "Okay, ciao", "Hasta luego", "À bientôt", "Bonne nuit", "じゃあね", "また明日", "おやすみ"])("a goodbye: %s", (x) => {
    expect(isGoodbye(x)).toBe(true);
  });
  it.each(["挂了", "嗯，挂了", "好，挂了", "挂了！", "服务器挂了", "挂了没有", "昨晚的构建又挂了", "别挂", "先别挂了", "好的", "谢谢", "", "帮我给妈妈发句拜拜", "bypass it", "say goodbye to the old build", "hang up the coat", "挂了吗", "衣服挂了吧台上", "Buenas noches", "Salut", "good night mode is broken", "じゃあ", "挂了吧？", "Goodbye?", "Bis morgen", "Hasta mañana", "また後で",
    "the build is good, bye the way"])("no goodbye: %s", (x) => {
    expect(isGoodbye(x)).toBe(false);
  });
});

describe("Arslan's words", () => {
  const words = (n: number, s: number, text: string, screen?: "code" | "held"): Line => ({ t: "words", n, s, text, ...(screen ? { screen } : {}) });
  it("a sentence is shown when it is heard, not when it arrives; a repeated one once", () => {
    let call = after([words(1, 1, "A."), words(1, 2, "B.")], open);
    expect([call.said.text, modeOf(call, REST)]).toEqual([[], "listen"]);
    call = after([{ t: "speaking", n: 1, s: 1 }, { t: "speaking", n: 1, s: 1 }], call);
    expect([call.said.text, modeOf(call, REST)]).toEqual([["A."], "say"]);
    call = after([{ t: "speaking", n: 1, s: 2 }, words(2, 1, "C."), { t: "speaking", n: 2, s: 1 }], call);
    expect(call.said.text).toEqual(["C."]);
    expect(modeOf(after([{ t: "quiet" }], call), REST)).toBe("listen");
  });
  it("keeps the last three sentences of a long speech", () => {
    const call = after([1, 2, 3, 4].flatMap((s): Line[] => [words(1, s, `${s}.`), { t: "speaking", n: 1, s }]), open);
    expect(call.said.text).toEqual(["2.", "3.", "4."]);
  });
  it("knows that a part is only on the screen from the sentence that says so, until he speaks again", () => {
    const call = after([words(1, 1, "It is on the screen.", "code")], open);
    expect(call.onScreen).toBe(null);
    const told = after([{ t: "speaking", n: 1, s: 1 }], call);
    expect(told.onScreen).toBe("code");
    const held = after([words(2, 1, "It is on the screen.", "held"), { t: "speaking", n: 2, s: 1 }, words(3, 1, "And that.", "code"), { t: "speaking", n: 3, s: 1 }], told);
    expect(held.onScreen).toBe("held");
    expect(after([{ t: "final", text: "thanks" }], held).onScreen).toBe(null);
  });
  it("a speech of which no sentence could be made is over, and he is told", () => {
    const call = after([{ t: "error", code: "no-voice", msg: "" }], after([{ t: "speaking", n: 1, s: 1 }], open));
    expect([call.speaking, call.note]).toEqual([false, "unspoken"]);
  });
});

describe("the end", () => {
  it.each([["window", "window"], ["locked", "locked"], ["page", "page"], ["him", null], ["new one", "dropped"]])("hung up by %s", (why, says) => {
    expect(last(open, { t: "hangup", why })).toEqual({ end: says });
  });
  it.each([["no-server", "gone"], ["mic-denied", "denied"], ["speech-denied", "deniedSpeech"], ["not-on-device", "noDictation"], ["no-input", "noMic"]])("%s", (code, says) => {
    expect(last(begun("c", T0), { t: "error", code, msg: "" })).toEqual({ end: says });
  });
  it("the helper gone is an end too", () => expect(last(open, { t: "ended" })).toEqual({ end: "dropped" }));
});

describe("what is shown", () => {
  it("not heard: the device went away; not understood: the recogniser failed three times; back with the first word", () => {
    const fail: Line = { t: "error", code: "recognition-failed", msg: "" };
    expect(modeOf(after([{ t: "state", hearing: false }], open), REST)).toBe("deaf");
    expect(modeOf(after([fail, fail], open), REST)).toBe("listen");
    const lost = after([fail, fail, fail], open);
    expect([modeOf(lost, REST), lost.deaf]).toEqual(["unclear", false]);          // the microphone is open: nothing may say that it is gone
    expect(last(lost, { t: "final", text: "hi" })).toMatchObject({ send: { text: "hi" } });
    expect(modeOf(after([{ t: "partial", text: "hi" }, { t: "partial", text: "" }], lost), REST)).toBe("listen");
    expect(modeOf(after([{ t: "state", hearing: false }, fail, fail, fail], open), REST)).toBe("deaf");
    expect(modeOf(after([{ t: "state", muted: true }], lost), REST)).toBe("mute");
  });
  it("a card that waits stands before the work, and his words before both", () => {
    expect(modeOf(open, { working: true, waiting: true })).toBe("wait");
    expect(modeOf(open, { working: true, waiting: false })).toBe("work");
    expect(modeOf(open, { working: true, waiting: false, stepping: false })).toBe("think");
    expect(modeOf(open, { working: true, waiting: false, stepping: true })).toBe("work");
    expect(modeOf(after([{ t: "partial", text: "hi" }], open), { working: true, waiting: true })).toBe("hear");
    expect(modeOf(begun("c", T0), { working: true, waiting: false })).toBe("connect");
  });
  it("never falls back to listening between final and first speech, and releases if a turn ends silent", () => {
    const sent = after([{ t: "final", text: "check the log" }], open, T0);
    // Right after final, before turn.working turns true: stays in think, never listen.
    expect(modeOf(sent, REST)).toBe("think");
    // While the turn streams with no tool step: think; with a tool step: work.
    expect(modeOf(sent, { working: true, waiting: false, stepping: false })).toBe("think");
    expect(modeOf(sent, { working: true, waiting: false, stepping: true })).toBe("work");
    // After stream_end (working=false) while TTS is still preparing: stays in think.
    let call = sent;
    const mid = onTick(call, false, T0 + 1000);
    if ("end" in mid) throw new Error("unexpected end");
    call = mid.call;
    expect(modeOf(call, REST)).toBe("think");
    // Once speech starts, enters say; once quiet, returns to listen.
    const spoken = after([{ t: "speaking", n: 1, s: 1 }], call, T0 + 2000);
    expect(modeOf(spoken, REST)).toBe("say");
    expect(modeOf(after([{ t: "quiet" }], spoken, T0 + 4000), REST)).toBe("listen");
    // If a turn ends silently with no speaking event, onTick releases back to listen after AWAIT_SPEECH_MS.
    const silent = onTick(call, false, T0 + 1000 + AWAIT_SPEECH_MS);
    if ("end" in silent) throw new Error("unexpected end");
    expect(modeOf(silent.call, REST)).toBe("listen");
  });

  it("times out awaiting even while muted and returns to mute without triggering idle hangup", () => {
    let call = after([{ t: "final", text: "check the log" }, { t: "state", muted: true }], open, T0);
    expect(modeOf(call, REST)).toBe("think");
    const first = onTick(call, false, T0 + 1000);
    if ("end" in first) throw new Error("unexpected end");
    call = first.call;
    expect(modeOf(call, REST)).toBe("think");
    expect(call.awaitingIdleAt).toBe(T0 + 1000);

    const timedOut = onTick(call, false, T0 + 1000 + AWAIT_SPEECH_MS);
    if ("end" in timedOut) throw new Error("unexpected end");
    expect(timedOut.say).toBeUndefined();
    expect(timedOut.call.awaiting).toBeNull();
    expect(modeOf(timedOut.call, REST)).toBe("mute");
  });
});

describe("nobody speaks", () => {
  const MIN = 60_000;
  /** One tick each second. */
  function wait(call: Call, ms: number, busy = false, from = T0) {
    const said: string[] = [];
    for (let at = from; at <= from + ms; at += 1000) {
      const step = onTick(call, busy, at);
      if ("end" in step) return { call, said, end: step.end, at: at - from };
      call = step.call;
      if (step.say) said.push(step.say);
    }
    return { call, said, end: undefined, at: ms };
  }
  it("is asked after three minutes, then it hangs up, also if nothing of that is heard", () => {
    const got = wait(open, 10 * MIN);
    expect([got.said, got.end]).toEqual([["still_there", "hanging_up"], "idle"]);
    expect(got.at).toBeGreaterThan(3 * MIN);
    expect(got.at).toBeLessThan(4 * MIN);
  });
  it("the question being heard does not start the three minutes again", () => {
    const asked = wait(open, 3 * MIN + 1000).call;
    const speaking = after([{ t: "speaking", n: 1, s: 1 }], asked, T0 + 3 * MIN + 2000);
    const during = wait(speaking, 2000, false, T0 + 3 * MIN + 2000).call;
    const quiet = after([{ t: "quiet" }], during, T0 + 3 * MIN + 5000);
    expect(modeOf(quiet, REST)).toBe("quiet");
    expect(wait(quiet, MIN, false, T0 + 3 * MIN + 5000).said).toEqual(["hanging_up"]);
  });
  it("an answer keeps the call", () => {
    const asked = wait(open, 3 * MIN + 1000).call;
    const back = after([{ t: "final", text: "yes" }], asked, T0 + 3 * MIN + 5000);
    expect(wait(back, 2 * MIN, false, T0 + 3 * MIN + 5000).said).toEqual([]);
  });
  it.each([["with a word that is only begun", [{ t: "partial", text: "no" }, { t: "final", text: "no, stay" }]], ["with a whole sentence", [{ t: "final", text: "no, stay" }]]] as [string, Line[]][])(
    "his voice after it said that it hangs up keeps the call, %s", (_, lines) => {
      const leaving = wait(open, 3 * MIN + 25_000).call;
      expect(leaving).toMatchObject({ bye: "idle" });
      const before = after(lines.slice(0, -1), leaving, T0 + 4 * MIN);
      const step = onLine(before, lines.at(-1)!, T0 + 4 * MIN) as Extract<Step, { call: Call }>;
      expect(step).toMatchObject({ send: { text: "no, stay" }, call: { bye: null, asked: false } });
      expect(wait(after([{ t: "quiet" }], step.call, T0 + 4 * MIN + 1000), 2 * MIN, false, T0 + 4 * MIN + 1000).end).toBeUndefined();
    });
  const fail: Line = { t: "error", code: "recognition-failed", msg: "" };
  const lost: [string, Line[]][] = [["the microphone went away", [{ t: "state", hearing: false }]], ["the recogniser keeps failing", [fail, fail, fail]]];
  it.each(lost)("%s: he is not asked what it cannot hear answered; it says why it hangs up, and so does the line afterwards", (_, lines) => {
    const call = after(lines, open);
    const got = wait(call, 10 * MIN);
    expect([got.said, got.end]).toEqual([["cant_hear"], "unheard"]);
    expect(got.at).toBeGreaterThan(3 * MIN);
    const leaving = wait(call, 3 * MIN + 1000).call;
    expect(onLine(leaving, { t: "quiet" }, T0 + 4 * MIN)).toEqual({ end: "unheard" });
    expect(onLine(leaving, { t: "error", code: "no-voice", msg: "" }, T0 + 4 * MIN)).toEqual({ end: "unheard" });
    expect(onLine(leaving, { t: "final", text: "I am here" }, T0 + 4 * MIN)).toMatchObject({ send: { text: "I am here" }, call: { bye: null } });
  });
  it.each(lost)("%s after it asked: the same reason", (_, lines) => {
    const got = wait(after(lines, wait(open, 3 * MIN + 1000).call, T0 + 3 * MIN + 2000), 5 * MIN, false, T0 + 3 * MIN + 2000);
    expect([got.said.at(-1), got.said.includes("still_there"), got.end]).toEqual(["cant_hear", false, "unheard"]);
  });
  it.each([["Arslan", [{ t: "speaking", n: 1, s: 1 }]], ["he", [{ t: "partial", text: "and then" }]]] as [string, Line[]][])(
    "the audio device went away while %s spoke: nothing ends that speech, so the call ends as not heard", (_, lines) => {
      const call = after([...lines, { t: "state", hearing: false }], open);
      expect(modeOf(call, REST)).toBe("deaf");
      const got = wait(call, 10 * MIN);
      expect([got.said, got.end]).toEqual([["cant_hear"], "unheard"]);
      expect(got.at).toBeGreaterThan(3 * MIN);
    });
  it.each([[{ t: "partial", text: "and then" }], [{ t: "final", text: "and then some" }]] as Line[][])(
    "a word that is recognised only after the device went away brings no microphone back: %o", (late) => {
      const call = after([{ t: "speaking", n: 1, s: 1 }, { t: "state", hearing: false }, late], open);
      expect([call.deaf, modeOf(call, REST)]).toEqual([true, "deaf"]);
      expect(wait(call, 10 * MIN).end).toBe("unheard");
      expect(after([{ t: "state", hearing: true }], call).deaf).toBe(false);
    });
  it("a word that is begun and never finished does not hold the call open", () => {
    expect(wait(after([{ t: "partial", text: "and then" }], open), 10 * MIN).said).toEqual(["still_there", "hanging_up"]);
  });
  it("the audio device went away during the goodbye: it is over all the same", () => {
    const call = after([{ t: "final", text: "bye" }, { t: "speaking", n: 1, s: 1 }, { t: "state", hearing: false }], open);
    const got = wait(call, MIN);
    expect([got.end, got.at < 10_000]).toEqual([null, true]);
  });
  it("after his own goodbye talk in the room does not hold the microphone open", () => {
    let call = after([{ t: "final", text: "bye" }], open);
    for (let at = T0 + 1000; at <= T0 + 20_000; at += 1000) {
      call = after([{ t: "partial", text: `word ${at}` }], call, at);
      const step = onTick(call, false, at);
      if ("end" in step) return expect([step.end, at - T0 <= 10_000]).toEqual([null, true]);
      call = step.call;
    }
    throw new Error("still open");
  });
  it("heard again before the three minutes are over: he is asked as always", () => {
    const back = after([{ t: "state", hearing: false }, { t: "state", hearing: true }], open);
    expect(wait(back, 10 * MIN).said).toEqual(["still_there", "hanging_up"]);
  });
  it.each([["something is being done", open, true], ["he is muted", after([{ t: "state", muted: true }], open), false],
    ["it is still connecting", begun("c", T0), false]] as const)("not while %s", (_, call, busy) => {
    const got = wait(call, 20 * MIN, busy);
    expect([got.said, got.end]).toEqual([[], undefined]);
  });
});

describe("what was not read out", () => {
  it("is the code and the tables, else the whole reply", () => {
    expect(unspoken("Here:\n```sh\nls\n```\nDone.")).toBe("```sh\nls\n```");
    expect(unspoken("Two rows.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nThat is all.")).toBe("| a | b |\n|---|---|\n| 1 | 2 |\n");
    expect(unspoken("The new password is on this line.")).toBe("The new password is on this line.");
  });
});

describe("what holds a call open", () => {
  const every3s = (line: Line, call: Call) => {
    for (let at = 0; at < 10 * 60_000; at += 1000) {
      const step = at % 3000 === 0 ? onLine(call, line, at) : onTick(call, false, at);
      if ("end" in step) return at;
      call = step.call;
    }
    return null;
  };
  it.each([[{ t: "state", hearing: true }], [{ t: "state", hearing: false }], [{ t: "state", voiceProcessing: false }]] as unknown as [Line][])(
    "no word about the device does: %j", (line) => {
      const call = after([{ t: "ready" }], begun("c1", 0));
      expect(every3s(line, { ...call, quietAt: 0 })).toBeLessThan(4 * 60_000);
      expect(every3s(line, { ...call, quietAt: 0, bye: "his" })).toBeLessThan(15_000);
    });
  it("his click on mute or unmute does: he is there", () => {
    expect(onLine({ ...open, quietAt: 0 }, { t: "state", muted: false }, 5000)).toMatchObject({ call: { quietAt: 5000 } });
  });
});
