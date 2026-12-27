/** v0.1.66 (memory merge): Materials keeps the graph's content search (the user's choice), and its empty state no
 *  longer promises a graph. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("react-i18next", () => {
  const t = (key: string, o?: Record<string, unknown>) => (o && "count" in o ? `${key}:${o.count}` : key);
  return { useTranslation: () => ({ t, i18n: { resolvedLanguage: "en" } }) };
});

import Materials from "../components/companion/Materials";
import { api } from "../api/client";
import en from "../locales/en.json";
import zh from "../locales/zh.json";
import ja from "../locales/ja.json";
import es from "../locales/es.json";
import de from "../locales/de.json";
import fr from "../locales/fr.json";

const leaf = (kind: string, ref: string, label: string) => ({ kind, ref, label, provenance: null, confidence: null,
  usage_count: 0, last_used_at: null, last_used_ref: null, value: 1 });
const HANDBOOK = leaf("material", "material:coll:3:handbook.pdf", "handbook.pdf");

beforeEach(() => {
  vi.spyOn(api, "getBrainTree").mockResolvedValue({ branches: [{ kind: "material", label: "m", children: [HANDBOOK] }] } as never);
  vi.spyOn(api, "getBrainEntry").mockResolvedValue({ kind: "material", ref: HANDBOOK.ref, label: "handbook.pdf",
    provenance: "fed", confidence: null, excerpt: "The crypto_salt…", usage_count: 0, last_used_at: null, last_used_ref: null } as never);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("says where he adds a file what of it goes to the model", () => {
  render(<Materials />);
  expect(screen.getByTestId("materials-pictures")).toHaveTextContent("feed.image_goes_to_model");
});

it("a scan stands under its own name, listed and found; the stored name is the hover text", async () => {
  const SCAN = leaf("material", "material:coll:3:[OCR:scan.pdf]", "[OCR:scan.pdf]");
  vi.spyOn(api, "getBrainTree").mockResolvedValue({ branches: [{ kind: "material", label: "m", children: [SCAN] }] } as never);
  vi.spyOn(api, "searchMaterials").mockResolvedValue({ query: "salt", truncated: false,
    results: [{ kind: "material", ref: SCAN.ref, title: SCAN.label, snippet: "" }] });
  render(<Materials />);
  expect(await screen.findByText("scan.pdf")).toHaveAttribute("title", "[OCR:scan.pdf]");
  fireEvent.change(screen.getByTestId("materials-search"), { target: { value: "salt" } });
  fireEvent.keyDown(screen.getByTestId("materials-search"), { key: "Enter" });
  await screen.findByTestId("materials-found");
  expect(screen.getByText("scan.pdf")).toHaveAttribute("title", "[OCR:scan.pdf]");
});

describe("Materials' content search", () => {
  it("typing filters by name; Enter searches the text, says so, and opens a hit", async () => {
    const search = vi.spyOn(api, "searchMaterials").mockResolvedValue({ query: "salt", truncated: true,
      results: [{ kind: "material", ref: HANDBOOK.ref, title: "handbook.pdf", snippet: "The crypto_salt is rotated" }] });
    render(<Materials />);
    await screen.findByText("handbook.pdf");
    const box = screen.getByTestId("materials-search");
    fireEvent.change(box, { target: { value: "salt" } });
    expect(screen.getByText("brain.materials_search_hint_local")).toBeInTheDocument();
    expect(screen.queryByText("handbook.pdf")).toBeNull();                 // the name filter: no name has "salt"
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(search).toHaveBeenCalledWith("salt"));
    const found = await screen.findByTestId("materials-found");
    expect(found).toHaveTextContent("brain.materials_search_hits:1");
    expect(found).toHaveTextContent("brain.materials_search_word");         // which pipeline ran, never a score
    expect(found).toHaveTextContent("brain.materials_search_truncated");
    expect(found).toHaveTextContent("The crypto_salt is rotated");
    expect(screen.getByText("brain.materials_search_hint_content")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("materials-hit"));
    expect(await screen.findByTestId("brain-entry-detail")).toBeInTheDocument();
    expect(api.getBrainEntry).toHaveBeenCalledWith("material", HANDBOOK.ref);
  });

  it("a failed search says so instead of looking like no match", async () => {
    vi.spyOn(api, "searchMaterials").mockRejectedValue(new Error("offline"));
    render(<Materials />);
    await screen.findByText("handbook.pdf");
    fireEvent.change(screen.getByTestId("materials-search"), { target: { value: "salt" } });
    fireEvent.keyDown(screen.getByTestId("materials-search"), { key: "Enter" });
    expect(await screen.findByRole("alert")).toHaveTextContent("offline");
    expect(screen.queryByText("brain.materials_search_none")).toBeNull();
  });
});

describe("Materials' empty state", () => {
  it("names what to do here, and promises no graph, in every language", async () => {
    vi.spyOn(api, "getBrainTree").mockResolvedValue({ branches: [] } as never);
    render(<Materials />);
    expect(await screen.findByTestId("materials-empty")).toHaveTextContent("brain.materials_empty");
    for (const messages of [en, zh, ja, es, de, fr]) {
      const text = (messages as { brain: Record<string, string> }).brain.materials_empty;
      expect(text.trim()).not.toBe("");
      expect(text).not.toMatch(/graph|图|グラフ|grafo|Graph|graphe/i);
      expect((messages as { brain: Record<string, string> }).brain.graph_empty_body).toBeUndefined();
    }
  });
});
