/** Which spoken language the recogniser is told to expect. */
import { describe, test, expect } from "vitest";
import { preferredVoiceLocale, voiceLangFor } from "../lib/speech";

describe("voiceLangFor", () => {
  test.each([
    ["zh", "zh-CN"], ["ja", "ja-JP"], ["de", "de-DE"],
    ["fr", "fr-FR"], ["es", "es-ES"], ["en", "en-US"],
    ["", "en-US"], [undefined, "en-US"],
  ])("%s -> %s", (input, expected) => {
    expect(voiceLangFor(input as string)).toBe(expected);
  });
});

describe("preferredVoiceLocale — the language he speaks", () => {
  test("the voice-input locale, when set, wins", () => {
    expect(preferredVoiceLocale("de-DE", "en")).toBe("de-DE");
  });
  test("empty or blank input locale falls back to the interface language", () => {
    expect(preferredVoiceLocale("", "zh")).toBe("zh-CN");
    expect(preferredVoiceLocale("   ", "ja")).toBe("ja-JP");
    expect(preferredVoiceLocale(undefined, undefined)).toBe("en-US");
  });
});
