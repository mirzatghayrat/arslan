/** The second ear's download as he meets it (docs/specs/2026-12-23-voice.md, 6b): offered once, in a call, and always in Settings. */
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: { size?: string; done?: string }) => (o?.size ? `${k}:${o.done ?? ""}/${o.size}` : k), i18n: { resolvedLanguage: "en" } }),
}));
const api = vi.hoisted(() => ({ getEarModel: vi.fn(), downloadEarModel: vi.fn(), removeEarModel: vi.fn(), earModelOffered: vi.fn() }));
vi.mock("../api/client", async (orig) => {
  const real = await orig<typeof import("../api/client")>();
  return { ...real, request: vi.fn(async () => ({})), api: { ...real.api, ...api } };
});
vi.mock("../call/field", async (orig) => ({ ...(await orig<object>()), drawField: () => () => {} }));

import type { EarModel as Ear } from "../api/client.types";
import { CallStrip, CallWindow } from "../call/CallWindow";
import { begun } from "../call/machine";
import { useCall } from "../call/store";
import CallModelRow from "../components/settings/CallModelRow";
import { gigabytes, useEarModel } from "../lib/callModels";

const TOTAL = 2_352_361_856;
/** What the server would say; the calls below change it. */
let server: Ear;
let sight: DocumentVisibilityState;
const says = (o: Partial<Ear>) => { server = { ...server, ...o }; };
const tick = (ms = 0) => act(() => vi.advanceTimersByTimeAsync(ms));
const offer = () => screen.queryByTestId("call-offer");
const call = async (id: number, on = true) => { act(() => useCall.setState({ call: { ...begun("c1", Date.now(), id), on } })); await tick(); };
const over = () => act(() => useCall.setState({ call: null }));

beforeEach(() => {
  vi.useFakeTimers();
  server = { state: "absent", done: 0, total: TOTAL, why: null, offered: false };
  sight = "visible";
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => sight);
  api.getEarModel.mockImplementation(async () => server);
  api.downloadEarModel.mockImplementation(async () => { says({ state: "downloading", why: null }); return server; });
  api.removeEarModel.mockImplementation(async () => { says({ state: "absent", done: 0, why: null }); return server; });
  api.earModelOffered.mockImplementation(async () => { says({ offered: true }); return server; });
  useEarModel.setState({ model: null, offeredIn: null, takenIn: null });
  useCall.setState({ call: null, ended: null, place: "window" });
});
afterEach(() => { cleanup(); useCall.setState({ call: null }); vi.useRealTimers(); vi.restoreAllMocks(); for (const f of Object.values(api)) f.mockReset(); });

