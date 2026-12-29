/** The web pages opened for a reply: a pill beside its steps, and the list it opens. The frames are the server's
 *  (`opened_pages` on `stream_end` and on a history row); the list shows them as text and never moves the app's window. */
import { act, cleanup, createEvent, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${Object.values(o).join(",")}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { shell, toast } = vi.hoisted(() => ({ shell: { openExternal: vi.fn(), shellAvailable: vi.fn() }, toast: vi.fn() }));
vi.mock("../lib/shell", async (orig) => ({ ...(await orig<object>()), ...shell }));
vi.mock("../components/kit", async (orig) => ({ ...(await orig<object>()), toast }));

import { toUiMessages } from "../api/adapters";
import type { OpenedPage } from "../api/client.types";
import ReplyFooter from "../components/reply/ReplyFooter";
import { pagesReadMessages } from "../locales/pagesRead";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";

const PAGES: OpenedPage[] = [
  { url: "https://river-walks.example/east-bank", title: "East bank path" },
  { url: "https://www.wetland-park.example/visit/hours?season=winter", title: null },
  { url: "https://roads.example/notice", title: "**Roadworks** <b>now</b>", partial: true },
];
const store = () => useArslanStore.getState();
const frame = (f: object) => act(() => store().handleFrame(f as never));
const show = () => {
  const message = toUiMessages(store().items).at(-1)!;
  return render(<ReplyFooter text={message.text} process={message.process!} latest pages={message.openedPages} />);
};
const history = (opened_pages?: OpenedPage[], steps = 2) => frame({ type: "history", messages: [{ message_id: 1, role: "arslan",
  content: "Take the east bank.", spawn_id: null, run_id: null, process: { steps, failed: 0, ms: 5 },
  ...(opened_pages ? { opened_pages } : {}) }] });
const pill = () => screen.getByTestId("reply-pages");
const texts = (id: string) => screen.queryAllByTestId(id).map((el) => el.textContent!.replace(/[\u2068\u2069]/g, ""));

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  shell.shellAvailable.mockReturnValue(true);
  shell.openExternal.mockResolvedValue(true);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.useRealTimers(); });

describe("the pages read for a reply", () => {
  it("come with the reply as it ends, and again from the history", () => {
    frame({ type: "stream_start" });
    frame({ type: "stream_chunk", content: "Take the east bank." });
    frame({ type: "stream_end", message_id: 1, opened_pages: PAGES });
    const { unmount } = show();
    expect(pill()).toHaveAccessibleName("pagesRead.read:3");
    expect(pill()).toHaveTextContent(/^$/);                          // the row shows the icon alone
    unmount();
    history(PAGES);
    show();
    expect(pill()).toHaveAccessibleName("pagesRead.read:3");
  });

  it("come with a background job's result", () => {
    frame({ type: "message", message_id: 1, role: "arslan", content: "Done.", job_id: "j1", outcome: null, run_id: 7,
      process: { steps: 2, failed: 0, ms: 5 }, opened_pages: PAGES });
    show();
    expect(pill()).toHaveAccessibleName("pagesRead.read:3");
  });

  it("go without a trace when their details were erased while the list was open", () => {
    history(PAGES);
    const { rerender } = show();
    fireEvent.click(pill());
    history();
    const message = toUiMessages(store().items).at(-1)!;
    rerender(<ReplyFooter text={message.text} process={message.process!} latest pages={message.openedPages} />);
    expect(screen.queryByTestId("reply-pages")).toBeNull();
    expect(screen.queryByTestId("pages-read")).toBeNull();
  });

  it("show nothing when there were none", () => {
    history();
    show();
    expect(screen.queryByTestId("reply-pages")).toBeNull();
  });

  it("are listed in order: the whole host, the title as plain text, the path without one, and a page read in part", () => {
    history(PAGES);
    show();
    fireEvent.click(pill());
    expect(texts("page-host")).toEqual(["river-walks.example", "www.wetland-park.example", "roads.example"]);
    expect(texts("page-title")).toEqual(["East bank path", "/visit/hours?season=winter", "**Roadworks** <b>now</b>"]);
    expect(screen.getAllByTestId("page-partial")).toHaveLength(1);
    expect(screen.getAllByTestId("page-read")[2]).toContainElement(screen.getByTestId("page-partial"));
    expect(screen.getByTestId("pages-read")).toHaveTextContent("pagesRead.note");
  });

  it("open in the place of the steps, one of the two at a time", () => {
    history(PAGES);
    show();
    fireEvent.click(screen.getByTestId("reply-steps"));
    expect(screen.getByTestId("process-list")).toBeInTheDocument();
    fireEvent.click(pill());
    expect(screen.queryByTestId("process-list")).toBeNull();
    expect(screen.getByTestId("reply-steps")).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("pages-read")).toBeInTheDocument();
    fireEvent.click(pill());
    expect(screen.queryByTestId("pages-read")).toBeNull();
  });

  it("open in the user's own browser, and say so when that fails", async () => {
    history(PAGES);
    show();
    fireEvent.click(pill());
    const page = screen.getAllByTestId("page-read")[0];
    expect(fireEvent.click(page)).toBe(false);                       // the app's window stays where it is
    expect(shell.openExternal).toHaveBeenCalledWith(PAGES[0].url);
    await act(async () => {});
    expect(toast).not.toHaveBeenCalled();
    shell.openExternal.mockResolvedValue(false);
    fireEvent.click(page);
    await waitFor(() => expect(toast).toHaveBeenCalledWith("externalLink.failed"));
  });

  it("never make a link of what is no web address", () => {
    history([{ url: "javascript:alert(1)", title: "x" }, { url: "not an address", title: "y" }, PAGES[0]]);
    show();
    expect(pill()).toHaveAccessibleName("pagesRead.read:1");
    fireEvent.click(pill());
    expect(texts("page-host")).toEqual(["river-walks.example"]);
  });

  it("show a look-alike host in its ASCII form", () => {
    history([{ url: "https://\u0430pple.example/", title: "x" }]);      // a Cyrillic first letter
    show();
    fireEvent.click(pill());
    expect(texts("page-host")[0]).toMatch(/^xn--/);
  });

  it("show the whole title and address after a rest on a page, and not on the way past", () => {
    vi.useFakeTimers();
    history(PAGES);
    show();
    fireEvent.click(pill());
    const [first, second] = screen.getAllByTestId("page-read");
    const move = (el: Element, movementX: number) => {               // jsdom's mouse events have no movement of their own
      const event = createEvent.mouseMove(el);
      Object.defineProperty(event, "movementX", { value: movementX });
      fireEvent(el, event);
    };
    move(first, 0);                                                  // the list opened under a pointer that is still
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.queryByTestId("page-tip")).toBeNull();
    move(first, 1);
    act(() => { vi.advanceTimersByTime(300); });
    fireEvent.mouseLeave(first);
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.queryByTestId("page-tip")).toBeNull();
    move(second, 1);
    act(() => { vi.advanceTimersByTime(300); });
    move(second, 1);                                                // moving on the same page is no new start
    act(() => { vi.advanceTimersByTime(200); });
    expect(screen.getByTestId("page-tip")).toHaveTextContent(PAGES[1].url);
    fireEvent.mouseLeave(second);
    expect(screen.queryByTestId("page-tip")).toBeNull();
  });
});

it("has every word in every language", () => {
  const keys = Object.keys(pagesReadMessages.en).sort();
  for (const words of Object.values(pagesReadMessages)) {
    expect(Object.keys(words).sort()).toEqual(keys);
    expect(Object.values(words).every(Boolean)).toBe(true);
  }
});
