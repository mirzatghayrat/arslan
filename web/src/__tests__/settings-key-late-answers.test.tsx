/**
 * Settings › Models: answers that come late, and changes from elsewhere. The real list runs against a small made-up server
 * whose requests can be held and let through in any order. What has to hold: a key that was given up is not saved, a key
 * goes to no address nobody pressed for, page and server agree, and "Works" is said only about what was asked.
 */
import React, { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, act, fireEvent, render, screen } from "@testing-library/react";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { changeLanguage: vi.fn() } }),
  initReactI18next: { type: "3rdParty", init: vi.fn() },
}));
vi.mock("../stores/authStore", () => ({ useAuthStore: { getState: () => ({ token: null }) } }));

interface Row { id: number; provider: string; model: string; base_url: string; api_key: string; last_health: string | null; is_primary: boolean }
interface Sent { key: string; address: string; model: string; via: string }
interface Held { kind: string; go: () => void; fail: (why?: string) => void }
const S = vi.hoisted(() => ({
  rows: new Map<number, Row>(), sends: [] as Sent[], held: [] as Held[], hold: new Set<string>(), puts: [] as Record<string, unknown>[],
  answer: (_: Sent): { ok: boolean; error?: string; code?: string; latency_ms?: number } => ({ ok: true, latency_ms: 5 }),
  models: async (_: string): Promise<{ error: string | null }> => ({ error: null }),
}));
vi.mock("../api/client", () => {
  const call = <T,>(kind: string, end: () => T) => new Promise<T>((resolve, reject) => {
    const go = () => { try { resolve(end()); } catch (e) { reject(e); } };
    if (S.hold.has(kind)) S.held.push({ kind, go, fail: (why = "500") => reject(new Error(why)) });
    else queueMicrotask(go);
  });
  const row = (id: number) => { const r = S.rows.get(id); if (!r) throw new Error("404"); return r; };
  const mask = (key: string) => (key ? `sk-...${key.slice(-4)}` : "");
  const shown = (r: Row) => ({ ...r, label: r.provider, api_key: mask(r.api_key), key_status: r.api_key ? "set" : "unset", last_health_at: null, last_health_detail: null });
  const ask = (hold: string, sent: Sent, then = () => {}) => {
    S.sends.push(sent);
    return call(hold, () => { then(); return S.answer(sent); });
  };
  const noModels = { models: [], fetched_at: null, stale: false, error: null, source: "static" };
  return {
    listProviderConfigs: () => call("list", () => [...S.rows.values()].map(shown)),
    updateProviderConfig: (id: number, patch: Record<string, unknown>) => {
      S.puts.push(patch);
      return call(Object.keys(patch)[0], () => {
        const key = String(patch.api_key ?? "");
        if (/^sk-\.\.\..{4}$/.test(key) && key !== mask(row(id).api_key)) throw new Error("422");
        return shown(Object.assign(row(id), patch, { last_health: null }));
      });
    },
    testLlm: (b: { model: string; base_url?: string; api_key: string }) =>
      ask("check", { key: b.api_key, address: b.base_url ?? "", model: b.model, via: "typed" }),
    tryProviderAddress: (id: number, b: { base_url: string; model: string }) =>
      ask("check", { key: row(id).api_key, address: b.base_url, model: b.model, via: "address" }),
    testProviderConfig: (id: number) => {
      const asked = { ...row(id) };
      const sent = { key: asked.api_key, address: asked.base_url, model: asked.model, via: "saved" };
      return ask("saved", sent, () => {
        const now = S.rows.get(id);
        const same = now && (["provider", "api_key", "base_url", "model"] as const).every((k) => now[k] === asked[k]);
        if (same) now.last_health = S.answer(sent).ok ? "ok" : "failed";
      });
    },
    fetchProviderModels: (id: number) => { S.sends.push({ key: row(id).api_key, address: row(id).base_url, model: "", via: "models" }); return Promise.resolve(noModels); },
    previewProviderModels: async (b: { base_url: string; api_key: string }) => {
      S.sends.push({ key: b.api_key, address: b.base_url, model: "", via: "preview" });
      return { ...noModels, ...await S.models(b.api_key) };
    },
    addProviderConfig: (b: Omit<Row, "id">) => call("add", () => {
      const id = Math.max(0, ...S.rows.keys()) + 1;                 // as SQLite does: a deleted model's id is used again
      S.rows.set(id, { ...b, id, last_health: null, is_primary: false });
      return shown(row(id));
    }),
    deleteProviderConfig: (id: number) => call("delete", () => { S.rows.delete(id); return { ok: true }; }),
    setPrimaryProviderConfig: (id: number) => call("primary", () => { for (const r of S.rows.values()) r.is_primary = r.id === id; return { ok: true }; }),
  };
});

import ProviderConfigList, { PREVIEW_DEBOUNCE_MS } from "../components/ProviderConfigList";
import { ConfirmHost } from "../components/kit";
import { listProviderConfigs } from "../api/client";
import type { ProviderConfig, ProviderOption } from "../api/client.types";

