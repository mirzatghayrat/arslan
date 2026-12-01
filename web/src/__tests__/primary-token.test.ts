// web/src/__tests__/primary-token.test.ts
// Locks the `current` palette's deep-orange CTA (#D9741A) and its dark label (#1F0F00). White on #D9741A
// was 3.25:1; the label and the hover background both clear WCAG AA body text (4.5:1) in light and dark.
// The dark hover goes lighter, as every other palette's dark hover does; the light --hub is no longer
// the same colour as --warning.
import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import { contrastRatio, relLuminance } from "../theme/contrast";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(resolve(here, "..", "theme", "tokens.css"), "utf8");

const PRIMARY = "#D9741A";
const AA_TEXT = 4.5;

// The block that opens right after `selector` (the `:root, [data-palette="current"]` arm for light, the
// `.dark, .dark[data-palette="current"]` arm for dark). Never the ember or any other palette block.
function block(selector: string): string {
  const start = css.indexOf(selector);
  expect(start).toBeGreaterThan(-1);
  const open = css.indexOf("{", start);
  return css.slice(open, css.indexOf("}", open));
}

function token(src: string, name: string): string {
  const m = src.match(new RegExp(`--${name}:\\s*(#[0-9A-F]{6})\\b`, "i"));
  expect(m, `--${name}`).not.toBeNull();
  return m![1].toUpperCase();
}

const light = block(':root,\n[data-palette="current"]');
const dark = block('.dark[data-palette="current"]');

describe("current palette primary CTA token", () => {
  for (const [mode, src] of [["light", light], ["dark", dark]] as const) {
    it(`${mode}: --primary is the deep orange`, () => {
      expect(token(src, "primary")).toBe(PRIMARY);
    });

    it(`${mode}: the label clears AA body text on --primary and on --primary-hover`, () => {
      const label = token(src, "primary-foreground");
      expect(contrastRatio(label, token(src, "primary"))).toBeGreaterThanOrEqual(AA_TEXT);
      expect(contrastRatio(label, token(src, "primary-hover"))).toBeGreaterThanOrEqual(AA_TEXT);
    });
  }

  it("does not read the ember block", () => {
    expect(dark).not.toMatch(/#F97316/i);
  });

  for (const palette of ["current", "ember", "terminal", "nebula", "slate", "glacier"]) {
    it(`${palette}: the dark hover goes lighter than --primary`, () => {
      const src = block(`.dark[data-palette="${palette}"]`);
      expect(relLuminance(token(src, "primary-hover"))).toBeGreaterThan(relLuminance(token(src, "primary")));
    });
  }

  it("light --hub is not the --warning colour", () => {
    expect(token(light, "hub")).not.toBe(token(light, "warning"));
  });
});
