import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ModelInfo, ModelListResult, ProviderOption, ProviderConfig } from '../api/client.types';
import {
  addProviderConfig,
  updateProviderConfig,
  setPrimaryProviderConfig,
  deleteProviderConfig,
  fetchProviderModels,
  previewProviderModels,
  testLlm,
  testProviderConfig,
} from '../api/client';
import type { TestLlmResult } from '../api/client';
import type { SelectOption } from './Select';
import ProviderCard from './settings/ProviderCard';
import ProviderDetailPane from './settings/ProviderDetailPane';
import AddModelForm, { type DraftConfig } from './settings/AddModelForm';
import { faultOf, type KeyFault, type KeyTrial } from './settings/KeyField';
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

/** The check of a SAVED key made in this session, per config id. `fresh`: the key was replaced by the one it checked. */
type TestStatusMap = Record<number, LiveTest & { latency?: number; fresh?: boolean }>;

/** What a check found. `code` says what kind of failure it is; a server that sends none leaves it open. */
type CheckResult = TestLlmResult & { code?: string | null };
/** Now, in the form the server uses for the time of a check (UTC, no zone). */
const nowUtc = () => new Date().toISOString().replace('Z', '');

/** Dynamic model list state per saved config id (lazy, fetched on first focus). */
type RowModelsMap = Record<number, { loading: boolean; result: ModelListResult | null }>;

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
  const trialSeq = useRef<Record<number, number>>({});
  const testSeq = useRef<Record<number, number>>({});
  /** The list as it is now, for what comes back after a wait. */
  const configsRef = useRef(providerConfigs);
  configsRef.current = providerConfigs;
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
  // Rows with base_url edits pending a blur-save.
  const baseUrlDirtyRef = useRef<Set<number>>(new Set());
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
  const statusFor = (config: ProviderConfig) =>
    providerStatus(config, testStatus[config.id]);

  // --- mutations ---

  const handleSetPrimary = async (id: number) => {
    setBusy(id);
    try {
      await setPrimaryProviderConfig(id);
      const updated = providerConfigs.map((c) => ({ ...c, is_primary: c.id === id }));
      onConfigsChange(updated);
    } finally {
      setBusy(null);
    }
  };

  const handleDelete = async (id: number) => {
    // 0.1.55: it deleted at once (with its saved key); now it asks first.
    const cfg = providerConfigs.find((c) => c.id === id);
    if (!(await confirmSheet({ title: t('confirm.providerTitle'),
      body: t('confirm.providerBody', { name: cfg ? `${cfg.label || cfg.provider} · ${cfg.model}` : '' }),
      action: t('confirm.delete') }))) return;
    setBusy(id);
    try {
      await deleteProviderConfig(id);
      const remaining = providerConfigs.filter((c) => c.id !== id);
      onConfigsChange(remaining);
      // Re-anchor the master-detail selection in the SAME batched update as the
      // list change so the detail pane never flashes its empty state before
      // landing on a survivor. The sync effect stays as a backstop for external
      // prop changes that drop the selected id.
      if (selectedId === id) {
        const primary = remaining.find((c) => c.is_primary);
        setSelectedId(primary?.id ?? remaining[0]?.id ?? null);
      }
      baseUrlInputRefs.current.delete(id);
      forgetKey(id);
      // SQLite reuses INTEGER PRIMARY KEY values (no AUTOINCREMENT) — purge every
      // per-row cache so a future config reusing this id starts clean instead of
      // inheriting stale models / dirty flags / fetch epoch. This includes the
      // persisted CapabilityBadges overrides (localStorage), which would
      // otherwise leak onto a new config reclaiming this id + model string.
      purgeCapabilityOverrides(id);
      modelsFetchedRef.current.delete(id);
      baseUrlDirtyRef.current.delete(id);
      setRowModels((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
      // Clear test status for deleted row
      setTestStatus((prev) => {
        const next = { ...prev };
        delete next[id];
        return next;
      });
    } finally {
      setBusy(null);
    }
  };

  /** The server drops the stored verdict on any change to what gets called (provider_config_service.update_config); the
   *  row has to agree, or it would vouch for something nobody has tried. */
  const NO_VERDICT = { last_health: null, last_health_at: null, last_health_detail: null };

  /** Forgets what is known about a row, and any answer still on its way about what it was before. */
  const dropVerdict = (id: number) => {
    testSeq.current[id] = (testSeq.current[id] ?? 0) + 1;
    setTestStatus((prev) => ({ ...prev, [id]: { state: 'idle' } }));
  };

  const handleModelChange = async (config: ProviderConfig, model: string) => {
    // A row nobody has checked may have a new address: its key goes there by "Check now", not by picking a model.
    const known = statusFor(config).status !== 'untested';
    onConfigsChange(providerConfigs.map((c) => (c.id === config.id ? { ...c, model, ...NO_VERDICT } : c)));
    dropVerdict(config.id);
    try {
      await updateProviderConfig(config.id, { model });
    } catch {
      onConfigsChange(providerConfigs);
      return;
    }
    if (known) void handleTestSaved(config.id);
  };

  /** Local-only (optimistic) edit — no network. Used by blur-saved fields. */
  const handleLocalFieldChange = (
    config: ProviderConfig,
    field: 'base_url',
    value: string,
  ) => {
    baseUrlDirtyRef.current.add(config.id);
    onConfigsChange(
      providerConfigs.map((c) => (c.id === config.id ? { ...c, [field]: value } : c)),
    );
  };

  /** Persist base_url on blur only (never per-keystroke). Saved, not checked: leaving a field is not a decision, and a
   *  check would send the saved key to whatever stands in it. It goes to a new address by a press ("Check now"). */
  const handleBaseUrlBlur = (config: ProviderConfig, value: string) => {
    if (!baseUrlDirtyRef.current.has(config.id)) return;
    // A custom row with a still-blank base_url would 422: the required hint stays, and a later blur tries again.
    if (config.provider === 'custom' && !value.trim()) return;
    void saveAddress(config.id, value);
  };

  /** The save of a row's address that is on its way, if one is: true once the server has it. */
  const addressSaves = useRef<Record<number, Promise<boolean>>>({});
  const saveAddress = (id: number, value: string): Promise<boolean> => {
    baseUrlDirtyRef.current.delete(id);
    dropVerdict(id);
    onConfigsChange(configsRef.current.map((c) => (c.id === id ? { ...c, base_url: value, ...NO_VERDICT } : c)));
    const save = updateProviderConfig(id, { base_url: value }).then(() => true, () => {
      // The write failed — mark the row dirty again so the next blur retries
      // instead of silently showing a base_url the server never received.
      baseUrlDirtyRef.current.add(id);
      return false;
    }).finally(() => { if (addressSaves.current[id] === save) delete addressSaves.current[id]; });
    addressSaves.current[id] = save;
    return save;
  };

  /** For a press that sends or saves a key: does the server have the address that is on screen now? True at once when
   *  nothing is pending. The key and the address are saved by two requests, and a key must not end up beside an address
   *  it was not meant for. Looks at the moment of the press, never later: what is typed after it was not pressed for. */
  const addressSettled = (id: number): true | Promise<boolean> => {
    if (!baseUrlDirtyRef.current.has(id)) return addressSaves.current[id] ?? true;
    const config = configsRef.current.find((c) => c.id === id);
    if (!config || (config.provider === 'custom' && !config.base_url.trim())) return Promise.resolve(false);
    return saveAddress(id, config.base_url);
  };

  const addressOf = (id: number) => configsRef.current.find((c) => c.id === id)?.base_url;
  /** Is the address still the one a press was made with? Not while it is being typed, nor once it is another. */
  const stillAt = (id: number, pressed: string | undefined) => !baseUrlDirtyRef.current.has(id) && addressOf(id) === pressed;

  // --- replacing a key: checked first, saved when it works ---

  const without = <T,>(map: Record<number, T>, id: number): Record<number, T> => {
    if (!(id in map)) return map;
    const next = { ...map };
    delete next[id];
    return next;
  };

  /** Drops a typed or unsaved key, and any answer still on its way for it. The saved key is not touched. */
  const forgetKey = (id: number) => {
    trialSeq.current[id] = (trialSeq.current[id] ?? 0) + 1;
    setTypedKeys((prev) => without(prev, id));
    setTrials((prev) => without(prev, id));
  };

  /** Saves a key and shows it as the row's own. A failed save keeps it as a trial, so nothing has to be pasted twice. */
  const saveKey = async (id: number, key: string): Promise<boolean> => {
    const seq = trialSeq.current[id];
    try {
      await updateProviderConfig(id, { api_key: key });
    } catch {
      if (trialSeq.current[id] === seq) setTrials((prev) => ({ ...prev, [id]: { state: 'failed', key, fault: 'unsaved', message: null } }));
      return false;
    }
    // The request needs the real key; the config list, which everything on the page reads, never gets it.
    onConfigsChange(configsRef.current.map((c) =>
      c.id === id ? { ...c, api_key: maskSecretForDisplay(key), key_status: 'set', ...NO_VERDICT } : c));
    if (trialSeq.current[id] === seq) forgetKey(id);
    return true;
  };

  /** Checks a new key with what the row shows now, and saves it only when it works: a bad paste replaces nothing. */
  const tryKey = async (id: number, typed: string) => {
    const key = typed.trim();
    if (!key) return;
    const seq = (trialSeq.current[id] ?? 0) + 1;
    trialSeq.current[id] = seq;
    setTypedKeys((prev) => without(prev, id));
    setTrials((prev) => ({ ...prev, [id]: { state: 'checking', key } }));
    const fail = (fault: KeyFault, message: string | null = null) => {
      if (trialSeq.current[id] === seq) setTrials((prev) => ({ ...prev, [id]: { state: 'failed', key, fault, message } }));
    };
    const pressed = addressOf(id);
    const settled = addressSettled(id);
    if (settled !== true && !await settled) return fail('server');
    if (trialSeq.current[id] !== seq) return;
    // The key goes to the address it was pasted for. To one typed since then, only by another press.
    if (!stillAt(id, pressed)) return fail('moved');
    for (;;) {
      const asked = configsRef.current.find((c) => c.id === id);
      if (!asked) return;
      let result: CheckResult;
      try {
        result = await testLlm({ provider: asked.provider, model: asked.model, base_url: asked.base_url || undefined, api_key: key });
      } catch {
        return fail('server');
      }
      if (trialSeq.current[id] !== seq) return;
      if (!stillAt(id, pressed)) return fail('moved');
      if (configsRef.current.find((c) => c.id === id)?.model !== asked.model) continue;   // another model: ask about that
      if (!result.ok) return fail(faultOf(result.code), result.error ?? null);
      if (await saveKey(id, key) && stillAt(id, pressed)) {
        setTestStatus((prev) => ({ ...prev, [id]: { state: 'ok', latency: result.latency_ms, at: nowUtc(), fresh: true } }));
        // Saving cleared the stored verdict; this stores the new one. It answers in the background: the page knows already.
        void handleTestSaved(id, true);
      }
      return;
    }
  };

  const handleKeySaveAnyway = async (id: number) => {
    const trial = trials[id];
    if (!trial) return;
    const fail = (fault: KeyFault) =>
      setTrials((prev) => (prev[id] === trial ? { ...prev, [id]: { state: 'failed', key: trial.key, fault, message: null } } : prev));
    const pressed = addressOf(id);
    const settled = addressSettled(id);
    if (settled !== true && !await settled) return fail('unsaved');
    if (!stillAt(id, pressed)) return fail('moved');
    if (await saveKey(id, trial.key) && stillAt(id, pressed)) void handleTestSaved(id);
  };

  /** One row is open at a time; a key that was not saved does not outlive its row. One being checked finishes. */
  const closeRow = () => {
    if (selectedId === null) return;
    if (trials[selectedId]?.state !== 'checking') forgetKey(selectedId);
    setTestStatus((prev) => (prev[selectedId]?.fresh ? { ...prev, [selectedId]: { ...prev[selectedId], fresh: false } } : prev));
  };
  const select = (id: number) => {
    closeRow();
    setSelectedId(id);
  };

  /** Checks a saved model and stores what was found. `quiet`: the page already says it works; only a failure changes that. */
  const handleTestSaved = async (id: number, quiet = false) => {
    // Only the latest check of a row may write: one of the old key can answer after the new key was saved.
    const seq = (testSeq.current[id] ?? 0) + 1;
    testSeq.current[id] = seq;
    if (!quiet) setTestStatus((prev) => ({ ...prev, [id]: { state: 'testing' } }));
    let found: TestStatusMap[number];
    try {
      const result: TestLlmResult = await testProviderConfig(id);
      if (result.ok && quiet) return;
      found = result.ok ? { state: 'ok', latency: result.latency_ms, at: nowUtc() }
        : { state: 'failed', error: result.error ?? 'Test failed', at: nowUtc() };
    } catch (err) {
      if (quiet) return;                               // our own server: nothing learned about the key
      found = { state: 'failed', error: err instanceof Error ? err.message : 'Test failed', at: nowUtc() };
    }
    if (testSeq.current[id] === seq) setTestStatus((prev) => ({ ...prev, [id]: found }));
  };

  /** "Check now" and "Check again". */
  const handleCheck = async (id: number) => {
    const pressed = addressOf(id);
    const settled = addressSettled(id);
    if (settled !== true) {
      setTestStatus((prev) => ({ ...prev, [id]: { state: 'testing' } }));
      const saved = await settled;
      if (!saved) return setTestStatus((prev) => ({ ...prev, [id]: { state: 'failed', error: t('modelKeys.noAnswer'), at: nowUtc() } }));
      if (!stillAt(id, pressed)) return dropVerdict(id);
    }
    void handleTestSaved(id);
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
  // counts once the field is left (committed_base_url), so a key never goes to an address still being typed.
  const [previewRetry, setPreviewRetry] = useState(0);
  const previewSeq = useRef(0);
  const draftProvider = draft?.provider;
  const draftBaseUrl = draft?.committed_base_url ?? '';
  const draftKey = draft?.api_key ?? '';
  useEffect(() => {
    const seq = ++previewSeq.current;
    if (!draftProvider || !draftKey.trim() || (draftProvider === 'custom' && !draftBaseUrl.trim())) {
      setDraft((prev) => (prev?.preview ? { ...prev, preview: undefined } : prev));
      return;
    }
    const timer = setTimeout(() => {
      setDraft((prev) => (prev ? { ...prev, preview: { state: 'loading', models: [], error: null } } : prev));
      previewProviderModels({ provider: draftProvider, base_url: draftBaseUrl, api_key: draftKey })
        .then((r) => {
          if (seq !== previewSeq.current) return;
          setDraft((prev) => (prev ? { ...prev, preview: {
            state: r.source === 'api' ? 'live' : 'built-in', models: r.models, error: r.error } } : prev));
        })
        .catch((e: unknown) => {
          if (seq !== previewSeq.current) return;
          setDraft((prev) => (prev ? { ...prev, preview: {
            state: 'built-in', models: [], error: e instanceof Error ? e.message : String(e) } } : prev));
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [draftProvider, draftBaseUrl, draftKey, previewRetry]);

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
    const key = draftKey.trim();
    if (!draftKeyIn || !key || !draftProvider || !draftModel || (draftProvider === 'custom' && !draftBaseUrl.trim())) {
      setDraftTrial(undefined);
      return;
    }
    setDraftTrial({ state: 'checking', key });
    const check = async (): Promise<KeyTrial> => {
      try {
        const r: CheckResult = await testLlm({ provider: draftProvider, model: draftModel, base_url: draftBaseUrl || undefined, api_key: key });
        return r.ok ? { state: 'ok', key, latency: r.latency_ms, at: nowUtc() }
          : { state: 'failed', key, fault: faultOf(r.code), message: r.error ?? null };
      } catch {
        return { state: 'failed', key, fault: 'server', message: null };
      }
    };
    void check().then((found) => { if (seq === draftTrialSeq.current) setDraftTrial(found); });
  }, [draftKeyIn, draftKey, draftProvider, draftModel, draftBaseUrl, draftRetry]);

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
        api_key: draft.api_key,
      });
      onConfigsChange([...providerConfigs, newConfig]);
      setDraft(null);
      // Land the master-detail selection on the freshly added config.
      setSelectedId(newConfig.id);
      // Key just saved — fetch the live model list once (doubles as key check).
      modelsFetchedRef.current.add(newConfig.id);
      void loadModels(newConfig.id, true);
      // The launch-time sweep already ran; a config added mid-session would
      // otherwise sit at "not tested" until someone pressed Test. Test it now,
      // which is also the fastest way to tell the user they typed a bad key.
      if (draftTrial?.state === 'ok') setTestStatus((prev) => ({ ...prev, [newConfig.id]: { state: 'ok', latency: draftTrial.latency, at: draftTrial.at } }));
      void handleTestSaved(newConfig.id, draftTrial?.state === 'ok');
    } catch (err) {
      // A rejected add MUST surface (never silent) — a validation 422 / network
      // failure otherwise looked like a dead "Add" button. Show the reason on
      // the draft's error channel and keep the draft open for a retry.
      setDraft((prev) =>
        prev
          ? {
              ...prev,
              error: err instanceof Error ? err.message : 'Add failed',
            }
          : prev,
      );
    } finally {
      setBusy(null);
    }
  };

  const handleDraftCancel = () => setDraft(null);
  const patchDraft = (patch: Partial<DraftConfig>) => setDraft((prev) => (prev ? { ...prev, ...patch, error: undefined } : prev));

  // --- P3: custom provider helpers ---

  /** Chip click on a SAVED row: fill the field (marks dirty) and FOCUS it —
   *  never auto-persist. The user reviews/edits the template (the Ollama
   *  remote chip is a literal placeholder that MUST be edited) and the
   *  natural blur performs the save via the existing dirty/blur machinery. */
  const handleChipFillSaved = (config: ProviderConfig, url: string) => {
    handleLocalFieldChange(config, 'base_url', url);
    baseUrlInputRefs.current.get(config.id)?.focus();
  };

  /** Fills the field and focuses it, as on a saved row: the address counts when the field is left. */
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
              // Keeps focus in the field: a blur would commit what was typed there, and the key would go to it.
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
              status={statusFor(config)}
              latency={testStatus[config.id]?.latency}
              justSaved={testStatus[config.id]?.fresh ?? false}
              typedKey={typedKeys[config.id] ?? null}
              trial={trials[config.id]}
              onKeyType={(v) => setTypedKeys((prev) => ({ ...prev, [config.id]: v }))}
              onKeyCommit={(v) => void tryKey(config.id, v)}
              onKeyReplace={() => { forgetKey(config.id); setTypedKeys((prev) => ({ ...prev, [config.id]: '' })); }}
              onKeyCancel={() => forgetKey(config.id)}
              onKeySaveAnyway={() => void handleKeySaveAnyway(config.id)}
              onCheck={() => void handleCheck(config.id)}
              onBaseUrlChange={(value) => handleLocalFieldChange(config, 'base_url', value)}
              onBaseUrlBlur={(value) => handleBaseUrlBlur(config, value)}
              registerBaseUrlRef={(el) => { baseUrlInputRefs.current.set(config.id, el); }}
              onSetPrimary={() => void handleSetPrimary(config.id)}
              onDelete={() => void handleDelete(config.id)}
              modelOptions={optionsForRow(config)}
              modelStaleHint={staleHintFor(config)}
              onModelFocus={() => ensureModelsLoaded(config.id)}
              onModelChange={(v) => void handleModelChange(config, v)}
              onModelRefresh={() => void loadModels(config.id, true)}
              showOllamaHint={showOllamaHint(config)}
              modelCapabilities={optionsForRow(config).find((m) => m.id === config.model)?.capabilities ?? []}
              customExtras={
                config.provider === 'custom'
                  ? renderCustomExtras({
                      baseUrl: config.base_url,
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
              onBaseUrlBlur={() => setDraft((prev) => (prev ? { ...prev, committed_base_url: prev.base_url } : prev))}
              onKeyType={(v) => patchDraft({ api_key: v })}
              onKeyCommit={(v) => patchDraft({ api_key: v.trim(), key_in: true })}
              onKeyReplace={() => patchDraft({ api_key: '', key_in: false })}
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
