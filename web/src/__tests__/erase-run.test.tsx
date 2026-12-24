/**
 * Erasing a run's details (v0.1.68): the question has only the lines that apply, a missing count is never made up,
 * the button says it is working, and only `erased` says that everything is gone.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n, { SUPPORTED_LANGUAGES } from "../i18n";

const { request, redactRun } = vi.hoisted(() => ({ request: vi.fn(), redactRun: vi.fn() }));
vi.mock("../api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../api/client")>()), api: { redactRun }, request }));

import { EraseStatus, useEraseRun } from "../components/eraseRun";
import { ConfirmHost, ToastHost } from "../components/kit";

const answered = vi.fn();
function Place({ runId }: { runId: number }) {
  const { erase, busy, label, outcome, erasing } = useEraseRun(runId, answered);
  return <><button type="button" data-testid="erase" disabled={busy} onClick={() => void erase()}>{label}</button>
    <EraseStatus outcome={outcome} erasing={erasing} /></>;
}
const page = (runId: number | null) => <>{runId != null && <Place runId={runId} />}<ConfirmHost /><ToastHost /></>;
const before = (started = {}, ssh_history = false) => ({ started: { ended: 0, going: 0, older_unknown: false, ...started }, ssh_history });
const ask = async () => { fireEvent.click(screen.getByTestId("erase")); return screen.findByTestId("confirm-sheet"); };
const lines = () => [...screen.getByTestId("erase-question").querySelectorAll("p")].map((p) => p.textContent);
const yes = () => fireEvent.click(screen.getByTestId("confirm-action"));

beforeEach(async () => {
  await i18n.changeLanguage("en");
  request.mockResolvedValue(before());
  redactRun.mockResolvedValue({ redacted: true, outputs: "erased" });
});
afterEach(() => {
  // The question lives in a store of its own: one left open would still be there in the next test.
  const no = screen.queryByTestId("confirm-cancel");
  if (no) fireEvent.click(no);
  cleanup(); vi.useRealTimers(); vi.resetAllMocks();
});

describe("the question", () => {
  it("has one line when the run started nothing", async () => {
    render(page(7));
    await ask();
    expect(request).toHaveBeenCalledWith("/runs/7/redact");
    expect(lines()).toEqual(["Its prompts and tool output are erased. The result in the chat stays."]);
    expect(redactRun).not.toHaveBeenCalled();
  });

  it("has every line that applies, in order, one task in the singular", async () => {
    request.mockResolvedValue(before({ ended: 3, going: 1, older_unknown: true }, true));
    render(page(7));
    await ask();
    expect(lines()).toEqual([
      "Its prompts and tool output are erased. The result in the chat stays.",
      "Also erased: the details of 3 background tasks it started.",
      "1 background task is still running. Its details are erased when it ends.",
      "It may have started older background work that Arslan can't match to it. That isn't erased here.",
      "The history of commands on other machines isn't erased."]);
  });

  it.each([["fails", () => Promise.reject(new Error("HTTP 404"))], ["has no counts", () => Promise.resolve({})]])(
    "asks without a number when the look-up %s, and can still erase", async (_, answer) => {
      request.mockImplementation(answer);
      render(page(7));
      const sheet = await ask();
      expect(sheet).toHaveTextContent("those of the background work it started too");
      expect(sheet.textContent).not.toMatch(/\d/);
      yes();
      await waitFor(() => expect(redactRun).toHaveBeenCalledWith(7));
    });

  it("asks without the numbers when they take longer than five seconds", async () => {
    vi.useFakeTimers();
    request.mockReturnValue(new Promise(() => {}));
    render(page(7));
    fireEvent.click(screen.getByTestId("erase"));
    await act(() => vi.advanceTimersByTimeAsync(4900));
    expect(screen.queryByTestId("confirm-sheet")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(200));
    expect(screen.getByTestId("confirm-sheet")).toHaveTextContent("those of the background work it started too");
  });

  it("erases nothing on No, and can be asked again", async () => {
    render(page(7));
    await ask();
    fireEvent.click(screen.getByTestId("confirm-cancel"));
    await waitFor(() => expect(screen.getByTestId("erase")).toBeEnabled());
    expect(redactRun).not.toHaveBeenCalled();
    expect(screen.getByTestId("erase-status")).toHaveTextContent("");
  });

  it("is not asked about a run that is no longer on screen", async () => {
    let answer = (_: unknown) => {};
    request.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const { rerender } = render(page(7));
    fireEvent.click(screen.getByTestId("erase"));
    rerender(page(8));
    await act(async () => answer(before()));
    expect(screen.queryByTestId("confirm-sheet")).toBeNull();
  });
});

it("calls it erasing everywhere: the button, the title and the red button", async () => {
  render(page(7));
  expect(screen.getByTestId("erase")).toHaveTextContent("Erase this run's details");
  expect(await ask()).toHaveTextContent("Erase this run's details?");
  expect(screen.getByTestId("confirm-action")).toHaveTextContent("Erase");
  expect(document.body).not.toHaveTextContent(/clear/i);
});

describe("the answer", () => {
  it("says it is working until the server answers, and takes no second click", async () => {
    let answer = (_: unknown) => {};
    redactRun.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    render(page(7));
    await ask();
    yes();
    const button = await screen.findByRole("button", { name: "Erasing…" });
    expect(button).toBeDisabled();
    expect(screen.getByTestId("erase-status")).toHaveTextContent("Erasing…");
    expect(answered).not.toHaveBeenCalled();
    await act(async () => answer({ redacted: true, outputs: "erased" }));
    expect(screen.getByTestId("erase-status")).toHaveTextContent("Details erased.");
    expect(answered).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["later", () => Promise.resolve({ redacted: true, outputs: "later" }), /^Most of it is erased\. The rest follows by itself/],
    ["failed", () => Promise.resolve({ redacted: true, outputs: "failed" }), /^Some of it couldn't be erased yet/],
    ["no word on it", () => Promise.resolve({ redacted: true }), /^Something went wrong/],
    ["a broken request", () => Promise.reject(new Error("HTTP 500")), /^Something went wrong/],
  ])("never says the details are erased after %s", async (_, outcome, words) => {
    redactRun.mockImplementation(outcome);
    render(page(7));
    await ask();
    yes();
    await waitFor(() => expect(screen.getByTestId("erase-status")).toHaveTextContent(words));
    expect(document.body).not.toHaveTextContent("Details erased.");
    expect(screen.getByTestId("erase")).toBeEnabled();
  });

  it("comes as a toast when the run is no longer on screen, and says nothing about the run that is", async () => {
    let answer = (_: unknown) => {};
    redactRun.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    const { rerender } = render(page(7));
    await ask();
    yes();
    await waitFor(() => expect(redactRun).toHaveBeenCalled());
    rerender(page(8));
    await act(async () => answer({ redacted: true, outputs: "failed" }));
    expect(screen.getByTestId("kit-toast")).toHaveTextContent("Some of it couldn't be erased yet");
    expect(screen.getByTestId("erase-status")).toHaveTextContent("");
    expect(answered).not.toHaveBeenCalled();
  });
});

it("has every text in the six languages, with the count in it where one belongs", () => {
  const english = i18n.getResourceBundle("en", "translation").eraseRun as Record<string, string>;
  for (const lang of SUPPORTED_LANGUAGES) {
    const texts = i18n.getResourceBundle(lang, "translation").eraseRun as Record<string, string>;
    expect(Object.keys(texts)).toEqual(Object.keys(english));
    for (const [key, text] of Object.entries(texts)) {
      expect(text, `${lang}.${key}`).toBeTruthy();
      expect(text.includes("{{count}}"), `${lang}.${key}`).toBe(/_(one|other)$/.test(key));
    }
  }
});
