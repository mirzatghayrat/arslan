import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string, v?: { language: string }) => k + (v ? `:${v.language}` : "") }) }));

import { toBackendSettingsPatch, toUiSettings } from "../api/adapters";
import CallLanguage from "../components/settings/CallLanguage";
import { callLocale, VOICE_LOCALE_BY_CODE } from "../lib/speech";
import { LANGUAGE_OPTIONS } from "../lib/languages";

afterEach(cleanup);
const select = () => screen.getByTestId("call-language") as HTMLSelectElement;

it("follows the app and says which language that is", () => {
  render(<CallLanguage value="" appLanguage="zh" onChange={vi.fn()} />);
  expect(select().value).toBe("");
  expect(select().selectedOptions[0].textContent).toBe("settings.callLanguageApp:简体中文");
  expect(screen.getByText("settings.callLanguageDesc")).toBeVisible();
});

it("offers every language of the app as the locale the ear and the voice are started with", () => {
  const onChange = vi.fn();
  render(<CallLanguage value="zh-CN" appLanguage="en" onChange={onChange} />);
  expect(select().value).toBe("zh-CN");
  expect([...select().options].map((o) => o.value)).toEqual(["", ...LANGUAGE_OPTIONS.map((o) => VOICE_LOCALE_BY_CODE[o.code])]);
  fireEvent.change(select(), { target: { value: "en-US" } });
  expect(onChange).toHaveBeenCalledWith("en-US");
  fireEvent.change(select(), { target: { value: "" } });
  expect(onChange).toHaveBeenLastCalledWith("");
});

it("a call has the app's language when the stored one is none of ours, and the list says so", () => {
  expect([callLocale("en-US", "zh"), callLocale(" en-US ", "zh"), callLocale("", "zh"), callLocale("xx-XX", "zh"), callLocale("en", "zh"), callLocale(undefined, undefined)])
    .toEqual(["en-US", "en-US", "zh-CN", "zh-CN", "zh-CN", "en-US"]);
  render(<CallLanguage value="xx-XX" appLanguage="zh" onChange={vi.fn()} />);
  expect(select().value).toBe("");
});

it("is stored under its own name, apart from the language of dictation", () => {
  expect(toBackendSettingsPatch({ callLanguage: "en-US" })).toEqual({ call_language: "en-US" });
  const ui = toUiSettings({ call_language: "en-US", voice_input_locale: "zh-CN" } as never);
  expect([ui.callLanguage, ui.voiceInputLocale]).toEqual(["en-US", "zh-CN"]);
});