const OLD = "https://old-made-up.example/v1";
const NEW = "https://new-made-up.example/v1";
const SAVED = "sk-made-up-saved-0000-ABCD";
const K1 = "sk-made-up-first-1111-WXYZ";
const K2 = "sk-made-up-second-2222-QRST";
const providers: ProviderOption[] = [
  { key: "deepseek", label: "DeepSeek", base_url: OLD, default_model: "deepseek-chat", native: false, models: ["deepseek-chat", "deepseek-reasoner"] },
  { key: "qwen", label: "Qwen", base_url: "https://qwen-made-up.example/v1", default_model: "qwen-max", native: false, models: ["qwen-max"] },
  { key: "custom", label: "Custom", base_url: "", default_model: "", native: false, models: [] },
];
const row = (over: Partial<Row> = {}): Row =>
  ({ id: 1, provider: "deepseek", model: "deepseek-chat", base_url: OLD, api_key: SAVED, last_health: "ok", is_primary: true, ...over });

const app = { list: [] as ProviderConfig[], set: (_: ProviderConfig[]) => {}, show: (_: boolean) => {} };
/** As App.tsx does: it holds the list, and draws Settings only while that page is open. */
function App({ first }: { first: ProviderConfig[] }) {
  const [configs, setConfigs] = useState(first);
  const [open, setOpen] = useState(true);
  Object.assign(app, { list: configs, set: setConfigs, show: setOpen });
  return <>{open && <ProviderConfigList startCollapsed llmProviders={providers} providerConfigs={configs} onConfigsChange={setConfigs} />}<ConfirmHost /></>;
}

const el = (id: string) => screen.getByTestId(id);
const click = (id: string) => fireEvent.click(el(id));
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
const start = async (...rows: Row[]) => {
  for (const r of rows.length ? rows : [row()]) S.rows.set(r.id, r);
  render(<App first={await listProviderConfigs()} />);
};
const openRow = (n = 0) => click(`provider-card-row-${n}`);
const paste = (id: string, text: string) => fireEvent.paste(el(id), { clipboardData: { getData: () => text } });
const replaceWith = (text: string, n = 0) => { click(`provider-config-key-${n}-replace`); paste(`provider-config-key-${n}`, text); };
const address = (value: string) => { const f = el("provider-config-baseurl-0"); fireEvent.change(f, { target: { value } }); fireEvent.blur(f); };
const shownAddress = () => (el("provider-config-baseurl-0") as HTMLInputElement).value;
const pickModel = (value: string) => {
  const m = el("provider-config-model-0");
  fireEvent.focus(m); fireEvent.change(m, { target: { value } }); fireEvent.keyDown(m, { key: "Enter" });
};
const leavePage = () => act(async () => { app.show(false); });
const comeBack = () => act(async () => { app.show(true); });
const readAgain = async () => { const list = await listProviderConfigs(); await act(async () => { app.set(list); }); };
const next = async (kind: string, how: "go" | "fail" = "go") => {
  const [held] = S.held.splice(S.held.findIndex((h) => h.kind === kind), 1);
  expect(held?.kind).toBe(kind);
  await act(async () => { held[how](); });
  await settle();
};
const says = (n = 0) => el(`provider-status-${n}`).getAttribute("data-status");
const savedKeys = () => S.puts.filter((p) => "api_key" in p).map((p) => p.api_key);
const deleteRow = async (n: number) => {
  click(`provider-config-delete-${n}`);
  const yes = await screen.findByTestId("confirm-action");
  await act(async () => { fireEvent.click(yes); });
  await settle();
};
const addQwen = async (key: string) => {
  click("provider-add-model");
  fireEvent.click(screen.getByLabelText("Provider"));
  fireEvent.pointerDown(screen.getByRole("option", { name: /Qwen/ }));
  paste("provider-draft-key", key);
  await settle();
};

beforeEach(() => {
  S.rows.clear(); S.hold.clear();
  S.sends.length = S.held.length = S.puts.length = 0;
  S.answer = () => ({ ok: true, latency_ms: 5 });
  S.models = async () => ({ error: null });
});
/** Longer than the pause before the key being added is used to ask for the list of models. */
const afterPause = () => act(async () => { await new Promise((r) => setTimeout(r, PREVIEW_DEBOUNCE_MS + 60)); });
const line = () => screen.queryByTestId("provider-config-baseurl-0-trial");
const keyLine = () => screen.queryByTestId("provider-config-trial-0");
const page = () => document.documentElement.outerHTML;

