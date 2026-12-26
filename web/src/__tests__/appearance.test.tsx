import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { it, expect, vi, beforeEach } from "vitest";
import { useThemeStore } from "../stores/themeStore";
import { AppearanceSettings } from "../components/AppearanceSettings";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k }) }));

beforeEach(() => useThemeStore.setState({ palette: "current", mode: "dark" }));

it("mode toggle flips the store mode", async () => {
  render(<AppearanceSettings />);
  // Three explicit choices now, not a toggle: pick "light" directly.
  await userEvent.click(screen.getByRole("radio", { name: "settings.modeLight" }));
  expect(useThemeStore.getState().mode).toBe("light");
});
