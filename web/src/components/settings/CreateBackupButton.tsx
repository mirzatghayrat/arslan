import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { createBackup, shellAvailable } from '../../lib/shell';
import { SettingRow } from './Row';

export default function CreateBackupButton() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!shellAvailable()) return null;
  return <SettingRow name={t('settingsPage.backup')}
    below={failed && <p role="alert" className="text-[12px] text-danger">{t('workspace.backupUnavailable')}</p>}>
    <button type="button" disabled={busy} className="set-value" onClick={async () => {
      setBusy(true); setFailed(false);
      try { setFailed(!await createBackup()); } finally { setBusy(false); }
    }}>{t('workspace.createBackup')}</button>
  </SettingRow>;
}