describe("a key that was given up", () => {
  const refuseK1 = ({ key }: Sent) => (key === K1 ? { ok: false, error: "No balance.", code: "payment" } : { ok: true, latency_ms: 5 });

  it("can't be given up while Save it anyway is on its way, since that could not be kept", async () => {
    S.answer = refuseK1;
    await start(); openRow(); replaceWith(K1); await settle();
    S.hold.add("api_key");
    click("provider-config-trial-0-save");
    expect(screen.queryByTestId("provider-config-trial-0-keep")).toBeNull();
    expect(screen.queryByTestId("provider-config-key-0-replace")).toBeNull();
    await next("api_key");
    expect(S.rows.get(1)!.api_key).toBe(K1);
  });

  it("Save it anyway does nothing once an address is on trial: the key waits for that press", async () => {
    S.answer = refuseK1;
    await start(); openRow(); replaceWith(K1); await settle();
    const save = el("provider-config-trial-0-save");
    address(NEW);
    fireEvent.click(save);
    await settle();
    expect(S.puts).toEqual([]);
    expect(el("provider-config-trial-0")).toHaveAttribute("data-state", "waiting");
  });

  it("by leaving Settings: the late answer saves nothing", async () => {
    await start(); openRow(); S.hold.add("check"); replaceWith(K1);
    await leavePage(); await comeBack(); openRow();
    S.hold.delete("check"); replaceWith(K2); await settle();
    expect(S.rows.get(1)!.api_key).toBe(K2);
    await next("check");
    expect(savedKeys()).toEqual([K2]);
    expect(app.list[0].api_key).toContain(K2.slice(-4));
  });

  it("by deleting its model: a new one with the same id does not get it", async () => {
    await start(row(), row({ id: 2, is_primary: false }));
    openRow(1); S.hold.add("check"); replaceWith(K1, 1);
    await deleteRow(1);
    S.hold.delete("check"); await addQwen(K2);
    await act(async () => { click("provider-draft-confirm"); }); await settle();
    expect(S.rows.get(2)).toMatchObject({ provider: "qwen", api_key: K2 });
    await next("check");
    expect(S.rows.get(2)).toMatchObject({ provider: "qwen", api_key: K2 });
    expect(savedKeys()).toEqual([]);
  });

  it("because its model went from elsewhere: it is not offered to a new one with the same id", async () => {
    S.answer = refuseK1;
    await start(row(), row({ id: 2, is_primary: false })); openRow(1); replaceWith(K1, 1); await settle();
    S.rows.delete(2); await readAgain();
    S.rows.set(2, row({ id: 2, provider: "qwen", model: "qwen-max", is_primary: false })); await readAgain();
    openRow(1);
    expect(screen.queryByTestId("provider-config-trial-1")).toBeNull();
  });
});

describe("an address nobody pressed for", () => {
  it("is gone after leaving Settings; a key goes to the one in use", async () => {
    await start(); openRow(); address("https://new-ma");
    await leavePage(); await comeBack(); openRow();
    expect(shownAddress()).toBe(OLD);
    replaceWith(K1); await settle();
    expect(S.sends.map((s) => s.address)).not.toContain("https://new-ma");
    expect(S.rows.get(1)).toMatchObject({ api_key: K1, base_url: OLD });
  });

  it("that could not be saved is not shown as saved, before or after leaving", async () => {
    await start(); openRow(); S.hold.add("base_url"); address(NEW);
    click("provider-config-baseurl-0-trial-save"); await next("base_url", "fail");
    expect(el("provider-config-baseurl-0-trial")).toHaveAttribute("data-fault", "unsaved");
    expect(app.list[0].base_url).toBe(OLD);
    await leavePage(); await comeBack(); openRow();
    expect(shownAddress()).toBe(OLD);
  });

  it("saved while Settings is being left: the page shows what the server has", async () => {
    await start(); openRow(); S.hold.add("base_url"); address(NEW);
    click("provider-config-baseurl-0-trial-save");
    await leavePage(); await next("base_url"); await comeBack(); openRow();
    expect(S.rows.get(1)!.base_url).toBe(NEW);
    expect(shownAddress()).toBe(NEW);
  });

  it("gets no key when the model field is used, or the row is closed and opened and its saved key checked", async () => {
    await start(); openRow(); address(NEW);
    fireEvent.focus(el("provider-config-model-0"));
    pickModel("deepseek-reasoner"); await settle();
    openRow(); openRow();
    expect(el("provider-config-advanced-0")).toHaveAttribute("open");
    click("provider-config-test-0"); await settle();
    expect(S.sends.length).toBeGreaterThan(2);
    expect(S.sends.every((s) => s.address === OLD)).toBe(true);
  });

  // The model is saved as soon as it is picked, the address only by its press: leaving in between keeps the one, not the other.
  const pairInUse = () => {
    expect(S.puts).toEqual([{ model: "deepseek-reasoner" }]);
    expect(S.rows.get(1)).toMatchObject({ model: "deepseek-reasoner", base_url: OLD });
    expect(app.list[0]).toMatchObject({ model: "deepseek-reasoner", base_url: OLD });
    expect((el("provider-config-model-0") as HTMLInputElement).value).toBe("deepseek-reasoner");
    expect(shownAddress()).toBe(OLD);
    expect(screen.queryByTestId("provider-config-baseurl-0-trial")).toBeNull();
    expect(document.documentElement.outerHTML).not.toContain(NEW);
  };

  it("with a model picked meanwhile, then left: the old address with the new model, and the old 'Works' is gone", async () => {
    await start(); openRow(); expect(says()).toBe("ok");
    address(NEW); S.hold.add("saved"); pickModel("deepseek-reasoner"); await settle();
    expect(says()).toBe("testing");
    await leavePage(); await comeBack(); openRow();
    pairInUse();
    expect(says()).toBe("untested");
    expect(S.sends.filter((s) => s.via === "saved")).toEqual([{ key: SAVED, address: OLD, model: "deepseek-reasoner", via: "saved" }]);
  });

  it("with a model still being saved when Settings is left: the same pair on return", async () => {
    await start(); openRow(); address(NEW); S.hold.add("model"); S.hold.add("saved"); pickModel("deepseek-reasoner");
    await leavePage(); await next("model"); await comeBack(); openRow();
    pairInUse();
    expect(says()).not.toBe("ok");
  });

  it("with a model picked meanwhile that the old address doesn't have: the row says so, about that pair", async () => {
    S.answer = ({ model }) => (model === "deepseek-reasoner" ? { ok: false, error: "no such model" } : { ok: true, latency_ms: 5 });
    await start(); openRow(); address(NEW); pickModel("deepseek-reasoner"); await settle();
    expect(says()).toBe("failed");
    expect(shownAddress()).toBe(NEW);
    expect(S.sends.every((s) => s.address === OLD)).toBe(true);
  });

  it("read from the server during a key's check: the key waits, with that address in view", async () => {
    await start(); openRow(); S.hold.add("check"); replaceWith(K1);
    S.rows.get(1)!.base_url = NEW; await readAgain();
    await next("check");
    expect(savedKeys()).toEqual([]);
    expect(el("provider-config-trial-0")).toHaveAttribute("data-state", "waiting");
    expect(el("provider-config-advanced-0")).toHaveAttribute("open");
    expect(shownAddress()).toBe(NEW);
  });
});

