/**
 * The composer's model + mode label and the new model popover: which rows, what is requested and when, the price line
 * that follows hover and focus, the "All" layer, keyboard alone, and no popover cut in a narrow window.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: "en", language: "en" } }),
}));
const { client, conv, modeApi } = vi.hoisted(() => ({
  client: { fetchProviderModels: vi.fn(), updateProviderConfig: vi.fn() },
  conv: { get: vi.fn(), set: vi.fn(), clear: vi.fn() },
  modeApi: { get: vi.fn(), set: vi.fn(), start: vi.fn() },
}));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), ...client }));
vi.mock("../api/conversationModel", () => ({ conversationModelApi: conv }));
vi.mock("../api/permissionMode", () => ({ permissionModeApi: modeApi }));

import type { ModelInfo, ProviderConfig } from "../api/client.types";
import { useArslanStore, initialArslanState } from "../stores/arslanStore";
import ConversationModelChip, { _resetChipCatalogs } from "../components/models/ConversationModelChip";
import { popoverRows } from "../components/models/ModelPopover";
import { loadFavourites } from "../components/models/ModelPicker";
import PermissionModePill from "../components/modes/PermissionModePill";
import { usePermissionMode } from "../components/modes/usePermissionMode";

const cfg = (id: number, provider: string, model: string, extra: Partial<ProviderConfig> = {}) =>
  ({ id, label: provider, provider, model, is_primary: id === 1, ...extra }) as ProviderConfig;
const m = (id: string, extra: Partial<ModelInfo> = {}) =>
  ({ id, display_name: null, context_window: 128000, capabilities: ["tools"], source: "api", ...extra }) as ModelInfo;
const configs = [cfg(1, "deepseek", "deepseek-chat"), cfg(2, "openrouter", "openai/gpt-4o-mini"), cfg(3, "kimi", "kimi-k2")];
const CATALOGS: Record<number, ModelInfo[]> = {
  1: [m("deepseek-chat")],
  2: [m("openai/gpt-4o-mini", { price_in: 0.15, price_out: 0.6 }), m("anthropic/claude-sonnet-4.5", { price_in: 3, price_out: 15 })],
  3: [m("kimi-k2"), m("kimi-k2-turbo")],
};
const price = () => screen.getByTestId("model-price-line").textContent;
const rowIds = () => Array.from(document.querySelectorAll("[data-testid='model-popover'] [data-testid^='model-row-']"))
  .map((e) => e.getAttribute("data-testid")!.replace("model-row-", ""));

function Label({ below = false }: { below?: boolean }) {
  const pm = usePermissionMode("c1");
  return <ConversationModelChip bare below={below} conversationId="c1" configs={configs} llmProviders={[]} onSetDefault={() => {}}
    mode={<PermissionModePill bare pm={pm} />} />;
}

beforeEach(() => {
  localStorage.clear();
  _resetChipCatalogs();
  useArslanStore.setState(initialArslanState(), true);
  client.fetchProviderModels.mockImplementation(async (id: number) => ({ models: CATALOGS[id] ?? [] }));
  conv.get.mockResolvedValue({ choice: null });
  conv.set.mockImplementation(async (_c: string, id: number, model: string) => ({ choice: { config_id: id, model } }));
  modeApi.get.mockResolvedValue({ own: null, chosen: "ask_risky", mode: "ask_risky", fallback: "", previous: null });
  modeApi.set.mockImplementation(async (_c: string, mode: string) => ({ own: mode, chosen: mode, mode, fallback: "", previous: null }));
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("which rows", () => {
  it("the current model first, then favourites, then each provider's own model; never more than six", () => {
    const many = Array.from({ length: 8 }, (_, i) => cfg(i + 1, `p${i + 1}`, `own-${i + 1}`));
    const ids = (rows: ReturnType<typeof popoverRows>) => rows.map((r) => `${r.choice.configId}:${r.choice.model}${r.fill ? "~" : ""}`);
    expect(ids(popoverRows(many, { configId: 3, model: "own-3" }, ["5::fav-a", "2::fav-b"]))).toEqual(
      ["3:own-3", "5:fav-a", "2:fav-b", "1:own-1~", "2:own-2~", "4:own-4~"]);
    // A favourite takes a fill-in's place; the current model is always there even beyond the favourites.
    expect(ids(popoverRows(many, { configId: 8, model: "x" }, ["1::a", "2::b", "3::c", "4::d", "5::e", "6::f"]))).toEqual(
      ["8:x", "1:a", "2:b", "3:c", "4:d", "5:e"]);
    // Fewer available means fewer rows; a favourite of a removed provider is skipped; duplicates once.
    expect(ids(popoverRows([many[0]], { configId: 1, model: "own-1" }, ["9::gone", "1::own-1"]))).toEqual(["1:own-1"]);
  });

  it("fill-ins carry no star and are not stored; starring the current model stores it", async () => {
    render(<Label />);
    fireEvent.click(screen.getByTestId("model-chip"));
    expect(rowIds()).toEqual(["1-deepseek-chat", "2-openai/gpt-4o-mini", "3-kimi-k2"]);
    expect(within(screen.getByTestId("model-row-1-deepseek-chat")).getAllByRole("button", { name: "models.star" })).toHaveLength(1);
    expect(within(screen.getByTestId("model-row-2-openai/gpt-4o-mini")).queryByRole("button", { name: "models.star" })).toBeNull();
    expect(loadFavourites()).toEqual([]);
    fireEvent.click(within(screen.getByTestId("model-row-1-deepseek-chat")).getByRole("button", { name: "models.star" }));
    expect(loadFavourites()).toEqual(["1::deepseek-chat"]);
  });
});

describe("what is requested, and when", () => {
  it("nothing for the other providers before the popover opens; then each shown provider once, however often it opens", async () => {
    render(<Label />);
    await act(async () => {});
    expect(client.fetchProviderModels).not.toHaveBeenCalledWith(2);
    expect(client.fetchProviderModels).not.toHaveBeenCalledWith(3);
    fireEvent.click(screen.getByTestId("model-chip"));
    await act(async () => {});
    fireEvent.click(screen.getByTestId("model-all"));        // the layer reuses the same answers
    fireEvent.click(screen.getByTestId("model-all-2"));
    await act(async () => {});
    fireEvent.click(screen.getByTestId("model-chip")); fireEvent.click(screen.getByTestId("model-chip"));
    await act(async () => {});
    for (const id of [1, 2, 3]) expect(client.fetchProviderModels.mock.calls.filter((c) => c[0] === id)).toHaveLength(1);
  });

  it("a failed catalog leaves the price line empty, shows no error, and picking still works", async () => {
    client.fetchProviderModels.mockImplementation(async (id: number) => { if (id === 2) throw new Error("boom"); return { models: CATALOGS[id] }; });
    render(<Label />);
    fireEvent.click(screen.getByTestId("model-chip"));
    const row = screen.getByTestId("model-row-2-openai/gpt-4o-mini");
    await userEvent.hover(within(row).getAllByRole("menuitemradio")[0]);
    await act(async () => {});
    expect(price()).toBe("");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("model-popover").textContent).not.toContain("models.failedToLoad");
    await act(async () => { fireEvent.click(within(row).getAllByRole("menuitemradio")[0]); });
    expect(conv.set).toHaveBeenCalledWith("c1", 2, "openai/gpt-4o-mini");
  });
});

describe("the price line", () => {
  it("follows hover and keyboard focus, real prices only; empty while loading", async () => {
    localStorage.setItem("arslan.model.favourites.v1", JSON.stringify(["2::anthropic/claude-sonnet-4.5"]));
    let release!: () => void;
    client.fetchProviderModels.mockImplementation(async (id: number) => { await new Promise<void>((r) => { if (id === 2) release = r; else r(); }); return { models: CATALOGS[id] }; });
    render(<Label />);
    fireEvent.click(screen.getByTestId("model-chip"));
    await act(async () => {});
    const sonnet = within(screen.getByTestId("model-row-2-anthropic/claude-sonnet-4.5")).getByRole("menuitemradio");
    fireEvent.mouseEnter(sonnet);
    expect(price()).toBe("");                                   // still loading: no placeholder
    await act(async () => { release(); });
    expect(price()).toBe('models.priceLine:{"input":"$3","output":"$15"}');
    fireEvent.mouseLeave(sonnet.parentElement!);
    expect(price()).toBe("");                                   // the current model has no price in this catalog
    act(() => within(screen.getByTestId("model-row-2-openai/gpt-4o-mini")).getByRole("menuitemradio").focus());
    expect(price()).toBe('models.priceLine:{"input":"$0.15","output":"$0.6"}');
  });
});

describe("the layer", () => {
  it("All N opens the full list with a way back; the count is shown once every catalog is known", async () => {
    render(<Label />);
    fireEvent.click(screen.getByTestId("model-chip"));
    expect(screen.getByTestId("model-all").textContent).toBe("models.allPlain");
    await waitFor(() => expect(screen.getByTestId("model-all").textContent).toBe('models.allN:{"count":5}'));
    fireEvent.click(screen.getByTestId("model-all"));
    expect(screen.getByTestId("model-search")).toBeTruthy();
    fireEvent.click(screen.getByTestId("model-back"));
    expect(screen.getByTestId("model-popover")).toBeTruthy();
  });
});

describe("keyboard alone", () => {
  it("picks a model: open, arrows, Enter, and focus returns to the label", async () => {
    const user = userEvent.setup();
    render(<Label />);
    const chip = screen.getByTestId("model-chip");
    chip.focus();
    await user.keyboard("{Enter}");
    const first = within(screen.getByTestId("model-row-1-deepseek-chat")).getByRole("menuitemradio");
    expect(document.activeElement).toBe(first);
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(within(screen.getByTestId("model-row-2-openai/gpt-4o-mini")).getByRole("menuitemradio"));
    expect(price()).toContain("0.15");
    expect(conv.set).not.toHaveBeenCalled();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(conv.set).toHaveBeenCalledWith("c1", 2, "openai/gpt-4o-mini"));
    expect(screen.queryByTestId("model-popover")).toBeNull();
    expect(document.activeElement).toBe(chip);
  });

  it("the arrows reach All, and Enter opens the full list with the search focused", async () => {
    const user = userEvent.setup();
    render(<Label />);
    screen.getByTestId("model-chip").focus();
    await user.keyboard("{Enter}{ArrowUp}");                     // wraps from the first row to the last item
    expect(document.activeElement).toBe(screen.getByTestId("model-all"));
    await user.keyboard("{Enter}");
    expect(document.activeElement).toBe(screen.getByTestId("model-search"));
  });

  it("Escape closes the popover and focus returns", async () => {
    const user = userEvent.setup();
    render(<Label />);
    const chip = screen.getByTestId("model-chip");
    chip.focus();
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("model-popover")).toBeTruthy();
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("model-popover")).toBeNull();
    expect(document.activeElement).toBe(chip);
  });

  it("switches mode: only Enter on a row sends it; Escape sends nothing and focus returns", async () => {
    const user = userEvent.setup();
    render(<Label />);
    const pill = await screen.findByTestId("permission-mode-pill");
    await waitFor(() => expect(pill.textContent).toContain("modes.askRisky"));
    pill.focus();
    await user.keyboard("{Enter}");
    expect(within(screen.getByRole("menu")).getAllByRole("menuitemradio")).toHaveLength(3);
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(modeApi.set).not.toHaveBeenCalled();
    await user.keyboard("{Escape}");
    expect(modeApi.set).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(pill);
    await user.keyboard("{Enter}{ArrowDown}{ArrowDown}");        // Plan, Ask when risky (current), Full access
    await user.keyboard("{Enter}");
    await waitFor(() => expect(modeApi.set).toHaveBeenCalledWith("c1", "full_access"));
    expect(document.activeElement).toBe(pill);
  });
});

describe("one label, and never cut in a narrow window", () => {
  const rect = (left: number, width = 100) => ({ top: 700, bottom: 728, left, right: left + width, width, height: 28, x: left, y: 700, toJSON: () => ({}) });
  const at = (el: HTMLElement, left: number) => vi.spyOn(el, "getBoundingClientRect").mockReturnValue(rect(left));
  const width = window.innerWidth, height = window.innerHeight;
  const size = (w: number, h: number) => { Object.defineProperty(window, "innerWidth", { configurable: true, value: w }); Object.defineProperty(window, "innerHeight", { configurable: true, value: h }); };
  afterEach(() => size(width, height));

  it("model and mode share one label, the mode's name always visible", async () => {
    render(<Label />);
    const label = screen.getByTestId("composer-label");
    expect(label.contains(screen.getByTestId("model-chip"))).toBe(true);
    expect(label.contains(await screen.findByTestId("permission-mode-pill"))).toBe(true);
    await waitFor(() => expect(screen.getByTestId("permission-mode-pill").textContent).toContain("modes.askRisky"));
  });

  it("the mode menu at 820 px is moved in from the right edge", async () => {
    size(820, 900);
    render(<Label />);
    const pill = await screen.findByTestId("permission-mode-pill");
    at(pill, 700);
    fireEvent.click(pill);
    const menu = screen.getByRole("menu");
    expect(menu.style.left).toBe("-212px");                     // 700 + 320 - (820 - 12)
    expect(menu.className).toContain("max-w-[calc(100vw-24px)]");
  });

  it("the model popover and its layer are moved in too, and the layer is wider", () => {
    size(820, 900);
    render(<Label />);
    const chip = screen.getByTestId("model-chip");
    at(chip, 500);
    fireEvent.click(chip);
    expect(screen.getByRole("dialog").style.left).toBe("-72px");   // 500 + 380 - 808
    fireEvent.click(screen.getByTestId("model-all"));
    expect(screen.getByRole("dialog").style.left).toBe("-148px");  // 500 + 456 - 808
  });
});
