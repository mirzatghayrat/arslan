import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

it("a date or time field takes the dark page's colours, so that its calendar does", () => {
  const css = readFileSync(join(process.cwd(), "src/index.css"), "utf8");
  expect(css).toMatch(/\.dark :is\(input\[type="date"\], input\[type="time"\], input\[type="datetime-local"\]\) \{ color-scheme: dark; \}/);
});
