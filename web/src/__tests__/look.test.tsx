/** Pictures and videos open large over the window (the owner, 2026-12-27); every other file still opens in the panel. */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { client, files } = vi.hoisted(() => ({ client: { downloadRunArtifact: vi.fn(), pastedPicture: vi.fn() },
  files: { read: vi.fn(), open: vi.fn(), reveal: vi.fn() } }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: client }));
vi.mock("../api/files", () => ({ filesApi: files }));
vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en", resolvedLanguage: "en" } }) }));

import type { StoredArtifact } from "../api/client.types";
import { AskCard } from "../components/kit";
import { closeLook, openFile, useLook, within } from "../components/look/look";
import LookHost from "../components/look/LookHost";
import { COMPOSER_INSERT_EVENT } from "../components/workbench/Reader";
import { FileGrid } from "../components/workbench/MadeFiles";
import { lookMessages } from "../locales/look";
import { useWorkbench } from "../stores/workbenchStore";

const art = (title: string, n = 1) => ({ run_id: 3, filename: `f${n}`, title, bytes: 2048 }) as StoredArtifact;
const FILES = [art("garden/plan.md", 1), art("garden/bed.png", 2), art("garden/walk.mp4", 3), art("garden/gate.jpg", 4)];
const path = (p: string) => ({ kind: "path" as const, path: p });
const answer = (code: string) => Object.assign(new Error(code), { detail: { code } });

