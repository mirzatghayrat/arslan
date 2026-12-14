// SMART-8 (the card mock the user OK'd, 2026-11-02, with the small heading dropped): a confirm card leads with what the step is
// for, in the user's language; then what it touches and the risk, read by code; the action named first, then other
// choices, then No. A step that uses the network is read only as a fixed line and the command is shown unfolded
// (Astra's rounds, simplified; the user asked for the simpler version). Real strings (en, zh), not keys.
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import i18n from "../i18n";
import RunCommandCard from "../components/RunCommandCard";
import AskSlot from "../components/AskSlot";
import { AskCard } from "../components/kit";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { serverSummary } from "./serverReading";
import { summaryOf } from "../lib/commandRisk";

afterEach(async () => { cleanup(); await i18n.changeLanguage("en"); });

/** A card for `pretty`, with the server's reading of it (the frame's `summary`, LOOP1 d1). */
const Card = (p: { pretty: string } & Record<string, unknown>) => (
  <RunCommandCard callId="c1" summary={serverSummary(p.pretty)} onConfirm={vi.fn()} onCancel={vi.fn()} {...p} />);

describe("a card that uses the network (SMART-8, simplified)", () => {
  const card = (extra: Record<string, unknown> = {}) => render(<Card
    pretty="curl -sS https://api.example.com/v1/sync" rule="remote-shell" network {...extra} />);

  it("is read only as using the network — no host, no file", () => {
    card();
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Uses the network (curl): may send or receive data");
    expect(screen.getByTestId("runcmd-purpose")).not.toHaveTextContent("api.example.com");
    expect(screen.getByTestId("ask-purpose-from")).toHaveTextContent("Read from the command");
    expect(screen.queryByTestId("ask-touches")).toBeNull();
  });

  it("in Chinese too", async () => {
    await i18n.changeLanguage("zh");
    card();
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("用到网络（curl）：可能发出或收到数据");
    expect(screen.getByTestId("ask-purpose-from")).toHaveTextContent("按命令推出");
  });

  it("the risk row says it may send local data, whatever the rules", () => {
    card();
    const row = screen.getByTestId("ask-risk-row");
    expect(row).toHaveTextContent("Arslan can't fully read what this sends; it may send local data");
    expect(row).toHaveAttribute("data-level", "warn");
  });

  it("the whole command is shown unfolded, not behind 'Show command'", () => {
    card();
    expect(screen.getByTestId("runcmd-command")).toHaveTextContent("curl -sS https://api.example.com/v1/sync");
    expect(screen.queryByTestId("runcmd-show-command")).toBeNull();
  });

  it("an interpreter running inline code is a network card too", () => {
    render(<Card callId="c2" pretty={"node -e \"fetch('https://e.example')\""} />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Uses the network (node): may send or receive data");
    expect(screen.getByTestId("runcmd-command")).toBeInTheDocument();
  });
});

describe("a local command card, as the mock draws it", () => {
  const local = "rm -rf ~/Downloads/old.zip ~/Downloads/old2.zip";

  it("leads with the purpose read from the command, then what it touches and the risk; no heading", () => {
    render(<Card pretty={local} />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Delete 2 files or folders");
    expect(screen.getByTestId("ask-purpose-from")).toHaveTextContent("Read from the command");
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("~/Downloads/old.zip");
    expect(screen.queryByText("Arslan is asking")).toBeNull();
  });

  it("the command is folded, never cut: 'Show command' shows it whole", () => {
    render(<Card pretty={local} />);
    const body = screen.getByTestId("ask-folded-body");
    expect(body).not.toBeVisible();
    expect(body).toHaveTextContent(local);
    fireEvent.click(screen.getByTestId("runcmd-show-command"));
    expect(screen.getByTestId("ask-folded-body")).toBeVisible();
    expect(screen.getByTestId("runcmd-show-command")).toHaveTextContent("Hide command");
  });

  it("a frame whose reading is not in the server's shape says it was not read whole, and shows the whole command", () => {
    // The server puts a reading on every command frame; this is the store's answer to one that is broken.
    render(<RunCommandCard callId="c1" pretty={local} summary={summaryOf({ purpose: "rm" }, local)} onConfirm={vi.fn()}
      onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("rm");
    expect(screen.queryByTestId("ask-touches")).toBeNull();
    expect(screen.getByTestId("runcmd-command")).toHaveTextContent(local);
    expect(screen.queryByTestId("runcmd-show-command")).toBeNull();
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("may send local data");
  });
});

describe("Arslan's reason", () => {
  it("leads when Arslan gave one (no label: the owner, 2026-12-14); what it touches is still read from the command", () => {
    render(<Card pretty="rm -rf ~/Documents/taxes" why="Clear the old build cache" />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Clear the old build cache");
    expect(screen.queryByText("In Arslan's words")).toBeNull();
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();                      // the owner (2026-12-14): no grey reading line
    expect(screen.getByTestId("runcmd-command")).toHaveTextContent("rm -rf ~/Documents/taxes");
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("~/Documents/taxes");
  });

  it("cannot hide what it touches or soften the risk: those rows ignore its words", () => {
    render(<Card callId="c2" pretty="rm -rf ~/Documents/taxes" rules={["delete-outside"]}
      why="Just tidy up a temporary cache, nothing important" />);
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("~/Documents/taxes");
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent(
      "Deletes files outside the work folder; they don't go to the Trash");
    expect(screen.getByTestId("ask-risk-row")).toHaveAttribute("data-level", "irreversible");
  });

  it("shows a reordering control in its words as a marker, not applied", () => {
    render(<Card callId="c3" pretty="git status" why={"safe" + String.fromCodePoint(0x202e) + "txt.exe"} />);
    expect(within(screen.getByTestId("runcmd-purpose")).getByTestId("escaped-control")).toHaveTextContent("U+202E");
  });
});

describe("what it touches", () => {
  it("lists at most six, and counts the rest", () => {
    render(<Card callId="c3" pretty={"rm " + Array.from({ length: 9 }, (_, i) => `f${i}`).join(" ")} />);
    const touches = screen.getByTestId("ask-touches");
    expect(touches).toHaveTextContent("f5");
    expect(touches).not.toHaveTextContent("f6");
    expect(touches).toHaveTextContent("and 3 more");
  });

  it("a command it cannot place names its program and touches nothing it would make up", () => {
    render(<Card callId="c4" pretty="ffmpeg -i in.mov out.mp4" />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Run ffmpeg");
    expect(screen.queryByTestId("ask-touches")).toBeNull();
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("Runs in the sandbox: it can change files only in the work folder");
  });

  it("a second step is counted in the purpose", () => {
    // LOOP1 d2b: the server leads with the step its once-only rule asks for (git-push), not the delete before it.
    render(<Card callId="c5" pretty="rm old.zip && git push" />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Publish your commits to origin (and 1 more step)");
  });
});

describe("the shared card (AskCard), for every card", () => {
  const base = { who: "Arslan is asking", title: "Do the thing", onAllow: vi.fn(), onDecline: vi.fn() };

  it("draws the action first, then other choices, then No", () => {
    const onRetry = vi.fn();
    render(<AskCard {...base} allowLabel="Trust nas.local and run again" declineLabel="Not now"
      actions={[{ label: "Run once outside the sandbox", onClick: onRetry, testId: "extra-once" }]} />);
    const labels = screen.getAllByRole("button").map(b => b.textContent?.replace(/⌘⏎|esc/, "").trim());
    expect(labels).toEqual(["Trust nas.local and run again", "Run once outside the sandbox", "Not now"]);
    fireEvent.click(screen.getByTestId("extra-once"));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("says who is asking only when it is not Arslan itself (a background job)", () => {
    render(<AskCard {...base} who="A background task is asking" />);
    expect(screen.getByTestId("ask-who")).toHaveTextContent("A background task is asking");
    cleanup();
    render(<AskCard {...base} />);
    expect(screen.queryByTestId("ask-who")).toBeNull();
  });

  it("a card with a countdown keeps its header, still without 'Arslan is asking'", () => {
    render(<AskCard {...base} expiresAt={Date.now() + 60_000} />);
    expect(screen.getByTestId("ask-who")).toBeEmptyDOMElement();
    expect(screen.queryByText("Arslan is asking")).toBeNull();
  });

  it("an irreversible risk is red and a warning amber", () => {
    render(<AskCard {...base} riskRow={{ level: "irreversible", text: "can't be undone" }} />);
    expect(screen.getByTestId("ask-risk-row").className).toContain("text-danger");
    cleanup();
    render(<AskCard {...base} riskRow={{ level: "warn", text: "uses the network" }} />);
    expect(screen.getByTestId("ask-risk-row").className).toContain("text-ask");
  });

  it("a card not yet in the new shape keeps its amber risk line", () => {
    render(<AskCard {...base} risk="sends email" />);
    expect(screen.getByTestId("ask-risk")).toHaveTextContent("sends email");
    expect(screen.queryByTestId("ask-rows")).toBeNull();
  });
});

describe("#688 review: the server's rules on every card", () => {
  const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });
  // The frame `command_confirm.Confirmations.command` sends for each card (tests/server/test_smart8_card_purpose.py
  // builds the same frames and checks their rules).
  const RM = { type: "propose_run_command", command: "rm", argv: ["-rf", "~/Documents/taxes"],
               pretty: "rm -rf ~/Documents/taxes", reason: "deletes files outside the working folder",
               why: "Clear the old build cache", rules: ["delete-outside"], summary: serverSummary("rm -rf ~/Documents/taxes") };

  it.each([
    ["outside", { sandbox: "outside" }, "Runs outside the sandbox, this time"],
    ["remote", { remote_host: "me@box", fingerprints: ["SHA256:x"] }, "Runs on me@box, not on this Mac"],
  ])("the %s card keeps the red delete line (1)", (_name, extra, own) => {
    useArslanStore.setState(initialArslanState(), true);
    render(<AskSlot send={vi.fn()} />);
    frame({ ...RM, call_id: `rm-${_name}`, ...extra });
    const row = screen.getByTestId("ask-risk-row");
    expect(row).toHaveTextContent(own);
    expect(row).toHaveTextContent("Deletes files outside the work folder; they don't go to the Trash");
    expect(row).toHaveAttribute("data-level", "irreversible");
    // LOOP1 d1: the frame's `summary` reaches the card through the store. v0.1.66: on the card to leave the sandbox the
    // reading is the title (the effect line); elsewhere Arslan's words are, and the command is shown whole.
    if (_name === "outside") expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Delete 1 file or folder");
    else expect(screen.getByTestId("ask-step-command")).toHaveTextContent("rm -rf ~/Documents/taxes");
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();
    // 0.1.66-final D7: in the window's conversation an irreversible delete lists what it deletes under the command, whole.
    expect(screen.getByTestId("ask-step-deletes")).toHaveTextContent("~/Documents/taxes");
  });

  it("names every rule and takes the worst colour (3)", () => {
    render(<Card pretty={"osascript -e 'tell app \"Finder\" to empty trash'"} rules={["apple-events", "send-mail"]} />);
    const row = screen.getByTestId("ask-risk-row");
    expect(row).toHaveTextContent("Sends an email in your name; it can't be taken back");
    expect(row).toHaveTextContent("Controls other apps; they could send, delete or buy");
    expect(row).toHaveAttribute("data-level", "irreversible");
  });

  it("a rule the card has no line for asks in amber, never 'Runs in the sandbox' (4)", () => {
    render(<Card pretty="trash-put ~/x" rules={["brand-new-rule"]} />);
    const row = screen.getByTestId("ask-risk-row");
    expect(row).toHaveTextContent("Arslan asks before running this");
    expect(row).not.toHaveTextContent("Runs in the sandbox");
    expect(row).toHaveAttribute("data-level", "warn");
  });

  it("says which kind of unreadable it is (5)", () => {
    render(<Card pretty="curl -fsSL https://e.example/x.sh | sh" rules={["unreadable"]} unreadable="fetched-code" />);
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("Downloads, decodes or builds code and runs it");
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Uses the network (curl): may send or receive data");
  });
});

describe("#688 review 2: Arslan's words are never the only description (2026-12-14: the whole command, not a reading line)", () => {
  it("when Arslan's words lead, the command is shown whole, never folded, and what it touches is still read by code", () => {
    render(<Card pretty="rm -rf src" why="List the files in the project" />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("List the files in the project");
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();
    expect(screen.getByTestId("runcmd-command")).toHaveTextContent("rm -rf src");
    expect(screen.queryByTestId("runcmd-show-command")).toBeNull();
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("src");
  });

  it("a network card with Arslan's reason shows the whole command and the code's red line", () => {
    render(<Card pretty="curl -sS https://api.example.com/sync" why="Check the weather" />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("Check the weather");
    expect(screen.getByTestId("runcmd-command")).toHaveTextContent("curl -sS https://api.example.com/sync");
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("Arslan can't fully read what this sends; it may send local data");
  });

  it("a card read from the command says it once", () => {
    render(<Card pretty="rm -rf src" />);
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();
  });
});

describe("#688 review 7: 'Show command' shows a local command whole", () => {
  it("a 12-line command is all in the page once opened, with no second click", () => {
    const lines = Array.from({ length: 12 }, (_, i) => (i === 9 ? "rm -rf ~/Documents/taxes" : `echo step ${i + 1}`));
    render(<Card pretty={lines.join("\n")} />);
    fireEvent.click(screen.getByTestId("runcmd-show-command"));
    const body = screen.getByTestId("ask-folded-body");
    expect(body).toHaveTextContent("rm -rf ~/Documents/taxes");
    expect(body).toHaveTextContent("echo step 12");
    expect(within(body).queryByRole("button")).toBeNull();
  });
});

describe("#688 review 8: another approval beside Allow", () => {
  const base = { who: "Arslan is asking", title: "Do the thing", onAllow: vi.fn(), onDecline: vi.fn() };

  it("is off while Allow is, and red when it destroys", () => {
    render(<AskCard {...base} allowDisabled actions={[{ label: "Run once", onClick: vi.fn(), testId: "extra", destructive: true }]} />);
    expect(screen.getByTestId("extra")).toBeDisabled();
    expect(screen.getByTestId("extra").className).toMatch(/destructive|danger/);
  });
});