describe("the whole key", () => {
  const wrapped = `${K1.slice(0, 12)}\n${K1.slice(12)}`;

  it("is not on the page when a refusal repeats it, and a line break inside a pasted one goes", async () => {
    S.answer = ({ key }) => ({ ok: false, error: `403: token ${key} is not allowed here` });
    await start(); openRow(); replaceWith(wrapped); await settle();
    expect(S.sends[0].key).toBe(K1);
    expect(el("provider-config-trial-0")).toHaveTextContent("403: token … is not allowed here");
    expect(document.documentElement.outerHTML).not.toContain(K1);
  });

  it("keeps a blank inside: a server on this Mac may take one", async () => {
    await start(); openRow(); replaceWith(" lm studio\n"); await settle();
    expect(savedKeys()).toEqual(["lm studio"]);
  });

  it("is not on the page when a model is added either", async () => {
    S.answer = ({ key }) => ({ ok: false, error: `403: token ${key} is not allowed here` });
    await start(); await addQwen(wrapped);
    expect(S.sends[0].key).toBe(K1);
    expect(el("provider-draft-trial")).toHaveAttribute("data-state", "failed");
    expect(document.documentElement.outerHTML).not.toContain(K1);
  });
});

describe("'Works' is about what was asked", () => {
  it("not about another model picked elsewhere", async () => {
    await start(row({ last_health: null })); openRow();
    click("provider-config-test-0"); await settle();
    expect(says()).toBe("ok");
    Object.assign(S.rows.get(1)!, { model: "deepseek-reasoner", last_health: null }); await readAgain();
    expect(says()).toBe("untested");
  });

  it("not about an address changed in the form after the key's check", async () => {
    await start(); await addQwen(K1);
    expect(el("provider-draft-trial")).toHaveAttribute("data-state", "ok");
    S.hold.add("saved");
    fireEvent.change(el("provider-draft-baseurl"), { target: { value: NEW } });
    await act(async () => { click("provider-draft-confirm"); }); await settle();
    expect(S.rows.get(2)!.base_url).toBe(NEW);
    expect(says(1)).toBe("testing");
  });

  it("not about an address saved without checking, which asks nothing", async () => {
    await start(); openRow(); address(NEW);
    click("provider-config-baseurl-0-trial-save"); await settle();
    expect(S.sends).toEqual([]);
    expect(says()).toBe("untested");
  });
});