beforeEach(() => {
  closeLook();
  useWorkbench.setState({ open: false, tab: "overview", extras: [], files: [], reader: null });
  for (const read of [client.downloadRunArtifact, client.pastedPicture, files.read]) read.mockImplementation(async () => new Blob(["x"]));
  let n = 0;
  globalThis.URL.createObjectURL = vi.fn(() => `blob:${++n}`) as never;
  globalThis.URL.revokeObjectURL = vi.fn();
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("what opens where", () => {
  it.each(["a.md", "a.html", "a.pdf", "a.csv", "a.docx", "a.mp3", "a.zip"])("%s opens in the panel", (name) => {
    openFile(path(`~/x/${name}`));
    expect(useWorkbench.getState()).toMatchObject({ open: true, reader: path(`~/x/${name}`) });
    expect(useLook.getState().list).toEqual([]);
  });

  it.each(["a.png", "a.JPG", "a.webp", "a.svg", "a.mp4", "a.mov"])("%s opens large, and the panel stays as it was", (name) => {
    openFile(path(`~/x/${name}`));
    expect(useLook.getState()).toMatchObject({ list: [path(`~/x/${name}`)], at: 0 });
    expect(useWorkbench.getState()).toMatchObject({ open: false, reader: null, files: [] });
  });

  it("stands among the pictures and videos it was opened from, none of the other files", () => {
    openFile(...within(FILES[2], FILES));
    expect(useLook.getState().at).toBe(1);
    expect(useLook.getState().list.map((s) => s.kind === "artifact" && s.file.title)).toEqual(["garden/bed.png", "garden/walk.mp4", "garden/gate.jpg"]);
  });
});

describe("the picture, large", () => {
  const open = async () => {
    render(<><FileGrid files={FILES} /><LookHost /></>);
    const icon = screen.getByRole("button", { name: /bed\.png/ });
    icon.focus();
    fireEvent.click(icon);
    await screen.findByTestId("look-image");
    return icon;
  };

  it("is Arslan's own copy, goes on by the arrows, and a video plays with its controls", async () => {
    await open();
    expect(client.downloadRunArtifact).toHaveBeenCalledWith(3, "f2");
    expect(screen.getByRole("dialog")).toHaveAccessibleName("bed.png");
    expect(screen.getByTestId("look-previous")).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(screen.getByTestId("look-previous"));
    expect(useLook.getState().at).toBe(0);
    fireEvent.keyDown(screen.getByTestId("look"), { key: "ArrowRight" });
    const video = await screen.findByTestId("look-video");
    expect(video).toHaveAttribute("controls");
    expect(screen.queryByTestId("look-image")).toBeNull();                          // never the last one under the new name
    fireEvent.keyDown(video, { key: "ArrowRight" });                                 // moves within the video
    expect(useLook.getState().at).toBe(1);
    fireEvent.click(screen.getByTestId("look-next"));
    expect(await screen.findByTestId("look-image")).toHaveAccessibleName("gate.jpg");
    expect(screen.getByTestId("look-next")).toHaveAttribute("aria-disabled", "true");
  });

  it.each([["Esc", () => fireEvent.keyDown(window, { key: "Escape" })], ["×", () => fireEvent.click(screen.getByTestId("look-close"))],
    ["a press on it", () => fireEvent.click(screen.getByTestId("look-image"))]])("%s puts it away and gives the keyboard back", async (_, away) => {
    const icon = await open();
    expect(screen.getByTestId("look-close")).toHaveFocus();
    away();
    await waitFor(() => expect(screen.queryByTestId("look")).toBeNull());
    expect(icon).toHaveFocus();
    expect(URL.revokeObjectURL).toHaveBeenCalled();
  });

  it("has the keys while a card waits behind it: Esc puts the picture away and answers nothing", async () => {
    const no = vi.fn(), yes = vi.fn();
    render(<><AskCard who="Arslan" title="Delete 2 files?" onAllow={yes} onDecline={no} /><LookHost /></>);
    act(() => openFile(path("~/x/a.png")));
    await screen.findByTestId("look-image");
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByTestId("look")).toBeNull());
    expect(no).not.toHaveBeenCalled();
    expect(yes).not.toHaveBeenCalled();
  });

  it("a card that comes while it is open waits behind it, is answered by no key, and is there when it closes", async () => {
    const no = vi.fn(), yes = vi.fn();
    const card = <AskCard who="Arslan" title="Delete 2 files?" onAllow={yes} onDecline={no} />;
    const view = render(<LookHost />);
    act(() => openFile(path("~/x/a.png")));
    await screen.findByTestId("look-image");
    view.rerender(<><LookHost />{card}</>);
    for (const key of ["Enter", " ", "ArrowRight"]) fireEvent.keyDown(screen.getByTestId("look-close"), { key, metaKey: key === "Enter" });
    fireEvent.keyDown(screen.getByTestId("look-close"), { key: "Escape" });
    fireEvent.keyDown(window, { key: "Escape" });                                    // a quick second one was meant for the picture
    await waitFor(() => expect(screen.queryByTestId("look")).toBeNull());
    expect(no).not.toHaveBeenCalled();
    expect(yes).not.toHaveBeenCalled();
    expect(screen.getByText("Delete 2 files?")).toBeVisible();
  });

  it("a video stops when it is closed, and when the next one is shown", async () => {
    const pause = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    try {
      render(<LookHost />);
      act(() => openFile(...within(FILES[2], FILES)));
      await screen.findByTestId("look-video");
      fireEvent.click(screen.getByTestId("look-next"));
      expect(pause).toHaveBeenCalled();
      fireEvent.click(screen.getByTestId("look-previous"));
      await screen.findByTestId("look-video");
      pause.mockClear();
      fireEvent.click(screen.getByTestId("look-close"));
      expect(pause).toHaveBeenCalled();
    } finally { pause.mockRestore(); }
  });

  it("keeps what the reader offered for a file on disk, behind one button", async () => {
    render(<LookHost />);
    act(() => openFile(path("~/x/a.png")));
    const image = await screen.findByTestId("look-image");
    const pick = (name: string) => { fireEvent.click(screen.getByTestId("look-more")); fireEvent.click(screen.getByRole("menuitem", { name })); };
    pick("workbench.actual");
    expect(image.className).toContain("max-w-none");
    expect(screen.getByTestId("look")).toBeInTheDocument();                          // a press in the menu is no press on the ground
    pick("workbench.reveal");
    expect(files.reveal).toHaveBeenCalledWith("~/x/a.png");
    pick("workbench.open");
    expect(files.open).toHaveBeenCalledWith("~/x/a.png");
    const got: string[] = [];
    window.addEventListener(COMPOSER_INSERT_EVENT, (e) => got.push((e as CustomEvent).detail), { once: true });
    pick("workbench.addToChat");
    expect(got).toEqual(["`~/x/a.png`"]);
    expect(screen.queryByTestId("look")).toBeNull();
  });

  it("Esc closes the open menu first, then the picture", async () => {
    render(<LookHost />);
    act(() => openFile(path("~/x/a.png")));
    fireEvent.click(await screen.findByTestId("look-more"));
    fireEvent.keyDown(screen.getByTestId("look-more"), { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByTestId("look")).toBeInTheDocument();
  });

  it("says why when it can't be shown", async () => {
    files.read.mockRejectedValue(answer("missing"));
    render(<LookHost />);
    act(() => openFile(path("~/x/a.png")));
    expect(await screen.findByRole("alert")).toHaveTextContent("workbench.missing");
  });

  it("has its words in every language", () => {
    for (const words of Object.values(lookMessages)) expect(Object.values(words).every((w) => w.trim())).toBe(true);
  });
});
