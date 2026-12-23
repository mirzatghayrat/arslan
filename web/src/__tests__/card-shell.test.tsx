/** v0.1.68: the asking card's shell in the Mac window's conversation: sentence titles, facts, answers on the right, and the unfolding. */
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));

import { AskCard } from "../components/kit";
import ActionApprovalCard from "../components/ActionApprovalCard";
import RunCommandCard from "../components/RunCommandCard";
import ScheduleGrantCard from "../components/ScheduleGrantCard";
import WorkspaceWriteCard from "../components/WorkspaceWriteCard";
import { CardLookScope, type CardLook } from "../components/kit/cardLook";
import { cardMessages } from "../locales/cards";
import { serverSummary } from "./serverReading";
import type { ReactElement } from "react";

afterEach(cleanup);
const STEP: CardLook = { look: "step", keys: true };
const step = (el: ReactElement) => render(<CardLookScope value={STEP}>{el}</CardLookScope>);
const noop = () => {};
const plain = (el: HTMLElement) => (el.textContent ?? "").replace(/[\u2066-\u2069]/g, "");      // without the direction marks around outside text

describe("the shell", () => {
  it("No comes before yes on every card; on one that cannot be taken back No is solid and the yes is red words", () => {
    const order = () => screen.getAllByRole("button").map((b) => b.dataset.testid);
    step(<AskCard who="kit.whoArslan" title="x" onAllow={noop} onDecline={noop} />);
    expect(order()).toEqual(["ask-decline", "ask-allow"]);
    expect(screen.getByTestId("ask-allow")).toHaveClass("bg-foreground");
    cleanup();
    step(<AskCard who="kit.whoArslan" title="x" irreversible onAllow={noop} onDecline={noop} />);
    expect(order()).toEqual(["ask-decline", "ask-allow"]);
    expect(screen.getByTestId("ask-decline")).toHaveClass("bg-foreground");
    expect(screen.getByTestId("ask-allow")).toHaveClass("text-danger-strong");
  });

  it("unfolds, except a card that must have been seen whole: that one is there at once", () => {
    step(<AskCard who="kit.whoArslan" title="x" onAllow={noop} onDecline={noop} />);
    expect(screen.getByTestId("ask-card")).toHaveClass("card-unfold");
    cleanup();
    step(<AskCard who="kit.whoArslan" title="x" wholeFirst detail="code" onAllow={noop} onDecline={noop} />);
    expect(screen.getByTestId("ask-card")).not.toHaveClass("card-unfold");
  });

  it("the unfolding moves only opacity and clip, ends before the answer guard does, and is off with reduced motion", () => {
    const sheet = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../index.css"), "utf8");
    const frames = sheet.match(/@keyframes card-unfold \{([\s\S]*?)\n\}/)![1];
    expect(new Set(Array.from(frames.matchAll(/([a-z-]+):/g), (m) => m[1]))).toEqual(new Set(["opacity", "clip-path"]));
    expect(Number(sheet.match(/\.card-unfold \{ animation: card-unfold (\d+)ms/)![1])).toBeLessThan(500);
    expect(sheet).toMatch(/prefers-reduced-motion: reduce\) \{ \.card-unfold \{ animation: none; \} \}/);
  });

  it("every fact read from the command is on the card, each its own sentence", () => {
    step(<RunCommandCard callId="c" pretty="git push" summary={serverSummary("git push")} rules={["git-push", "unreadable"]} unreadable="complex"
      network remoteHost="deploy@web-1" fingerprints={["SHA256:x"]} options={["once"]} onConfirm={noop} onCancel={noop} />);
    expect(screen.getByTestId("ask-risk-row").textContent).toBe(['runcmd.risk.remote:{"host":"deploy@web-1"}', "runcmd.risk.rule.git-push",
      "runcmd.risk.rule.unreadable-complex", "runcmd.risk.network"].join("cards.stop") + "cards.end");
    expect(screen.getByTestId("runcmd-fingerprints")).toHaveTextContent("SHA256:x");
  });

  it("a warning stands in full text colour and weight, apart from a plain fact, which is grey", () => {
    const run = (more: object) => step(<RunCommandCard callId="c" pretty="ls" summary={serverSummary("ls")} options={["once"]} onConfirm={noop} onCancel={noop} {...more} />);
    const row = () => screen.getByTestId("ask-risk-row");
    run({});
    expect(row()).toHaveAttribute("data-level", "info");
    expect(row()).toHaveClass("text-muted-foreground");
    expect(row()).not.toHaveClass("font-medium");
    // Another machine, outside the sandbox, over the network.
    for (const more of [{ remoteHost: "deploy@web-1" }, { sandbox: "outside", permKind: "outside" }, { network: true }]) {
      cleanup();
      run(more);
      expect(row(), JSON.stringify(more)).toHaveAttribute("data-level", "warn");
      expect(row()).toHaveClass("font-medium", "text-foreground");
      expect(row()).not.toHaveClass("text-muted-foreground");
    }
  });
});

