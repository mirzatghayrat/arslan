/**
 * The undo sheet says what an undo can't bring back: before the click (secret files that changed and were never copied,
 * folders that weren't saved and why, until when it works), and after it (what was kept and why). When everything came
 * back, the message is the short one it always was.
 */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { undoTurn, runCheckpoint, toast } = vi.hoisted(() => ({ undoTurn: vi.fn(), runCheckpoint: vi.fn(), toast: vi.fn() }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: { undoTurn, runCheckpoint } }));
vi.mock("../components/kit", async (orig) => ({ ...(await orig<object>()), toast }));

import { ApiError } from "../api/client";
import type { RunCheckpoint } from "../api/client.types";
import UndoTurnSheet, { TURN_UNDONE_EVENT } from "../components/reply/UndoTurnSheet";
import { formatUiDateTime } from "../lib/localeFormatting";
import { processMessages } from "../locales/process";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

const NONE = { secret: [], maybe: [], other: [], unreadable: [] };
const ZERO = { secret: 0, maybe: 0, other: 0, unreadable: 0 };
const BOX: RunCheckpoint = {
  exists: true, changed: 1, created: 0, skipped: [], excluded: [], later: [], running: false, restored_at: null,
  conversation: false, reason: "none", legacy: false, counts: { certain: 1, changed: 0 }, unsaved: NONE, unsaved_counts: ZERO,
  listed: { certain: [{ folder: "/w", path: "a.md", kind: "edited", by: "wrote" }], changed: [] },
};
const row = (path: string, folder = "/w") => ({ folder, path });
/** A line's text without the marks that keep a file name's own direction (isolate). */
const text = (id: string) => screen.getByTestId(id).textContent!.replace(/[\u2066-\u2069]/g, "");
const open = (info: RunCheckpoint, onClose = vi.fn()) => { render(<UndoTurnSheet runId={7} info={info} onClose={onClose} />); return onClose; };
const undoFiles = async (run: object, info = BOX) => {
  undoTurn.mockResolvedValue({ run_id: 7, later: [], runs: [{ run_id: 7, restored: [], trashed: [], failed: [], not_saved: [],
    user_changed: [], kept_whole: [], trash: {}, git: null, ...run }] });
  const closed = open(info);
  fireEvent.click(screen.getByTestId("undo-files"));
  await waitFor(() => expect(undoTurn).toHaveBeenCalled());
  return closed;
};