describe("the list", () => {
  it("keeps a key saved while a delete was being confirmed", async () => {
    await start(row(), row({ id: 2, is_primary: false }));
    openRow(0); S.hold.add("check"); replaceWith(K1);
    openRow(1); click("provider-config-delete-1");
    const yes = await screen.findByTestId("confirm-action");
    await next("check");
    await act(async () => { fireEvent.click(yes); }); await settle();
    expect(app.list.map((c) => c.api_key.slice(-4))).toEqual([K1.slice(-4)]);
  });

  it("keeps an address saved while Make main was on its way", async () => {
    await start(row({ is_primary: false }), row({ id: 2 })); openRow();
    S.hold.add("primary"); click("provider-config-primary-0");
    address(NEW); click("provider-config-baseurl-0-trial-save"); await settle();
    await next("primary");
    expect(app.list[0]).toMatchObject({ base_url: NEW, is_primary: true });
  });

  it("a model that could not be saved goes back alone; an address saved after it stays", async () => {
    await start(); openRow(); S.hold.add("model"); pickModel("deepseek-reasoner");
    address(NEW); click("provider-config-baseurl-0-trial-save"); await settle();
    expect(S.puts).toEqual([{ model: "deepseek-reasoner" }]);          // one write at a time
    await next("model", "fail");
    expect(app.list[0]).toMatchObject({ model: "deepseek-chat", base_url: NEW });
    expect(S.rows.get(1)).toMatchObject({ model: "deepseek-chat", base_url: NEW });
    expect(says()).toBe("untested");
  });

  it("a model picked just before an address is checked: asked with the one on screen, and both are in use", async () => {
    await start(); openRow(); S.hold.add("model"); pickModel("deepseek-reasoner");
    address(NEW); click("provider-config-baseurl-0-trial-check"); await settle();
    expect(S.sends.filter((s) => s.via === "address")).toEqual([{ key: SAVED, address: NEW, model: "deepseek-reasoner", via: "address" }]);
    await next("model");
    expect(S.puts).toEqual([{ model: "deepseek-reasoner" }, { base_url: NEW }]);
    expect(S.rows.get(1)).toMatchObject({ model: "deepseek-reasoner", base_url: NEW });
    expect(says()).toBe("ok");
  });

  it("and when that model could not be saved, 'Works' is not said on the strength of its check", async () => {
    S.answer = ({ model }) => (model === "deepseek-reasoner" ? { ok: true, latency_ms: 5 } : { ok: false, error: "no" });
    await start(); openRow(); S.hold.add("model"); pickModel("deepseek-reasoner");
    address(NEW); click("provider-config-baseurl-0-trial-check"); await settle();
    await next("model", "fail");
    expect(S.rows.get(1)).toMatchObject({ model: "deepseek-chat", base_url: NEW });
    expect(app.list[0]).toMatchObject({ model: "deepseek-chat", base_url: NEW });
    expect(says()).toBe("failed");
    expect(el("provider-config-baseurl-0-trial")).toHaveTextContent("modelKeys.addressSaved");
  });

  it("Add can't be cancelled once it is on its way", async () => {
    await start(); await addQwen(K1); S.hold.add("add");
    await act(async () => { click("provider-draft-confirm"); });
    expect(screen.getByRole("button", { name: "common.cancel" })).toBeDisabled();
    await next("add");
    expect(app.list).toHaveLength(2);
  });
});

describe("a save still on its way when Settings is left and opened again", () => {
  it("holds the page until it is in: no key can join an address nobody saw", async () => {
    await start(); openRow(); S.hold.add("base_url"); address(NEW);
    click("provider-config-baseurl-0-trial-save");
    await leavePage(); await comeBack(); await settle();
    expect(el("provider-waits")).toHaveTextContent("modelKeys.saving");
    expect(screen.queryByTestId("provider-card-row-0")).toBeNull();
    S.hold.add("list"); await next("base_url");
    expect(S.held.map((h) => h.kind)).toEqual(["list", "list"]);          // read by the page that was left, and by this one
    expect(screen.queryByTestId("provider-waits")).not.toBeNull();
    await act(async () => { S.held.pop()!.go(); }); await settle(); openRow();
    expect(shownAddress()).toBe(NEW);
  });

  it("for six seconds at most, and then shows what the server has", async () => {
    await start(); openRow(); S.hold.add("base_url"); address(NEW);
    click("provider-config-baseurl-0-trial-save");
    await leavePage();
    vi.useFakeTimers();
    try {
      await comeBack();
      await act(async () => { await vi.advanceTimersByTimeAsync(5900); });
      expect(screen.queryByTestId("provider-waits")).not.toBeNull();
      await act(async () => { await vi.advanceTimersByTimeAsync(200); });
    } finally { vi.useRealTimers(); }
    openRow();
    expect(shownAddress()).toBe(OLD);
    await next("base_url");
  });

  it("another model's change made meanwhile stays", async () => {
    await start(row(), row({ id: 2, provider: "qwen", model: "qwen-max", is_primary: false }));
    openRow(); S.hold.add("base_url"); address(NEW); click("provider-config-baseurl-0-trial-save");
    await leavePage();
    S.rows.get(2)!.model = "qwen-plus"; await readAgain();
    await next("base_url");
    expect(app.list.map((c) => [c.model, c.base_url])).toEqual([["deepseek-chat", NEW], ["qwen-plus", OLD]]);
  });

  it("a key's save that waits behind another one is not sent once its model is deleted", async () => {
    await start(row(), row({ id: 2, is_primary: false })); openRow(1);
    S.hold.add("model");
    const m = el("provider-config-model-1");
    fireEvent.focus(m); fireEvent.change(m, { target: { value: "deepseek-reasoner" } }); fireEvent.keyDown(m, { key: "Enter" });
    replaceWith(K1, 1); await settle();
    await deleteRow(1); await addQwen(K2);
    await act(async () => { click("provider-draft-confirm"); }); await settle();
    await next("model", "fail");
    expect(savedKeys()).toEqual([]);
    expect(S.rows.get(2)).toMatchObject({ provider: "qwen", api_key: K2 });
  });
});

