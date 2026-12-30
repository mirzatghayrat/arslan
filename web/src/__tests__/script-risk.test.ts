/** 0.1.55 decision 1: the risk line comes from the script, not from the model's summary. */
import { describe, it, expect } from "vitest";
import { appleScriptRisk, blankLiterals } from "../lib/scriptRisk";

describe("appleScriptRisk", () => {
  it("a read-only script has no risk line", () => {
    expect(appleScriptRisk('tell application "Notes"\n  set ms to (notes whose name = "Hands 冒烟")\n  return count of ms\nend tell')).toBeNull();
  });
  it("names delete and its line", () => {
    const r = appleScriptRisk('tell application "Notes"\n  delete (notes whose name = "Hands 冒烟")\nend tell');
    expect(r).toMatchObject({ effects: ["delete"], lines: [2], words: ["delete"], unknown: false });
  });
  it("a word inside a string or a comment does not count", () => {
    expect(appleScriptRisk('tell application "Notes" to get (notes whose name = "delete me, send it")\n-- delete later\n(* move *)')).toBeNull();
  });
  it("finds every effect: shell, send, create, modify, save, quit", () => {
    const r = appleScriptRisk([
      'do shell script "rm -rf ~/x"',
      'tell application "Mail" to send theMessage',
      'make new note with properties {name:"a"}',
      'set body of n to "hello"',
      'save front document',
      'quit',
    ].join("\n"))!;
    expect(r.effects).toEqual(["shell", "send", "create", "modify", "save", "quit"]);
    expect(r.lines).toEqual([1, 2, 3, 4, 5, 6]);
  });
  it("says which line does what: two effects on two lines, and the same effect on two lines", () => {
    expect(appleScriptRisk('delete note 1\nget name of note 2\nsend theMessage')!.found).toEqual([
      { line: 1, effect: "delete", word: "delete" }, { line: 3, effect: "send", word: "send" }]);
    const twice = appleScriptRisk("delete note 1\ndelete note 2")!;
    expect(twice.found).toEqual([{ line: 1, effect: "delete", word: "delete" }, { line: 2, effect: "delete", word: "delete" }]);
    expect(twice).toMatchObject({ effects: ["delete"], lines: [1, 2], words: ["delete"] });
  });
  it("two effects on one line come in the order they are written", () => {
    const r = appleScriptRisk("if done then save it else delete it")!;
    expect(r.found).toEqual([{ line: 1, effect: "save", word: "save" }, { line: 1, effect: "delete", word: "delete" }]);
    expect(r).toMatchObject({ effects: ["delete", "save"], lines: [1] });
  });
  it("a word inside a string or a comment is no entry, beside one that is", () => {
    expect(appleScriptRisk('get note "delete me"\n-- send it\n(* move\nmove *)\nquit -- save')!.found).toEqual([{ line: 5, effect: "quit", word: "quit" }]);
    expect(appleScriptRisk("run script x")!.found).toEqual([]);
  });
  it("cannot see through run script / raw events: says so", () => {
    expect(appleScriptRisk('run script (read file "x")')).toMatchObject({ effects: [], unknown: true });
    expect(appleScriptRisk("tell application \"Finder\" to «event coredelo» x")?.unknown).toBe(true);
  });
  it("blanking keeps line numbers", () => {
    expect(blankLiterals('a "x\ny" b').split("\n")).toHaveLength(2);
  });
});