describe("the offer in a call", () => {
  it("is made when he is connected, says what it is for and how big, and downloads nothing by itself", async () => {
    render(<CallWindow />);
    await call(1, false);
    expect(offer()).toBeNull();
    expect(api.getEarModel).not.toHaveBeenCalled();
    await call(1);
    expect(offer()).toHaveTextContent("ear.askear.whyear.getSize:/2.35");
    expect(offer()!.compareDocumentPosition(screen.getByTestId("call-hang-up")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await tick(60_000);
    expect(api.downloadEarModel).not.toHaveBeenCalled();
    expect(api.earModelOffered).toHaveBeenCalledTimes(1);
  });

  it.each([["left alone", false], ["closed", true]])("is not made again after he %s it", async (_n, closes) => {
    render(<CallWindow />);
    await call(1);
    if (closes) { fireEvent.click(screen.getByTestId("call-offer-close")); expect(offer()).toBeNull(); await tick(5000); expect(offer()).toBeNull(); }
    over();
    let answer = (_: Ear) => {};
    api.getEarModel.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    await call(2);
    expect(offer()).toBeNull();                                      // not for a moment either, before the server has answered
    await act(async () => answer(server));
    expect(offer()).toBeNull();
  });

  it("does not count while the window is out of sight, and is made again when that was not kept", async () => {
    sight = "hidden";
    render(<CallWindow />);
    await call(1);
    sight = "visible";
    await call(2, false);                                             // not connected yet
    sight = "hidden";
    await call(1);
    expect(api.earModelOffered).not.toHaveBeenCalled();
    over();
    await call(2);
    api.earModelOffered.mockRejectedValueOnce(new Error("away"));
    sight = "visible";
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await tick();
    expect(offer()).toHaveAttribute("data-state", "offer");
    over();
    await call(3);
    expect(offer()).toHaveAttribute("data-state", "offer");
  });

  it.each([["downloading", {}], ["ready", {}], ["unfit", {}], ["stopped", { done: 5 }], ["absent", { offered: true }]] as const)(
    "is not made when it is %s", async (state, more) => {
      says({ state, ...more });
      render(<CallWindow />);
      await call(1);
      expect(offer()).toBeNull();
      expect(api.earModelOffered).not.toHaveBeenCalled();
    });

  it("shows how far it is after his press, and that it is here", async () => {
    render(<CallWindow />);
    await call(1);
    fireEvent.click(screen.getByTestId("call-offer-get"));
    expect(offer()).toHaveTextContent("ear.going0%");                 // at once
    await tick();
    says({ done: TOTAL * 0.319 });
    await tick(1000);
    expect(offer()).toHaveTextContent("ear.going31%");
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "31");
    says({ state: "ready", done: TOTAL });
    await tick(1000);
    expect(offer()).toHaveTextContent("ear.here");
    expect(api.downloadEarModel).toHaveBeenCalledTimes(1);
    over();
    await call(2);
    expect(offer()).toBeNull();
  });

  it.each([["network", "ear.cut"], ["space", "ear.noRoom"], ["failed", "ear.failed"], ["wrong", "ear.failed"], [null, "ear.cut"]] as const)("says when it stopped: %s", async (why, words) => {
    render(<CallWindow />);
    await call(1);
    fireEvent.click(screen.getByTestId("call-offer-get"));
    await tick();
    says({ state: "stopped", why });
    await tick(1000);
    expect(offer()).toHaveTextContent(words);
  });

  it("is not made a second time when he cancels what he took, in the same call", async () => {
    render(<><CallWindow /><CallModelRow kind="ear" /></>);
    await call(1);
    fireEvent.click(screen.getByTestId("call-offer-get"));
    await tick();
    fireEvent.click(screen.getByTestId("ear-remove"));
    await tick();
    expect(offer()).toBeNull();
  });

  it("goes on asking when the server does not answer once, and a press that did not arrive leaves nothing running", async () => {
    render(<CallWindow />);
    await call(1);
    api.downloadEarModel.mockRejectedValueOnce(new Error("away"));
    fireEvent.click(screen.getByTestId("call-offer-get"));
    await tick();
    expect(offer()).toBeNull();
    act(() => { void useEarModel.getState().download(1); });
    await tick();
    api.getEarModel.mockRejectedValueOnce(new Error("away"));
    await tick(1000);
    says({ state: "ready", done: TOTAL });
    await tick(1000);
    expect(offer()).toHaveTextContent("ear.here");
  });

  it("stands above the strip in the conversation too, and not over other pages", async () => {
    useCall.setState({ place: "chat" });
    const { rerender } = render(<CallStrip />);
    await call(1);
    expect(offer()).toHaveTextContent("ear.ask");
    rerender(<CallStrip floating />);
    expect(offer()).toBeNull();
  });
});

describe("Settings", () => {
  const row = () => screen.getByTestId("ear-model");
  /** What the row can do, beside "Details". */
  const does = () => [...row().querySelectorAll(".set-control button")].map((b) => b.textContent);
  const show = async (o: Partial<Ear>) => { says(o); render(<CallModelRow kind="ear" />); await tick(); };
  /** The server takes `ms` to answer the next press of this kind. */
  const slow = (press: typeof api.downloadEarModel, ms: number, then: Partial<Ear>) =>
    press.mockImplementationOnce(() => new Promise((r) => setTimeout(() => { says(then); r(server); }, ms)));

  it("a server that takes its time: the row shows at once that the press was taken, goes on moving, and follows the download", async () => {
    await show({});
    slow(api.downloadEarModel, 3500, { state: "downloading" });
    fireEvent.click(screen.getByTestId("ear-get"));
    for (let i = 0; i < 3; i++) {
      await tick(1000);
      expect([row().dataset.state, does()]).toEqual(["downloading", ["ear.cancel"]]);
      expect(screen.getByRole("progressbar").firstElementChild).toHaveClass("motion-safe:animate-pulse");
    }
    expect(api.downloadEarModel).toHaveBeenCalledTimes(1);
    await tick(1000); says({ done: TOTAL / 2 }); await tick(2000);
    expect(row()).toHaveTextContent("ear.sofar:1.18/2.35");
  });

  it("and he can cancel before the server has answered", async () => {
    await show({});
    slow(api.downloadEarModel, 3500, { state: "downloading" });
    fireEvent.click(screen.getByTestId("ear-get")); await tick(1000);
    slow(api.removeEarModel, 3000, { state: "absent", done: 0 });
    fireEvent.click(screen.getByTestId("ear-remove"));
    await tick(8000);
    expect([row().dataset.state, does()]).toEqual(["absent", ["ear.get"]]);
  });

  it("a press that failed says so, and the next look counts again", async () => {
    await show({});
    api.downloadEarModel.mockImplementationOnce(() => new Promise((_, no) => setTimeout(() => no(new Error("away")), 1500)));
    fireEvent.click(screen.getByTestId("ear-get"));
    await tick(3000);
    expect([row().dataset.state, does()]).toEqual(["absent", ["ear.get"]]);
  });

  it("always has it: the same sentence, the size, and the same download", async () => {
    await show({ offered: true });
    expect(row()).toHaveTextContent("ear.titleear.why ear.about:0.00/2.35ear.get");
    fireEvent.click(screen.getByTestId("ear-get"));
    await tick();
    says({ done: TOTAL / 2 });
    await tick(1000);
    expect(row()).toHaveTextContent("ear.sofar:1.18/2.35");
    fireEvent.click(screen.getByTestId("ear-remove"));
    await tick();
    expect(row()).toHaveAttribute("data-state", "absent");
    expect(api.removeEarModel).toHaveBeenCalledTimes(1);
  });

  it.each([
    [{ done: TOTAL / 2, why: "network" }, "ear.stoppedNetwork:1.18/2.35", ["ear.discard", "ear.goOn"]],
    [{ done: TOTAL / 2, why: null }, "ear.stopped:1.18/2.35", ["ear.discard", "ear.goOn"]],
    [{ done: TOTAL / 2, why: "failed" }, "ear.stopped:1.18/2.35", ["ear.discard", "ear.goOn"]],
    [{ done: TOTAL / 2, why: "wrong" }, "ear.stoppedWrong:1.18/2.35", ["ear.discard", "ear.goOn"]],
    [{ done: 0, why: "wrong" }, "ear.stoppedWrong:0.00/2.35", ["ear.get"]],
    [{ done: 0, why: "space" }, "ear.stoppedRoom:0.00/2.35", ["ear.get"]],
    [{ done: 0, why: "failed" }, "ear.stoppedFailed:0.00/2.35", ["ear.get"]],
  ] as const)("says why it stopped and how to go on: %j", async (o, words, buttons) => {
    await show({ state: "stopped", ...o });
    expect(row()).toHaveTextContent(words);
    expect(does()).toEqual(buttons);
  });

  it("can be deleted when it is here, and is not offered on a Mac that cannot run it", async () => {
    await show({ state: "ready", done: TOTAL });
    expect(does()).toEqual(["ear.remove"]);
    cleanup();
    await show({ state: "unfit", done: 0 });
    expect(row()).toHaveTextContent("ear.unfit");
    expect(does()).toEqual([]);
  });

  it("writes the size as each language does", () => {
    expect([gigabytes(TOTAL, "en"), gigabytes(TOTAL, "de"), gigabytes(TOTAL, "zh")]).toEqual(["2.35", "2,35", "2.35"]);
  });
});
