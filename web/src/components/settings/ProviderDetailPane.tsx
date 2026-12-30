/**
 * The fields of one saved model, opened under its row: the key first, then the model, then what is rarely needed.
 *
 * Owns no state: what is checked, saved and kept is decided in the container (ProviderConfigList). The provider of a
 * saved model is fixed: another provider needs another key, so it is another entry (Add model).
 */

import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import type { ModelInfo, ProviderConfig } from '../../api/client.types';
import type { StatusView } from '../../lib/providerStatus';
import ModelCombobox from '../ModelCombobox';
import CapabilityBadges from './CapabilityBadges';
import UnpricedNote from '../models/UnpricedNote';
import ToolTransportWarning from './ToolTransportWarning';
import AddressField, { type AddressTrial } from './AddressField';
import KeyField, { looksShortened, ShortenedLine, TrialLine, type KeyTrial } from './KeyField';
import { hasKey } from './ProviderCard';
import { formatRelativeTime } from './relativeTime';

export const INPUT_CLS = 'set-value set-wide !py-2';
export const LABEL_CLS = 'block mb-1.5 text-xs font-medium font-sans text-muted-foreground';

export interface ProviderDetailPaneProps {
  config: ProviderConfig;
  index: number;
  busy: boolean;
  providerLabel: string;
  native: boolean;
  baseUrlPlaceholder: string;
  status: StatusView;
  /** Round-trip time of a check made in this session; not kept by the server. */
  latency?: number;
  /** The key was replaced just now and works. */
  justSaved: boolean;

  /** What is typed for a new key; null while the saved one is shown. */
  typedKey: string | null;
  trial?: KeyTrial;
  onKeyType: (value: string) => void;
  onKeyCommit: (value: string) => void;
  onKeyReplace: () => void;
  onKeyCancel: () => void;
  onKeySaveAnyway: () => void;
  onCheck: () => void;

  /** A changed address, until it is in use. */
  address?: AddressTrial;
  onAddressChange: (value: string) => void;
  onAddressCheck: () => void;
  onAddressSave: () => void;
  onAddressBack: () => void;
  registerBaseUrlRef: (el: HTMLInputElement | null) => void;
  onSetPrimary: () => void;
  onDelete: () => void;

  modelOptions: ModelInfo[];
  modelStaleHint?: string;
  onModelFocus: () => void;
  onModelChange: (value: string) => void;
  onModelRefresh: () => void;
  showOllamaHint: boolean;
  /** API-derived capabilities of the selected model (tools/vision/reasoning). */
  modelCapabilities: string[];
  customExtras: React.ReactNode;
  /** No preset address stands behind an empty field: a custom entry, or a provider this version does not know. */
  needsAddress: boolean;
}

