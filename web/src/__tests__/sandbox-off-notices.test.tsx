/**
 * Saying the sandbox is off: the strip above the composer (Full access + sandbox off), the note under the Settings
 * switch, and the Full access line no longer claiming that reading a credential file asks. Text only: no permission
 * logic changes here.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, waitFor, act } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: object) => (o ? `${k}:${JSON.stringify(o)}` : k) }),
}));
const api = vi.hoisted(() => ({ get: vi.fn(), set: vi.fn(), start: vi.fn() }));
vi.mock("../api/permissionMode", () => ({ permissionModeApi: api }));

import ModeStrip from "../components/modes/ModeStrip";
import AdvancedSection from "../components/settings/AdvancedSection";
import { usePermissionMode } from "../components/modes/usePermissionMode";
import type { ModeState } from "../api/permissionMode";
import { useArslanStore } from "../stores/arslanStore";
import { useSettingsStore } from "../stores/settingsStore";
import type { AppSettings } from "../api/client.types";
import en from "../locales/en.json";
import zh from "../locales/zh.json";
import ja from "../locales/ja.json";
import de from "../locales/de.json";
import fr from "../locales/fr.json";
import es from "../locales/es.json";

const state = (over: Partial<ModeState> = {}): ModeState =>
  ({ own: null, chosen: "full_access", mode: "full_access", fallback: "", previous: null, ...over });
const setSandbox = (v: boolean | undefined) =>
  useSettingsStore.setState({ settings: { default_permission_mode: "ask", terminal_sandbox_enabled: v } as AppSettings });

function Harness({ id }: { id: string }) {
  const pm = usePermissionMode(id);
  return <ModeStrip pm={pm} />;
}
const strip = () => screen.queryByTestId("mode-sandbox-off");

beforeEach(() => {
  api.get.mockReset();
  useArslanStore.setState({ streaming: false });
});

describe("the strip: Full access with the sandbox off", () => {
  it("shows the notice", async () => {
    setSandbox(false);
    api.get.mockResolvedValue(state());
    render(<Harness id="c1" />);
    await waitFor(() => expect(strip()).toBeTruthy());
    expect(strip()!.textContent).toBe("modes.sandboxOffBanner");
    // The same colour as Full access has on the button, so the more serious state never looks the weaker.
    expect(strip()!.className).toContain("border-danger/40");
  });

  it("says nothing with the sandbox on, or while the setting is not known", async () => {
    api.get.mockResolvedValue(state());
    setSandbox(true);
    const { unmount } = render(<Harness id="c1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await act(async () => {});
    expect(strip()).toBeNull();
    unmount();
    useSettingsStore.setState({ settings: null });
    render(<Harness id="c1" />);
    await act(async () => {});
    expect(strip()).toBeNull();
    act(() => setSandbox(undefined));
    await act(async () => {});
    expect(strip()).toBeNull();
  });

  it("says so too when the sandbox can't start on this Mac, without pointing at the switch, and it goes by itself", async () => {
    setSandbox(true);
    api.get.mockResolvedValue(state({ no_sandbox: true }));
    render(<Harness id="c1" />);
    await waitFor(() => expect(strip()?.textContent).toBe("modes.noSandboxBanner"));
    api.get.mockResolvedValue(state({ no_sandbox: false }));
    act(() => { useArslanStore.getState().handleFrame({ type: "permission_mode_changed", undo_off: false }); });
    await waitFor(() => expect(strip()).toBeNull());
  });

  it.each([{ chosen: "ask_risky", mode: "ask_risky" }, { mode: "ask", fallback: "" }] as Partial<ModeState>[])(
    "in Full access only: %o", async (over) => {
      setSandbox(true);
      api.get.mockResolvedValue(state({ no_sandbox: true, ...over }));
      render(<Harness id="c1" />);
      await waitFor(() => expect(api.get).toHaveBeenCalled());
      await act(async () => {});
      expect(strip()).toBeNull();
    });

  it("says nothing while the terminal itself is switched off: no command runs then", async () => {
    api.get.mockResolvedValue(state({ no_sandbox: true }));
    setSandbox(false);
    render(<Harness id="c1" />);
    await waitFor(() => expect(strip()).toBeTruthy());
    act(() => useSettingsStore.setState((s) => ({
      settings: { ...s.settings, orchestrator_shell_enabled: "false" } as AppSettings })));
    expect(strip()).toBeNull();
  });

  it.each(["plan", "ask", "ask_risky"] as const)("says nothing in %s", async (mode) => {
    setSandbox(false);
    api.get.mockResolvedValue(state({ chosen: mode, mode }));
    render(<Harness id="c1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await act(async () => {});
    expect(strip()).toBeNull();
  });

  it("follows the switch without a reload", async () => {
    setSandbox(true);
    api.get.mockResolvedValue(state());
    render(<Harness id="c1" />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await act(async () => {});
    expect(strip()).toBeNull();
    act(() => setSandbox(false));
    await waitFor(() => expect(strip()).toBeTruthy());
    act(() => setSandbox(true));
    await waitFor(() => expect(strip()).toBeNull());
  });

  it("stacks under the undo-off notice and hides neither", async () => {
    setSandbox(false);
    api.get.mockResolvedValue(state({ undo_off: true }));
    render(<Harness id="c1" />);
    await waitFor(() => expect(strip()).toBeTruthy());
    const undo = screen.getByTestId("mode-undo-off");
    expect(undo.compareDocumentPosition(strip()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps the fallback banner and shows no sandbox notice beside it", async () => {
    setSandbox(false);
    api.get.mockResolvedValue(state({ chosen: "ask_risky", mode: "ask", fallback: "sandbox_off" }));
    render(<Harness id="c1" />);
    await waitFor(() => expect(screen.getByTestId("mode-fallback")).toBeTruthy());
    expect(strip()).toBeNull();
  });
});

describe("Settings: the note under the sandbox switch", () => {
  const base = {
    telemetry: false, onTelemetryChange: vi.fn(), orchestratorShellEnabled: true, onOrchestratorShellChange: vi.fn(),
    workspaceDir: "", onWorkspaceDirChange: vi.fn(), lanDiscoveryEnabled: false, onLanDiscoveryChange: vi.fn(),
    sshEnabled: false, onSshChange: vi.fn(), defaultReadEnabled: true, onDefaultReadChange: vi.fn(),
    voiceInputLocale: "", onVoiceInputLocaleChange: vi.fn(), voiceMode: "push_to_talk" as const,
    onVoiceModeChange: vi.fn(), voiceEndpointSilenceMs: 900, onVoiceEndpointSilenceChange: vi.fn(),
    defaultPermissionMode: "ask_risky" as const, onDefaultPermissionModeChange: vi.fn(),
  };
  it("shows only while the switch is off", () => {
    const { rerender } = render(<AdvancedSection {...base} terminalSandboxEnabled={true} />);
    expect(screen.queryByTestId("settings-terminal-sandbox-off-note")).toBeNull();
    rerender(<AdvancedSection {...base} terminalSandboxEnabled={false} />);
    const note = screen.getByTestId("settings-terminal-sandbox-off-note");
    expect(note.textContent).toBe("settings.terminalSandboxOffNote");
    expect(note.classList.contains("text-danger")).toBe(true);   // the same state as the strip's notice, the same colour
  });
});

describe("locales", () => {
  const all = { en, zh, ja, de, fr, es } as Record<string, any>;
  it.each(Object.keys(all))("%s has the new lines, translated", (l) => {
    for (const [ns, key] of [["modes", "sandboxOffBanner"], ["modes", "noSandboxBanner"], ["settings", "terminalSandboxOffNote"]]) {
      const v = all[l][ns][key];
      expect(typeof v).toBe("string");
      if (l !== "en") expect(v).not.toBe(all.en[ns][key]);
    }
  });
  it("Chinese text is the approved one", () => {
    expect(zh.settings.terminalSandboxOffNote).toBe("沙盒关着：命令能读到你的密钥和其他个人文件，也能把它们发到网上。在“完全访问”下，这样的命令大多不会先问你。");
    expect(zh.modes.sandboxOffBanner).toBe("完全访问，沙盒已关：命令能读到你的密钥并联网，大多不会先问你。可在设置里打开沙盒。");
  });
  // Measured: with the sandbox off, plainly reading a credential file shows no card; only changing one asks.
  const changing: Record<string, string> = {
    en: "changing credential files", zh: "改凭据文件", ja: "認証情報のファイルの変更",
    de: "Zugangsdaten-Dateien ändern", fr: "la modification des fichiers d’identifiants",
    es: "modificar archivos de credenciales",
  };
  it.each(Object.keys(all))("%s: the Full access line says changing credential files asks, not reading", (l) => {
    expect(all[l].modes.fullAccessLine).toContain(changing[l]);
  });
  // The owner's decision of 2026-12-19: Full access asks for these too, once per server in each conversation.
  const perServer: Record<string, string> = {
    en: "ask once per server in each conversation", zh: "每段对话里每个服务器问一次", ja: "会話ごとにサーバーにつき一度確認します",
    de: "fragen einmal pro Server in jedem Gespräch", fr: "demandent une fois par serveur dans chaque conversation",
    es: "preguntan una vez por servidor en cada conversación",
  };
  const silentCounts: Record<string, string> = {
    en: "a tool that says nothing about itself counts as one", zh: "没说明自己会做什么的工具也算在内", ja: "何も示していないツールも、これに含まれます",
    de: "das nichts über sich angibt, zählt dazu", fr: "un outil qui ne dit rien de lui-même compte comme tel",
    es: "una herramienta que no dice nada de sí misma cuenta como una de ellas",
  };
  // `browser_run_code_unsafe` on a server outside the sandbox: a card at each call, in every mode (SECURITY.md).
  const codeAsks: Record<string, string> = {
    en: "run code outside the sandbox ask every time", zh: "在沙盒外运行代码的工具每次都问", ja: "コードを実行する一部のツールは、毎回確認します",
    de: "Code außerhalb der Sandbox ausführen, fragen jedes Mal", fr: "du code hors du bac à sable demandent à chaque fois",
    es: "ejecutan código fuera del entorno aislado preguntan cada vez",
  };
  it.each(Object.keys(all))("%s: the Full access line says a server's deleting tools ask once per server, silent ones too, and code every time", (l) => {
    expect(all[l].modes.fullAccessLine).toContain(perServer[l]);
    expect(all[l].modes.fullAccessLine).toContain(silentCounts[l]);
    expect(all[l].modes.fullAccessLine).toContain(codeAsks[l]);
    expect(all[l].modes.fullAccessLine).not.toMatch(/even ones that delete|会删除东西的|削除するものも|auch löschende|même ceux qui suppriment|incluso las que borran/);
  });
});
