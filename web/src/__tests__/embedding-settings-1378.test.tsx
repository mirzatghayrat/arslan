import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("../hooks/useBrainTree", () => ({ useBrainTree: () => ({ branches: [], loading: false, error: null, refresh: vi.fn() }) }));
vi.mock("../components/brain/NoteEditor", () => ({ default: () => null }));

import { api } from "../api/client";
import type { EmbeddingStatus } from "../api/client.types";
import EmbeddingSettings from "../components/EmbeddingSettings";
import Materials from "../components/companion/Materials";

const status = (local: string, model: string | null = null): EmbeddingStatus => ({
  model, embedded: 0, pending: model ? 3 : 0, total: 3,
  reindex: { running: false, done: 0, total: 0, error: null }, local_model: { status: local, error: null } });

describe("semantic search in Settings (#1378)", () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it("shows nothing where the local model can't run", async () => {
    const asked = vi.spyOn(api, "embeddingStatus").mockResolvedValue(status("unavailable"));
    const { container } = render(<EmbeddingSettings />);
    await waitFor(() => expect(asked).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });

  it("offers the download, and no choice of a provider", async () => {
    vi.spyOn(api, "embeddingStatus").mockResolvedValue(status("absent"));
    render(<EmbeddingSettings />);
    expect(await screen.findByText("settings.embeddingDownload")).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByText("settings.embeddingReindex")).toBeNull();
  });

  it("offers the reindex once the model is there", async () => {
    vi.spyOn(api, "embeddingStatus").mockResolvedValue(status("ready", "local:multilingual-e5-small"));
    render(<EmbeddingSettings />);
    expect(await screen.findByText("settings.embeddingReindex")).toBeInTheDocument();
    expect(screen.queryByText("settings.embeddingDownload")).toBeNull();
  });
});

it("says where he adds a file that pictures and scans go to the model", () => {
  render(<Materials />);
  expect(screen.getByTestId("materials-pictures")).toHaveTextContent("feed.image_goes_to_model");
});
