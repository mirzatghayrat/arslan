import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import BrowserReader from "../components/BrowserReader";
import { browserApi, type ReaderFrame } from "../api/browser";

const frame: ReaderFrame = { session_id: "session", conversation_id: "conversation", task_id: null, revision: 4,
  title: "Example", url: "https://example.com", text: "Untrusted <script> text", screenshot: "eA==",
  links: [{ id: "link-1", label: "Next", url: "https://example.com/next" }], can_back: true, can_forward: false,
  blocked_connections: 0, width: 1000, height: 700, scroll_y: 0, mode: "isolated_read_only" };
beforeEach(() => {
  vi.spyOn(browserApi, "createReader").mockResolvedValue({ session_id: "session" });
  vi.spyOn(browserApi, "readerAction").mockResolvedValue(frame);
  vi.spyOn(browserApi, "closeReader").mockResolvedValue(undefined);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("does not create a browser until the user navigates, and binds link clicks to the frame", async () => {
  render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  expect(browserApi.createReader).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  expect(browserApi.createReader).toHaveBeenCalledWith("conversation", null);
  fireEvent.click(screen.getByText("dock.links"));
  fireEvent.click(screen.getByText("Next"));
  await waitFor(() => expect(browserApi.readerAction).toHaveBeenLastCalledWith("session", { action: "link", link_id: "link-1", revision: 4 }));
  expect(document.querySelector("iframe")).toBeNull();
});

it("stops a live session and does not revive its old frame", async () => {
  render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  fireEvent.click(screen.getByLabelText("dock.stop"));
  await waitFor(() => expect(browserApi.closeReader).toHaveBeenCalledWith("session"));
  expect(screen.queryByAltText("browser.screenshot")).not.toBeInTheDocument();
});

it("retains a failed-to-close session for an explicit stop retry", async () => {
  render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  vi.mocked(browserApi.closeReader).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(screen.getByLabelText("dock.stop"));
  await screen.findByRole("alert");
  expect(screen.queryByAltText("browser.screenshot")).not.toBeInTheDocument();
  expect(screen.getByLabelText("dock.stop")).toBeEnabled();
  fireEvent.click(screen.getByLabelText("dock.stop"));
  await waitFor(() => expect(browserApi.closeReader).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByLabelText("dock.stop")).toBeDisabled());
  expect(browserApi.closeReader).toHaveBeenLastCalledWith("session");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("does not start another navigation while the previous session is closing", async () => {
  render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  let finish!: () => void;
  vi.mocked(browserApi.closeReader).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByLabelText("dock.stop"));
  expect(screen.getByLabelText("browser.open")).toBeDisabled();
  expect(screen.getByLabelText("dock.stop")).toBeDisabled();
  fireEvent.submit(screen.getByLabelText("browser.url").closest("form")!);
  expect(browserApi.createReader).toHaveBeenCalledTimes(1);
  expect(browserApi.readerAction).toHaveBeenCalledTimes(1);
  await act(async () => finish());
  expect(screen.getByLabelText("browser.open")).toBeEnabled();
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  expect(browserApi.createReader).toHaveBeenCalledTimes(2);
});

it("retries cleanup on unmount after a failed explicit stop", async () => {
  const view = render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  vi.mocked(browserApi.closeReader).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(screen.getByLabelText("dock.stop"));
  await screen.findByRole("alert");
  view.unmount();
  expect(browserApi.closeReader).toHaveBeenCalledTimes(2);
  expect(browserApi.closeReader).toHaveBeenLastCalledWith("session");
});

it("does not publish an in-flight frame after a failed stop", async () => {
  const onTitle = vi.fn();
  render(<BrowserReader conversationId="conversation" taskId={null} onTitle={onTitle} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  await screen.findByAltText("browser.screenshot");
  let finish!: (value: ReaderFrame) => void;
  vi.mocked(browserApi.readerAction).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  fireEvent.click(screen.getByLabelText("dock.refresh"));
  vi.mocked(browserApi.closeReader).mockRejectedValueOnce(new Error("offline"));
  fireEvent.click(screen.getByLabelText("dock.stop"));
  await screen.findByRole("alert");
  await act(async () => finish({ ...frame, title: "Late frame", revision: 5 }));
  expect(screen.queryByAltText("browser.screenshot")).not.toBeInTheDocument();
  expect(onTitle).toHaveBeenCalledTimes(1);
  expect(screen.getByLabelText("dock.stop")).toBeEnabled();
});

it("closes a newly created session if the tab disappeared while creation was pending", async () => {
  let finish!: (value: { session_id: string }) => void;
  vi.mocked(browserApi.createReader).mockReturnValue(new Promise(resolve => { finish = resolve; }));
  const view = render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
  fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
  fireEvent.click(screen.getByLabelText("browser.open"));
  view.unmount();
  finish({ session_id: "late" });
  await waitFor(() => expect(browserApi.closeReader).toHaveBeenCalledWith("late"));
  expect(browserApi.readerAction).not.toHaveBeenCalled();
});

it.each(["browser.navigation_failed", "browser.frame_too_large", "browser.stale_view", "browser.runtime_failed", "browser.session_expired"])(
  "removes the previous screenshot and link controls after %s", async code => {
    render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
    fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByLabelText("browser.open"));
    await screen.findByAltText("browser.screenshot");
    vi.mocked(browserApi.readerAction).mockRejectedValueOnce({ detail: { code } });
    fireEvent.click(screen.getByLabelText("dock.refresh"));
    await screen.findByRole("alert");
    expect(screen.queryByAltText("browser.screenshot")).not.toBeInTheDocument();
    expect(screen.queryByText("Next")).not.toBeInTheDocument();
    expect(screen.getByLabelText("dock.refresh")).toBeDisabled();
    if (!["browser.runtime_failed", "browser.session_expired"].includes(code)) {
      expect(screen.getByLabelText("dock.stop")).not.toBeDisabled();
    }
    fireEvent.click(screen.getByLabelText("browser.open"));
    await screen.findByAltText("browser.screenshot");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(browserApi.createReader).toHaveBeenCalledTimes(
      ["browser.runtime_failed", "browser.session_expired"].includes(code) ? 2 : 1,
    );
  });

describe("the address field (WB1)", () => {
  it("sends words to Bing, adds https:// to a bare address, keeps https://, refuses other schemes", async () => {
    const { addressOrSearch, SEARCH_URL } = await import("../lib/browserAddress");
    expect(addressOrSearch("time machine apfs")).toBe(`${SEARCH_URL}time%20machine%20apfs`);
    expect(addressOrSearch("备份 照片")).toBe(`${SEARCH_URL}${encodeURIComponent("备份 照片")}`);
    expect(addressOrSearch("example.com")).toBe("https://example.com");
    expect(addressOrSearch("apple.com/support?x=1")).toBe("https://apple.com/support?x=1");
    // a port is passed through; the backend opens 443 only (browser_proxy.validate_url), so this one uses it
    expect(addressOrSearch("example.com:443/a")).toBe("https://example.com:443/a");
    expect(addressOrSearch("  https://a.example/x  ")).toBe("https://a.example/x");
    for (const bad of ["http://a.example", "file:///etc/hosts", "javascript:alert(1)", "ftp://a.example"]) expect(addressOrSearch(bad)).toBeNull();
    expect(addressOrSearch("   ")).toBeNull();
  });

  it("navigates to the Bing URL for words, and says why for http://", async () => {
    render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
    const field = screen.getByLabelText("browser.url");
    expect(field).toHaveAttribute("type", "text");
    expect(field).toHaveAttribute("placeholder", "browser.searchOrAddress");
    fireEvent.change(field, { target: { value: "http://a.example" } });
    fireEvent.click(screen.getByLabelText("browser.open"));
    expect(await screen.findByRole("alert")).toHaveTextContent("browser.httpsOnly");
    expect(browserApi.createReader).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: "weather kashgar" } });
    fireEvent.click(screen.getByLabelText("browser.open"));
    await waitFor(() => expect(browserApi.readerAction).toHaveBeenCalledWith("session",
      { action: "navigate", url: "https://www.bing.com/search?q=weather%20kashgar" }));
  });
});

