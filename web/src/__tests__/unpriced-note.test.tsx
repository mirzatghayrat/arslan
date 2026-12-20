import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: "en" } }) }));
const { client } = vi.hoisted(() => ({ client: { request: vi.fn(), fetchProviderModels: vi.fn() } }));
vi.mock("../api/client", async (orig) => ({ ...(await orig<object>()), ...client }));

import type { ProviderConfig } from "../api/client.types";
import ModelPicker from "../components/models/ModelPicker";
import ModelPopover from "../components/models/ModelPopover";
import UnpricedNote, { _resetUnpricedAnswers } from "../components/models/UnpricedNote";

const cfg = { id: 1, label: "", provider: "custom", model: "mystery-9", base_url: "", api_key: "", is_primary: true } as ProviderConfig;

beforeEach(() => {
  _resetUnpricedAnswers();
  client.fetchProviderModels.mockResolvedValue({ models: [] });
  // The server's answer: only the unknown name has no price.
  client.request.mockImplementation(async (path: string) => ({ unpriced: path.includes("model=mystery-9") }));
});
afterEach(cleanup);

describe("the unpriced-model line", () => {
  it("shows by a model the server says has no price, and not by a priced one", async () => {
    const { rerender } = render(<UnpricedNote provider="custom" model="mystery-9" />);
    expect(await screen.findByTestId("model-unpriced")).toHaveTextContent("models.unpriced");
    rerender(<UnpricedNote provider="anthropic" model="claude-sonnet-5" />);
    await waitFor(() => expect(screen.queryByTestId("model-unpriced")).toBeNull());
  });

  it("shows in the model picker for the selected model only", async () => {
    render(<ModelPicker configs={[cfg]} current={{ configId: 1, model: "mystery-9" }} need={null} onPick={() => {}} label={(c) => c.provider} />);
    expect(await screen.findByTestId("model-unpriced")).toBeInTheDocument();
    cleanup();
    render(<ModelPicker configs={[cfg]} current={{ configId: 1, model: "claude-sonnet-5" }} need={null} onPick={() => {}} label={(c) => c.provider} />);
    await waitFor(() => expect(client.request).toHaveBeenCalledWith(expect.stringContaining("model=claude-sonnet-5")));
    expect(screen.queryByTestId("model-unpriced")).toBeNull();
  });

  it("shows in the main popover once the server has answered, from the same one source; not when it can't answer", async () => {
    const popover = () => <ModelPopover configs={[cfg]} current={{ configId: 1, model: "mystery-9" }} need={null} onPick={() => {}} label={(c) => c.provider}
      onAll={() => {}} menuRef={{ current: null }} onMenuKeyDown={() => {}} />;
    let answer!: (v: { unpriced: boolean }) => void;
    client.request.mockImplementationOnce(() => new Promise((r) => { answer = r; }));
    render(popover());
    await waitFor(() => expect(client.request).toHaveBeenCalledWith("/settings/model-unpriced?provider=custom&model=mystery-9"));
    expect(screen.queryByTestId("model-unpriced")).toBeNull();           // not while the answer is unknown
    await act(async () => { answer({ unpriced: true }); });
    expect(screen.getByTestId("model-unpriced")).toBeInTheDocument();
    cleanup(); _resetUnpricedAnswers();
    client.request.mockReset();
    client.request.mockRejectedValue(new Error("offline"));
    render(popover());
    await waitFor(() => expect(client.request).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByTestId("model-unpriced")).toBeNull();           // not after a failure either
  });

  it("every language has the text, and it says the spend isn't shown", async () => {
    const { modelsMessages } = await import("../locales/models");
    const text = (lang: "en" | "zh" | "ja" | "es" | "de" | "fr") => (modelsMessages[lang] as Record<string, string>).unpriced;
    expect(text("en")).toBe("This model has no known price, so its spend isn't shown.");
    expect(text("zh")).toBe("这个模型没有价格，花费不显示");
    const seen = new Set<string>();
    for (const lang of ["ja", "es", "de", "fr"] as const) { expect(text(lang).length).toBeGreaterThan(15); seen.add(text(lang)); }
    expect(seen.size).toBe(4);
  });
});