describe("the card's header", () => {
  it("the title keeps room of its own: who asks and the time left go to another row when the card is narrow", () => {
    step(<AskCard who="jobs.askingBadge" title="x" expiresAt={Date.now() + 60_000} onAllow={noop} onDecline={noop} />);
    const title = screen.getByRole("heading").parentElement!;
    expect(title).toHaveClass("min-w-[min(10rem,calc(100%-50px))]");
    expect(title.parentElement).toHaveClass("flex-wrap");
    const side = screen.getByTestId("ask-step-tag").parentElement!;
    expect(side).toContainElement(screen.getByTestId("ask-time-left"));
    expect(side.parentElement).toBe(title.parentElement);
  });

  it("the time left appears within ten seconds of the last five minutes, also after a Mac slept or its clock was set back", () => {
    vi.useFakeTimers();
    try {
      const start = new Date("2026-12-23T10:00:00Z").getTime();
      vi.setSystemTime(start);
      step(<AskCard who="kit.whoArslan" title="x" expiresAt={start + 1_800_000} onAllow={noop} onDecline={noop} />);
      expect(screen.queryByTestId("ask-time-left")).toBeNull();
      vi.setSystemTime(start + 1_600_000);                               // slept: the clock moved on, the timers did not
      act(() => { vi.advanceTimersByTime(10_000); });
      expect(screen.getByTestId("ask-time-left")).toBeInTheDocument();
      vi.setSystemTime(start);                                           // set back: far from the end again
      act(() => { vi.advanceTimersByTime(1_000); });
      expect(screen.queryByTestId("ask-time-left")).toBeNull();
      act(() => { vi.advanceTimersByTime(1_510_000); });
      expect(screen.getByTestId("ask-time-left")).toBeInTheDocument();
    } finally { vi.useRealTimers(); }
  });
});

it("a command let out of the sandbox says in the conversation what that means", () => {
  step(<RunCommandCard callId="c" pretty="npm publish" summary={serverSummary("npm publish")} sandbox="outside" permKind="outside" options={["once"]} onConfirm={noop} onCancel={noop} />);
  expect(screen.getByTestId("runcmd-sandbox-note")).toHaveTextContent("runcmd.sandboxOutsideNote");
});

