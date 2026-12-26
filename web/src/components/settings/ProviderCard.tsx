/**
 * One saved model, as one row of the page: a summary that is always visible,
 * and the editable fields inline underneath when it is the selected one.
 *
 * This replaces a left list + right detail pane. That split cost the fields half
 * the width for no benefit — there was never more than one detail pane, so the
 * right column was empty space whenever nothing was selected, and cramped
 * whenever something was. Inline expansion keeps the whole list in view AND
 * gives the fields the full width.
 *
 * The card owns no state: selection, status and every handler live in the
 * container, so the "what does this dot mean" logic stays in one place.
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import type { ProviderConfig, ProviderOption } from '../../api/client.types';
import type { StatusView } from '../../lib/providerStatus';
import ProviderStatusPill from './ProviderStatusPill';
import { formatRelativeTime } from './relativeTime';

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

  return (
    <div data-setting="" data-testid={`provider-card-${index}`} data-selected={selected ? 'true' : 'false'}>
      <button type="button" data-testid={`provider-card-row-${index}`} data-selected={selected ? 'true' : 'false'}
        aria-expanded={selected} aria-controls={`provider-details-${config.id}`} onClick={() => onSelect(config.id)}
        className="set-row group w-full text-left">
        <span className="min-w-0">
          <span className="block truncate text-[14px] text-foreground">{label}</span>
          <span className="block truncate text-[12px] text-muted-foreground">
            {config.model}{config.is_primary && <span className="ml-2.5" title={t('settings.primary')}>{t('settings.primary')}</span>}</span>
        </span>
        <span className="set-control !gap-3">
          {status.at && <span className="hidden text-[12px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 sm:inline">{formatRelativeTime(status.at, t)}</span>}
          <ProviderStatusPill status={status.status} testId={`provider-status-${index}`} />
          <span className="set-value">{t(selected ? 'settingsPage.collapse' : 'settings.editModel')}</span>
        </span>
      </button>

      {/* The reason stands under the row too: someone looking for why nothing works should not have to open each one. */}
      {status.status === 'failed' && status.reason && (
        <p data-testid={`provider-reason-${index}`} className="pb-2 text-[12px] leading-relaxed text-danger">{status.reason}</p>
      )}

      {selected && children && <div id={`provider-details-${config.id}`} className="pb-5 pt-2">{children}</div>}
    </div>
  );
}
