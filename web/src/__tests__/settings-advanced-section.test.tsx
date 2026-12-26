/**
 * AdvancedSection — the "Advanced" settings section.
 *
 * Verifies the section is self-contained and hosts (per spec B1): the telemetry
 * toggle, the orchestrator-shell toggle, the confirm-policy Select (shown only
 * when shell is enabled), and the spawn-mode Select. Also asserts the spawn-mode
 * desc + option labels now use the NEW i18n keys (the hardcoded English is gone)
 * and that the toggle / Select onChange callbacks fire. Behavior mirrors the
 * pre-extraction inline controls — no persistence change here (Task 6 owns save).
 */

import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock("../components/BrowserPanel", () => ({
  default: ({ open }: { open: boolean }) => (open ? <div data-testid="browser-panel-open" /> : null),
}));

import AdvancedSection from "../components/settings/AdvancedSection";
import { ConfirmHost } from "../components/kit";

type Props = React.ComponentProps<typeof AdvancedSection>;

function setup(overrides: Partial<Props> = {}) {
  const props: Props = {
    telemetry: false,
    onTelemetryChange: vi.fn(),
    orchestratorShellEnabled: false,
    onOrchestratorShellChange: vi.fn(),
    workspaceDir: "",
    onWorkspaceDirChange: vi.fn(),
    lanDiscoveryEnabled: false,
    onLanDiscoveryChange: vi.fn(),
    sshEnabled: false,
    onSshChange: vi.fn(),
    defaultReadEnabled: true, onDefaultReadChange: vi.fn(),
    voiceInputLocale: "", onVoiceInputLocaleChange: vi.fn(),
    voiceMode: "push_to_talk", onVoiceModeChange: vi.fn(),
    voiceEndpointSilenceMs: 900, onVoiceEndpointSilenceChange: vi.fn(),
    defaultPermissionMode: "ask_risky",
    onDefaultPermissionModeChange: vi.fn(),
    ...overrides,
  };
  render(<AdvancedSection {...props} />);
  return props;
}

describe("AdvancedSection", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders the telemetry and terminal toggles; spawn mode and read-aloud are gone (0.1.48)", () => {
    setup();
    expect(document.getElementById("settings-telemetry-toggle")).not.toBeNull();
    expect(document.getElementById("settings-shell-toggle")).not.toBeNull();
    expect(document.getElementById("settings-spawn-mode")).toBeNull();
    expect(screen.queryByTestId("voice-output-toggle")).toBeNull();
  });

  it("shows the mode for new conversations whether or not the terminal is on (S5a-2: modes govern writes too)", () => {
    setup({ orchestratorShellEnabled: false });
    expect(document.getElementById("settings-default-permission-mode")).not.toBeNull();
    expect(screen.getByText("settings.labelDefaultPermissionMode")).toBeInTheDocument();
    expect(screen.getByText("settings.defaultPermissionModeDesc")).toBeInTheDocument();
    expect(screen.queryByText("settings.labelShellConfirmPolicy")).toBeNull();
  });

  it("fires onTelemetryChange when the telemetry toggle is flipped", () => {
    const props = setup({ telemetry: false });
    fireEvent.click(document.getElementById("settings-telemetry-toggle") as HTMLInputElement);
    expect(props.onTelemetryChange).toHaveBeenCalledWith(true);
  });

  it("fires onOrchestratorShellChange when the shell toggle is flipped", () => {
    const props = setup({ orchestratorShellEnabled: false });
    fireEvent.click(document.getElementById("settings-shell-toggle") as HTMLInputElement);
    expect(props.onOrchestratorShellChange).toHaveBeenCalledWith(true);
  });

  async function openModes() {
    const user = userEvent.setup();
    await user.click(document.getElementById("settings-default-permission-mode") as HTMLButtonElement);
    return user;
  }

  it("offers the three modes in order, and picking Plan needs no sheet", async () => {
    render(<ConfirmHost />);
    const props = setup();
    const user = await openModes();
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["modes.plan", "modes.askRisky", "modes.fullAccess"]);
    await user.click(options[0]);
    expect(props.onDefaultPermissionModeChange).toHaveBeenCalledWith("plan");
    expect(screen.queryByTestId("confirm-sheet")).toBeNull();
  });

  // "Ask every step" isn't a choice; a stored one is named on the control, never listed.
  it("a stored default of Ask every step is named, not listed, with no item selected", async () => {
    const props = setup({ defaultPermissionMode: "ask" });
    const control = document.getElementById("settings-default-permission-mode")!;
    expect(control.textContent).toBe("modes.ask");
    await openModes();
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["modes.plan", "modes.askRisky", "modes.fullAccess"]);
    expect(options.filter((o) => o.getAttribute("aria-selected") === "true")).toEqual([]);
    expect(props.onDefaultPermissionModeChange).not.toHaveBeenCalled();
    expect(screen.queryByTestId("settings-default-mode-unread")).toBeNull();
  });

  it("a stored default that can't be read is temporary, with its reason, and no item to pick", async () => {
    const props = setup({ defaultPermissionMode: "ask", defaultPermissionModeUnread: true });
    expect(document.getElementById("settings-default-permission-mode")!.textContent).toBe("modes.askForNow");
    expect(screen.getByTestId("settings-default-mode-unread").textContent).toBe("settings.defaultPermissionModeUnread");
    const user = await openModes();
    const options = within(screen.getByRole("listbox")).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["modes.plan", "modes.askRisky", "modes.fullAccess"]);
    expect(options.filter((o) => o.getAttribute("aria-selected") === "true")).toEqual([]);
    expect(props.onDefaultPermissionModeChange).not.toHaveBeenCalled();
    await user.click(options[1]);
    expect(props.onDefaultPermissionModeChange).toHaveBeenCalledWith("ask_risky");
  });

  it("the reason goes as soon as a mode is picked, before the server answers", () => {
    setup({ defaultPermissionMode: "plan", defaultPermissionModeUnread: true });
    expect(document.getElementById("settings-default-permission-mode")!.textContent).toBe("modes.plan");
    expect(screen.queryByTestId("settings-default-mode-unread")).toBeNull();
  });

  it("the control is 44px tall", () => {
    setup();
    expect(document.getElementById("settings-default-permission-mode")!.className).toContain("min-h-[44px]");
  });

  it.each([["ask_risky", true], ["full_access", true], ["ask", false], ["plan", false]] as const)(
    "the undo pointer (R63) shows under a default that runs unasked (%s: %s)", (mode, shown) => {
      setup({ defaultPermissionMode: mode });
      expect(screen.queryByTestId("shell-policy-undo-pointer")?.textContent ?? null)
        .toBe(shown ? "settings.shellPolicyUndoPointer" : null);
    });

  it("offers the two voice modes and reports the pick", () => {
    const props = setup({ voiceMode: "push_to_talk" });
    const sel = screen.getByTestId("voice-mode") as HTMLSelectElement;
    expect(Array.from(sel.options).map((o) => o.value)).toEqual(["off", "push_to_talk"]);
    expect(screen.getByText("ui.voiceHoldDesc")).toBeInTheDocument();
    expect(screen.queryByTestId("voice-endpoint-silence"), "the pause belongs to Conversation").toBeNull();
    fireEvent.change(sel, { target: { value: "off" } });
    expect(props.onVoiceModeChange).toHaveBeenCalledWith("off");
  });

  it("Conversation shows only to someone who has it chosen, who can leave it", () => {
    const props = setup({ voiceMode: "conversation" });
    const sel = screen.getByTestId("voice-mode") as HTMLSelectElement;
    expect(Array.from(sel.options).map((o) => o.value)).toEqual(["off", "push_to_talk", "conversation"]);
    expect(sel.value).toBe("conversation");
    expect(screen.getByText("settings.voiceModeDesc")).toBeInTheDocument();
    fireEvent.change(sel, { target: { value: "push_to_talk" } });
    expect(props.onVoiceModeChange).toHaveBeenCalledWith("push_to_talk");
  });

  it("the endpoint silence is a number in milliseconds, clamped to 300–3000", () => {
    const props = setup({ voiceMode: "conversation", voiceEndpointSilenceMs: 900 });
    const input = screen.getByTestId("voice-endpoint-silence") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "50" } });
    expect(props.onVoiceEndpointSilenceChange).toHaveBeenLastCalledWith(300);
    fireEvent.change(input, { target: { value: "1500" } });
    expect(props.onVoiceEndpointSilenceChange).toHaveBeenLastCalledWith(1500);
  });
});

