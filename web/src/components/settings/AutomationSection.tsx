import { useTranslation } from 'react-i18next';
import ProactiveDiagnosisCap from './ProactiveDiagnosisCap';
import { SettingRow, Switch } from './Row';

/**
 * What runs on its own and calls the model provider: both rows say that they cost money, on the page and not behind
 * "Details", and both are off by default. A control that spends and is shown nowhere is one the user cannot see or stop.
 */
export default function AutomationSection({
  heartbeatEnabled, onHeartbeatEnabledChange, heartbeatChecklist, onHeartbeatChecklistChange,
}: {
  heartbeatEnabled: boolean;
  onHeartbeatEnabledChange?: (v: boolean) => void;
  heartbeatChecklist: string;
  onHeartbeatChecklistChange?: (v: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <div data-testid="settings-automation">
      {/* A checklist Arslan re-reads on a cadence (P2 §1.3). */}
      <SettingRow testId="settings-heartbeat" name={t('settings.labelHeartbeat')} short={t('settingsPage.checklist')}
        full={<><p>{t('settings.heartbeatDesc')}</p><p data-testid="heartbeat-spend-note">{t('settings.heartbeatSpendNote')}</p></>}
        below={heartbeatEnabled && <textarea id="settings-heartbeat-checklist" data-testid="heartbeat-checklist" rows={4}
          aria-label={t('settings.labelHeartbeat')} value={heartbeatChecklist} placeholder={t('settings.heartbeatPlaceholder')}
          onChange={(e) => onHeartbeatChecklistChange?.(e.target.value)} className="set-value resize-none" />}>
        <Switch id="settings-heartbeat-toggle" testId="heartbeat-toggle" label={t('settings.labelHeartbeat')}
          checked={heartbeatEnabled} onChange={onHeartbeatEnabledChange} />
      </SettingRow>
      <ProactiveDiagnosisCap />
    </div>
  );
}
