/**
 * MemoryDataSection — the "Memory & Data" settings section.
 *
 * Self-contained card lifted verbatim out of SettingsScreen's `memory` slot.
 * Per spec B1 this section groups: the semantic-retrieval embedding config
 * (<EmbeddingSettings/>, rendered as-is) and the run-debug detail retention-days
 * input. (The session-end distillation toggle went with C8-4, v0.1.63.)
 *
 * Copy fix (spec B3): the retention label + hint were hardcoded Chinese inline;
 * they now come from the i18n keys settings.retentionLabel / settings.retentionHint
 * (×6 locales). The below-minimum clamp (Math.max(1, …)) is preserved so the
 * retention behavior is unchanged by the extraction.
 *
 * Settings controls own NO persistence. The deletion-record child performs only
 * an explicit authenticated export. onChange callbacks are value-based so the
 * host keeps the exact save path it had before extraction (Task 6 owns save).
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { Database } from 'lucide-react';
import type { ProviderConfig } from '../../api/client.types';
import EmbeddingSettings from '../EmbeddingSettings';
import DeletionManifestExport from './DeletionManifestExport';
import CreateBackupButton from './CreateBackupButton';

export interface MemoryDataSectionProps {
  /** Multi-model provider configurations (for the embedding-provider picker). */
  providerConfigs: ProviderConfig[];
  /** Currently selected embedding config id (empty string = built-in local). */
  embeddingConfigId: string;
  onEmbeddingConfigIdChange: (value: string) => void;
  /** Days before the boot sweep redacts sensitive/bulky run fields. */
  retentionDays: number;
  onRetentionDaysChange: (value: number) => void;
  /** 0.1.52 (D1): "Remember me and use it in conversations" (on by default). Optional so older hosts still render. */
  memoryInConversations?: boolean;
  onMemoryInConversationsChange?: (value: boolean) => void;
  /** v0.1.67: sensitive entries are used too (off by default); it only works while the switch above is on. */
  sensitiveMemoryInConversations?: boolean;
  onSensitiveMemoryChange?: (value: boolean) => void;
  /** 0.1.52 S5: "Learned practices take effect" (on by default). */
  learnedPracticesTakeEffect?: boolean;
  onLearnedPracticesChange?: (value: boolean) => void;
  /** 0.1.55 §11: the embedding model moved to Models; the rest stays in Memory & privacy. */
  only?: MemoryBlock[];
  bare?: boolean;
}

export type MemoryBlock = 'remember' | 'practices' | 'data' | 'embedding' | 'retention';

export default function MemoryDataSection({
  providerConfigs,
  embeddingConfigId,
  onEmbeddingConfigIdChange,
  retentionDays,
  onRetentionDaysChange,
  memoryInConversations = true,
  onMemoryInConversationsChange,
  sensitiveMemoryInConversations = false,
  onSensitiveMemoryChange,
  learnedPracticesTakeEffect = true,
  onLearnedPracticesChange,
  only,
  bare = false,
}: MemoryDataSectionProps) {
  const { t } = useTranslation();

  const blocks: [MemoryBlock, React.ReactNode][] = [
    ['remember', (<>
      <div className="flex items-start justify-between gap-4">
        <div>
          <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelMemoryInConversations')}</h4>
          <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.memoryInConversationsDesc')}</p>
        </div>
        <input id="settings-memory-in-conversations" data-testid="settings-memory-in-conversations" type="checkbox"
          checked={memoryInConversations} onChange={(e) => onMemoryInConversationsChange?.(e.target.checked)}
          className="kit-switch mt-0.5" />
      </div>
      <div className="flex items-start justify-between gap-4">
        <div>
          <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelSensitiveMemory')}</h4>
          <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.sensitiveMemoryDesc')}</p>
        </div>
        <input id="settings-sensitive-memory" data-testid="settings-sensitive-memory" type="checkbox"
          aria-label={t('settings.labelSensitiveMemory')} disabled={!memoryInConversations}
          checked={memoryInConversations && sensitiveMemoryInConversations}
          onChange={(e) => onSensitiveMemoryChange?.(e.target.checked)}
          className="kit-switch mt-0.5 disabled:opacity-50" />
      </div>
    </>)],
    ['practices', (<>
      <div className="flex items-start justify-between gap-4">
        <div>
          <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelLearnedPractices')}</h4>
          <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.learnedPracticesDesc')}</p>
        </div>
        <input id="settings-learned-practices" data-testid="settings-learned-practices" type="checkbox"
          checked={learnedPracticesTakeEffect} onChange={(e) => onLearnedPracticesChange?.(e.target.checked)}
          className="kit-switch mt-0.5" />
      </div>
    </>)],
    ['data', (<>
      <DeletionManifestExport />
      <CreateBackupButton />
    </>)],
    ['embedding', (<>
      <EmbeddingSettings
        providerConfigs={providerConfigs}
        embeddingConfigId={embeddingConfigId}
        onEmbeddingConfigIdChange={onEmbeddingConfigIdChange}
      />
    </>)],
    ['retention', (<>
      {/* Run debug detail retention — days before boot sweep redacts sensitive/bulky run fields */}
      <div className="flex items-center justify-between">
        <div>
          <h4 className="text-[13px] font-medium text-foreground">{t('settings.retentionLabel')}</h4>
          <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
            {t('settings.retentionHint')}
          </p>
        </div>
        <input
          id="settings-run-debug-retention-days"
          type="number"
          min={1}
          value={retentionDays}
          onChange={(e) => onRetentionDaysChange(Math.max(1, Number(e.target.value) || 1))}
          className="w-24 bg-surface border border-border-strong focus:border-primary focus:ring-1 focus:ring-ring rounded-xl px-3 py-2 text-xs text-foreground focus:outline-none transition-all font-mono"
        />
      </div>
    </>)],
  ];
  const shown = blocks.filter(([k]) => !only || only.includes(k))
    .map(([k, node]) => <React.Fragment key={k}>{node}</React.Fragment>);
  if (bare) return <div className="space-y-5">{shown}</div>;
  return (
    <div className="bg-surface/60 border border-border rounded-2xl p-6 space-y-6">
      <div className="flex items-center gap-2 pb-4 border-b border-border/50 select-none">
        <Database className="w-4.5 h-4.5 text-primary-text" />
        <h3 className="text-xs font-semibold font-mono uppercase tracking-widest text-foreground leading-none">{t('settings.navMemory')}</h3>
      </div>
      {shown}
    </div>
  );
}
