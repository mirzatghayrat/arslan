import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { proactiveApi } from '../../api/proactive';
import { proactiveErrorText } from '../../lib/proactive';
import { SettingRow } from './Row';

/** Daily limits offered, in US$. 0 = off. A stored value outside this list (set through the
 * API) is shown as itself rather than silently replaced. */
export const DIAGNOSIS_LIMITS = [0, 0.25, 0.5, 1, 2, 5];

/** Guessing why something went wrong: the one part of looking out that spends money, limited by the day. */
export default function ProactiveDiagnosisCap() {
  const { t } = useTranslation();
  const [limit, setLimit] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    proactiveApi.config().then((config) => { if (alive) setLimit(config?.diagnosis_daily_usd ?? null); })
      .catch((cause) => { if (alive) setError(proactiveErrorText(t, 'settings', cause)); });
    return () => { alive = false; };
  }, [t]);
  async function choose(value: number) {
    const before = limit;
    setLimit(value); setError(null);
    try { setLimit((await proactiveApi.saveConfig({ diagnosis_daily_usd: value })).diagnosis_daily_usd); }
    catch (cause) { setLimit(before); setError(proactiveErrorText(t, 'settings', cause)); }
  }
  const options = limit !== null && !DIAGNOSIS_LIMITS.includes(limit) ? [...DIAGNOSIS_LIMITS, limit].sort((a, b) => a - b) : DIAGNOSIS_LIMITS;
  return (
    <SettingRow testId="settings-proactive-diagnosis" name={t('proactive.settings.diagnosisTitle')} short={t('settingsPage.guess')}
      full={<><p>{t('proactive.settings.diagnosisDesc')}</p>
        <p data-testid="proactive-diagnosis-spend-note">{t('proactive.settings.diagnosisHonest')}</p></>}
      below={error && <p role="alert" className="text-[12px] text-danger">{error}</p>}>
      <select data-testid="proactive-diagnosis-limit" aria-label={t('proactive.settings.diagnosisLimit')} disabled={limit === null}
        value={limit ?? 0} onChange={(e) => void choose(Number(e.target.value))} className="set-value">
        {options.map((value) => <option key={value} value={value}>
          {value === 0 ? t('proactive.settings.diagnosisOff') : t('settingsPage.perDay', { usd: `$${value.toFixed(2)}` })}</option>)}
      </select>
    </SettingRow>
  );
}