// 0.1.42: the work panel's footer link is gone; browser setup (the only
// caller of POST /browser/setup) and static preview live here now.
describe("AdvancedSection · browser setup home", () => {
  it("opens the browser setup and static preview panel", () => {
    setup();
    expect(screen.queryByTestId("browser-panel-open")).toBeNull();
    fireEvent.click(screen.getByTestId("settings-browser-setup"));
    expect(screen.getByTestId("browser-panel-open")).toBeInTheDocument();
  });
});

describe("AdvancedSection · background job budget (0.1.43)", () => {
  it("offers three tiers, states the chosen tier's limits, and saves the pick", async () => {
    const onBackgroundJobBudgetChange = vi.fn();
    setup({ backgroundJobBudget: "standard", onBackgroundJobBudgetChange });
    expect(screen.getByText("jobs.budgetLabel")).toBeInTheDocument();
    expect(screen.getByTestId("job-budget-desc")).toHaveTextContent("jobs.budgetDesc");
    const select = document.getElementById("settings-background-job-budget")!;
    await userEvent.click(select);
    await userEvent.click(await screen.findByText("jobs.budgetTier.ample"));
    expect(onBackgroundJobBudgetChange).toHaveBeenCalledWith("ample");
  });
});

describe("AdvancedSection · no per-task dollar limit", () => {
  it("shows the work budget tier and no dollar-limit control or text", () => {
    setup({ backgroundJobBudget: "standard", onBackgroundJobBudgetChange: vi.fn() });
    expect(screen.getByTestId("job-budget-desc")).toBeInTheDocument();
    expect(screen.queryByTestId("settings-task-usd-cap")).toBeNull();
    expect(screen.queryByTestId("settings-task-usd-cap-enabled")).toBeNull();
    expect(screen.queryByTestId("task-usd-cap-desc")).toBeNull();
    expect(screen.queryByText(/usdCap/)).toBeNull();
  });

  it("is not in the settings registry, so settings search can't find it", async () => {
    const { FIELD_HOMES } = await import("../components/settings/sectionRegistry");
    expect(Object.keys(FIELD_HOMES).filter((k) => /usd|dollar/i.test(k))).toEqual([]);
    expect(FIELD_HOMES["advanced.background_job_budget"]).toBe("background");
  });
});
