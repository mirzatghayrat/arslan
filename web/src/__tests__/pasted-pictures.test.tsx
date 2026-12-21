/** The pictures the user pasted show in their own message: a thumbnail for each picture line Arslan saved (its id comes
 *  with the history row, or in a full stored line), the name as before for one it did not save, and a click opens the
 *  picture in the reader. The text the server stores and the model reads is not touched here. Synthetic pictures. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock } = vi.hoisted(() => ({ apiMock: { pastedPicture: vi.fn(), extractAttachmentFile: vi.fn(),
  extractAttachmentUrl: vi.fn() } }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: apiMock }));

import i18n from "../i18n";
import { toUiMessages } from "../api/adapters";
import OrchestratorChat from "../components/OrchestratorChat";
import { pastedPictures } from "../components/PastedPictures";
import Reader from "../components/workbench/Reader";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { useWorkbench } from "../stores/workbenchStore";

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

  it("opens the picture in the reader on a click", async () => {
    bubble([row("[图片:shot.png]", [{ name: "shot.png", id: ID }])]);
    fireEvent.click(await screen.findByTestId("pasted-picture"));
    expect(useWorkbench.getState().reader).toEqual({ kind: "pasted", id: ID, name: "shot.png" });
    expect(useWorkbench.getState().open).toBe(true);
    cleanup();
    render(<Reader source={{ kind: "pasted", id: ID, name: "shot.png" }} onBack={vi.fn()} />);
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

  it("an older message whose text still holds the full stored line shows its picture", async () => {
    bubble([row(`old one\n[图片:shot.png, saved at /somewhere/uploads/${ID} (image/png, 2 KB, id ${ID})]`)]);
    expect(await screen.findByAltText("shot.png")).toHaveAttribute("src", "blob:pasted");
    expect(apiMock.pastedPicture).toHaveBeenCalledWith(ID);
    expect(screen.getByText(/old one/).textContent).toBe("old one");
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
