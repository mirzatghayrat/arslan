import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ModelInfo, ModelListResult, ProviderOption, ProviderConfig } from '../api/client.types';
import {
  addProviderConfig,
  updateProviderConfig,
  setPrimaryProviderConfig,
  deleteProviderConfig,
  fetchProviderModels,
  listProviderConfigs,
  previewProviderModels,
  testLlm,
  testProviderConfig,
  tryProviderAddress,
} from '../api/client';
import type { TestLlmResult } from '../api/client';
import type { SelectOption } from './Select';
import ProviderCard from './settings/ProviderCard';
import ProviderDetailPane from './settings/ProviderDetailPane';
import AddModelForm, { type DraftConfig } from './settings/AddModelForm';
import { type AddressTrial } from './settings/AddressField';
import { cleanKey, faultOf, looksShortened, withoutKey, type KeyFault, type KeyTrial } from './settings/KeyField';
import { purgeCapabilityOverrides } from './settings/CapabilityBadges';
import { formatRelativeTime } from './settings/relativeTime';
import { providerStatus, type LiveTest } from '../lib/providerStatus';
import { maskSecretForDisplay } from '../lib/maskSecretForDisplay';
import { confirmSheet } from "./kit";

/** MODEL1: how long typing must pause before the typed key is used to fetch the live model list. */
export const PREVIEW_DEBOUNCE_MS = 500;

interface ProviderConfigListProps {
  llmProviders: ProviderOption[];
  providerConfigs: ProviderConfig[];
  /** Called after any mutation so the parent can refresh the list. */
  onConfigsChange: (updated: ProviderConfig[]) => void;
  /** Show the overview first; details open when a model is selected. */
  startCollapsed?: boolean;
}

/** P3: quick-pick base_url templates for the custom OpenAI-compatible
 *  provider. Labels are product names (not translated) except the Ollama
 *  remote chip, whose "(remote)" qualifier is localized via labelKey. */
const CUSTOM_BASE_URL_TEMPLATES: { label?: string; labelKey?: string; url: string }[] = [
  { label: 'LM Studio', url: 'http://localhost:1234/v1' },
  { label: 'vLLM', url: 'http://localhost:8000/v1' },
  { label: 'llama.cpp', url: 'http://localhost:8080/v1' },
  { label: 'LiteLLM', url: 'http://localhost:4000' },
  { labelKey: 'settings.customChipOllamaRemote', url: 'http://<host>:11434/v1' },
];

/** The check of a SAVED key made in this session, per config id. `fresh`: the key was replaced by the one it checked.
 *  `about`: what was asked (aboutOf). Another model picked elsewhere, under Model roles for one, is not vouched for. */
type TestStatusMap = Record<number, LiveTest & { latency?: number; fresh?: boolean; about?: string }>;
const aboutOf = (c: ProviderConfig) => [c.provider, c.model, c.base_url || ''].join('\n');

/** Now, in the form the server uses for the time of a check (UTC, no zone). */
const nowUtc = () => new Date().toISOString().replace('Z', '');

/** Dynamic model list state per saved config id (lazy, fetched on first focus). */
type RowModelsMap = Record<number, { loading: boolean; result: ModelListResult | null }>;

/** Saves on their way, also from a page that was left meanwhile: what they change is not in the list yet. A page opened
 *  now waits for them (this long at most) before it shows a row, or a key could join an address nobody sees. */
const savesOnTheirWay = new Set<Promise<unknown>>();
const WAIT_FOR_SAVES_MS = 6000;

