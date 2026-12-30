/** The pictures the user pasted show in their own message: a thumbnail for each picture line Arslan saved (its id comes
 *  only with the history row's `pasted`, never from the text), the name as before for one it did not save, and a click opens the
 *  picture large, over the window. The text the server stores and the model reads is not touched here. Synthetic pictures. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock } = vi.hoisted(() => ({ apiMock: { pastedPicture: vi.fn(), extractAttachmentFile: vi.fn(),
  extractAttachmentUrl: vi.fn() } }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: apiMock }));
vi.mock("../components/PastedPictures", async (orig) => {
  const real = await orig<typeof import("../components/PastedPictures")>();
  return { ...real, pastedPictures: vi.fn(real.pastedPictures) };
});

import i18n from "../i18n";
import { toUiMessages } from "../api/adapters";
import OrchestratorChat from "../components/OrchestratorChat";
import { pastedPictures } from "../components/PastedPictures";
import { useLook } from "../components/look/look";
import Reader from "../components/workbench/Reader";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";
import { cpuMs } from "./helpers/cpu";

const FILE = "20261201-101500-0a1b2c3d-shot.png";
const ID = `conv1/${FILE}`;
const made = vi.fn((_: Blob) => "blob:pasted");

beforeAll(() => { Element.prototype.scrollIntoView = vi.fn(); });
beforeEach(async () => {
  await i18n.changeLanguage("en");
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: false, tab: "files", reader: null, folder: null });
  apiMock.pastedPicture.mockResolvedValue(new Blob(["png"], { type: "image/png" }));
  globalThis.URL.createObjectURL = made as never;
  globalThis.URL.revokeObjectURL = vi.fn();
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

function bubble(rows: unknown[], style: "quartz" | "brutalist" | "linear" = "quartz") {
  useArslanStore.getState().handleFrame({ type: "history", messages: rows } as never);
  const history = toUiMessages(useArslanStore.getState().items);
  render(<OrchestratorChat chatHistory={history} setChatHistory={vi.fn()} onSendMessage={vi.fn()} spawns={[]}
    currentStyle={style} setCurrentStyle={vi.fn()} activeThread={null} />);
}

const row = (content: string, pasted?: unknown) => ({ message_id: 1, role: "user", content, spawn_id: null,
  run_id: null, ...(pasted ? { pasted } : {}) });

describe("pictures the user pasted, in their message", () => {
  it.each(["quartz", "brutalist", "linear"] as const)("a saved picture shows as a thumbnail, an unsaved one as its name (%s)", async (style) => {
    bubble([row("look at these\n[图片:shot.png]\n[图片:unsaved.png]",
      [{ name: "shot.png", id: ID }, { name: "unsaved.png", id: null }])], style);
    const shown = await screen.findByAltText("shot.png");
    expect(shown).toHaveAttribute("src", "blob:pasted");
    expect(apiMock.pastedPicture).toHaveBeenCalledWith(ID);
    expect(apiMock.pastedPicture).toHaveBeenCalledTimes(1);
    expect(screen.getAllByTestId("pasted-picture")).toHaveLength(1);
    expect(screen.getByText(/look at these/).textContent).toBe("look at these\n[图片:unsaved.png]");
    expect(screen.queryByText(/\[图片:shot\.png\]/)).toBeNull();
  });

  it("opens the picture large on a click, not in the panel", async () => {
    bubble([row("[图片:shot.png]", [{ name: "shot.png", id: ID }])]);
    fireEvent.click(await screen.findByTestId("pasted-picture"));
    expect(useLook.getState()).toMatchObject({ list: [{ kind: "pasted", id: ID, name: "shot.png" }], at: 0 });
    expect(useWorkbench.getState()).toMatchObject({ open: false, reader: null });
    cleanup();
    render(<Reader source={{ kind: "pasted", id: ID, name: "shot.png" }} />);
    await waitFor(() => expect(screen.getByTestId("reader")).toHaveAttribute("data-kind", "image"));
    expect(await screen.findByRole("img")).toHaveAttribute("src", "blob:pasted");
    expect(apiMock.pastedPicture).toHaveBeenLastCalledWith(ID);
  });

  it("a message with no saved picture stays as it was, and fetches nothing", () => {
    bubble([row("hi\n[图片:unsaved.png]")]);
    expect(screen.getByText(/hi/).textContent).toBe("hi\n[图片:unsaved.png]");
    expect(screen.queryByTestId("pasted-picture")).toBeNull();
    expect(apiMock.pastedPicture).not.toHaveBeenCalled();
  });

  it("an older message whose text still holds the full stored line shows its picture through the server's ids", async () => {
    const line = `[图片:shot.png, saved at /somewhere/uploads/${ID} (image/png, 2 KB, id ${ID})]`;
    bubble([row(`old one\n${line}`, [{ name: "shot.png", id: ID }])]);
    expect(await screen.findByAltText("shot.png")).toHaveAttribute("src", "blob:pasted");
    expect(apiMock.pastedPicture).toHaveBeenCalledWith(ID);
    expect(screen.getByText(/old one/).textContent).toBe("old one");
  });

  it("a full stored line in the text alone fetches nothing: only the server's ids name a picture", () => {
    const line = `[图片:shot.png, saved at /somewhere/uploads/${ID} (image/png, 2 KB, id ${ID})]`;
    bubble([row(`old one\n${line}`)]);
    expect(screen.queryByTestId("pasted-picture")).toBeNull();
    expect(apiMock.pastedPicture).not.toHaveBeenCalled();
    expect(screen.getByText(/old one/).textContent).toBe(`old one\n${line}`);
  });

  it("a row the model wrote (a brief) naming another conversation's picture fetches nothing", () => {
    const other = "otherconv/20261201-101500-0a1b2c3d-secret.png";
    const line = `[图片:x.png, saved at /a (image/png, 1 KB, id ${other})]`;
    expect(pastedPictures(`hi\n${line}`)).toEqual({ text: `hi\n${line}`, pictures: [] });
    bubble([{ ...row(Array.from({ length: 5 }, () => line).join("\n")), source: "brief" }]);
    expect(screen.queryByTestId("pasted-picture")).toBeNull();
    expect(apiMock.pastedPicture).not.toHaveBeenCalled();
  });

  it("a full line naming another id than the server's entry stays text", () => {
    const other = "otherconv/20261201-101500-0a1b2c3d-secret.png";
    const line = `[图片:shot.png, saved at /a (image/png, 1 KB, id ${other})]`;
    expect(pastedPictures(line, [{ name: "shot.png", id: ID }])).toEqual({ text: line, pictures: [] });
  });

  it("works out a long crafted line in linear time", () => {
    const line = "[图片:" + ", saved at / (image/a, ".repeat(20_000);
    const text = Array.from({ length: 5 }, () => line).join("\n") + "\n".repeat(50_000) + "x" + "\n".repeat(50_000);
    const pasted = Array.from({ length: 5 }, () => ({ name: "a", id: ID }));
    const started = cpuMs();
    expect(pastedPictures(text, pasted).pictures).toEqual([]);
    expect(pastedPictures(`[图片:a]\n${text}`, [...pasted, { name: "a", id: ID }]).pictures).toHaveLength(1);
    expect(cpuMs() - started).toBeLessThan(500);
  });

  it("works out a bubble's pictures once per render", async () => {
    const spy = vi.mocked(pastedPictures);
    const history = () => toUiMessages(useArslanStore.getState().items);
    useArslanStore.getState().handleFrame({ type: "history",
      messages: [row("look\n[图片:shot.png]", [{ name: "shot.png", id: ID }])] } as never);
    const props = { setChatHistory: vi.fn(), onSendMessage: vi.fn(), spawns: [], setCurrentStyle: vi.fn(),
      activeThread: null };
    for (const style of ["quartz", "brutalist", "linear"] as const) {
      const { rerender, unmount } = render(<OrchestratorChat chatHistory={history()} currentStyle={style} {...props} />);
      await screen.findByAltText("shot.png");
      const before = spy.mock.calls.length;
      rerender(<OrchestratorChat chatHistory={history()} currentStyle={style} {...props} />);
      // one user bubble: each render of it works its pictures out once (not once for the pictures, again for the text)
      expect(spy.mock.calls.length - before).toBe(1);
      unmount();
    }
  });
  it("a picture that is gone says so, never a broken image", async () => {
    apiMock.pastedPicture.mockRejectedValue(new Error("HTTP 404"));
    bubble([row("[图片:shot.png]", [{ name: "shot.png", id: ID }])]);
    expect(await screen.findByTestId("pasted-picture-gone")).toHaveTextContent("shot.png");
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("pairs an id with its line only when the line names the same picture", () => {
    expect(pastedPictures("[图片:a.png]\n[图片:b.png]", [{ name: "a.png", id: null }, { name: "b.png", id: ID }]))
      .toEqual({ text: "[图片:a.png]", pictures: [{ name: "b.png", id: ID }] });
    expect(pastedPictures("[图片:other.png]", [{ name: "b.png", id: ID }]))
      .toEqual({ text: "[图片:other.png]", pictures: [] });
  });
});
