// For a test in which the person clicks before an effect has run. Import it before React: it holds the scheduler's tasks,
// so the effect comes after the click every time, however slow the machine is.
import { giveBack, held } from "./heldTasks";
import { act, waitFor } from "@testing-library/react";
import { expect } from "vitest";

giveBack();

/** Runs the held tasks one by one until `shown` holds, and leaves what is behind it pending. */
export async function until(shown: () => void) {
  await waitFor(() => {
    try { shown(); } catch (notYet) { held.shift()?.(); throw notYet; }
  }, { timeout: 20_000 });
  expect(held.length).toBeGreaterThan(0);       // the late effect is still to come
}

/** Runs every late effect, and what it asks for. */
export const late = () => act(async () => {
  while (held.length) { held.shift()!(); await Promise.resolve(); }
});