describe("what a check found", () => {
  const refuse = () => ({ ok: false, error: "no", code: "auth" });

  it("by Check again is still there after Settings was left", async () => {
    await start(); openRow(); S.answer = refuse; click("provider-config-test-0"); await settle();
    expect(says()).toBe("failed");
    await leavePage(); await comeBack();
    expect(says()).toBe("failed");
  });

  it("about a replaced key as well", async () => {
    await start(row({ last_health: "failed" })); openRow(); replaceWith(K1); await settle();
    await leavePage(); await comeBack();
    expect(says()).toBe("ok");
  });

  it("is not said about an address that came from elsewhere meanwhile", async () => {
    await start(row({ last_health: null })); openRow(); S.hold.add("saved"); click("provider-config-test-0");
    S.rows.get(1)!.base_url = NEW; await readAgain(); await next("saved");
    expect(app.list[0].last_health).toBeNull();
    expect(says()).toBe("untested");
  });

  it("stays what it was when Arslan's own server did not answer", async () => {
    await start(); openRow(); S.hold.add("saved"); click("provider-config-test-0"); await next("saved", "fail");
    expect(says()).toBe("failed");
    await leavePage(); await comeBack();
    expect(says()).toBe("ok");
  });

  it("only after Settings was left is there on return", async () => {
    await start(row({ last_health: null })); openRow(); S.hold.add("saved"); click("provider-config-test-0");
    await leavePage(); await next("saved"); await comeBack();
    expect(says()).toBe("ok");
  });

  it("about a model without a key is not said about the key saved unchecked meanwhile", async () => {
    await start(row({ provider: "custom", api_key: "", last_health: null })); openRow();
    S.hold.add("saved"); click("provider-config-test-0");
    S.answer = ({ key }) => (key ? { ok: false, error: "timed out", code: "transport" } : { ok: true, latency_ms: 5 });
    paste("provider-config-key-0", K1); await settle();
    const asked = S.sends.length;
    click("provider-config-trial-0-save"); await settle();
    expect(S.rows.get(1)!.api_key).toBe(K1);
    expect(S.sends).toHaveLength(asked);                 // "Save without checking" asks nobody
    await next("saved");
    expect(says()).toBe("untested");
  });
});

describe("the line under a saved address", () => {
  const both = async () => {
    await start(); openRow(); address(NEW); replaceWith(K1);
    click("provider-config-baseurl-0-trial-check"); await settle();
    expect(line()).toHaveTextContent("modelKeys.bothWork");
  };

  it("vouches for nothing the row does not: another key, refused and saved anyway", async () => {
    await both();
    S.answer = () => ({ ok: false, error: "no", code: "auth" });
    replaceWith(K2); await settle(); click("provider-config-trial-0-save"); await settle();
    expect(says()).toBe("failed");
    expect(line()).toHaveTextContent("modelKeys.addressSaved");
  });

  it("nor after a later check that failed", async () => {
    await both();
    S.answer = () => ({ ok: false, error: "no", code: "auth" });
    click("provider-config-test-0"); await settle();
    expect(line()).toHaveTextContent("modelKeys.addressSaved");
  });

  it("no longer says 'not checked' once it was", async () => {
    await start(); openRow(); address(NEW); click("provider-config-baseurl-0-trial-save"); await settle();
    expect(line()).toHaveTextContent("modelKeys.addressUnchecked");
    click("provider-config-test-0"); await settle();
    expect(line()).toHaveTextContent("modelKeys.addressSaved");
  });

  it("goes with its row", async () => {
    await both(); openRow(); openRow();
    expect(line()).toBeNull();
  });
});

describe("page and server agree", () => {
  const agree = () => expect(app.list[0]).toMatchObject({ model: S.rows.get(1)!.model, base_url: S.rows.get(1)!.base_url });

  it.each(["go", "fail"] as const)("about two models picked in a row, whatever became of the first (%s)", async (how) => {
    await start(); openRow(); S.hold.add("model"); pickModel("deepseek-reasoner"); pickModel("another-one"); await settle();
    await next("model", how);
    expect(app.list[0].model).toBe("another-one");
    await next("model");
    expect(S.rows.get(1)!.model).toBe("another-one");
    agree();
  });

  it("about a model that could not be saved after another key was: the old key's 'Works' does not come back", async () => {
    S.answer = ({ key }) => (key === K1 ? { ok: false, error: "No balance.", code: "payment" } : { ok: true, latency_ms: 5 });
    await start(); openRow(); replaceWith(K1); await settle();
    S.hold.add("api_key"); S.hold.add("model"); S.hold.add("saved");
    click("provider-config-trial-0-save"); pickModel("deepseek-reasoner");
    await next("api_key"); await next("model", "fail");
    agree();
    expect(says()).not.toBe("ok");
  });

  it("about a model whose save the list was read in the middle of", async () => {
    await start(); openRow(); S.hold.add("model"); pickModel("deepseek-reasoner"); await readAgain();
    expect(app.list[0].model).toBe("deepseek-chat");
    await next("model");
    agree();
  });

  it("about the old address typed back while the new one is being saved: it is not in use any more", async () => {
    await start(); openRow(); S.hold.add("base_url"); address(NEW); click("provider-config-baseurl-0-trial-save"); address(OLD);
    await next("base_url");
    expect(S.rows.get(1)!.base_url).toBe(NEW);
    expect(shownAddress()).toBe(OLD);
    expect(line()).toHaveAttribute("data-state", "changed");
  });
});

