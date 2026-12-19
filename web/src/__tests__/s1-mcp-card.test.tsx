/** S1: an MCP tool's card in the window starts on "In this conversation" (a tool is usually used again in the
 *  same conversation); a destructive one offers it too but starts on this time; other kinds keep their narrowest start. Only the
 *  window's starting choice changes: the options' order is the server's, and the island and the phone still
 *  answer the first ("this time"). */
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import ActionApprovalCard from "../components/ActionApprovalCard";

afterEach(() => { cleanup(); });

function allow(permKind: string, options: string[], alwaysLabel?: string) {
  const onConfirm = vi.fn();
  render(<ActionApprovalCard kind="mcp_tool" target="files/write_file" detail='{"path": "/a"}' permKind={permKind}
    options={options} alwaysLabel={alwaysLabel} onConfirm={onConfirm} onCancel={vi.fn()} />);
  fireEvent.click(screen.getByTestId("action-allow"));
  return onConfirm.mock.calls[0][0];
}

describe("S1: the MCP card's starting choice", () => {
  it("an MCP tool's yes is for this conversation unless the person picks this time", async () => {
    await i18n.changeLanguage("en");
    expect(allow("mcp_tool", ["once", "conversation"])).toBe("conversation");
  });

  it("a destructive tool's yes is for this time unless the person picks the conversation", async () => {
    await i18n.changeLanguage("en");
    expect(allow("destructive", ["once", "conversation"])).toBe("once");
    cleanup();
    const onConfirm = vi.fn();
    render(<ActionApprovalCard kind="mcp_tool" target="files/rm" detail='{"path": "/a"}' permKind="destructive"
      options={["once", "conversation"]} onConfirm={onConfirm} onCancel={vi.fn()} />);
    expect(screen.getByTestId("action-card")).toHaveAttribute("data-risky", "true");         // still the red card
    expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent(
      "In this conversation: all of this server’s tools that may delete or change things, even ones not used yet");
    fireEvent.click(screen.getByTestId("action-scope-conversation"));
    fireEvent.click(screen.getByTestId("action-allow"));
    expect(onConfirm).toHaveBeenCalledWith("conversation");
  });

  it("a destructive tool's card starts on the conversation where the server lists it first (Full access)", async () => {
    await i18n.changeLanguage("en");
    render(<ActionApprovalCard kind="mcp_tool" target="files/rm" detail='{"path": "/a"}' permKind="destructive"
      options={["conversation", "once"]} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    const choices = within(screen.getByTestId("action-scope")).getAllByRole("radio") as HTMLInputElement[];
    expect(choices.map((c) => [c.value, c.checked])).toEqual([["conversation", true], ["once", false]]);
    expect(choices[0].parentElement).toHaveTextContent("all of this server’s tools that may delete or change things");
    cleanup();
    expect(allow("destructive", ["conversation", "once"])).toBe("conversation");
  });

  it("its 'In this conversation' says it covers any use of the tool, with any arguments (⓪Plan's review)", async () => {
    await i18n.changeLanguage("en");
    render(<ActionApprovalCard kind="mcp_tool" target="files/write_file" detail='{"path": "/a"}' permKind="mcp_tool"
      options={["once", "conversation"]} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByTestId("action-scope-conversation").parentElement).toHaveTextContent(
      String(i18n.t("kit.scope.conversationFor", { label: String(i18n.t("kit.scope.anyToolUse")) })));
  });

  it("other kinds still start on their narrowest choice", async () => {
    await i18n.changeLanguage("en");
    expect(allow("app", ["task", "conversation", "always"], "Notes")).toBe("task");
  });
});
