import { expect, test } from "vitest";
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve } from "node:path";

/**
 * The shell never sets the global `__TAURI__` (`withGlobalTauri` is off), so code that asks for it silently reaches
 * nothing; hold to talk did. Use `lib/shell.ts` or `@tauri-apps/api`. The one exception goes when the call replaces
 * conversation mode.
 */
test("no source file asks for the global the shell does not set", () => {
  const src = resolve(dirname(fileURLToPath(import.meta.url)), "..");
  const asks = (readdirSync(src, { recursive: true }) as string[])
    .filter((file) => /\.tsx?$/.test(file) && !file.includes("__tests__") && /\b__TAURI__\b/.test(readFileSync(join(src, file), "utf8")));
  expect(asks).toEqual(["hooks/useConversationMode.ts"]);
});
