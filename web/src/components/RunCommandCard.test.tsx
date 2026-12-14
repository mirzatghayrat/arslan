import { render, screen, fireEvent } from "@testing-library/react";
import { describe, test, expect, vi } from "vitest";
import RunCommandCard from "./RunCommandCard";
import "../i18n";
import { serverSummary } from "../__tests__/serverReading";

describe("RunCommandCard", () => {
  test("shows the full command and fires confirm with the choice ticked", () => {
    const onConfirm = vi.fn();
    render(
      <RunCommandCard
        callId="c1"
        pretty="git status" summary={serverSummary("git status")}
        reason="check repo"
        options={["once", "conversation"]}
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.getByText("git status")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("runcmd-scope-conversation"));
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c1", "conversation");
  });

  test("cancel fires onCancel", () => {
    const onCancel = vi.fn();
    render(
      <RunCommandCard
        callId="c1"
        pretty="git status" summary={serverSummary("git status")}
        reason=""
        onConfirm={vi.fn()}
        onCancel={onCancel}
      />,
    );
    fireEvent.click(screen.getByTestId("runcmd-cancel"));
    expect(onCancel).toHaveBeenCalledWith("c1");
  });

  test("a remote command names the machine and shows its fingerprint", () => {
    render(
      <RunCommandCard
        callId="c9"
        pretty="git status" summary={serverSummary("git status")}
        reason="risk: HIGH"
        remoteHost="me@192.168.1.8"
        fingerprints={["256 SHA256:abc123 (ED25519)"]}
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.getByTestId("runcmd-remote-note")).toBeInTheDocument();
    expect(screen.getByTestId("ask-touches")).toHaveTextContent("me@192.168.1.8");          // the machine, read by code
    expect(screen.getByTestId("ask-risk-row")).toHaveTextContent("Runs on me@192.168.1.8, not on this Mac");
    expect(screen.getByText("256 SHA256:abc123 (ED25519)")).toBeInTheDocument();
  });

  test("a remote command offers this time only", () => {
    // Not cosmetic: the backend answers a remote command this time only (`remote` is once-only),
    // so offering more would be a promise broken in a safety dialog.
    const onConfirm = vi.fn();
    render(
      <RunCommandCard
        callId="c9"
        pretty="git status" summary={serverSummary("git status")}
        reason="risk: HIGH"
        remoteHost="me@192.168.1.8"
        fingerprints={["fp"]}
        permKind="remote"
        options={["once"]}
        onConfirm={onConfirm}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.queryByRole("radiogroup")).toBeNull();
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("c9", "once");
  });

  test("a local command is not dressed up as a remote one", () => {
    render(
      <RunCommandCard
        callId="c1"
        pretty="git status" summary={serverSummary("git status")}
        reason=""
        onConfirm={vi.fn()}
        onCancel={vi.fn()}
      />,
    );
    expect(screen.queryByTestId("runcmd-remote-note")).toBeNull();
    expect(screen.queryByTestId("runcmd-fingerprints")).toBeNull();
  });

  test("a background job's card says so", () => {
    const onConfirm = vi.fn();
    render(
      <RunCommandCard callId="bg1" pretty="ls" summary={serverSummary("ls")} reason="" background onConfirm={onConfirm} onCancel={vi.fn()} />,
    );
    expect(screen.getByTestId("runcmd-background")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("runcmd-run"));
    expect(onConfirm).toHaveBeenCalledWith("bg1", undefined);
  });
});