describe("a write card", () => {
  const write = (props: Partial<Parameters<typeof WorkspaceWriteCard>[0]> = {}) => {
    const onConfirm = vi.fn();
    step(<WorkspaceWriteCard callId="w" workspace="/Users/me/Work" action="write_file" path="notes/plan.md" options={["once", "conversation"]}
      onConfirm={onConfirm} onCancel={noop} {...props} />);
    return onConfirm;
  };

  it("is titled with the act and the file, and says the whole path and the folder", () => {
    write();
    expect(plain(screen.getByRole("heading"))).toBe('cards.write.write:{"file":"plan.md"}');
    expect(plain(screen.getByTestId("ask-facts"))).toBe("cards.write.filenotes/plan.mdcards.write.folder/Users/me/Work");
    cleanup();
    write({ action: "edit_file" });
    expect(plain(screen.getByRole("heading"))).toBe('cards.write.edit:{"file":"plan.md"}');
  });

  it("keeps the file's and the folder's names apart from the words around them, direction marks and all", () => {
    write({ path: "notes/a\u202Egpj.md", workspace: "/Users/me/W\u202Eork" });
    expect(screen.getByRole("heading").textContent).toBe('cards.write.write:{"file":"\u2068agpj.md\u2069"}');
    expect(Array.from(screen.getByTestId("ask-facts").querySelectorAll("dd"), (d) => d.textContent)).toEqual(["\u2068notes/agpj.md\u2069", "\u2068/Users/me/Work\u2069"]);
  });

  it("one that undo cannot put back is an act that cannot be taken back: red, No focused, no Cmd+Enter; a click still answers", () => {
    const onConfirm = write({ noUndo: true, options: ["once"] });
    expect(plain(screen.getByRole("heading"))).toBe('cards.write.replace:{"file":"plan.md"}');
    expect(screen.getByTestId("wswrite-no-undo")).toHaveTextContent("wswrite.noUndoBody");
    expect(screen.getByTestId("wswrite-card")).toHaveAttribute("data-irreversible", "true");
    expect(screen.getByTestId("wswrite-deny")).toHaveFocus();
    fireEvent.keyDown(window, { key: "Enter", metaKey: true });
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("wswrite-allow"));
    expect(onConfirm).toHaveBeenCalledWith("w", "once");
  });
});

describe("a schedule card", () => {
  const schedule = (when: string, name = "Email digest") => step(<ScheduleGrantCard callId="s" name={name} when={when} prompt="Read the mail" options={["once"]}
    onConfirm={noop} onCancel={noop} />);

  it("says what runs, and how often in a row of its own; a cron line is left as it is there", () => {
    schedule("every: 86400");
    expect(plain(screen.getByRole("heading"))).toContain("cards.schedule.title:");
    expect(plain(screen.getByRole("heading"))).toContain("schedgrant.every_day");
    expect(screen.getByTestId("ask-facts")).toHaveTextContent("cards.schedule.whenschedgrant.every_day");
    cleanup();
    schedule("cron: 0 9 * * 1-5");
    expect(plain(screen.getByRole("heading"))).toBe('cards.schedule.titleCron:{"name":"Email digest","when":"cron: 0 9 * * 1-5"}');
    expect(screen.getByTestId("ask-facts")).toHaveTextContent("cron: 0 9 * * 1-5");
    expect(screen.getByTestId("schedule-prompt")).toHaveTextContent("Read the mail");
    expect(screen.getByTestId("schedule-unattended")).toBeInTheDocument();
  });

  it("a name that imitates or pushes away how often it runs can do neither: it is kept apart, cut in the middle, and the row says it", () => {
    schedule("every: 3600", "Digest\u202E” every day");
    expect(screen.getByRole("heading").textContent).toContain('"name":"\u2068Digest” every day\u2069"');
    expect(screen.getByTestId("ask-facts").textContent).toBe("cards.schedule.whenschedgrant.every_hour:{\"count\":1}");
    cleanup();
    schedule("every: 3600", `Start ${"x".repeat(400)} end`);
    const title = plain(screen.getByRole("heading"));
    expect(title).toMatch(/"name":"Start x+…x+ end"/);
    expect(title.length).toBeLessThan(220);
    expect(screen.getByTestId("ask-facts")).toHaveTextContent("schedgrant.every_hour");
  });
});

it("the cards' words exist in all six languages, with the same names in braces", () => {
  const flat = (o: object, at = ""): string[] => Object.entries(o).flatMap(([k, v]) => typeof v === "string"
    ? [`${at}${k} ${(v.match(/\{\{\w+\}\}/g) ?? []).sort().join(",")}`] : flat(v as object, `${at}${k}.`));
  expect(Object.keys(cardMessages).sort()).toEqual(["de", "en", "es", "fr", "ja", "zh"]);
  for (const table of Object.values(cardMessages)) expect(flat(table)).toEqual(flat(cardMessages.en));
});