describe("before the click", () => {
  it("names a secret file the turn changed or deleted, and says nothing when there is none", () => {
    open({ ...BOX, unsaved: { ...NONE, secret: [row(".env")] }, unsaved_counts: { ...ZERO, secret: 1 } });
    expect(text("undo-unsaved-secret")).toBe('process.undoUnsaved_secret:{"names":".env"}');
    for (const id of ["maybe", "other", "unreadable"]) expect(screen.queryByTestId(`undo-unsaved-${id}`)).toBeNull();
    cleanup();
    open(BOX);                                                    // an untouched .env: the server names none
    expect(screen.queryByTestId("undo-unsaved-secret")).toBeNull();
  });

  it("says only what is certain when the record can't tell, and what couldn't be read or copied", () => {
    open({ ...BOX, unsaved: { ...NONE, maybe: [row(".env")], other: [row("big.bin")] },
      unsaved_counts: { ...ZERO, maybe: 1, other: 1 } });
    expect(text("undo-unsaved-maybe")).toBe('process.undoUnsaved_maybe:{"names":".env"}');
    expect(text("undo-unsaved-other")).toBe('process.undoUnsaved_other:{"names":"big.bin"}');
    expect(screen.queryByTestId("undo-unsaved-secret")).toBeNull();
  });

  it("gives a folder that wasn't saved with its reason; a reason it doesn't know leaves the name alone", () => {
    open({ ...BOX, skipped: [{ path: "/Volumes/usb", reason: "other_volume" }, { path: "/x", reason: "new_reason" }],
      unsaved: { ...NONE, unreadable: [row("closed"), row(".", "/w2")] }, unsaved_counts: { ...ZERO, unreadable: 2 } });
    expect(text("undo-skipped")).toContain("/Volumes/usb (process.undoSkip_other_volume), /x, ");
    expect(text("undo-skipped")).toContain("/w/closed (process.undoSkip_unreadable), /w2 (process.undoSkip_unreadable)");
    expect(text("undo-skipped")).not.toContain("new_reason");
  });

  it("shows until when it can be undone, in local time (the API's times are UTC without a zone)", () => {
    open({ ...BOX, expires_at: "2026-12-29T03:04:05" });
    const until = formatUiDateTime(new Date(Date.UTC(2026, 11, 29, 3, 4, 5)), "en");
    expect(text("undo-until")).toBe(`process.undoUntil:${JSON.stringify({ date: until })}`);
  });

  it("a long list shows the first few and a count; asking shows the rest, past the server's cut too", async () => {
    const all = Array.from({ length: 12 }, (_, i) => row(`keys/k${i}.pem`));
    const counts = { ...ZERO, secret: 12 };
    runCheckpoint.mockResolvedValue({ ...BOX, unsaved: { ...NONE, secret: all }, unsaved_counts: counts });
    open({ ...BOX, unsaved: { ...NONE, secret: all.slice(0, 10) }, unsaved_counts: counts });
    expect(text("undo-unsaved-secret")).toContain("k7.pem");
    expect(text("undo-unsaved-secret")).not.toContain("k8.pem");
    expect(text("undo-unsaved-secret")).toContain('process.undoMore:{"count":4}');
    fireEvent.click(screen.getByTestId("undo-unsaved-secret-more"));
    await waitFor(() => expect(text("undo-unsaved-secret")).toContain("k11.pem"));
    expect(runCheckpoint).toHaveBeenCalledWith(7, true);
    expect(screen.queryByTestId("undo-unsaved-secret-more")).toBeNull();
  });

  it("an older server's answer, without the new fields, opens as before", () => {
    open({ ...BOX, unsaved: undefined, unsaved_counts: undefined, expires_at: undefined });
    expect(screen.getByTestId("undo-files")).toBeTruthy();
    expect(screen.queryByTestId("undo-until")).toBeNull();
    expect(screen.queryByTestId("undo-skipped")).toBeNull();
  });
});

