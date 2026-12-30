/**
 * Add model: provider, key, model. A key is checked as soon as it is in (pasted, or the field left), with the model
 * chosen below it; the provider's own model list comes with it (MODEL1, v0.1.64). Nothing is saved until Add. An address
 * changed after the key gets that key only by a press.
 *
 * Owns no state: the container (ProviderConfigList) does.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle } from 'lucide-react';
import type { ModelInfo } from '../../api/client.types';
import Select, { type SelectOption } from '../Select';
import ModelCombobox from '../ModelCombobox';
import ToolTransportWarning from './ToolTransportWarning';
import KeyField, { looksShortened, ShortenedLine, TrialLine, type KeyTrial } from './KeyField';
import { INPUT_CLS, LABEL_CLS } from './ProviderDetailPane';

/** Draft state for the add-new flow (owned by the container as state). */
export interface DraftConfig {
  provider: string;
  model: string;
  base_url: string;
  /** The only address a key may go to: the one on screen when the key came, or the one "Check now" was pressed for. */
  committed_base_url: string;
  api_key: string;
  /** The key is in (pasted, Enter, or the field left): it is shown as dots and checked. */
  key_in: boolean;
  /** Why Add was refused. */
  error?: string;
  /** MODEL1: the provider's answer to the typed key. Absent until a key is typed; "built-in" carries the reason. */
  preview?: { state: 'loading' | 'live' | 'built-in'; models: ModelInfo[]; error: string | null };
}

