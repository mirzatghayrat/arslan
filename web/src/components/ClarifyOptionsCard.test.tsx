import { render, screen, fireEvent } from "@testing-library/react";
import { describe, test, expect, vi } from "vitest";
import ClarifyOptionsCard from "./ClarifyOptionsCard";
import "../i18n";

const OPTIONS = [
  { label: "先出大纲", hint: "快速对齐结构" },
  { label: "直接生成整页 HTML", hint: "暗色磨砂玻璃风格" },
];

describe("ClarifyOptionsCard (PA-3)", () => {
  test("renders question + options with hints; a click fires onPick with the label", () => {
    const onPick = vi.fn();
    render(
      <ClarifyOptionsCard
        question="接下来往哪个方向推进?"
        options={OPTIONS}
        onPick={onPick}
      />,
    );
    expect(screen.getByText("接下来往哪个方向推进?")).toBeInTheDocument();
    expect(screen.getByText("先出大纲")).toBeInTheDocument();
    expect(screen.getByText("快速对齐结构")).toBeInTheDocument();
    expect(screen.getByText("暗色磨砂玻璃风格")).toBeInTheDocument();

    const buttons = screen.getAllByTestId("clarify-option");
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[1]);
    expect(onPick).toHaveBeenCalledWith("直接生成整页 HTML");
  });

  test("answered: one line with the question, nothing left to press", () => {
    const onPick = vi.fn();
    const { rerender } = render(<ClarifyOptionsCard question="选一个方向" options={OPTIONS} onPick={onPick} />);
    fireEvent.click(screen.getAllByTestId("clarify-option")[0]);
    rerender(<ClarifyOptionsCard question="选一个方向" options={OPTIONS} answered onPick={onPick} />);
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("选一个方向")).toBeInTheDocument();
    expect(screen.getByTestId("clarify-answered")).toHaveTextContent("先出大纲");
    expect(onPick).toHaveBeenCalledTimes(1);
  });

  test("answered before it was drawn here: it says a choice was sent, not which", () => {
    render(<ClarifyOptionsCard question="选一个方向" options={OPTIONS} answered onPick={vi.fn()} />);
    expect(screen.getByTestId("clarify-answered").textContent).toBeTruthy();
    expect(screen.getByTestId("clarify-answered")).not.toHaveTextContent("先出大纲");
  });

  test("own words are sent trimmed; blank ones, and an Enter that ends a composition, are not", () => {
    const onPick = vi.fn();
    render(<ClarifyOptionsCard question="选一个方向" options={OPTIONS} onPick={onPick} />);
    const own = screen.getByTestId("clarify-own");
    expect(screen.queryByTestId("clarify-own-send")).toBeNull();
    fireEvent.change(own, { target: { value: "   " } });
    fireEvent.submit(own);
    expect(onPick).not.toHaveBeenCalled();
    fireEvent.change(own, { target: { value: " 两个都要 " } });
    expect(fireEvent.keyDown(own, { key: "Enter", isComposing: true })).toBe(false);     // held back, so the form is not submitted
    expect(fireEvent.keyDown(own, { key: "Enter" })).toBe(true);
    fireEvent.click(screen.getByTestId("clarify-own-send"));
    expect(onPick.mock.calls.map(([text]) => text)).toEqual(["两个都要"]);
  });

  test("a letter answers from inside the card only, never while typing or with a modifier", () => {
    const onPick = vi.fn();
    render(<ClarifyOptionsCard question="选一个方向" options={OPTIONS} onPick={onPick} />);
    fireEvent.keyDown(document.body, { key: "b" });
    fireEvent.keyDown(screen.getByTestId("clarify-own"), { key: "b" });
    fireEvent.keyDown(screen.getAllByTestId("clarify-option")[0], { key: "b", metaKey: true });
    fireEvent.keyDown(screen.getAllByTestId("clarify-option")[0], { key: "c" });
    expect(onPick).not.toHaveBeenCalled();
    fireEvent.keyDown(screen.getAllByTestId("clarify-option")[0], { key: "b" });
    expect(onPick.mock.calls).toEqual([["直接生成整页 HTML"]]);
  });
});
