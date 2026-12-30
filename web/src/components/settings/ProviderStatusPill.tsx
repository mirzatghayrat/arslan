/**
 * One provider's status, said in words with a mark in front, so that a column of them can be read at a glance.
 *
 * It says what is known: "not checked" is a state it is allowed to be in rather than something dressed as working. Only
 * a model that does not work has a colour.
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { Check, X } from 'lucide-react';
import type { ProviderStatus } from '../../lib/providerStatus';
import { KeyDots } from './KeyField';

const STYLES: Record<ProviderStatus, string> = {
  ok: 'text-foreground',
  failed: 'text-danger',
  untested: 'text-muted-foreground',
  testing: 'text-muted-foreground',
};

const LABEL_KEYS: Record<ProviderStatus, string> = {
  ok: 'modelKeys.works',
  failed: 'modelKeys.notWorking',
  untested: 'modelKeys.unchecked',
  testing: 'modelKeys.checking',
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
    <span data-testid={testId} data-status={status} data-look={status === 'testing' ? 'checking' : undefined}
      className={`model-state ${STYLES[status]}`}>
      {status === 'ok' && <Check aria-hidden className="h-[15px] w-[15px]" strokeWidth={2.4} />}
      {status === 'failed' && <X aria-hidden className="h-[15px] w-[15px]" strokeWidth={2.4} />}
      {status === 'testing' && <KeyDots count={3} />}
      {t(LABEL_KEYS[status])}
    </span>
  );
}