export default function AddModelForm({ draft, trial, busy, providerLabel, providerOptions, native, baseUrlPlaceholder, builtInModels,
  customExtras, onProvider, onModel, onBaseUrl, onBaseUrlBlur, onAddressCheck, onKeyType, onKeyCommit, onKeyReplace, onKeyRetry, onRetryPreview,
  onConfirm, onCancel }: {
  draft: DraftConfig;
  trial?: KeyTrial;
  busy: boolean;
  providerLabel: string;
  providerOptions: SelectOption[];
  native: boolean;
  baseUrlPlaceholder: string;
  builtInModels: ModelInfo[];
  customExtras: React.ReactNode;
  onProvider: (key: string) => void;
  onModel: (v: string) => void;
  onBaseUrl: (v: string) => void;
  onBaseUrlBlur: () => void;
  onAddressCheck: () => void;
  onKeyType: (v: string) => void;
  onKeyCommit: (v: string) => void;
  onKeyReplace: () => void;
  onKeyRetry: () => void;
  onRetryPreview: () => void;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const { preview } = draft;
  const modelSource = preview?.state === 'live' ? 'live' : preview?.state === 'loading' ? 'loading' : 'built-in';
  const models = preview?.state === 'live' ? preview.models : builtInModels;
  const failed = trial?.state === 'failed';
  const shortened = looksShortened(draft.api_key);
  return (
    <div data-testid="provider-detail-pane" className="set-fields min-w-0 space-y-3.5">
      <div className="min-w-0">
        <span className={LABEL_CLS}>{t('settings.providerLabel')}</span>
        <Select value={draft.provider} onChange={onProvider} options={providerOptions}
          placeholder={t('settings.addModelChooseProvider')} ariaLabel="Provider" />
      </div>

      {/* Shown while choosing, not only after saving: the point is to catch
          someone before they pick a provider whose tools will never fire. */}
      {draft.provider && <ToolTransportWarning provider={draft.provider} />}

      {/* Base URL (non-native providers only): part of the draft payload, and where the key below is sent */}
      {draft.provider && !native && (
        <div className="min-w-0">
          <span className={LABEL_CLS}>{t('settings.labelBaseUrl')}</span>
          <input type="text" data-testid="provider-draft-baseurl" value={draft.base_url} onChange={(e) => onBaseUrl(e.target.value)}
            onBlur={onBaseUrlBlur} placeholder={baseUrlPlaceholder || t('settings.labelBaseUrl')} aria-label={t('settings.labelBaseUrl')}
            className={INPUT_CLS} />
          {draft.base_url !== draft.committed_base_url && draft.api_key.trim() && !shortened && (draft.base_url.trim() || draft.provider !== 'custom') && (
            <div className="key-line" role="status" data-testid="provider-draft-address-line">
              <b>{t('modelKeys.keyNotSent')}</b>
              <button type="button" data-testid="provider-draft-address-check" onClick={onAddressCheck}>{t('modelKeys.checkNow')}</button>
            </div>
          )}
        </div>
      )}

      {/* MODEL1: the key comes before the model, so the model list can be the provider's own. */}
      <div className="min-w-0">
        <label htmlFor="provider-draft-key" className={LABEL_CLS}>{t('settings.labelConfigApiKey')}</label>
        <KeyField id="provider-draft-key" testId="provider-draft-key"
          shown={draft.key_in ? draft.api_key : null}
          look={trial?.state === 'checking' ? 'checking' : trial?.state === 'ok' ? 'works' : failed && trial.fault === 'key' ? 'refused' : 'rest'}
          typed={draft.api_key} placeholder={t('settings.labelConfigApiKey')} disabled={!draft.provider}
          onType={onKeyType} onCommit={onKeyCommit} onReplace={onKeyReplace}
          replaceLabel={t(failed ? 'modelKeys.pasteAnother' : 'modelKeys.replace')} />
        {trial
          ? <TrialLine trial={trial} isNew={false} provider={providerLabel} testId="provider-draft-trial" onRetry={onKeyRetry} />
          : shortened ? <ShortenedLine testId="provider-draft-shortened" /> : draft.provider && (
            <p data-testid="provider-draft-key-hint" className="key-line">{t('settings.addModelKeyHint', { provider: providerLabel })}</p>
          )}
      </div>

      {/* A failed fetch: the built-in list, marked, with the reason and a way to ask again. A failed check above says why already. */}
      {preview?.state === 'built-in' && !failed && (
        <div data-testid="provider-draft-fallback" role="status"
          className="min-w-0 flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-xs text-foreground">
          <AlertTriangle aria-hidden="true" className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
          <div className="min-w-0 flex-1 space-y-0.5">
            <p>{t('settings.addModelFallback', { provider: providerLabel })}</p>
            {preview.error && <p className="text-muted-foreground break-words">{preview.error}</p>}
          </div>
          <button type="button" data-testid="provider-draft-retry" onClick={onRetryPreview}
            className="shrink-0 rounded-md border border-border px-2 py-1 text-xs hover:border-border-strong">
            {t('settings.addModelRetry')}
          </button>
        </div>
      )}

      {/* Model: the provider's live list once it answered, else the built-in list (marked). */}
      <div className="min-w-0">
        <div className="flex items-baseline justify-between gap-2">
          <span className={LABEL_CLS}>{t('settings.modelLabel')}</span>
          {draft.provider && (
            <span data-testid="provider-draft-model-source" data-source={modelSource}
              className={`text-xs ${modelSource === 'live' ? 'text-foreground' : 'text-muted-foreground'}`}>
              {modelSource === 'live'
                ? t('settings.addModelLive', { provider: providerLabel, count: models.length })
                : modelSource === 'loading'
                  ? t('settings.addModelLoading', { provider: providerLabel })
                  : t('settings.addModelBuiltIn')}
            </span>
          )}
        </div>
        <ModelCombobox data-testid="provider-draft-model" value={draft.model} onChange={onModel} options={models}
          disabled={!draft.provider} ariaLabel="Model" />
      </div>

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button type="button" data-testid="provider-draft-confirm" onClick={onConfirm}
          disabled={!draft.provider || !draft.model || (draft.provider === 'custom' && !draft.base_url.trim()) || shortened || busy}
          className="rounded-[9px] bg-foreground px-3 py-[5px] text-[13px] text-background transition-opacity hover:opacity-90 disabled:opacity-30">
          {t(failed ? 'modelKeys.addAnyway' : 'settings.btnAddConfirm')}
        </button>
        {/* Once Add is on its way it can't be taken back. */}
        <button type="button" onClick={onCancel} disabled={busy} className="set-value disabled:opacity-40">{t('common.cancel')}</button>
      </div>

      {/* A rejected addProviderConfig must surface here (never silent) so the draft stays open with an actionable reason. */}
      {draft.error && <p data-testid="provider-draft-error" className="text-[12px] text-danger">{draft.error}</p>}

      {/* P3: custom-provider extras (hint / quick-pick chips / compat note) */}
      {customExtras}
    </div>
  );
}
