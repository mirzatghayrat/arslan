import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import DeletionManifestExport from './DeletionManifestExport';
import DeletionRecordLine from './DeletionRecordLine';
import CreateBackupButton from './CreateBackupButton';
import { SettingRow, Switch } from './Row';
import SectionGuard from './SectionGuard';

export interface MemoryDataSectionProps {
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
  only?: MemoryBlock[];
}

export type MemoryBlock = 'remember' | 'practices' | 'record' | 'backup' | 'retention' | 'deletions';

/** What Arslan remembers and how long it keeps things. The host saves; the backup and the list of deletions act by themselves. */
export default function MemoryDataSection({
  retentionDays, onRetentionDaysChange, memoryInConversations = true, onMemoryInConversationsChange,
  sensitiveMemoryInConversations = false, onSensitiveMemoryChange, learnedPracticesTakeEffect = true, onLearnedPracticesChange, only,
}: MemoryDataSectionProps) {
  const { t } = useTranslation();
  const blocks: [MemoryBlock, ReactNode][] = [
    ['remember', <>
      <SettingRow name={t('settings.labelMemoryInConversations')} short={t('settingsPage.remember')} full={t('settings.memoryInConversationsDesc')}>
        <Switch id="settings-memory-in-conversations" testId="settings-memory-in-conversations" label={t('settings.labelMemoryInConversations')}
          checked={memoryInConversations} onChange={onMemoryInConversationsChange} />
      </SettingRow>
      <SettingRow name={t('settings.labelSensitiveMemory')} short={t('settingsPage.sensitive')} full={t('settings.sensitiveMemoryDesc')}>
        <Switch id="settings-sensitive-memory" testId="settings-sensitive-memory" label={t('settings.labelSensitiveMemory')}
          disabled={!memoryInConversations} checked={memoryInConversations && sensitiveMemoryInConversations} onChange={onSensitiveMemoryChange} />
      </SettingRow>
    </>],
    ['practices', <SettingRow name={t('settings.labelLearnedPractices')} full={t('settings.learnedPracticesDesc')}>
      <Switch id="settings-learned-practices" testId="settings-learned-practices" label={t('settings.labelLearnedPractices')}
        checked={learnedPracticesTakeEffect} onChange={onLearnedPracticesChange} />
    </SettingRow>],
    ['record', <DeletionRecordLine />],
    ['backup', <CreateBackupButton />],
    // Run debug detail retention: days before the boot sweep redacts sensitive/bulky run fields.
    ['retention', <SettingRow name={<label htmlFor="settings-run-debug-retention-days">{t('settings.retentionLabel')}</label>}
      full={t('settings.retentionHint')} changed={retentionDays !== 30}>
      <input id="settings-run-debug-retention-days" type="number" min={1} value={retentionDays} className="set-value"
        onChange={(e) => onRetentionDaysChange(Math.max(1, Number(e.target.value) || 1))} />
      <span aria-hidden className="text-muted-foreground">{t('settingsPage.days')}</span>
    </SettingRow>],
    ['deletions', <DeletionManifestExport />],
  ];
  return <>{blocks.filter(([k]) => !only || only.includes(k)).map(([k, node]) => <SectionGuard key={k}>{node}</SectionGuard>)}</>;
}
