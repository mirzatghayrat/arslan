/**
 * 0.1.51 P3: the run_command card's two sandbox questions, and the Advanced switch.
 * Leaving the sandbox is always said first in the card's 「风险」 row (SMART-8: the purpose leads the card); its
 * "In this conversation" (S4a) lets
 * every command of the conversation out, never "don't ask again for this kind of command".
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, cleanup } from "@testing-library/react";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../components/BrowserPanel", () => ({ default: () => null }));

import RunCommandCard from "../components/RunCommandCard";
import { serverSummary } from "./serverReading";
import AdvancedSection from "../components/settings/AdvancedSection";

afterEach(() => cleanup());

describe("#1266 row 6: Always allow in this project", () => {
  it("a command card offers Always with its own label, and In this conversation keeps its plain words", () => {
    const onConfirm = vi.fn();
    render(<RunCommandCard callId="c9" pretty="npm publish" summary={serverSummary("npm publish")} permKind="command"
                           rules={["publish"]} options={["once", "conversation", "always"]}
                           alwaysLabel="“npm publish”, exactly as written, in /p" onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-scope-conversation").parentElement).toHaveTextContent(/^kit\.scope\.conversation$/);
    expect(screen.getByTestId("runcmd-scope-always").parentElement).toHaveTextContent("kit.scope.always");
    fireEvent.click(screen.getByTestId("runcmd-scope-always"));
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c9", "always");
  });
});

describe("RunCommandCard sandbox questions", () => {
  it("asking to leave says so, and its \"In this conversation\" is for this conversation", () => {
    const onConfirm = vi.fn();
    render(<RunCommandCard callId="c1" pretty="mv ~/Downloads/a.png ~/Pictures/" summary={serverSummary("mv ~/Downloads/a.png ~/Pictures/")}
                           sandbox="outside" permKind="outside"
                           options={["once", "conversation"]} onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("runcmd.purpose.move");
    expect(screen.getByTestId("ask-risk-row").textContent).toMatch(/^runcmd\.risk\.outside/);
    expect(screen.getByTestId("runcmd-sandbox-note")).toHaveTextContent("runcmd.sandboxOutsideNote");
    fireEvent.click(screen.getByTestId("runcmd-scope-conversation"));
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("runcmd.runOutside");
    expect(onConfirm).toHaveBeenCalledWith("c1", "conversation");
  });

  it("asking to leave the sandbox leads with what the command does, read by code; Arslan's reason follows in its own row (v0.1.66)", () => {
    render(<RunCommandCard callId="c2" pretty="rm ~/Downloads/old.dmg" summary={serverSummary("rm ~/Downloads/old.dmg")}
                           sandbox="outside" why="clean up Downloads"
                           rules={["delete-outside"]} reason="deletes files" onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-purpose")).not.toHaveTextContent("clean up Downloads");
    expect(screen.getByTestId("runcmd-purpose").textContent).toMatch(/^runcmd\.purpose\./);           // the code's reading
    expect(screen.getByTestId("ask-purpose-from")).toHaveTextContent("kit.purposeFromCommand");
    expect(screen.getByTestId("runcmd-why")).toHaveTextContent("kit.arslanSays");
    expect(screen.getByTestId("runcmd-why")).toHaveTextContent("clean up Downloads");
    expect(screen.queryByTestId("runcmd-reading")).toBeNull();                                  // said once, as the title
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("~/Downloads/old.dmg");      // read by code, not said
    expect(screen.getByTestId("ask-risk-row").textContent).toMatch(/^runcmd\.risk\.outside.*runcmd\.risk\.rule\.delete-outside$/);
    expect(screen.getByTestId("ask-risk-row")).toHaveAttribute("data-level", "irreversible");
  });

  it("a background job's card offers this conversation too (S4a), and an ordinary card is unchanged", () => {
    render(<RunCommandCard callId="c3" pretty="mv a b" summary={serverSummary("mv a b")} sandbox="outside" background permKind="outside"
                           options={["once", "conversation"]} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-scope-conversation")).toBeInTheDocument();
    cleanup();
    render(<RunCommandCard callId="c4" pretty="git status" summary={serverSummary("git status")} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByTestId("runcmd-purpose")).toHaveTextContent("runcmd.purpose.git");
    expect(screen.getByTestId("ask-purpose-from")).toHaveTextContent("kit.purposeFromCommand");
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("runcmd.risk.sandboxed");
    expect(screen.queryByTestId("runcmd-sandbox-note")).toBeNull();
    expect(screen.getByTestId("runcmd-run")).toHaveTextContent("runcmd.run");
  });
});

describe("Advanced › Run commands in a sandbox", () => {
  const base = {
    telemetry: false, onTelemetryChange: vi.fn(), orchestratorShellEnabled: true, onOrchestratorShellChange: vi.fn(),
    workspaceDir: "", onWorkspaceDirChange: vi.fn(), lanDiscoveryEnabled: false, onLanDiscoveryChange: vi.fn(),
    sshEnabled: false, onSshChange: vi.fn(), defaultReadEnabled: true, onDefaultReadChange: vi.fn(),
    voiceInputLocale: "", onVoiceInputLocaleChange: vi.fn(), voiceMode: "push_to_talk" as const,
    onVoiceModeChange: vi.fn(), voiceEndpointSilenceMs: 900, onVoiceEndpointSilenceChange: vi.fn(),
    defaultPermissionMode: "ask_risky" as const, onDefaultPermissionModeChange: vi.fn(),
  };

  it("is on unless turned off, reports changes, and hides with the terminal", () => {
    const onChange = vi.fn();
    const { rerender } = render(<AdvancedSection {...base} onTerminalSandboxChange={onChange} />);
    const toggle = screen.getByTestId("settings-terminal-sandbox-toggle") as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    fireEvent.click(toggle);
    expect(onChange).toHaveBeenCalledWith(false);
    rerender(<AdvancedSection {...base} terminalSandboxEnabled={false} onTerminalSandboxChange={onChange} />);
    expect((screen.getByTestId("settings-terminal-sandbox-toggle") as HTMLInputElement).checked).toBe(false);
    rerender(<AdvancedSection {...base} orchestratorShellEnabled={false} />);
    expect(screen.queryByTestId("settings-terminal-sandbox-toggle")).toBeNull();
  });
});