describe("after the click", () => {
  it("everything came back: the short message, and the sheet closes", async () => {
    const closed = await undoFiles({ restored: ["a.md"], git: "restored" });
    await waitFor(() => expect(closed).toHaveBeenCalled());
    expect(toast).toHaveBeenCalledWith("process.undoDone");
    expect(screen.queryByTestId("undo-stayed")).toBeNull();
  });

  it("a file changed since is named, and the sheet stays until it is read", async () => {
    const closed = await undoFiles({ restored: ["a.md"], trash: { "a.md": "a 2.md" }, user_changed: ["b.md"] });
    await screen.findByTestId("undo-stayed");
    expect(text("undo-kept-changed")).toBe('process.undoKept_changed:{"names":"b.md"}');
    expect(text("undo-result")).toBe('process.undoDoneTrash:{"count":1}');
    expect(screen.getByText("process.undoStayedTitle")).toBeTruthy();
    expect(toast).not.toHaveBeenCalled();
    expect(closed).not.toHaveBeenCalled();
    expect(screen.queryByTestId("undo-files")).toBeNull();        // it is undone: nothing to press again
    fireEvent.click(screen.getByTestId("undo-close"));
    expect(closed).toHaveBeenCalled();
  });

  it("nothing came back: it doesn't say undone", async () => {
    await undoFiles({ user_changed: ["a.md"] });
    await screen.findByTestId("undo-stayed");
    expect(screen.queryByTestId("undo-result")).toBeNull();
  });

  it("a kept .git is named, from its own answer or as part of one change", async () => {
    await undoFiles({ restored: ["a.md"], git: "kept" });
    expect((await screen.findByTestId("undo-kept-git")).textContent).toBe("process.undoKeptGit");
    cleanup();
    undoTurn.mockReset();
    await undoFiles({ kept_whole: [{ paths: [".git/HEAD", ".git/index"], changed_since: [".git"], copy_changed: [] }] });
    expect(await screen.findByTestId("undo-kept-git")).toBeTruthy();
    expect(screen.queryByTestId("undo-kept-with")).toBeNull();
  });

  it("a repository that lives elsewhere (a worktree) is no news", async () => {
    await undoFiles({ restored: ["a.md"], git: "outside" });
    await waitFor(() => expect(toast).toHaveBeenCalledWith("process.undoDone"));
  });

  it("what wasn't in the copy is named", async () => {
    await undoFiles({ restored: ["a.md"], not_saved: [".env"] });
    await screen.findByTestId("undo-stayed");
    expect(text("undo-kept-missing")).toBe('process.undoKept_missing:{"names":".env"}');
  });

  it("a move kept whole names both ends, each with its reason", async () => {
    await undoFiles({ user_changed: ["new.md"], kept_whole: [
      { paths: ["new.md", "old.md"], changed_since: ["new.md"], copy_changed: [] },
      { paths: ["x.md", "y.md"], changed_since: [], copy_changed: ["y.md"] }] });
    await screen.findByTestId("undo-stayed");
    expect(text("undo-kept-changed")).toContain('"names":"new.md"');
    expect(text("undo-kept-copy")).toBe('process.undoKept_copy:{"names":"y.md"}');
    expect(text("undo-kept-with")).toBe('process.undoKept_with:{"names":"old.md, x.md"}');
  });

  it("a path a later run kept and this turn's undo then put back is not called kept", async () => {
    undoTurn.mockResolvedValue({ runs: [{ run_id: 9, user_changed: ["a.md"] }, { run_id: 7, restored: ["a.md"] }] });
    open(BOX);
    fireEvent.click(screen.getByTestId("undo-files"));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("process.undoDone"));
  });

  it("something failed: the sheet stays ready to try again, and says what was kept as well", async () => {
    await undoFiles({ failed: ["a.md"], user_changed: ["b.md"] });
    await screen.findByTestId("undo-not-back");
    expect(text("undo-kept-changed")).toContain("b.md");
    expect(screen.getByTestId("undo-files")).toBeTruthy();
  });

  it("both: the conversation is replaced when the list is closed, for the reply that holds the sheet goes with it", async () => {
    const seen = vi.fn();
    window.addEventListener(TURN_UNDONE_EVENT, seen);
    const conversation = { conversation_id: "c1", messages: 2, later_turns: 0, facts: 0, history: [] };
    undoTurn.mockResolvedValue({ conversation, files: { later: [], runs: [{ run_id: 7, restored: ["a.md"], user_changed: ["b.md"] }] } });
    const closed = open({ ...BOX, conversation: true, reason: null, last_message_id: 3 });
    fireEvent.click(screen.getByTestId("undo-both"));
    await screen.findByTestId("undo-stayed");
    expect(seen).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("undo-close"));
    window.removeEventListener(TURN_UNDONE_EVENT, seen);
    expect((seen.mock.calls[0][0] as CustomEvent).detail).toEqual(conversation);
    expect(closed).toHaveBeenCalled();
  });

  it("the conversation failed after the files: what was kept is still named", async () => {
    undoTurn.mockRejectedValue(new ApiError("refused", 409, { code: "conversation_failed",
      files: { runs: [{ restored: ["a.md"], not_saved: [".env"] }] } }));
    open({ ...BOX, conversation: true, reason: null, last_message_id: 3 });
    fireEvent.click(screen.getByTestId("undo-both"));
    await screen.findByTestId("undo-stayed");
    expect(text("undo-result")).toBe("process.undoConversationFailed");
    expect(text("undo-kept-missing")).toContain(".env");
  });
});

it("all six languages have every new line, with its names", () => {
  const keys = ["undoUnsaved_secret", "undoUnsaved_maybe", "undoUnsaved_other", "undoSkipped", "undoKept_changed", "undoKept_with",
    "undoKept_copy", "undoKept_missing"];
  for (const [lang, all] of Object.entries(processMessages)) {
    const words = all as Record<string, string>;
    for (const key of keys) expect(words[key], `${lang} ${key}`).toContain("{{names}}");
    expect(words.undoUntil, lang).toContain("{{date}}");
    for (const key of ["undoStayedTitle", "undoKeptGit", "undoSkip_too_large", "undoSkip_low_disk", "undoSkip_other_volume",
      "undoSkip_unreadable"]) expect(words[key], `${lang} ${key}`).toBeTruthy();
  }
});
