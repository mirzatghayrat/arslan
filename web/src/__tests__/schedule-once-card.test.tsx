/** v0.1.69: a task that runs once. The card words the schedule from the values the server parsed and will store, in the window's
 *  language, and says at first sight whether it runs once or again and again; a list can use the same words. */
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import type { ScheduleParts } from "../api/client.types";
import AskSlot from "../components/AskSlot";
import { CardLookScope } from "../components/kit/cardLook";
import ScheduleGrantCard from "../components/ScheduleGrantCard";
import i18n from "../i18n";
import { scheduleWords } from "../lib/scheduleWords";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

const LANGUAGES = ["en", "zh", "ja", "es", "de", "fr"] as const;

async function speak(language: string) {
  await i18n.changeLanguage(language);
  return i18n.t;
}

const parts = (more: Partial<ScheduleParts>): ScheduleParts => ({ schedule_kind: "cron", interval_s: null, cron: null, cron_days: null,
  cron_time: null, run_at: null, next_due_at: null, ...more });
/** 15:30 here, as the server sends an instant: UTC, without a zone. */
const at = new Date(2026, 11, 31, 15, 30).toISOString().slice(0, 19);
const ONCE = parts({ schedule_kind: "once", run_at: at, next_due_at: at });
const plain = (text: string) => text.replace(/[\u00a0\u202f\u2068\u2069]/g, " ").replace(/ +/g, " ").trim();

beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(async () => { cleanup(); await i18n.changeLanguage("en"); });

describe("when a task runs, in words", () => {
  const cases: [string, ScheduleParts, Record<string, string>][] = [
    ["once", ONCE, {
      en: "once, on Thursday, December 31, 2026 at 03:30 PM", zh: "一次，2026年12月31日星期四 15:30", ja: "1 回だけ、2026年12月31日木曜日 15:30",
      es: "una sola vez, el jueves, 31 de diciembre de 2026, 15:30", de: "einmal, am Donnerstag, 31. Dezember 2026 um 15:30",
      fr: "une seule fois, le jeudi 31 décembre 2026 à 15:30" }],
    ["on some days", parts({ cron: "30 15 * * 0,4", cron_days: [4, 0], cron_time: "15:30" }), {
      en: "every Thursday and Sunday at 03:30 PM", zh: "每星期四和星期日 15:30", ja: "毎週木曜日、日曜日の 15:30",
      es: "cada jueves y domingo a las 15:30", de: "jeden Donnerstag und Sonntag um 15:30", fr: "chaque jeudi et dimanche à 15:30" }],
    ["every day", parts({ cron: "0 9 * * *", cron_days: [1, 2, 3, 4, 5, 6, 0], cron_time: "09:00" }), {
      en: "every day at 09:00 AM", zh: "每天 09:00", ja: "毎日 09:00", es: "cada día a las 09:00", de: "jeden Tag um 09:00", fr: "chaque jour à 09:00" }],
    ["every so many seconds", parts({ schedule_kind: "interval", interval_s: 1000 }), {
      en: "every 1000 seconds", zh: "每 1000 秒", ja: "1000 秒ごと", es: "cada 1000 segundos", de: "alle 1000 Sekunden", fr: "toutes les 1000 secondes" }],
    ["every few hours", parts({ schedule_kind: "interval", interval_s: 7200 }), {
      en: "every 2 hours", zh: "每 2 小时", ja: "2 時間ごと", es: "cada 2 horas", de: "alle 2 Stunden", fr: "toutes les 2 heures" }],
  ];
  it.each(LANGUAGES.flatMap((language) => cases.map(([name, value, said]) => [language, name, value, said[language]] as const)))(
    "%s: %s", async (language, _name, value, said) => {
      expect(plain(scheduleWords(value, await speak(language), language))).toBe(said);
    });

  it("a cron line that isn't one time on some days stays as it is, with its next time", async () => {
    const t = await speak("en");
    const line = parts({ cron: "0 9 1 * *", next_due_at: at });
    expect(plain(scheduleWords(line, t, "en"))).toBe("0 9 1 * * · next on Thursday, December 31, 2026 at 03:30 PM");
    expect(scheduleWords({ ...line, next_due_at: null }, t, "en")).toBe("0 9 1 * *");
  });
});

describe("the card", () => {
  const card = (schedule: ScheduleParts, step: boolean) => render(
    <CardLookScope value={{ look: step ? "step" : "float", keys: true }}>
      <ScheduleGrantCard callId="s1" name="Call the dentist" when="the server's words" schedule={schedule} prompt="Remind me"
        options={["once", "conversation"]} onConfirm={() => {}} onCancel={() => {}} />
    </CardLookScope>);

  it.each(LANGUAGES)("%s: says once in its title and when in a row the name can't reach", async (language) => {
    const t = await speak(language);
    card(ONCE, true);
    const shown = plain(screen.getByTestId("schedule-card").textContent ?? "");
    expect(plain(screen.getByRole("heading").textContent ?? "")).toBe(plain(t("cards.schedule.titleOnce", { name: " Call the dentist " })));
    expect(shown).toContain(plain(scheduleWords(ONCE, t, language)));
    expect(shown).toContain(t("schedgrant.promptOnce"));
    expect(shown).not.toContain("the server's words");
  });

  it("a repeated one says how often in its title, a cron line only in its row", async () => {
    await speak("en");
    card(parts({ cron: "30 15 * * 4", cron_days: [4], cron_time: "15:30" }), true);
    expect(plain(screen.getByRole("heading").textContent ?? "")).toBe("Run “ Call the dentist ” every Thursday at 03:30 PM");
    cleanup();
    card(parts({ cron: "0 9 1 * *", next_due_at: at }), true);
    expect(plain(screen.getByRole("heading").textContent ?? "")).toBe("Run “ Call the dentist ” on a schedule");
    expect(plain(screen.getByTestId("schedule-card").textContent ?? "")).toContain("0 9 1 * * · next on Thursday");
  });

  it("the other look of the card doesn't call it recurring", async () => {
    await speak("en");
    card(ONCE, false);
    const shown = screen.getByTestId("schedule-card").textContent ?? "";
    expect(shown).toContain("a task that runs once");
    expect(shown).not.toMatch(/recurring|each time/);
  });

  it("the values reach it from the frame", async () => {
    await speak("en");
    act(() => { useArslanStore.getState().handleFrame({ type: "propose_schedule", call_id: "s1", name: "n", when: "the server's words",
      schedule: ONCE, options: ["once"] } as never); });
    render(<AskSlot send={() => {}} />);
    expect(screen.getByTestId("schedule-card").textContent).toContain("Thursday, December 31, 2026");
  });
});