export default function ProviderConfigList({
  llmProviders,
  providerConfigs,
  onConfigsChange,
  startCollapsed = false,
}: ProviderConfigListProps) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState<number | null>(null);
  const [testStatus, setTestStatus] = useState<TestStatusMap>({});
  const [draft, setDraft] = useState<DraftConfig | null>(null);
  // What is typed for a new key, and a new key that is being checked or was not accepted, per saved config id. Both hold
  // the real key, so they live here only: never in the config list, never on screen. They go when the row closes; a key
  // still being checked then keeps its answer for the next look at the row.
  const [typedKeys, setTypedKeys] = useState<Record<number, string>>({});
  const [trials, setTrials] = useState<Record<number, KeyTrial>>({});
  const trialsRef = useRef(trials);                      // written at once, by putTrial: a blur and a click can share a tick
  const trialSeq = useRef<Record<number, number>>({});
  // A changed address, per saved config id. It is a trial until a press confirms it: the list (`base_url`) always holds
  // the address the server uses, so a saved key only ever goes to one that was pressed for.
  const [addresses, setAddresses] = useState<Record<number, AddressTrial>>({});
  const addressesRef = useRef(addresses);                // written at once, by putAddress
  const addressSeq = useRef<Record<number, number>>({});
  const testSeq = useRef<Record<number, number>>({});
  /** The list as it is now, for what comes back after a wait. */
  const configsRef = useRef(providerConfigs);
  configsRef.current = providerConfigs;
  const alive = useRef(true);
  const [waiting, setWaiting] = useState(() => savesOnTheirWay.size > 0);
  useEffect(() => {
    if (!waiting) return;
    let here = true;
    const enough = new Promise((resolve) => setTimeout(resolve, WAIT_FOR_SAVES_MS));
    const readList = async () => {
      await Promise.race([Promise.allSettled([...savesOnTheirWay]), enough]);
      const list = await listProviderConfigs().catch(() => null);
      if (!here) return;
      if (list) onConfigsChange(list);
      setWaiting(false);
    };
    void readList();
    return () => { here = false; };
    // Once, when the page opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Leaving Settings gives up every check on its way: what it would save is not on screen any more, and the row may be
  // another one by then.
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      for (const { current } of [trialSeq, addressSeq, testSeq]) for (const id of Object.keys(current)) current[Number(id)] += 1;
    };
  }, []);
  /** Changes the list as it is now, never a copy from before a wait. After Settings was left (a save was on its way) this
   *  component's list is old: the server's is read instead. */
  const changeList = (change: (now: ProviderConfig[]) => ProviderConfig[]) => {
    if (!alive.current) {
      listProviderConfigs().then(onConfigsChange, () => {});
      return;
    }
    configsRef.current = change(configsRef.current);
    onConfigsChange(configsRef.current);
  };
  const changeRow = (id: number, change: (row: ProviderConfig) => ProviderConfig) =>
    changeList((now) => now.map((c) => (c.id === id ? change(c) : c)));
  const rowNow = (id: number) => configsRef.current.find((c) => c.id === id);

  /** One write at a time for a row: two on their way can land in either order. */
  const writes = useRef<Record<number, Promise<unknown>>>({});
  const goneSeq = useRef<Record<number, number>>({});    // goes up when a row goes: its id can be another model's next
  const modelSeq = useRef<Record<number, number>>({});
  const write = (id: number, patch: Parameters<typeof updateProviderConfig>[1]): Promise<unknown> => {
    const before = writes.current[id];
    const row = goneSeq.current[id];
    const send = () => {
      if (goneSeq.current[id] !== row) throw new Error('The model was deleted');
      return updateProviderConfig(id, patch);
    };
    const mine = Promise.resolve(before ? before.then(send, send) : send());
    writes.current[id] = mine;
    savesOnTheirWay.add(mine);
    const done = () => {
      savesOnTheirWay.delete(mine);
      if (writes.current[id] === mine) delete writes.current[id];
    };
    mine.then(done, done);
    return mine;
  };
  // Master-detail selection: which saved config's detail pane is shown. Default
  // to the primary config, else the first, else null (draft-only / empty).
  const [selectedId, setSelectedId] = useState<number | null>(() => {
    if (startCollapsed) return -1;
    const primary = providerConfigs.find((c) => c.is_primary);
    return primary?.id ?? providerConfigs[0]?.id ?? null;
  });
  const [rowModels, setRowModels] = useState<RowModelsMap>({});
  // Rows whose dynamic model list was already requested (fetch once per row).
  const modelsFetchedRef = useRef<Set<number>>(new Set());
  // FIX 3: saved-row base_url inputs, so a quick-pick chip can focus the
  // field for review instead of auto-persisting a template value.
  const baseUrlInputRefs = useRef<Map<number, HTMLInputElement | null>>(new Map());

  // Keep the selection valid as the config list changes (e.g. deleting the
  // selected row moves selection to a survivor; an external refresh that drops
  // the selected id re-anchors to the primary/first). The draft owns the pane
  // while active, so leave selection untouched then.
  // 0.1.63: replaces only the selection this render saw: a card picked (or a config added) before this effect ran
  // stays picked (provider-list-late-effect.test.tsx).
  useEffect(() => {
    if (draft) return;
    // -1 is an intentional collapsed list, not a stale config id.
    if (selectedId === -1) return;
    if (selectedId != null && providerConfigs.some((c) => c.id === selectedId)) return;
    const primary = providerConfigs.find((c) => c.is_primary);
    const fallback = primary?.id ?? providerConfigs[0]?.id ?? null;
    setSelectedId((cur) => (cur === selectedId ? fallback : cur));
  }, [providerConfigs, selectedId, draft]);

  // --- helpers ---

  const modelsFor = (providerKey: string): string[] =>
    llmProviders.find((p) => p.key === providerKey)?.models ?? [];

  const defaultModelFor = (providerKey: string): string =>
    llmProviders.find((p) => p.key === providerKey)?.default_model ?? '';

  const baseUrlFor = (providerKey: string): string =>
    llmProviders.find((p) => p.key === providerKey)?.base_url ?? '';

  /** The server refuses such a row without an address: there is no preset to fall back on. */
  const needsAddress = (providerKey: string): boolean =>
    providerKey === 'custom' || !llmProviders.some((p) => p.key === providerKey);

  const isNative = (providerKey: string): boolean =>
    llmProviders.find((p) => p.key === providerKey)?.native ?? false;

  /** Static seed models (from the provider preset) shaped as ModelInfo. */
  const staticModelInfos = (providerKey: string): ModelInfo[] =>
    modelsFor(providerKey).map((m) => ({
      id: m,
      display_name: null,
      context_window: null,
      capabilities: [],
      source: 'static',
    }));

  // --- dynamic model lists (lazy per row) ---

  const loadModels = async (id: number, refresh = false) => {
    setRowModels((prev) => ({
      ...prev,
      [id]: { loading: true, result: prev[id]?.result ?? null },
    }));
    try {
      const result = await fetchProviderModels(id, refresh);
      setRowModels((prev) => ({ ...prev, [id]: { loading: false, result } }));
    } catch {
      setRowModels((prev) => ({
        ...prev,
        [id]: { loading: false, result: prev[id]?.result ?? null },
      }));
    }
  };

  /** Fetch a row's dynamic model list the first time its combobox is focused. */
  const ensureModelsLoaded = (id: number) => {
    if (modelsFetchedRef.current.has(id)) return;
    modelsFetchedRef.current.add(id);
    void loadModels(id, false);
  };

  /** Combobox options for a saved row: dynamic list when non-empty, else seed. */
  const optionsForRow = (config: ProviderConfig): ModelInfo[] => {
    const result = rowModels[config.id]?.result;
    if (result && result.models.length > 0) return result.models;
    return staticModelInfos(config.provider);
  };

  /** Inline hint under the model field when the served list is stale. */
  const staleHintFor = (config: ProviderConfig): string | undefined => {
    const result = rowModels[config.id]?.result;
    if (!result || !result.stale) return undefined;
    if (result.fetched_at) {
      const rel = formatRelativeTime(result.fetched_at, t);
      const updated = t('settings.modelLastUpdated', { time: rel });
      return result.error ? `${updated} · ${t('settings.modelRefreshFailed')}` : updated;
    }
    // Pure static fallback (never fetched successfully).
    return t('settings.modelStaticFallback');
  };

  /** Ollama daemon-down empty state: dynamic list empty + error present. */
  const showOllamaHint = (config: ProviderConfig): boolean => {
    if (config.provider !== 'ollama') return false;
    const result = rowModels[config.id]?.result;
    return !!result && result.models.length === 0 && result.error != null;
  };

  // --- one status per config: "can this LLM answer a message?" ---

  /** Merge the persisted verdict with any test running in THIS session. The
   *  container owns this so every surface — card, pill, composer chip — reads
   *  the same answer from the same place. */
  const liveFor = (config: ProviderConfig) => {
    const live = testStatus[config.id];
    return live?.about !== undefined && live.about !== aboutOf(config) ? undefined : live;
  };
  const statusFor = (config: ProviderConfig) => providerStatus(config, liveFor(config));

  // --- mutations ---

  const handleSetPrimary = async (id: number) => {
    setBusy(id);
    try {
      await setPrimaryProviderConfig(id);
      changeList((now) => now.map((c) => ({ ...c, is_primary: c.id === id })));
    } finally {
      setBusy(null);
    }
  };

  /** SQLite reuses INTEGER PRIMARY KEY values (no AUTOINCREMENT): everything kept per row goes with it, so that a later
   *  config with this id starts clean. (The CapabilityBadges overrides in localStorage are purged by handleDelete.) */
  const forgetRow = (id: number) => {
    take(goneSeq, id);                                   // a save that still waits its turn is not sent
    delete writes.current[id];
    forgetKey(id);
    forgetAddress(id);
    take(testSeq, id);
    take(modelSeq, id);
    baseUrlInputRefs.current.delete(id);
    modelsFetchedRef.current.delete(id);
    setRowModels((prev) => without(prev, id));
    setTestStatus((prev) => without(prev, id));
  };
  // A row can also go from outside: the list is read again after a change under Model roles.
  useEffect(() => {
    const kept = [typedKeys, trialsRef.current, addressesRef.current, testStatus].flatMap((map) => Object.keys(map).map(Number));
    for (const id of new Set(kept)) if (!providerConfigs.some((c) => c.id === id)) forgetRow(id);
    // Only a changed list can drop a row.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [providerConfigs]);

  const handleDelete = async (id: number) => {
    // 0.1.55: it deleted at once (with its saved key); now it asks first.
    const cfg = providerConfigs.find((c) => c.id === id);
    if (!(await confirmSheet({ title: t('confirm.providerTitle'),
      body: t('confirm.providerBody', { name: cfg ? `${cfg.label || cfg.provider} · ${cfg.model}` : '' }),
      action: t('confirm.delete') }))) return;
    setBusy(id);
    try {
      await deleteProviderConfig(id);
      const remaining = configsRef.current.filter((c) => c.id !== id);
      changeList((now) => now.filter((c) => c.id !== id));
      // Re-anchor the master-detail selection in the SAME batched update as the
      // list change so the detail pane never flashes its empty state before
      // landing on a survivor. The sync effect stays as a backstop for external
      // prop changes that drop the selected id.
      if (selectedId === id) {
        const primary = remaining.find((c) => c.is_primary);
        setSelectedId(primary?.id ?? remaining[0]?.id ?? null);
      }
      purgeCapabilityOverrides(id);
      forgetRow(id);
    } finally {
      setBusy(null);
    }
  };

  /** The server drops the stored verdict on any change to what gets called (provider_config_service.update_config); the
   *  row has to agree, or it would vouch for something nobody has tried. */
  const NO_VERDICT = { last_health: null, last_health_at: null, last_health_detail: null };

  /** Forgets what is known about a row, and any answer still on its way about what it was before. */
  const dropVerdict = (id: number) => {
    take(testSeq, id);
    setTestStatus((prev) => ({ ...prev, [id]: { state: 'idle' } }));
  };

  const handleModelChange = async (id: number, model: string) => {
    const before = rowNow(id);
    if (!before) return;
    const latest = take(modelSeq, id);
    changeRow(id, (c) => ({ ...c, model, ...NO_VERDICT }));
    dropVerdict(id);
    try {
      await write(id, { model });
    } catch {
      const { model: old, last_health, last_health_at, last_health_detail } = before;
      changeRow(id, (c) => {
        if (c.model !== model) return c;
        // The old verdict was about the old address and key as well: it comes back only with both.
        const asBefore = c.base_url === before.base_url && c.api_key === before.api_key;
        return { ...c, model: old, ...(asBefore && { last_health, last_health_at, last_health_detail }) };
      });
      return;
    }
    // The list was read again while this was being saved, with the old model still in it.
    if (latest()) changeRow(id, (c) => (c.model === model ? c : { ...c, model, ...NO_VERDICT }));
    const now = rowNow(id);
    if (now && (!needsAddress(now.provider) || now.base_url.trim())) void handleTestSaved(id);
  };

  // --- replacing a key: checked first, saved when it works ---

  const without = <T,>(map: Record<number, T>, id: number): Record<number, T> => {
    if (!(id in map)) return map;
    const next = { ...map };
    delete next[id];
    return next;
  };

  const putTrial = (id: number, trial: KeyTrial | null) => {
    trialsRef.current = trial ? { ...trialsRef.current, [id]: trial } : without(trialsRef.current, id);
    setTrials(trialsRef.current);
  };
  const putAddress = (id: number, address: AddressTrial | null) => {
    addressesRef.current = address ? { ...addressesRef.current, [id]: address } : without(addressesRef.current, id);
    setAddresses(addressesRef.current);
  };
  /** A new number for a row; `current` is false once a later press, a change or a way back took the next one. */
  const take = (seqs: React.RefObject<Record<number, number>>, id: number) => {
    const seq = (seqs.current[id] ?? 0) + 1;
    seqs.current[id] = seq;
    return () => seqs.current[id] === seq;
  };

  /** Drops a typed or unsaved key, and any answer still on its way for it. The saved key is not touched. */
  const forgetKey = (id: number) => {
    take(trialSeq, id);
    setTypedKeys((prev) => without(prev, id));
    putTrial(id, null);
  };

  /** Saves a key, an address, or both by one request, and shows them as the row's own. */
  const saveRow = async (id: number, patch: { api_key?: string; base_url?: string }): Promise<boolean> => {
    try {
      await write(id, patch);
    } catch {
      return false;
    }
    const { api_key: key, base_url } = patch;
    // The request needs the real key; the config list, which everything on the page reads, never gets it.
    changeRow(id, (c) => ({
      ...c, ...(base_url !== undefined && { base_url }),
      ...(key && { api_key: maskSecretForDisplay(key), key_status: 'set' as const }), ...NO_VERDICT }));
    dropVerdict(id);
    if (key && trialsRef.current[id]?.key === key) forgetKey(id);
    return true;
  };

  /** What was just checked and saved works. Saving cleared the stored verdict; the second check stores the new one. It
   *  answers in the background: the page knows already. False when the row has another model by now: that one is checked
   *  in view, and nothing is said about it before. */
  const showWorks = (id: number, about: string, latency: number | undefined, fresh: boolean): boolean => {
    const row = rowNow(id);
    if (!row) return false;
    const same = aboutOf(row) === about;
    if (same) setTestStatus((prev) => ({ ...prev, [id]: { state: 'ok', latency, at: nowUtc(), fresh, about } }));
    void handleTestSaved(id, same);
    return same;
  };

  /** Asks about the row, and again when another model was picked meanwhile. Null once the answer is not wanted any more;
   *  'server' when Arslan's own server did not answer; 'moved' when the row became another provider's. */
  const ask = async (id: number, check: (row: ProviderConfig) => Promise<TestLlmResult>, current: () => boolean) => {
    for (;;) {
      const row = rowNow(id);
      if (!row) return null;
      let result: TestLlmResult | null;
      try { result = await check(row); } catch { result = null; }
      const now = rowNow(id);
      if (!current() || !now) return null;
      if (now.provider !== row.provider) return 'moved';
      if (now.model !== row.model) continue;
      return result ? { ...result, model: row.model } : 'server';
    }
  };

  /** Checks a new key at the row's address and saves it only when it works: a bad paste replaces nothing. While a changed
   *  address is on trial the key joins that trial instead: nothing is sent until the press there. */
  const tryKey = async (id: number, typed: string) => {
    const key = cleanKey(typed);
    const row = rowNow(id);
    if (!key || !row) return;
    const current = take(trialSeq, id);
    setTypedKeys((prev) => without(prev, id));
    if (onTrial(id)) return putTrial(id, { state: 'waiting', key });
    putTrial(id, { state: 'checking', key });
    const fail = (fault: KeyFault, message: string | null = null) => { if (current()) putTrial(id, { state: 'failed', key, fault, message }); };
    const address = row.base_url;
    const result = await ask(id, ({ provider, model }) => testLlm({ provider, model, base_url: address || undefined, api_key: key }), current);
    if (!result) return;
    // The list was read again with another address: what was found says nothing about that one.
    if (result === 'moved' || rowNow(id)?.base_url !== address) return putTrial(id, { state: 'waiting', key });
    if (result === 'server') return fail('server');
    if (!result.ok) return fail(faultOf(result.code), withoutKey(result.error, key));
    const about = aboutOf({ ...row, model: result.model });
    if (await saveRow(id, { api_key: key })) showWorks(id, about, result.latency_ms, true);
    else fail('unsaved');                                // kept as a trial, so nothing has to be pasted twice
  };

  const handleKeySaveAnyway = async (id: number) => {
    const trial = trialsRef.current[id];
    if (!trial || trial.state === 'checking' || onTrial(id)) return;
    const current = take(trialSeq, id);
    // On its way it can't be taken back: no "Keep the old key" meanwhile.
    putTrial(id, { state: 'checking', key: trial.key });
    // A key nobody could check is saved as it is; one that did not pass is asked about again, which stores the reason.
    if (await saveRow(id, { api_key: trial.key })) {
      if (trial.state === 'failed' && trial.fault !== 'unreached') void handleTestSaved(id);
    } else if (current()) putTrial(id, { state: 'failed', key: trial.key, fault: 'unsaved', message: null });
  };

  // --- changing an address: the old one stays in use until a press confirms the new one ---

  /** Is a changed address waiting for a press, or being checked or saved? */
  const onTrial = (id: number) => { const a = addressesRef.current[id]; return !!a && a.state !== 'saved'; };

  /** Drops a changed address, and any answer still on its way for it. The one in use is not touched. */
  const forgetAddress = (id: number) => {
    take(addressSeq, id);
    putAddress(id, null);
  };

  const handleAddressChange = (id: number, value: string) => {
    forgetAddress(id);
    if (value.trim() !== (rowNow(id)?.base_url ?? '')) putAddress(id, { state: 'changed', value });
    // A new key that is being checked, or did not pass, was for the address before this one: it waits for the press too.
    const trial = trialsRef.current[id];
    if (!trial || trial.state === 'waiting') return;
    take(trialSeq, id);
    putTrial(id, { state: 'waiting', key: trial.key });
  };

  /** "Back to the old address": the whole trial goes, a new key that waited with it included. */
  const handleAddressBack = (id: number) => {
    forgetAddress(id);
    if (trialsRef.current[id]) forgetKey(id);
  };

  /** The two presses under a changed address. `check`: with the new key that waits, else with the saved one, which only
   *  the server has; it is saved when it works. Otherwise it is saved unchecked. Address and key go in one request: both
   *  are saved, or neither. */
  const handleAddressPress = async (id: number, check: boolean) => {
    const address = addressesRef.current[id];
    const row = rowNow(id);
    if (!address || !row || (address.state !== 'changed' && address.state !== 'failed')) return;
    const value = address.value.trim();
    if (needsAddress(row.provider) && !value) return;
    const key = trialsRef.current[id]?.key;
    // Typing on makes it another address: the press was not for that one.
    const current = take(addressSeq, id);
    const sameKey = () => !!key && trialsRef.current[id]?.key === key;
    const show = (state: 'changed' | 'checking' | 'saving') => {
      putAddress(id, { state, value: address.value });
      if (key && sameKey()) putTrial(id, { state: state === 'changed' ? 'waiting' : 'checking', key });
    };
    const fail = (fault: KeyFault, message: string | null = null, unusable = false) => {
      if (!current()) return;
      show('changed');
      putAddress(id, { state: 'failed', value: address.value, fault, message, unusable });
    };
    let found: (TestLlmResult & { model: string }) | undefined;
    if (check) {
      show('checking');
      const result = await ask(id, ({ provider, model }) => (key
        ? testLlm({ provider, model, base_url: value || undefined, api_key: key })
        : tryProviderAddress(id, { base_url: value, model })), current);
      if (!result) return;
      if (result === 'moved') return show('changed');
      if (result === 'server') return fail('server');
      if (!result.ok) return fail(faultOf(result.code), key ? withoutKey(result.error, key) : result.error ?? null, result.code === 'key_unusable');
      found = result;
    }
    show('saving');
    if (!await saveRow(id, { base_url: value, ...(key && { api_key: key }) })) return fail('unsaved');
    const works = !!found && showWorks(id, aboutOf({ ...row, base_url: value, model: found.model }), found.latency_ms, false);
    if (!found && address.state === 'failed' && address.fault !== 'unreached') void handleTestSaved(id);
    if (current()) {
      putAddress(id, { state: 'saved', value, how: works ? (key ? 'both' : 'works') : found || address.state === 'failed' ? 'anyway' : 'unchecked' });
      return;
    }
    // Typed on while the save was on its way. What is on screen is compared with the address in use now.
    const typed = addressesRef.current[id]?.value;
    if (typed?.trim() === value) forgetAddress(id);
    else if (typed === undefined && rowNow(id)) putAddress(id, { state: 'changed', value: row.base_url });
  };

  /** One row is open at a time; a key that was not saved does not outlive its row. One being checked finishes. A changed
   *  address is no secret and stays as it was left: not in use, and shown so when the row is opened again. */
  const closeRow = () => {
    if (selectedId === null) return;
    if (trialsRef.current[selectedId]?.state !== 'checking') forgetKey(selectedId);
    if (addressesRef.current[selectedId]?.state === 'saved') forgetAddress(selectedId);
    setTestStatus((prev) => (prev[selectedId]?.fresh ? { ...prev, [selectedId]: { ...prev[selectedId], fresh: false } } : prev));
  };
  const select = (id: number) => {
    closeRow();
    setSelectedId(id);
  };

  /** Checks a saved model; the server stores what was found, and the list gets it too, so that it is still there after
   *  Settings was left. `quiet`: the page already says it works; only a failure changes that. */
  const handleTestSaved = async (id: number, quiet = false) => {
    // Only the latest check of a row may write: one of the old key can answer after the new key was saved.
    const current = take(testSeq, id);
    const row = rowNow(id);
    const about = row && aboutOf(row);
    if (!quiet) setTestStatus((prev) => ({ ...prev, [id]: { state: 'testing', about } }));
    let found: TestStatusMap[number];
    let stored = false;
    try {
      const result: TestLlmResult = await testProviderConfig(id);
      stored = true;
      if (!alive.current) return changeList((now) => now);         // the server has the verdict; the list is read again
      found = result.ok ? { state: 'ok', latency: result.latency_ms, at: nowUtc() }
        : { state: 'failed', error: result.error ?? 'Test failed', at: nowUtc() };
    } catch (err) {
      if (quiet) return;                               // our own server: nothing learned about the key
      found = { state: 'failed', error: err instanceof Error ? err.message : 'Test failed', at: nowUtc() };
    }
    if (!current()) return;
    if (!quiet || found.state === 'failed') setTestStatus((prev) => ({ ...prev, [id]: { ...found, about } }));
    if (stored) changeRow(id, (c) => (aboutOf(c) !== about ? c : {
      ...c, last_health: found.state, last_health_at: found.at ?? null, last_health_detail: found.error ?? null }));
  };

  // --- Draft (add-new) flow ---

  // MODEL1 (max review): no provider is preselected, so a key can't go anywhere the user didn't pick.
  const openDraft = () => {
    closeRow();
    if (llmProviders.length === 0) return;
    setDraft({ provider: '', model: '', base_url: '', committed_base_url: '', api_key: '', key_in: false });
  };

  // MODEL1 (v0.1.64): once a key is typed, ask the provider for its live model list, once per provider, base URL
  // and key (debounced while typing). Nothing is stored. An answer for an older key, or one that lands after
  // Cancel, is dropped: each run of this effect takes a new number and only the latest may write. The base URL
  // counts when a key comes after it, or by "Check now" (committed_base_url): until then no key is sent anywhere.
  const [previewRetry, setPreviewRetry] = useState(0);
  const previewSeq = useRef(0);
  const draftProvider = draft?.provider;
  const draftBaseUrl = draft?.committed_base_url ?? '';
  const draftKey = cleanKey(draft?.api_key ?? '');
  const draftMoved = !!draft && draft.base_url !== draft.committed_base_url;
  useEffect(() => {
    const seq = ++previewSeq.current;
    if (!draftProvider || !draftKey.trim() || looksShortened(draftKey) || draftMoved || (draftProvider === 'custom' && !draftBaseUrl.trim())) {
      setDraft((prev) => (prev?.preview ? { ...prev, preview: undefined } : prev));
      return;
    }
    const timer = setTimeout(() => {
      setDraft((prev) => (prev ? { ...prev, preview: { state: 'loading', models: [], error: null } } : prev));
      previewProviderModels({ provider: draftProvider, base_url: draftBaseUrl, api_key: draftKey })
        .then((r) => {
          if (seq !== previewSeq.current) return;
          setDraft((prev) => (prev ? { ...prev, preview: {
            state: r.source === 'api' ? 'live' : 'built-in', models: r.models, error: withoutKey(r.error, draftKey) } } : prev));
        })
        .catch((e: unknown) => {
          if (seq !== previewSeq.current) return;
          setDraft((prev) => (prev ? { ...prev, preview: {
            state: 'built-in', models: [], error: withoutKey(e instanceof Error ? e.message : String(e), draftKey) } } : prev));
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [draftProvider, draftBaseUrl, draftMoved, draftKey, previewRetry]);

  const handleDraftProviderChange = (providerKey: string) => {
    setDraft((prev) =>
      prev
        ? {
            ...prev,
            provider: providerKey,
            model: defaultModelFor(providerKey),
            base_url: baseUrlFor(providerKey),
            committed_base_url: baseUrlFor(providerKey),
            api_key: '',                 // MODEL1 (max review): a key typed for one provider never goes to another
            key_in: false,
            preview: undefined,
            error: undefined,
          }
        : prev,
    );
  };

  // The check of the key being added: once it is in, with the model and the address chosen, and again when one of them
  // changes. Like the preview, only the latest run may write, and a custom provider without an address is asked nothing.
  const [draftTrial, setDraftTrial] = useState<KeyTrial | undefined>();
  const [draftRetry, setDraftRetry] = useState(0);
  const draftTrialSeq = useRef(0);
  const draftKeyIn = draft?.key_in ?? false;
  const draftModel = draft?.model ?? '';
  useEffect(() => {
    const seq = ++draftTrialSeq.current;
    const key = draftKey;
    if (!draftKeyIn || !key || draftMoved || !draftProvider || !draftModel || (draftProvider === 'custom' && !draftBaseUrl.trim())) {
      setDraftTrial(undefined);
      return;
    }
    setDraftTrial({ state: 'checking', key });
    const check = async (): Promise<KeyTrial> => {
      try {
        const r: TestLlmResult = await testLlm({ provider: draftProvider, model: draftModel, base_url: draftBaseUrl || undefined, api_key: key });
        return r.ok ? { state: 'ok', key, latency: r.latency_ms, at: nowUtc() }
          : { state: 'failed', key, fault: faultOf(r.code), message: withoutKey(r.error, key) };
      } catch {
        return { state: 'failed', key, fault: 'server', message: null };
      }
    };
    void check().then((found) => { if (seq === draftTrialSeq.current) setDraftTrial(found); });
  }, [draftKeyIn, draftKey, draftProvider, draftModel, draftBaseUrl, draftMoved, draftRetry]);

  const handleDraftConfirm = async () => {
    // FIX 1 (spec B3/D3): api_key is deliberately NOT required — keyless
    // configs (ollama, LM Studio, vLLM, …) are legitimate; an empty key just
    // means no Authorization header. The backend accepts empty keys.
    if (!draft || !draft.provider || !draft.model) return;
    // P3: custom has no preset base_url to fall back on — refuse a blank one
    // (mirrors the server-side 422 guard).
    if (draft.provider === 'custom' && !draft.base_url.trim()) return;
    const providerInfo = llmProviders.find((p) => p.key === draft.provider);
    setBusy(-1);
    try {
      const newConfig = await addProviderConfig({
        label: providerInfo?.label ?? draft.provider,
        provider: draft.provider,
        model: draft.model,
        base_url: draft.base_url,
        api_key: draftKey,
      });
      changeList((now) => [...now, newConfig]);
      setDraft(null);
      // Land the master-detail selection on the freshly added config.
      setSelectedId(newConfig.id);
      // Key just saved — fetch the live model list once (doubles as key check).
      modelsFetchedRef.current.add(newConfig.id);
      void loadModels(newConfig.id, true);
      // The launch-time sweep already ran; a config added mid-session would
      // otherwise sit at "not tested" until someone pressed Test. Test it now,
      // which is also the fastest way to tell the user they typed a bad key.
      const works = !draftMoved && draftTrial?.state === 'ok' ? draftTrial : null;
      if (works) setTestStatus((prev) => ({ ...prev, [newConfig.id]: { state: 'ok', latency: works.latency, at: works.at, about: aboutOf(newConfig) } }));
      void handleTestSaved(newConfig.id, !!works);
    } catch (err) {
      // A rejected add MUST surface (never silent) — a validation 422 / network
      // failure otherwise looked like a dead "Add" button. Show the reason on
      // the draft's error channel and keep the draft open for a retry.
      setDraft((prev) =>
        prev
          ? {
              ...prev,
              error: withoutKey(err instanceof Error ? err.message : null, draftKey) ?? 'Add failed',
            }
          : prev,
      );
    } finally {
      setBusy(null);
    }
  };

  const handleDraftCancel = () => setDraft(null);
  /** With no key in the form, or only a shortened one, there is nothing to send: the address on screen is the one the next key is meant for. */
  const withAddress = (d: DraftConfig): DraftConfig => (d.api_key.trim() && !looksShortened(d.api_key) ? d : { ...d, committed_base_url: d.base_url });
  const patchDraft = (patch: Partial<DraftConfig>) => setDraft((prev) => (prev ? { ...prev, ...patch, error: undefined } : prev));

  // --- P3: custom provider helpers ---

  /** Chip click on a SAVED row: fill the field and FOCUS it for review (the Ollama remote chip is a literal placeholder
   *  that MUST be edited). Like a typed address, it is used only after a press. */
  const handleChipFillSaved = (config: ProviderConfig, url: string) => {
    handleAddressChange(config.id, url);
    baseUrlInputRefs.current.get(config.id)?.focus();
  };

  /** Fills the field and focuses it, as on a saved row. */
  const handleChipFillDraft = (url: string) => {
    setDraft((prev) =>
      prev ? { ...prev, base_url: url, error: undefined } : prev,
    );
    document.querySelector<HTMLInputElement>('[data-testid="provider-draft-baseurl"]')?.focus();
  };

  /** P3 custom-row extras: required-base_url hint + quick-pick chips + static
   *  compatibility note. Rendered full-width under the fields of any custom
   *  row (saved or draft). */
  const renderCustomExtras = (opts: {
    baseUrl: string;
    onChip: (url: string) => void;
    requiredTestId: string;
    noteTestId: string;
  }) => (
    <div className="w-full space-y-1.5">
      {!opts.baseUrl.trim() && (
        <p
          data-testid={opts.requiredTestId}
          className="text-[10px] font-mono text-danger"
        >
          {t('settings.customBaseUrlRequired')}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-[12px] text-muted-foreground">
          {t('settings.customQuickFill')}
        </span>
        {CUSTOM_BASE_URL_TEMPLATES.map((tpl) => {
          const label = tpl.labelKey ? t(tpl.labelKey) : tpl.label ?? '';
          return (
            <button
              key={tpl.url}
              type="button"
              // Keeps focus in the field: a blur would make what was typed there the address of the next key.
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => opts.onChip(tpl.url)}
              className="set-value !px-2 !py-0.5 !text-[12px]"
            >
              {label}
            </button>
          );
        })}
      </div>
      <p
        data-testid={opts.noteTestId}
        className="text-[12px] text-muted-foreground"
      >
        {t('settings.customCompatNote')}
      </p>
    </div>
  );

  const providerSelectOptions: SelectOption[] = llmProviders.map((p) => ({
    value: p.key,
    label: `${p.label}${p.native ? ' (Native)' : ''}`,
  }));

  const primaryConfig = providerConfigs.find((config) => config.is_primary);
  const primaryFailed = primaryConfig && statusFor(primaryConfig).status === 'failed';

  if (waiting) {
    return <p role="status" data-testid="provider-waits" className="key-line address-checking">{t('modelKeys.saving')}</p>;
  }
  return (
    <div>
      {primaryFailed && (
        <div data-testid="provider-primary-warning" role="status" className="flex items-start gap-3 py-2 text-[12px]">
          <div className="min-w-0 flex-1">
            <p className="text-danger">{t('settings.defaultNeedsAttention')}</p>
            <p className="text-muted-foreground">{t('settings.defaultNeedsAttentionBody')}</p>
          </div>
          <button type="button" data-testid="provider-review-primary" className="set-value shrink-0"
            onClick={() => select(primaryConfig.id)} disabled={draft !== null}>{t('settings.reviewDefault')}</button>
        </div>
      )}
      {/* One row a model; the selected one unfolds its fields under it. */}
      <div className="model-list">
        {providerConfigs.map((config, idx) => (
          <ProviderCard
            key={config.id}
            config={config}
            index={idx}
            llmProviders={llmProviders}
            selected={!draft && config.id === selectedId}
            onSelect={(id) => select(selectedId === id && !draft ? -1 : id)}
            status={statusFor(config)}
          >
            <ProviderDetailPane
              config={config}
              index={idx}
              busy={busy === config.id}
              providerLabel={llmProviders.find((p) => p.key === config.provider)?.label ?? config.label}
              native={isNative(config.provider)}
              baseUrlPlaceholder={baseUrlFor(config.provider)}
              needsAddress={needsAddress(config.provider)}
              status={statusFor(config)}
              latency={liveFor(config)?.latency}
              justSaved={liveFor(config)?.fresh ?? false}
              typedKey={typedKeys[config.id] ?? null}
              trial={trials[config.id]}
              onKeyType={(v) => setTypedKeys((prev) => ({ ...prev, [config.id]: v }))}
              onKeyCommit={(v) => void tryKey(config.id, v)}
              onKeyReplace={() => { forgetKey(config.id); setTypedKeys((prev) => ({ ...prev, [config.id]: '' })); }}
              onKeyCancel={() => forgetKey(config.id)}
              onKeySaveAnyway={() => void handleKeySaveAnyway(config.id)}
              onCheck={() => void handleTestSaved(config.id)}
              address={addresses[config.id]}
              onAddressChange={(value) => handleAddressChange(config.id, value)}
              onAddressCheck={() => void handleAddressPress(config.id, true)}
              onAddressSave={() => void handleAddressPress(config.id, false)}
              onAddressBack={() => handleAddressBack(config.id)}
              registerBaseUrlRef={(el) => { baseUrlInputRefs.current.set(config.id, el); }}
              onSetPrimary={() => void handleSetPrimary(config.id)}
              onDelete={() => void handleDelete(config.id)}
              modelOptions={optionsForRow(config)}
              modelStaleHint={staleHintFor(config)}
              onModelFocus={() => ensureModelsLoaded(config.id)}
              onModelChange={(v) => void handleModelChange(config.id, v)}
              onModelRefresh={() => void loadModels(config.id, true)}
              showOllamaHint={showOllamaHint(config)}
              modelCapabilities={optionsForRow(config).find((m) => m.id === config.model)?.capabilities ?? []}
              customExtras={
                config.provider === 'custom'
                  ? renderCustomExtras({
                      baseUrl: addresses[config.id]?.value ?? config.base_url,
                      onChip: (url) => handleChipFillSaved(config, url),
                      requiredTestId: `provider-config-custom-required-${idx}`,
                      noteTestId: `provider-config-custom-note-${idx}`,
                    })
                  : null
              }
            />
          </ProviderCard>
        ))}

        {/* Draft (add-new) form as its own card at the end of the list. */}
        {draft && (
          <div data-testid="provider-draft-card" className="py-4">
            <h3 className="mb-4 text-[13px] font-semibold">{t('settings.btnAddModel')}</h3>
            <AddModelForm
              draft={draft}
              trial={draftTrial}
              busy={busy === -1}
              providerLabel={llmProviders.find((p) => p.key === draft.provider)?.label ?? draft.provider}
              providerOptions={providerSelectOptions}
              native={isNative(draft.provider)}
              baseUrlPlaceholder={baseUrlFor(draft.provider)}
              builtInModels={staticModelInfos(draft.provider)}
              onProvider={handleDraftProviderChange}
              onModel={(v) => patchDraft({ model: v })}
              onBaseUrl={(v) => patchDraft({ base_url: v })}
              onBaseUrlBlur={() => setDraft((prev) => (prev ? withAddress(prev) : prev))}
              onAddressCheck={() => setDraft((prev) => (prev ? { ...prev, committed_base_url: prev.base_url } : prev))}
              onKeyType={(v) => setDraft((prev) => (prev ? withAddress({ ...prev, api_key: v, error: undefined }) : prev))}
              onKeyCommit={(v) => patchDraft({ api_key: cleanKey(v), key_in: true })}
              onKeyReplace={() => setDraft((prev) => (prev ? withAddress({ ...prev, api_key: '', key_in: false, error: undefined }) : prev))}
              onKeyRetry={() => setDraftRetry((n) => n + 1)}
              onRetryPreview={() => setPreviewRetry((n) => n + 1)}
              onConfirm={() => void handleDraftConfirm()}
              onCancel={handleDraftCancel}
              customExtras={
                draft.provider === 'custom'
                  ? renderCustomExtras({
                      baseUrl: draft.base_url,
                      onChip: handleChipFillDraft,
                      requiredTestId: 'provider-draft-custom-required',
                      noteTestId: 'provider-draft-custom-note',
                    })
                  : null
              }
            />
          </div>
        )}

      </div>

      {!draft && (
        <div data-setting="" className="flex items-baseline gap-6 py-2 text-[13px]">
          <button type="button" data-testid="provider-add-model" onClick={openDraft} className="set-quiet"
            disabled={llmProviders.length === 0}>{t('settings.btnAddModel')}</button>
        </div>
      )}
    </div>
  );
}