describe("how long a yes lasts", () => {
  const ask = (props: object = {}) => step(<ActionApprovalCard kind="browser_site" target="example.com" detail="" permKind="site" options={["task", "conversation", "always"]}
    alwaysLabel="example.com and its subdomains" onConfirm={noop} onCancel={noop} {...props} />);

  it("the row keeps the height of its longest line, so choosing moves nothing, and only the chosen line can be read", () => {
    ask();
    const lines = Array.from(screen.getByTestId("action-scope-line").parentElement!.children);
    expect(lines).toHaveLength(3);
    for (const l of lines) expect(l).toHaveClass("[grid-area:1/1]");
    expect(lines.map((l) => [l.classList.contains("invisible"), l.getAttribute("aria-hidden")])).toEqual([[false, null], [true, "true"], [true, "true"]]);
  });

  it("a new scheduled task's yes says it is created, never that something is allowed once", () => {
    step(<ScheduleGrantCard callId="s" name="Digest" when="every: 86400" options={["once", "conversation"]} onConfirm={noop} onCancel={noop} />);
    expect(screen.getByTestId("schedule-allow")).toHaveTextContent("cards.schedule.yes");
    // "Just once" under "Run it every day" would read as one run.
    expect(screen.getByTestId("schedule-choice-once").closest("label")!.textContent).toBe("cards.schedule.once");
    expect(screen.getByTestId("schedule-choice-once")).toHaveAttribute("aria-label", "cards.schedule.once. cards.schedule.onceLine");
    expect(screen.getByTestId("schedule-choice-line")).toHaveTextContent("cards.schedule.onceLine");
    fireEvent.click(screen.getByTestId("schedule-choice-conversation"));
    expect(screen.getByTestId("schedule-allow")).toHaveTextContent("cards.schedule.yesChat");
  });

  it("a card with one choice draws none, and its button keeps the name of the act", () => {
    ask({ options: ["once"] });
    expect(screen.queryAllByRole("radio")).toEqual([]);
    expect(screen.getByTestId("action-allow")).toHaveTextContent("hands.allow");
  });
});

it("a kind named like a built-in of the language is only a kind with no words of its own", () => {
  for (const kind of ["constructor", "toString", "__proto__"]) {
    step(<ActionApprovalCard kind={kind} target="x" detail="" title="Do it?" options={["once"]} onConfirm={noop} onCancel={noop} />);
    expect(screen.getByRole("heading")).toHaveTextContent("Do it?");
    expect(screen.getByTestId("action-card").querySelector("svg.lucide-circle-question-mark")).not.toBeNull();
    cleanup();
  }
});

describe("a script card", () => {
  const script = (detail: string) => step(<ActionApprovalCard kind="mac_script" target="Notes" detail={detail} permKind="opaque" options={["once"]} onConfirm={noop} onCancel={noop} />);
  const tinted = () => Array.from(screen.getByTestId("ask-code").querySelectorAll("[data-tint]"), (l) => l.textContent);

  it("names every line that does something, tints exactly those, and folds none of them away", () => {
    script(["tell app", "a", "b", "c", "d", "e", "f", "delete x", "send y", "end"].join("\n"));
    expect(screen.getByTestId("ask-risk").textContent).toMatch(/"what\\":\\"kit\.risk\.delete\\",\\"lines\\":\\"8.*kit\.risk\.send\\",\\"lines\\":\\"9/);
    expect(tinted()).toEqual(["8delete x", "9send y"]);
    // Nor below a scroll of the box's own: it is as tall as its lines. A script with nothing named keeps its height.
    expect(screen.getByTestId("ask-code").className).not.toMatch(/max-h|overflow/);
    cleanup();
    script("a\nb");
    expect(screen.getByTestId("ask-code")).toHaveClass("max-h-64", "overflow-auto");
  });

  it("says that part of it can't be read, in the same place and weight, whatever else was found", () => {
    script('delete x\nrun script "y"');
    expect(screen.getByTestId("ask-risk").textContent).toMatch(/cards\.script\.will.*cards\.script\.also/);
    cleanup();
    script('run script "y"');
    expect(screen.getByTestId("ask-risk")).toHaveTextContent("kit.riskUnknown");
    expect(tinted()).toEqual([]);
  });
});
