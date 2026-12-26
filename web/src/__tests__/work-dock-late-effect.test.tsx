/**
 * The Workbench's browser dock keeps what the person did when its effects run late.
 *
 * Two effects read `tabs` / `selected` from the render they closed over and then wrote them outright: dropping a
 * conversation's saved tabs when it turns temporary, and re-anchoring the selection when the selected tab is gone.
 * The privacy flag reaches the dock after an API answer, so that render's effects
 * wait for React's scheduler task; a click in between was undone when they ran (a closed tab came back, a picked tab
 * moved to the first one). Same race as AskQueue's (askqueue-late-effect.test.tsx); here the test holds the scheduler's
 * tasks and runs them one by one, so the order is the bad one every time, however slow the machine is.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";

const { held, setImmediate: own } = vi.hoisted(() => {
  // React's scheduler runs its renders and passive effects on setImmediate in Node, captured when it loads: hold them.
  const g = globalThis as unknown as { setImmediate: (cb: (...a: unknown[]) => void, ...a: unknown[]) => unknown };
  const held: (() => void)[] = [], { setImmediate } = g;
  g.setImmediate = (cb, ...a) => held.push(() => cb(...a));
  return { held, setImmediate };
});

import { useEffect, useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import WorkDock from "../components/WorkDock";
import { saveDock } from "../lib/workDock";

Object.assign(globalThis, { setImmediate: own });      // the scheduler has its own copy by now; nothing else is held

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../components/BrowserReader", () => ({ default: ({ conversationId }: { conversationId: string }) => <div>Reader: {conversationId}</div> }));
vi.mock("../components/BrowserPanel", () => ({ default: () => null }));

beforeEach(() => {
  localStorage.clear();
  // c's tab is the one the privacy change drops; q and r belong to other conversations and stay.
  saveDock([{ id: "c", kind: "browser", conversationId: "c", taskId: null },
    { id: "q", kind: "browser", conversationId: "q", taskId: null },
    { id: "r", kind: "browser", conversationId: "r", taskId: null }], 420, false);
});
afterEach(cleanup);

/** The conversation turns temporary from an async answer, so the dock re-renders outside act. */
function TurnsTemporary() {
  const [temporary, setTemporary] = useState(false);
  useEffect(() => { void Promise.resolve().then(() => setTemporary(true)); }, []);
  return <>
    {temporary && <span data-testid="temporary" />}
    <WorkDock embedded open onOpen={() => {}} onClose={() => {}} conversationId="c" taskId={null} temporary={temporary} />
  </>;
}

/** Runs the held tasks one by one until `shown` holds, and leaves what is behind it pending. */
async function until(shown: () => void) {
  await waitFor(() => {
    try { shown(); } catch (notYet) { held.shift()?.(); throw notYet; }
  }, { timeout: 20_000 });
  expect(held.length).toBeGreaterThan(0);       // the late effect is still to come
}

/** Every late effect, and what it asks for. */
const late = () => act(async () => {
  while (held.length) { held.shift()!(); await Promise.resolve(); }
});

describe("WorkDock (embedded)", () => {
  it("keeps a tab closed when the effect that drops the conversation's saved tabs runs late", async () => {
    render(<TurnsTemporary />);
    await until(() => screen.getByTestId("temporary"));   // committed; the drop is still pending
    fireEvent.click(screen.getAllByLabelText("dock.closeTab")[2]);   // r
    await late();
    expect(screen.queryByText("Reader: r")).toBeNull();
    expect(screen.queryByText("Reader: c")).toBeNull();
    expect(screen.getByText("Reader: q")).toBeInTheDocument();
  });

  it("keeps the tab picked when the effect that re-anchors the selection runs late", async () => {
    render(<TurnsTemporary />);
    // c (the selected tab) is gone and the re-anchor is still pending.
    await until(() => expect(screen.getAllByRole("tab")).toHaveLength(2));
    fireEvent.click(screen.getAllByRole("tab")[1]);   // r
    await late();
    const [q, r] = screen.getAllByRole("tab");
    expect(r).toHaveAttribute("aria-selected", "true");
    expect(q).toHaveAttribute("aria-selected", "false");
  });

  it("keeps a tab opened in that moment selected, though the late effect's list does not have it", async () => {
    render(<TurnsTemporary />);
    await until(() => expect(screen.getAllByRole("tab")).toHaveLength(2));
    fireEvent.click(screen.getByLabelText("dock.newBrowser"));
    await late();
    const tabs = screen.getAllByRole("tab");
    expect(tabs).toHaveLength(3);
    expect(tabs[2]).toHaveAttribute("aria-selected", "true");
  });
});