describe("a shortened key, copied from a provider's own list", () => {
  const FORMS = ["sk-...WXYZ", "AI...WXYZ", "***", "sk-ant-api03-abc...WXYZ", "sk-…WXYZ", "sk-proj-********WXYZ", "••••WXYZ"];
  const KEY = "provider-config-key-0";
  const said = () => screen.queryByTestId("provider-config-shortened-0");
  const nothingSent = () => { expect(S.sends).toEqual([]); expect(S.puts).toEqual([]); };

  it.each(FORMS)("%s is named at once: no check, no save, no way to save it anyway", async (form) => {
    await start(); openRow(); replaceWith(form);
    expect(said()).toHaveTextContent("modelKeys.shortenedNext");
    expect(said()!.querySelectorAll("button")).toHaveLength(0);
    await settle();
    nothingSent();
    expect(keyLine()).toBeNull();
    expect(says()).toBe("ok");
  });

  it("neither Enter nor leaving the field sends it, and the field stays open", async () => {
    await start(); openRow(); click(`${KEY}-replace`);
    fireEvent.change(el(KEY), { target: { value: FORMS[0] } });
    expect(said()).not.toBeNull();
    fireEvent.keyDown(el(KEY), { key: "Enter" }); fireEvent.blur(el(KEY)); await settle();
    expect(said()).not.toBeNull();
    nothingSent();
  });

  it("the whole key pasted over it is checked and saved, without anything being deleted first", async () => {
    await start(); openRow(); replaceWith(FORMS[0]); paste(KEY, FORMS[2]);
    expect(said()).not.toBeNull();
    nothingSent();
    paste(KEY, K1); await settle();
    expect(said()).toBeNull();
    expect(S.rows.get(1)!.api_key).toBe(K1);
    expect(new Set(S.sends.map((s) => s.key))).toEqual(new Set([K1]));
  });

  it("Cancel goes back to the saved key", async () => {
    await start(); openRow(); replaceWith(FORMS[0]); click(`${KEY}-cancel`);
    expect(said()).toBeNull();
    expect(el(`${KEY}-masked`)).toHaveTextContent("ABCD");
  });

  it("does not join a new address: that one is checked and saved with the saved key", async () => {
    await start(); openRow(); address(NEW); replaceWith(FORMS[0]); await settle();
    expect(said()).not.toBeNull();
    nothingSent();
    click("provider-config-baseurl-0-trial-check"); await settle();
    expect(S.puts).toEqual([{ base_url: NEW }]);
    expect(S.rows.get(1)).toMatchObject({ api_key: SAVED, base_url: NEW });
  });

  it("is said for a model without a key as well", async () => {
    await start(row({ api_key: "", last_health: null })); openRow(); paste(KEY, FORMS[0]); await settle();
    expect(said()).not.toBeNull();
    nothingSent();
  });

  it("a real key is not taken for one", async () => {
    for (const key of ["sk-made_up.with.single-dots*and..two", "lm studio"]) {
      S.rows.clear(); await start(); openRow(); replaceWith(key); await settle();
      expect(S.rows.get(1)!.api_key).toBe(key);
      cleanup();
    }
  });

  it("in Add model: named at once, nothing asked, and Add waits for the whole key", async () => {
    await start(); await addQwen(FORMS[0]); await afterPause();
    expect(el("provider-draft-shortened")).toHaveTextContent("modelKeys.shortenedNext");
    expect(el("provider-draft-confirm")).toBeDisabled();
    fireEvent.blur(el("provider-draft-key")); await afterPause();
    expect(S.sends).toEqual([]);
    paste("provider-draft-key", K1); await afterPause();
    expect(screen.queryByTestId("provider-draft-shortened")).toBeNull();
    expect(el("provider-draft-confirm")).toBeEnabled();
    expect(new Set(S.sends.map((s) => s.key))).toEqual(new Set([K1]));
  });

  it("in Add model with the address changed: no 'Check now' for it, and the whole key goes to the address on screen", async () => {
    await start(); await addQwen(FORMS[0]);
    const f = el("provider-draft-baseurl");
    fireEvent.change(f, { target: { value: NEW } });
    expect(screen.queryByTestId("provider-draft-address-line")).toBeNull();
    fireEvent.blur(f);
    paste("provider-draft-key", K1); await afterPause();
    expect(new Set(S.sends.map((s) => s.address))).toEqual(new Set([NEW]));
  });
});

