/**
 * One provider's status, said in words rather than implied by a colour.
 *
 * There used to be a bare coloured dot whose green meant "the model-list
 * endpoint answered" — a fact that is true of a public model list with no key
 * at all. A dot cannot carry that caveat, so it read as "this works" and was
 * wrong exactly when it mattered. The pill says what it knows, and "not tested"
 * is a state it is allowed to be in rather than something dressed as working.
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import type { ProviderStatus } from '../../lib/providerStatus';

const STYLES: Record<ProviderStatus, string> = {
  ok: 'text-muted-foreground',
  failed: 'text-danger',
  untested: 'text-muted-foreground',
  testing: 'text-muted-foreground',
};

const LABEL_KEYS: Record<ProviderStatus, string> = {
  ok: 'settings.statusOk',
  failed: 'settings.statusFailed',
  untested: 'settings.statusUntested',
  testing: 'settings.statusTesting',
};

export default function ProviderStatusPill({
  status,
  testId,
}: {
  status: ProviderStatus;
  testId?: string;
}) {
  const { t } = useTranslation();
  return (
    <span
      data-testid={testId}
      data-status={status}
      className={`inline-flex items-center gap-1.5 whitespace-nowrap text-[12px] ${STYLES[status]}`}
    >
      {status === 'testing' && <Loader2 aria-hidden className="h-3 w-3 animate-spin" />}
      {t(LABEL_KEYS[status])}
    </span>
  );
}
