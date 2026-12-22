// v0.1.66 (the user's decision of 2026-12-02, "fix now, minimal"): every palette × mode, read from theme/tokens.css itself,
// meets WCAG AA body text (4.5:1) where text sits on the theme's colours:
// - the primary hue as text (`--primary-text`, used by `text-primary-text` and the CSS that colours text with it) on
//   --background, --surface and --surface-raised;
// - the button label (`--primary-foreground`) on --primary and on --primary-hover.
// Only text moved: --primary (buttons, borders, rings) is pinned as it was. palettes.ts mirrors the tokens it lists.
import { describe, it, expect } from "vitest";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve } from "node:path";
import { contrastRatio } from "../theme/contrast";
import { PALETTE_TOKENS } from "../theme/palettes";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(resolve(here, "..", "theme", "tokens.css"), "utf8");
const AA_TEXT = 4.5;
const PALETTES = ["current", "ember", "terminal", "nebula", "slate", "glacier"] as const;

// The --primary of each block before v0.1.66's text fix: buttons, borders and rings never moved.
const PRIMARY: Record<string, string> = {
  "current/light": "#D9741A", "current/dark": "#D9741A", "ember/light": "#C2410C", "ember/dark": "#F97316",
  "terminal/light": "#15803D", "terminal/dark": "#22C55E", "nebula/light": "#6D28D9", "nebula/dark": "#8B5CF6",
  "slate/light": "#1D4ED8", "slate/dark": "#3B82F6", "glacier/light": "#0E7490", "glacier/dark": "#06B6D4",
};

function block(palette: string, mode: "light" | "dark"): string {
  const selector = `${mode === "dark" ? ".dark" : ""}[data-palette="${palette}"]`;
  const at = css.split("\n").findIndex((line) => line.trim().replace(/,$/, "").replace(/\s*\{$/, "") === selector);
  expect(at, selector).toBeGreaterThan(-1);
  const start = css.split("\n").slice(0, at).join("\n").length;
  const open = css.indexOf("{", start);
  return css.slice(open, css.indexOf("}", open));
}

function token(src: string, name: string): string {
  const m = src.match(new RegExp(`--${name}:\\s*(#[0-9A-F]{6})\\b`, "i"));
  expect(m, `--${name}`).not.toBeNull();
  return m![1].toUpperCase();
}

describe.each(PALETTES)("%s", (palette) => {
  describe.each(["light", "dark"] as const)("%s", (mode) => {
    const src = block(palette, mode);

    it.each(["background", "surface", "surface-raised"])("primary text on --%s clears 4.5:1", (surface) => {
      expect(contrastRatio(token(src, "primary-text"), token(src, surface))).toBeGreaterThanOrEqual(AA_TEXT);
    });

    it.each(["primary", "primary-hover"])("the button label on --%s clears 4.5:1", (fill) => {
      expect(contrastRatio(token(src, "primary-foreground"), token(src, fill))).toBeGreaterThanOrEqual(AA_TEXT);
    });

    it("leaves the brand's --primary where it was", () => {
      expect(token(src, "primary")).toBe(PRIMARY[`${palette}/${mode}`]);
    });

    it("is mirrored in palettes.ts", () => {
      const mirror = PALETTE_TOKENS[palette][mode];
      expect(mirror.primary.toUpperCase()).toBe(token(src, "primary"));
      expect(mirror.primaryForeground.toUpperCase()).toBe(token(src, "primary-foreground"));
      expect(mirror.background.toUpperCase()).toBe(token(src, "background"));
      expect(mirror.surface.toUpperCase()).toBe(token(src, "surface"));
    });
  });
});

describe("the default palette's ground (v0.1.68)", () => {
  const GROUND = ["background", "surface", "surface-raised", "sidebar"];

  it.each(["light", "dark"] as const)("%s: ground, lines and text have no hue", (mode) => {
    for (const name of [...GROUND, "border", "border-strong", "foreground", "muted-foreground", "subtle-foreground"])
      expect(token(block("current", mode), name), name).toMatch(/^#(..)\1\1$/);
  });

  it.each(["light", "dark"] as const)("%s: body, secondary, red and blue text clear 4.5:1 on all of it", (mode) => {
    const src = block("current", mode);
    for (const text of ["foreground", "muted-foreground", "danger", "info"]) for (const ground of GROUND)
      expect(contrastRatio(token(src, text), token(src, ground)), `${text} on ${ground}`).toBeGreaterThanOrEqual(AA_TEXT);
  });
});

describe("primary-coloured text", () => {
  const root = resolve(here, "..");
  const files = (dir: string): string[] => readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === "__tests__" ? [] : files(path);
    return /\.(tsx?|css)$/.test(name) ? [path] : [];
  });

  it("goes through --primary-text, never the button colour", () => {
    const bare = /(^|[^-\w])text-primary(?![-\w])/;
    const raw = /(^|[^-\w])color:\s*var\(--primary\)/;
    const offenders = files(root).filter((path) => {
      const text = readFileSync(path, "utf8");
      return bare.test(text) || raw.test(text);
    });
    expect(offenders.map((path) => path.slice(root.length + 1))).toEqual([]);
  });
});