describe("a key and where it goes", () => {
  it("another provider under the same id during the check: the key is not saved there, nor asked about", async () => {
    await start(); openRow(); S.hold.add("check"); replaceWith(K1);
    Object.assign(S.rows.get(1)!, { provider: "qwen", model: "qwen-max" }); await readAgain();
    await next("check");
    expect(savedKeys()).toEqual([]);
    expect(S.sends.filter((s) => s.key === K1)).toHaveLength(1);
    expect(keyLine()).toHaveAttribute("data-state", "waiting");
  });

  it("beside an address on trial the key's line has no button of its own", async () => {
    await start(); openRow(); address(NEW); replaceWith(K1); await settle();
    expect(keyLine()).toHaveAttribute("data-state", "waiting");
    expect(keyLine()!.querySelectorAll("button")).toHaveLength(0);
  });

  it("checked together with a new address: a refusal that repeats it does not bring it onto the page", async () => {
    S.answer = ({ key }) => ({ ok: false, error: `403: token ${key} is not allowed here` });
    await start(); openRow(); address(NEW); replaceWith(K1); click("provider-config-baseurl-0-trial-check"); await settle();
    expect(line()).toHaveTextContent("403: token … is not allowed here");
    expect(page()).not.toContain(K1);
  });

  it("Enter in the address field sends nothing: only the press under it does", async () => {
    await start(); openRow(); address(NEW);
    fireEvent.keyDown(el("provider-config-baseurl-0"), { key: "Enter" }); await settle();
    expect(S.sends).toEqual([]);
    expect(S.puts).toEqual([]);
  });

  it("the list on the page gets its last four characters only", async () => {
    await start(); openRow(); replaceWith(K1); await settle();
    expect(S.rows.get(1)!.api_key).toBe(K1);
    expect(app.list[0].api_key.slice(-4)).toBe(K1.slice(-4));
    expect(JSON.stringify(app.list)).not.toContain(K1.slice(0, 12));
  });

  it("the field stays while the window is left to copy the key, and what is half typed is not sent", async () => {
    await start(); openRow(); click("provider-config-key-0-replace");
    const field = el("provider-config-key-0");
    const away = vi.spyOn(document, "hasFocus").mockReturnValue(false);
    try {
      expect(document.activeElement).toBe(field);
      fireEvent.blur(field);
      expect(el("provider-config-key-0")).toBe(field);
      fireEvent.change(field, { target: { value: "sk-made" } }); fireEvent.blur(field); await settle();
      expect(S.sends).toEqual([]);
    } finally { away.mockRestore(); }
    fireEvent.change(field, { target: { value: "" } }); fireEvent.blur(field);
    expect(screen.queryByTestId("provider-config-key-0")).toBeNull();
  });
});

describe("adding a model", () => {
  const draftAddress = (value: string) => { const f = el("provider-draft-baseurl"); fireEvent.change(f, { target: { value } }); fireEvent.blur(f); };
  const sentTo = (where: string) => S.sends.filter((s) => s.address === where);

  it.each(["an answer", "a failure"])("the list of models repeats the key in %s: the page does not", async (how) => {
    S.models = async (key) => { if (how === "a failure") throw new Error(`401 for ${key}`); return { error: `401 for ${key}` }; };
    await start(); await addQwen(K1); await afterPause();
    expect(page()).toContain("401 for");
    expect(page()).not.toContain(K1);
  });

  it("refused with a sentence that repeats the key: the page does not", async () => {
    await start(); await addQwen(K1); S.hold.add("add");
    await act(async () => { click("provider-draft-confirm"); });
    const held = S.held.pop()!;
    held.fail(`422: ${K1} is no key`); await settle();
    expect(page()).toContain("is no key");
    expect(page()).not.toContain(K1);
  });

  it("an address changed after the key gets nothing until its press; a key put in after it goes there", async () => {
    await start(); await addQwen(K1); await afterPause();
    const asked = S.sends.length;
    draftAddress(NEW); await afterPause();
    expect(S.sends).toHaveLength(asked);
    click("provider-draft-key-replace"); paste("provider-draft-key", K2); await afterPause();
    expect(new Set(sentTo(NEW).map((s) => s.key))).toEqual(new Set([K2]));
  });

  it("a late check with the first model says nothing about the second", async () => {
    await start(); S.hold.add("check"); await addQwen(K1);
    const m = el("provider-draft-model");
    fireEvent.focus(m); fireEvent.change(m, { target: { value: "qwen-plus" } }); fireEvent.keyDown(m, { key: "Enter" }); await settle();
    await next("check");
    expect(el("provider-draft-trial")).toHaveAttribute("data-state", "checking");
  });
});
