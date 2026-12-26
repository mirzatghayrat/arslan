/**
 * SettingsShell: a search field, six tabs and one page with every setting on it (the mock the owner agreed to on
 * 2026-12-26; before that a side nav that showed one section at a time).
 *
 * `t` is a passthrough, so names render as their keys. The shell owns no setting: these tests give it rows of their own.
 */

import React from "react";
import { describe, it, expect, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string, o?: Record<string, unknown>) => (o ? `${key} ${JSON.stringify(o)}` : key) }),
}));

import SettingsShell from "../components/settings/SettingsShell";
import { AddLine, MoreSettings, OpenedAt, Segments, SettingRow } from "../components/settings/Row";
import { SETTINGS_SECTIONS, type SettingsSectionId } from "../components/settings/sectionRegistry";

const IDS: SettingsSectionId[] = ["general", "models", "abilities", "background", "memory", "connections"];

const CHILDREN: Partial<Record<SettingsSectionId, React.ReactNode>> = {
  general: <>
    <SettingRow testId="row-name" name="Your name"><input data-testid="field-name" defaultValue="" /></SettingRow>
    <MoreSettings testId="general-more">
      <SettingRow testId="row-spoken" name="Spoken language" />
      <SettingRow testId="row-raw" name="Raw data" full="Shows what each tool answered." changed />
    </MoreSettings>
  </>,
  models: <SettingRow testId="row-provider" name="Provider" />,
  abilities: <>
    <SettingRow testId="row-read" name="Read files" short="Reading only" full="Never changes a document." />
    <SettingRow testId="row-hidden" name="Belongs to a switch that is off" hidden />
  </>,
  background: <SettingRow testId="row-look" name="Look out" />,
  memory: <SettingRow testId="row-keep" name="Keep facts" />,
  connections: <SettingRow testId="row-phone" name="Phone" />,
};

const page = (props: Partial<React.ComponentProps<typeof SettingsShell>> = {}) => (
  <SettingsShell activeSection="models" onSectionChange={vi.fn()} foot={<p data-testid="foot">Version</p>} {...props}>{CHILDREN}</SettingsShell>
);
const type = (text: string) => userEvent.type(screen.getByTestId("settings-search"), text);
/** On the page as far as its own marks and its section's say (jsdom applies no stylesheet). */
const shown = (testId: string) => {
  const el = screen.getByTestId(testId);
  return !el.closest("[hidden]") && !el.closest("[data-miss]");
};

