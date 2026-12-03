/**
 * v0.1.66 loosening (7): a tool's time limit is a setting (10-120 s, default 20), read and written as the server
 * stores it, and clamped the same way on both sides.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k, i18n: { resolvedLanguage: "en", language: "en" } }),
}));

import { clampToolTimeoutS } from "../api/adapters";
import AdvancedSection from "../components/settings/AdvancedSection";
import { processMessages } from "../locales/process";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the tool time limit", () => {
  it("clamps to 10-120 and falls back to 20", () => {
    expect([undefined, "", "abc", "0", "5", "45", "300", 60].map((v) => clampToolTimeoutS(v as never)))
      .toEqual([20, 20, 20, 20, 10, 45, 120, 60]);
  });

  it("is shown with the terminal settings and saves a clamped value", () => {
    type Props = React.ComponentProps<typeof AdvancedSection>;
    const save = vi.fn();
    const props = {
      telemetry: false, onTelemetryChange: vi.fn(), orchestratorShellEnabled: true, onOrchestratorShellChange: vi.fn(),
      defaultPermissionMode: "ask", onDefaultPermissionModeChange: vi.fn(), workspaceDir: "/w", onWorkspaceDirChange: vi.fn(),
      lanDiscoveryEnabled: false, onLanDiscoveryChange: vi.fn(), sshEnabled: false, onSshChange: vi.fn(),
      defaultReadEnabled: true, onDefaultReadChange: vi.fn(), voiceInputLocale: "", onVoiceInputLocaleChange: vi.fn(),
      voiceMode: "push_to_talk", onVoiceModeChange: vi.fn(), voiceEndpointSilenceMs: 900, onVoiceEndpointSilenceChange: vi.fn(),
      toolTimeoutS: 20, onToolTimeoutChange: save,
    } as unknown as Props;
    render(<AdvancedSection {...props} />);
    const input = screen.getByTestId("tool-timeout") as HTMLInputElement;
    expect(input.value).toBe("20");
    fireEvent.change(input, { target: { value: "500" } });
    fireEvent.change(input, { target: { value: "45" } });
    expect(save.mock.calls.map((c) => c[0])).toEqual([120, 45]);
  });

  it("has its words in every language", async () => {
    for (const lang of Object.keys(processMessages)) {
      const messages = (await import(`../locales/${lang}.json`)).default as { settings: Record<string, string> };
      expect(messages.settings.labelToolTimeout).toBeTruthy();
      expect(messages.settings.toolTimeoutDesc).toBeTruthy();
    }
  });
});
