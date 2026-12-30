/** Pictures a connected server's tool returned: small previews with their source, live and after a reload, apart from
 *  the files the reply made, and honest when the stored copy is gone. */
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiMock } = vi.hoisted(() => ({ apiMock: { downloadRunArtifact: vi.fn(), getRun: vi.fn() } }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), api: apiMock }));

import i18n from "../i18n";
import { toUiMessages } from "../api/adapters";
import type { StoredArtifact } from "../api/client.types";
import ReplyArtifacts from "../components/reply/ReplyArtifacts";
import RunReplay from "../components/RunReplay";
import { workbenchMessages } from "../locales/workbench";
import { initialArslanState, useArslanStore } from "../stores/arslanStore";
import { useLook } from "../components/look/look";
import { useWorkbench } from "../stores/workbenchStore";

const picture = (i = 1, from_tool = { server: "Playwright", tool: "browser_take_screenshot" }): StoredArtifact => ({
  kind: "file", run_id: 9, filename: `run_9_${"a".repeat(14)}${10 + i}_tool-picture.png`, title: "tool-picture.png", bytes: 2048,
  sha256: "b".repeat(64), media_type: "image/svg+xml", url: "https://elsewhere.example/x.svg", logical_key: "c".repeat(64), from_tool });
const reply = () => toUiMessages(useArslanStore.getState().items).find((m) => m.text === "done")!;
const made = vi.fn((_: Blob) => "blob:shown");

beforeEach(async () => {
  await i18n.changeLanguage("en");
  useArslanStore.setState(initialArslanState(), true);
  useWorkbench.setState({ open: false, tab: "files", reader: null, folder: null });
  apiMock.downloadRunArtifact.mockResolvedValue(new Blob(["png"]));
  globalThis.URL.createObjectURL = made as never;
  globalThis.URL.revokeObjectURL = vi.fn();
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

function live() {
  const frame = useArslanStore.getState().handleFrame as (f: unknown) => void;
  frame({ type: "stream_start", source: "arslan", run_id: 9 });
  frame({ type: "tool_call", tool: "mcp_1__shot", args_summary: "{}" });
  frame({ type: "tool_result", tool: "mcp_1__shot", ok: true, summary: "ok", pictures: [picture(1), picture(2)] });
  frame({ type: "stream_chunk", content: "done" });
  frame({ type: "stream_end", message_id: 5, run_id: 9 });
}

describe("pictures from a connected server's tool", () => {
  it("shows live with its source, as a preview that opens large, and is no file card", async () => {
    live();
    expect(reply().pictures).toHaveLength(2);                 // same title and key: still two pictures
    expect(reply().files).toEqual([]);
    render(<ReplyArtifacts activity={reply().toolActivity} files={reply().files} pictures={reply().pictures} />);
    const [shown] = await screen.findAllByAltText("Picture from Playwright's browser_take_screenshot");
    expect(shown).toHaveAttribute("src", "blob:shown");
    expect(apiMock.downloadRunArtifact).toHaveBeenCalledWith(9, picture(1).filename);   // Arslan's route, not `url`
    expect(made.mock.calls[0][0].type).toBe("image/png");
    expect(screen.queryByTestId("file-card")).toBeNull();
    fireEvent.click(shown);
    expect(useLook.getState()).toMatchObject({ at: 0, list: [1, 2].map((n) => ({ kind: "artifact", file: { filename: picture(n).filename } })) });
    expect(useWorkbench.getState()).toMatchObject({ open: false, reader: null });
  });

  it("shows the same after a reload", async () => {
    useArslanStore.getState().handleFrame({ type: "history", messages: [
      { message_id: 5, role: "arslan", content: "done", spawn_id: null, run_id: 9, pictures: [picture(1)] }] } as never);
    expect(reply().files).toEqual([]);
    render(<ReplyArtifacts files={reply().files} pictures={reply().pictures} />);
    expect(await screen.findByAltText("Picture from Playwright's browser_take_screenshot")).toBeInTheDocument();
  });

  it("shows a background job's pictures and files under its own result, never under the next reply", () => {
    const frame = useArslanStore.getState().handleFrame as (f: unknown) => void;
    const job = { ...picture(3), run_id: 8 }, report = { ...job, title: "report.md", filename: "run_8_report.md", from_tool: undefined };
    frame({ type: "tool_call", tool: "mcp_1__shot", args_summary: "{}" });            // the job's frames come in between
    frame({ type: "tool_result", tool: "mcp_1__shot", ok: true, summary: "ok", pictures: [job], artifacts: [report] });
    frame({ type: "message", message_id: 4, role: "arslan", content: "job done", job_id: "j", outcome: "done", run_id: 8,
      pictures: [job], files: [report] });
    live();
    expect(reply().pictures).toEqual([picture(1), picture(2)]);
    expect(reply().files).toEqual([]);
    const result = toUiMessages(useArslanStore.getState().items).find((m) => m.text === "job done")!;
    expect(result.pictures).toEqual([job]);
    expect(result.files).toEqual([report]);
  });

  it("says when the stored copy is gone, and still where it came from", async () => {
    apiMock.downloadRunArtifact.mockRejectedValue(new Error("404"));
    render(<ReplyArtifacts pictures={[picture()]} />);
    expect(await screen.findByText("The file is gone.")).toBeInTheDocument();
    expect(screen.getByText("Picture from Playwright's browser_take_screenshot")).toBeInTheDocument();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("shows the server's words as words", () => {
    render(<ReplyArtifacts pictures={[picture(1, { server: "<img src=x>", tool: "$t(common.you)" })]} />);
    expect(screen.getByTestId("tool-picture")).toHaveTextContent("Picture from <img src=x>'s $t(common.you)");
  });

  it("shows three, and the rest on a click; nothing without pictures", async () => {
    const { container, rerender } = render(<ReplyArtifacts pictures={[]} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<ReplyArtifacts pictures={[1, 2, 3, 4, 5].map((i) => picture(i))} />);
    expect(screen.getAllByTestId("tool-picture")).toHaveLength(3);
    fireEvent.click(screen.getByTestId("tool-pictures-more"));
    await waitFor(() => expect(screen.getAllByTestId("tool-picture")).toHaveLength(5));
    expect(screen.getAllByTestId("tool-picture")[3]).toContainElement(document.activeElement as HTMLElement);   // the first new one
  });

  it("is a picture in the run's replay too, not one of its saved files", async () => {
    const report = { ...picture(7), title: "report.md", filename: "run_9_report.md", from_tool: undefined };
    apiMock.getRun.mockResolvedValue({ steps: [], artifacts: [report, picture(1)], run: { id: 9, conversation_id: "c",
      spawn_name: null, user_message: "look", total_ms: 1, task_tokens: 1, status: "recorded" } });
    render(<RunReplay runId={9} onClose={() => {}} />);
    expect(await screen.findAllByTestId("tool-picture")).toHaveLength(1);
    expect(screen.getByTestId("artifact-downloads")).toHaveTextContent("report.md");
    expect(screen.getByTestId("artifact-downloads")).not.toHaveTextContent("tool-picture.png");
  });

  it("names the server and the tool in every language", () => {
    const keys = Object.keys(workbenchMessages.en).sort();
    for (const [lang, words] of Object.entries(workbenchMessages)) {
      expect((words as Record<string, string>).toolPicture, lang).toMatch(/(?=.*\{\{server\}\})(?=.*\{\{tool\}\})/);
      expect(Object.keys(words).sort(), lang).toEqual(keys);
    }
    expect(new Set(Object.values(workbenchMessages).map((w) => (w as Record<string, string>).toolPicture)).size).toBe(6);
  });
});