describe("SettingsShell", () => {
  it("has the six sections as tabs, one each, in the order of the page", () => {
    render(page());
    expect(SETTINGS_SECTIONS.map((s) => s.id)).toEqual(IDS);
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
    const tabs = screen.getAllByTestId(/^settings-nav-/);
    expect(tabs.map((b) => b.dataset.testid)).toEqual(IDS.map((id) => `settings-nav-${id}`));
    const sections = Array.from(document.querySelectorAll("[data-section]"));
    expect(sections.map((s) => (s as HTMLElement).dataset.testid)).toEqual(IDS.map((id) => `settings-${id}`));
  });

  it("shows every section at once, under its own heading, and the version line last", () => {
    render(page());
    for (const s of SETTINGS_SECTIONS) expect(screen.getByRole("heading", { level: 2, name: s.labelKey })).toBeInTheDocument();
    for (const id of ["row-name", "row-provider", "row-read", "row-look", "row-keep", "row-phone"]) expect(shown(id)).toBe(true);
    expect(screen.getByTestId("row-phone").compareDocumentPosition(screen.getByTestId("foot")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("a section that cannot be drawn says so in its place, and the other five stay usable", () => {
    const logged = vi.spyOn(console, "error").mockImplementation(() => {});
    const Broken = (): React.ReactNode => { throw new Error("made up"); };
    render(<SettingsShell activeSection="general" onSectionChange={vi.fn()} foot={<p data-testid="foot">Version</p>}>{{ ...CHILDREN, memory: <Broken /> }}</SettingsShell>);
    expect(screen.getByRole("alert")).toHaveTextContent("settingsPage.sectionBroken");
    expect(screen.getByTestId("settings-memory")).toContainElement(screen.getByRole("alert"));
    expect(screen.getByTestId("foot")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "settings.navMemoryPrivacy" })).toBeInTheDocument();
    for (const id of ["row-name", "row-provider", "row-read", "row-look", "row-phone"]) expect(shown(id)).toBe(true);
    logged.mockRestore();
  });

  it("marks the section on screen, and a tab's click asks for its section and brings it to the top", async () => {
    const onSectionChange = vi.fn();
    render(page({ onSectionChange }));
    expect(screen.getByTestId("settings-nav-models")).toHaveAttribute("aria-current", "page");
    expect(document.querySelectorAll('[aria-current="page"]')).toHaveLength(1);
    const box = screen.getByTestId("settings-content");
    box.scrollTo = vi.fn();
    Object.defineProperty(screen.getByTestId("settings-memory"), "offsetTop", { value: 640 });
    await userEvent.click(screen.getByTestId("settings-nav-memory"));
    expect(onSectionChange).toHaveBeenCalledWith("memory");
    expect(vi.mocked(box.scrollTo).mock.calls[0]?.[0] ?? { top: box.scrollTop }).toMatchObject({ top: 640 });
  });

  it("scrolling by hand moves the mark to the section that is on screen", () => {
    const onSectionChange = vi.fn();
    render(page({ activeSection: "general", onSectionChange }));
    IDS.forEach((id, i) => Object.defineProperty(screen.getByTestId(`settings-${id}`), "offsetTop", { value: i * 500 }));
    const box = screen.getByTestId("settings-content");
    fireEvent.wheel(box);
    box.scrollTop = 1010;
    fireEvent.scroll(box);
    expect(onSectionChange).toHaveBeenLastCalledWith("abilities");
  });

  it("has a way back", async () => {
    const onBack = vi.fn();
    render(page({ onBack }));
    await userEvent.click(screen.getByTestId("settings-back"));
    expect(onBack).toHaveBeenCalledOnce();
  });

  it("fills the window, and only the page under the search and the tabs scrolls", () => {
    const { container } = render(page());
    const root = container.firstElementChild as HTMLElement;
    expect(root.className).toMatch(/min-h-0/);
    const scrollers = Array.from(root.querySelectorAll("*")).filter((el) => /(^|\s)overflow-y-auto(\s|$)/.test(el.getAttribute("class") ?? ""));
    expect(scrollers).toEqual([screen.getByTestId("settings-content")]);
    expect(scrollers[0].contains(screen.getByTestId("settings-search"))).toBe(false);
    expect(scrollers[0].contains(screen.getByTestId("settings-nav-models"))).toBe(false);
  });
});

describe("the search", () => {
  it("shows the settings that match, by name, short line or whole explanation, and nothing else", async () => {
    render(page());
    await type("reading only");
    expect(["row-name", "row-provider", "row-read", "row-look"].filter(shown)).toEqual(["row-read"]);
    expect(document.querySelector('[aria-current="page"]')).toBeNull();
    await userEvent.clear(screen.getByTestId("settings-search"));
    await type("never changes a doc");
    expect(["row-name", "row-provider", "row-read", "row-look"].filter(shown)).toEqual(["row-read"]);
    await userEvent.clear(screen.getByTestId("settings-search"));
    expect(["row-name", "row-provider", "row-read", "row-look"].filter(shown)).toHaveLength(4);
  });

  it("finds what is folded away, and what belongs to a switch that is off", async () => {
    render(page());
    expect(shown("row-raw")).toBe(false);
    await type("raw data");
    expect(shown("row-raw")).toBe(true);
    expect(shown("row-spoken")).toBe(false);
    await userEvent.clear(screen.getByTestId("settings-search"));
    expect(shown("row-hidden")).toBe(false);
    await type("switch that is off");
    expect(shown("row-hidden")).toBe(true);
  });

  it("a section's own name shows the whole section", async () => {
    render(page());
    await type("navmemory");
    expect(shown("row-keep")).toBe(true);
    expect(shown("row-provider")).toBe(false);
  });

  it("starts at the top, wherever the page was, and gives the section back when the field is emptied", async () => {
    render(page({ activeSection: "memory" }));
    const box = screen.getByTestId("settings-content");
    Object.defineProperty(screen.getByTestId("settings-memory"), "offsetTop", { value: 640 });
    box.scrollTop = 640;
    await type("read");
    expect(box.scrollTop).toBe(0);
    await userEvent.clear(screen.getByTestId("settings-search"));
    expect(box.scrollTop).toBe(640);
  });

  it("finds the last line by its own words, not by what it unfolds", async () => {
    render(page({ foot: <div data-testid="foot"><p data-foot="">Arslan 1.2.3</p><p hidden>notes about apples</p></div> }));
    await type("1.2.3");
    expect(shown("foot")).toBe(true);
    expect(screen.queryByTestId("settings-search-empty")).toBeNull();
    await userEvent.clear(screen.getByTestId("settings-search"));
    await type("apples");
    expect(shown("foot")).toBe(false);
    expect(screen.getByTestId("settings-search-empty")).toBeInTheDocument();
  });

  it("says so when nothing matches; Escape empties the field and nothing else", async () => {
    const outer = vi.fn();
    render(<div onKeyDown={outer}>{page()}</div>);
    await type("zzzzz");
    expect(screen.getByTestId("settings-search-empty")).toBeInTheDocument();
    outer.mockClear();
    await userEvent.keyboard("{Escape}");
    expect(screen.getByTestId("settings-search")).toHaveValue("");
    expect(outer).not.toHaveBeenCalled();
    expect(screen.queryByTestId("settings-search-empty")).toBeNull();
  });

  it("keeps what was half typed in a field while something else is searched", async () => {
    render(page());
    const field = screen.getByTestId("field-name");
    await userEvent.type(field, "Al");
    await type("phone");
    expect(shown("row-name")).toBe(false);
    await userEvent.clear(screen.getByTestId("settings-search"));
    expect(screen.getByTestId("field-name")).toBe(field);
    expect(field).toHaveValue("Al");
  });
});

describe("the rows", () => {
  it("the fold says how many it holds and how many differ from their default, and opens on a click", async () => {
    render(page());
    const more = screen.getByTestId("general-more");
    expect(more).toHaveTextContent('settingsPage.moreChanged {"count":2,"changed":1}');
    expect(more).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(more);
    expect(shown("row-spoken")).toBe(true);
  });

  it("the whole explanation opens under its row and closes again", async () => {
    render(page());
    const text = screen.getByText("Never changes a document.");
    expect(text).not.toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "settingsPage.explain Read files" }));
    expect(text).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "settingsPage.collapse Read files" }));
    expect(text).not.toBeVisible();
  });

  it("a fold opens by itself for a link that names one of its rows, and for a row nothing works without", () => {
    const { unmount } = render(<OpenedAt.Provider value="inside"><MoreSettings testId="m"><SettingRow id="inside" testId="r" name="Inside" /></MoreSettings></OpenedAt.Provider>);
    expect(shown("r")).toBe(true);
    expect(screen.getByTestId("r")).toHaveAttribute("data-highlighted", "true");
    unmount();
    render(<MoreSettings testId="m"><SettingRow needed testId="r" name="Inside" /></MoreSettings>);
    expect(shown("r")).toBe(true);
  });

  it("Return adds what was typed, but not the letters an input method is still turning into a word", () => {
    const onAdd = vi.fn();
    render(<AddLine testId="a" value="ka" onValue={vi.fn()} onAdd={onAdd} label="l" placeholder="p" add="Add" />);
    const field = screen.getByTestId("a-input");
    fireEvent.keyDown(field, { key: "Enter", isComposing: true });
    fireEvent.keyDown(field, { key: "Enter", keyCode: 229 });
    expect(onAdd).not.toHaveBeenCalled();
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onAdd).toHaveBeenCalledOnce();
  });

  it("a few choices are one stop for Tab, and the arrows choose the next, round the ends", () => {
    const Pick = () => {
      const [value, setValue] = React.useState("b");
      return <Segments label="Pick" value={value} onChange={setValue} options={["a", "b", "c"].map((v) => ({ value: v, label: v }))} />;
    };
    render(<Pick />);
    const at = (name: string) => screen.getByRole("radio", { name });
    expect(["a", "b", "c"].map((n) => at(n).tabIndex)).toEqual([-1, 0, -1]);
    fireEvent.keyDown(at("b"), { key: "ArrowRight" });
    expect(at("c")).toBeChecked();
    expect(at("c")).toHaveFocus();
    fireEvent.keyDown(at("c"), { key: "ArrowDown" });
    expect(at("a")).toBeChecked();
    fireEvent.keyDown(at("a"), { key: "ArrowLeft" });
    expect(at("c")).toBeChecked();
  });

  it("a warning is said on the row, not behind Details", () => {
    render(<SettingRow name="Sandbox" short="calm words" warning="It is off" full="long" />);
    expect(screen.getByText("It is off")).toBeVisible();
    expect(screen.queryByText("calm words")).toBeNull();
  });
});
