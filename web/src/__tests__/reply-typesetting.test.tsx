/** How a reply is set (design language v1): size and room make a heading, lines only between a table's rows, numbers on the right. */
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import "../i18n";
import Markdown from "../components/Markdown";

afterEach(cleanup);
const show = (md: string) => render(<Markdown>{md}</Markdown>).container;
const sides = (md: string) => {
  const c = show(md);
  const of = (sel: string) => Array.from(c.querySelectorAll<HTMLElement>(sel)).map((e) => e.style.textAlign || "left");
  const got = { heads: of("th"), cells: of("tbody tr:first-child td") };
  cleanup();
  return got;
};
const column = (...cells: string[]) => sides(`| what | n |\n|---|---|\n${cells.map((v) => `| a | ${v} |`).join("\n")}\n`);

describe("a table's numbers", () => {
  it.each([[["8", "11", "46"]], [["312 秒", "0 秒"]], [["$1,299.50", "$20"]], [["+3%", "-1.5%", "—"]], [["1.2 MB", "300 KB"]], [["**8**", "9"]]])(
    "%j go to the right, heading and all", (cells) => {
      expect(column(...cells)).toEqual({ heads: ["left", "right"], cells: ["left", "right"] });
    });

  it.each([[["8", "a few"]], [["2026-12-23", "2026-12-24"]], [["1.2.3", "1.2.4"]], [["5-10", "10-20"]], [["—", ""]], [["7:30", "8:15"]]])(
    "%j are not a column of amounts, and stay", (cells) => {
      expect(column(...cells)).toEqual({ heads: ["left", "left"], cells: ["left", "left"] });
    });

  it("an alignment the reply asked for is kept", () => {
    expect(sides("| a | b |\n|:--|:-:|\n| 1 | 2 |\n")).toEqual({ heads: ["left", "center"], cells: ["left", "center"] });
  });

  it("a heading alone, as while the reply is still coming, is nothing to line up", () => {
    expect(sides("| a | b |\n|---|---|\n").heads).toEqual(["left", "left"]);
  });
});

describe("headings, quotes and notes", () => {
  it("a heading is its text: no bar, no line, no capitals", () => {
    const c = show("# One\n\n## Two\n\n### Three\n\n#### Four\n");
    for (const h of c.querySelectorAll<HTMLElement>("h1, h2, h3, h4")) {
      expect(h.children).toHaveLength(0);
      expect(h.style.borderBottom + h.style.textTransform).toBe("");
    }
    expect(c.querySelectorAll("h1, h2, h3, h4")).toHaveLength(4);
  });

  it.each(["NOTE", "TIP", "WARNING", "IMPORTANT", "CAUTION"])("a [!%s] says its kind in a word, with its text whole", (kind) => {
    const c = show(`> [!${kind}]\n> Mind the **gap**.\n>\n> And the step.\n`);
    const box = c.querySelector<HTMLElement>("[data-alert]")!;
    expect(box.dataset.alert).toBe(kind.toLowerCase());
    expect(box.querySelector("strong")!.textContent!.length).toBeGreaterThan(1);
    expect(box.textContent).toContain("Mind the gap.");
    expect(box.textContent).toContain("And the step.");
    expect(box.textContent).not.toContain("[!");
  });

  it("a link is underlined before the pointer is on it", () => {
    show("See [the page](https://example.org).");
    expect(screen.getByRole("link").style.textDecoration).toContain("underline");
  });
});