export default function ProviderDetailPane(props: ProviderDetailPaneProps) {
  const { t } = useTranslation();
  const { config, index, status, trial, typedKey, address } = props;
  const newAddress = !!address && address.state !== 'saved';
  // Open from the start for a custom entry and for an address that waits for a press; after that it is the owner's.
  const details = useRef<HTMLDetailsElement>(null);
  const [startsOpen] = useState(config.provider === 'custom' || newAddress);
  // A key that waits goes out by a press, and the address it goes to has to be in view for that.
  const keyWaits = trial?.state === 'waiting';
  useEffect(() => { if (keyWaits && details.current) details.current.open = true; }, [keyWaits]);
  const keyId = `provider-config-key-${index}`;
  const saved = hasKey(config);
  // A model that answers without a key needs none; the field comes when it is asked for.
  const keyless = !saved && config.key_status !== 'undecryptable' && status.status === 'ok' && typedKey === null && !trial;
  // The server falls back to a preset address; a custom entry has none, and the key must not go anywhere else.
  const noAddress = props.needsAddress && !config.base_url.trim();
  const shown = trial ? trial.key : typedKey === null && saved ? config.api_key : null;
  const look = trial ? (trial.state === 'checking' ? 'checking' : trial.state === 'failed' && trial.fault === 'key' ? 'refused' : 'rest')
    : status.status === 'testing' ? 'checking' : props.justSaved ? 'works' : 'rest';

  return (
    <div data-testid="provider-detail-pane" className="set-fields min-w-0 space-y-3.5">
      <div>
        {!keyless && <>
          <label htmlFor={keyId} className={LABEL_CLS}>{t('settings.labelConfigApiKey')}</label>
          <KeyField
            id={keyId}
            testId={keyId}
            shown={shown}
            look={look}
            typed={typedKey ?? ''}
            placeholder={t(config.key_status === 'undecryptable' ? 'settings.keyReenter' : saved ? 'modelKeys.pasteNew' : 'modelKeys.pasteFirst')}
            disabled={noAddress}
            focusInput={typedKey !== null}
            onType={props.onKeyType}
            onCommit={props.onKeyCommit}
            onCancel={typedKey !== null && (saved || status.status === 'ok') ? props.onKeyCancel : undefined}
            onReplace={props.onKeyReplace}
            replaceLabel={t(trial?.state === 'failed' ? 'modelKeys.pasteAnother' : 'modelKeys.replace')}
          />
        </>}
        {trial ? (
          <TrialLine trial={trial} isNew={saved} withAddress={newAddress} provider={props.providerLabel} testId={`provider-config-trial-${index}`}
            onRetry={() => props.onKeyCommit(trial.key)} onKeep={saved ? props.onKeyCancel : undefined} onSave={props.onKeySaveAnyway} />
        ) : looksShortened(typedKey ?? '') ? (
          <ShortenedLine testId={`provider-config-shortened-${index}`} />
        ) : typedKey !== null && saved ? (
          <div className="key-line"><span>{t(newAddress ? 'modelKeys.pasteWaits' : 'modelKeys.oldStays')}</span></div>
        ) : noAddress ? (
          <div className="key-line"><span>{t('modelKeys.addressFirst')}</span></div>
        ) : (
          <Verdict {...props} saved={saved} keyless={keyless} />
        )}
        {config.key_status === 'undecryptable' && !trial && (
          <p data-testid={`provider-config-key-undecryptable-${index}`} className="mt-1 text-[12px] text-danger">
            {t('settings.keyUndecryptableReason')}
          </p>
        )}
      </div>

      <ToolTransportWarning provider={config.provider} />

      {/* Model combobox (dynamic catalog, lazy-fetched on first focus) */}
      <div className="min-w-0" onFocus={props.onModelFocus}>
        <span className={LABEL_CLS}>{t('settings.modelLabel')}</span>
        <ModelCombobox
          data-testid={`provider-config-model-${index}`}
          value={config.model}
          onChange={props.onModelChange}
          options={props.modelOptions}
          staleHint={props.modelStaleHint}
          onRefresh={props.onModelRefresh}
          ariaLabel="Model"
        />
        <UnpricedNote className="mt-1" provider={config.provider} model={config.model} />
        {props.showOllamaHint && (
          <p data-testid={`provider-config-ollama-hint-${index}`} className="mt-1 text-[12px] text-muted-foreground">
            {t('settings.ollamaNotDetected')}{' '}
            <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className="underline text-foreground">
              {t('settings.ollamaDownload')}
            </a>
          </p>
        )}
      </div>

      {/* The rare things on one line: the address and abilities unfold, the two actions stand at its right end. */}
      <div className="relative">
        <details
          ref={details}
          open={startsOpen || undefined}
          data-testid={`provider-config-advanced-${index}`}
          className="group/connection"
        >
          <summary className="set-quiet inline-flex items-center gap-1.5 cursor-pointer list-none text-[13px] [&::-webkit-details-marker]:hidden">
            {t('modelKeys.details')}
            <ChevronRight className="h-3.5 w-3.5 transition-transform group-open/connection:rotate-90" aria-hidden />
          </summary>
          <div className="space-y-4 pt-4">
            {!props.native && (
              <div className="min-w-0">
                <label htmlFor={`provider-config-baseurl-${index}`} className={LABEL_CLS}>{t('settings.labelBaseUrl')}</label>
                <AddressField
                  id={`provider-config-baseurl-${index}`}
                  value={config.base_url}
                  trial={address}
                  status={status.status}
                  inUse={config.base_url || props.baseUrlPlaceholder}
                  required={props.needsAddress}
                  withKey={!!trial}
                  placeholder={props.baseUrlPlaceholder || t('settings.labelBaseUrl')}
                  label={t('settings.labelBaseUrl')}
                  className={INPUT_CLS}
                  inputRef={props.registerBaseUrlRef}
                  onChange={props.onAddressChange}
                  onCheck={props.onAddressCheck}
                  onSave={props.onAddressSave}
                  onBack={props.onAddressBack}
                />
              </div>
            )}
            <div>
              <CapabilityBadges configId={config.id} model={config.model} capabilities={props.modelCapabilities} />
              <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{t('settings.capabilityDisplayNote')}</p>
            </div>
            {props.customExtras}
          </div>
        </details>
        {/* The main model can be neither made main nor deleted: another one has to be main first. */}
        {!config.is_primary && (
          <div className="absolute right-0 top-[3px] flex gap-5 text-[13px]">
            <button type="button" data-testid={`provider-config-primary-${index}`} className="set-quiet" disabled={props.busy}
              onClick={props.onSetPrimary}>{t('modelKeys.makeMain')}</button>
            <button type="button" data-testid={`provider-config-delete-${index}`} className="set-quiet hover:!text-danger" disabled={props.busy}
              onClick={props.onDelete}>{t('modelKeys.remove')}</button>
          </div>
        )}
      </div>
    </div>
  );
}

/** What the last check of the SAVED key found: the one place that says why a model does not work. */
function Verdict({ index, status, latency, justSaved, saved, keyless, onCheck, onKeyReplace }:
  ProviderDetailPaneProps & { saved: boolean; keyless: boolean }) {
  const { t } = useTranslation();
  if (status.status === 'testing') {
    return <div className="key-line" role="status"><b>{t(saved ? 'modelKeys.checkingThis' : 'modelKeys.checking')}</b></div>;
  }
  const when = status.at && formatRelativeTime(status.at, t);
  return (
    <div className="key-line" role="status" data-testid={`provider-config-verdict-${index}`}>
      <b className={status.status === 'failed' ? 'text-danger' : ''}>{t(
        status.status === 'failed' ? 'modelKeys.notWorking'
          : status.status === 'untested' ? 'modelKeys.unchecked'
            : !saved ? 'modelKeys.noKeyNeeded' : justSaved ? 'modelKeys.newWorks' : 'modelKeys.thisWorks')}</b>
      {when && <span>{status.status === 'ok' && latency != null
        ? t('modelKeys.checkedTook', { when, seconds: Math.max(0.1, latency / 1000).toFixed(1) })
        : t('modelKeys.checked', { when })}</span>}
      <button type="button" data-testid={`provider-config-test-${index}`} onClick={onCheck}>
        {t(status.status === 'untested' ? 'modelKeys.checkNow' : 'modelKeys.checkAgain')}</button>
      {keyless && <button type="button" data-testid={`provider-config-add-key-${index}`} onClick={onKeyReplace}>{t('modelKeys.addKey')}</button>}
      {status.status === 'failed' && status.reason && <p data-testid={`provider-reason-${index}`}>{status.reason}</p>}
    </div>
  );
}