it("DIFF2: a start address (a PR's link) opens once at start, https only", async () => {
  const { unmount } = render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}}
    startUrl="https://github.com/o/r/pull/42" />);
  await screen.findByAltText("browser.screenshot");
  expect(browserApi.readerAction).toHaveBeenCalledTimes(1);
  expect(browserApi.readerAction).toHaveBeenCalledWith("session", { action: "navigate", url: "https://github.com/o/r/pull/42" });
  unmount();
  vi.mocked(browserApi.readerAction).mockClear();
  for (const bad of ["javascript:alert(1)", "http://github.com/o/r", "https://user:pw@github.com/o/r", "github.com/o/r",
                     "two words", "data:text/html,x"]) {
    const { unmount: gone } = render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} startUrl={bad} />);
    await act(async () => { await Promise.resolve(); });
    gone();
  }
  expect(browserApi.readerAction).not.toHaveBeenCalled();                  // never a search, a scheme added, or credentials
});

describe("the page takes the panel's size and scrolls with the wheel", () => {
  let told: () => void = () => {};
  let laid = { width: 540, height: 800 };
  const real = globalThis.ResizeObserver;
  const wide = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth")!, high = Object.getOwnPropertyDescriptor(Element.prototype, "clientHeight")!;
  beforeEach(() => {
    laid = { width: 540, height: 800 };
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => laid.width });
    Object.defineProperty(Element.prototype, "clientHeight", { configurable: true, get: () => laid.height });
    globalThis.ResizeObserver = class { constructor(tell: () => void) { told = tell; } observe() {} disconnect() {} } as unknown as typeof ResizeObserver;
    vi.mocked(browserApi.readerAction).mockImplementation(async (_id, action) => ({ ...frame, width: action.width ?? 1000, height: action.height ?? 700 }));
  });
  afterEach(() => {
    Object.defineProperty(Element.prototype, "clientWidth", wide); Object.defineProperty(Element.prototype, "clientHeight", high);
    globalThis.ResizeObserver = real; vi.useRealTimers();
  });
  const calls = () => vi.mocked(browserApi.readerAction).mock.calls.map(([, action]) => action);
  const wheel = (deltaY: number, more = {}) => fireEvent.wheel(screen.getByTestId("browser-view"), { deltaY, ...more });
  async function opened() {
    render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} startUrl="https://example.com/" />);
    await screen.findByAltText("browser.screenshot");
    expect(calls()).toEqual([{ action: "navigate", url: "https://example.com/", width: 540, height: 800 }]);
    vi.mocked(browserApi.readerAction).mockClear();
  }
  /** The next answer waits until it is let go. */
  function held() {
    let go!: (next?: Partial<ReaderFrame>) => void;
    vi.mocked(browserApi.readerAction).mockImplementationOnce(() => new Promise((resolve) => {
      go = (next) => resolve({ ...frame, width: 540, height: 800, ...next });
    }));
    return (next?: Partial<ReaderFrame>) => act(async () => { go(next); await Promise.resolve(); });
  }

  it("one scroll is under way at a time, and what is scrolled meanwhile goes in the next one", async () => {
    await opened();
    const go = held();
    wheel(100);
    wheel(40); wheel(60);
    expect(calls()).toEqual([{ action: "scroll", by: 100, width: 540, height: 800 }]);
    expect(screen.getByAltText("browser.screenshot").style.transform).toBe("translateY(-100px)");      // what no picture has yet
    expect(screen.queryByRole("status")).not.toBeInTheDocument();                                       // nothing blinks or is disabled
    expect(screen.getByLabelText("dock.refresh")).not.toBeDisabled();
    await go({ scroll_y: 100 });
    await waitFor(() => expect(calls()).toHaveLength(2));
    expect(calls()[1]).toEqual({ action: "scroll", by: 100, width: 540, height: 800 });
  });

  it("asks nothing more at the page's end, and leaves a pinch and a sideways move alone", async () => {
    await opened();
    wheel(100, { ctrlKey: true }); wheel(10, { deltaX: 90 });
    expect(calls()).toHaveLength(0);
    wheel(300);                                         // the answer says the page did not move
    await waitFor(() => expect(calls()).toHaveLength(1));
    await act(async () => { await Promise.resolve(); });
    wheel(50);
    expect(calls()).toHaveLength(1);
    expect(screen.getByAltText("browser.screenshot").style.transform).toBe("");
    wheel(-50);
    expect(calls()).toHaveLength(2);
  });

  it("takes a new picture once when the panel rests at another size, and none while it is hidden", async () => {
    await opened();
    vi.useFakeTimers();
    laid = { width: 600, height: 800 }; told();
    laid = { width: 700, height: 800 }; told();
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(calls()).toEqual([{ action: "scroll", by: 0, width: 700, height: 800 }]);
    laid = { width: 0, height: 0 }; told();
    await act(async () => { await vi.advanceTimersByTimeAsync(300); });
    expect(calls()).toHaveLength(1);
  });

  it("does not ask again and again when the answer has another size", async () => {
    await opened();
    vi.mocked(browserApi.readerAction).mockResolvedValue(frame);
    vi.useFakeTimers();
    laid = { width: 700, height: 800 }; told();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(calls()).toHaveLength(1);
  });

  it("a link pressed during a scroll waits for it, and goes with the new picture's number", async () => {
    await opened();
    const go = held();
    wheel(100);
    fireEvent.click(screen.getByText("Next"));
    expect(calls()).toHaveLength(1);
    await go({ scroll_y: 100, revision: 5 });
    await waitFor(() => expect(calls()).toHaveLength(2));
    expect(calls()[1]).toEqual({ action: "link", link_id: "link-1", revision: 5, width: 540, height: 800 });
  });

  it("keeps the old number, which the server refuses, when the new picture has another link there", async () => {
    await opened();
    const go = held();
    wheel(100);
    fireEvent.click(screen.getByText("Next"));
    await go({ scroll_y: 100, revision: 5, links: [{ id: "link-1", label: "Other", url: "https://example.com/other" }] });
    await waitFor(() => expect(calls()).toHaveLength(2));
    expect(calls()[1]).toMatchObject({ action: "link", revision: 4 });
  });

  it("a scroll that fails while an address is being opened leaves no error above the page that comes", async () => {
    await opened();
    let fail!: () => void;
    vi.mocked(browserApi.readerAction).mockImplementationOnce(() => new Promise((_, reject) => { fail = () => reject(new Error("offline")); }));
    wheel(100);
    fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com/two" } });
    fireEvent.click(screen.getByLabelText("browser.open"));
    expect(calls()).toHaveLength(1);
    await act(async () => { fail(); await Promise.resolve(); });
    await screen.findByAltText("browser.screenshot");
    expect(calls()[1]).toMatchObject({ action: "navigate", url: "https://example.com/two" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("scrolls by the keys when the page has the focus", async () => {
    await opened();
    const view = screen.getByTestId("browser-view");
    expect(view).toHaveAttribute("tabindex", "0");
    fireEvent.keyDown(view, { key: "PageDown" });
    expect(calls()).toEqual([{ action: "scroll", by: 720, width: 540, height: 800 }]);
  });
});

describe("the browser that is not installed yet", () => {
  const missing = Object.assign(new Error("409"), { detail: { code: "browser.setup_required" } });
  const open = () => {
    render(<BrowserReader conversationId="conversation" taskId={null} onTitle={() => {}} />);
    fireEvent.change(screen.getByLabelText("browser.url"), { target: { value: "https://example.com" } });
    fireEvent.click(screen.getByLabelText("browser.open"));
  };

  it("is downloaded only by a click, and then the page that was asked for opens", async () => {
    const setup = vi.spyOn(browserApi, "setup").mockResolvedValue({ ready: true, reason: null, version: "1" });
    vi.mocked(browserApi.createReader).mockRejectedValueOnce(missing);
    open();
    const button = await screen.findByRole("button", { name: "browser.setup" });
    expect(screen.getByText("browser.setup_notice")).toBeInTheDocument();
    expect(setup).not.toHaveBeenCalled();
    fireEvent.click(button); fireEvent.click(button);
    await screen.findByAltText("browser.screenshot");
    expect(setup).toHaveBeenCalledOnce();
    expect(browserApi.readerAction).toHaveBeenCalledWith("session", expect.objectContaining({ action: "navigate", url: "https://example.com" }));
    expect(screen.queryByTestId("browser-install")).toBeNull();
  });

  it("says when the download did not work, and can be tried again", async () => {
    vi.spyOn(browserApi, "setup").mockRejectedValue(new Error("offline"));
    vi.mocked(browserApi.createReader).mockRejectedValueOnce(missing);
    open();
    fireEvent.click(await screen.findByRole("button", { name: "browser.setup" }));
    expect(await screen.findByText("browser.setup_failed")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "browser.setup" })).toBeEnabled();
  });

  it("says what is missing when a download would not help", async () => {
    vi.mocked(browserApi.createReader).mockRejectedValueOnce(Object.assign(new Error("409"), { detail: { code: "browser.node_required" } }));
    open();
    expect(await screen.findByText("browser.node_required")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "browser.setup" })).toBeNull();
  });
});
