/**
 * One saved model, as one row of the page: its name, its key and whether it works, in columns that line up down the
 * list; the editable fields are inline underneath when it is the selected one.
 *
 * The row says only THAT a model does not work. Why is in the opened row (ProviderDetailPane), so that the list stays
 * one glance long (owner, 2026-12-28).
 *
 * The card owns no state: selection, status and every handler live in the container.
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import type { ProviderConfig, ProviderOption } from '../../api/client.types';
import type { StatusView } from '../../lib/providerStatus';
import ProviderStatusPill from './ProviderStatusPill';
import { KeyDots, keyTail } from './KeyField';

/** A row from before key_status counts as having a key when the server sent a masked one. */
export const hasKey = (config: ProviderConfig): boolean =>
  config.key_status ? config.key_status === 'set' : !!config.api_key;

export interface ProviderCardProps {
  config: ProviderConfig;
  index: number;
  llmProviders: ProviderOption[];
  selected: boolean;
  onSelect: (id: number) => void;
  status: StatusView;
  /** The editable fields, rendered inline when this card is the selected one. */
  children?: React.ReactNode;
}

export default function ProviderCard({
  config,
  index,
  llmProviders,
  selected,
  onSelect,
  status,
  children,
}: ProviderCardProps) {
  const { t } = useTranslation();
  const label =
    llmProviders.find((p) => p.key === config.provider)?.label ?? config.label ?? config.provider;
  const tail = keyTail(config.api_key);

  return (
    <div data-setting="" data-testid={`provider-card-${index}`} data-selected={selected ? 'true' : 'false'}>
      <button type="button" data-testid={`provider-card-row-${index}`} data-selected={selected ? 'true' : 'false'}
        aria-expanded={selected} aria-controls={`provider-details-${config.id}`} onClick={() => onSelect(config.id)}
        className="model-row">
        <span className="min-w-0">
          <span className="block truncate text-[14px] text-foreground">{label}</span>
          <span className="block truncate text-[12px] text-muted-foreground">
            {config.model}{config.is_primary && <span className="ml-2.5" title={t('settings.primary')}>{t('modelKeys.main')}</span>}</span>
        </span>
        {/* Opened, the key is in its field right below: not twice. */}
        <span className="model-key" data-testid={`provider-row-key-${index}`}>
          {!selected && (hasKey(config)
            ? <><span className="sr-only">{tail ? t('modelKeys.savedAs', { tail }) : t('modelKeys.savedShort')}</span>
              <KeyDots count={4} /><span aria-hidden="true" className="key-tail">{tail}</span></>
            : t(config.key_status === 'undecryptable' ? 'modelKeys.unreadable'
              : status.status === 'ok' ? 'modelKeys.noKeyNeeded' : 'modelKeys.noKey'))}
        </span>
        <ProviderStatusPill status={status.status} testId={`provider-status-${index}`} />
        <ChevronRight aria-hidden className="model-chevron" />
      </button>

      {selected && children && <div id={`provider-details-${config.id}`} className="pb-6 pt-1">{children}</div>}
    </div>
  );
}
