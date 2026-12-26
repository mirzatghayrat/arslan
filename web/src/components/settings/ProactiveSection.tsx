import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { proactiveApi, type ProactiveConfig } from '../../api/proactive';
import WatchesPanel from '../proactive/WatchesPanel';
import { proactiveErrorText } from '../../lib/proactive';

import { SettingRow, Switch, ValueButton } from './Row';

export { WATCH_INTERVALS } from '../proactive/WatchesPanel';

/**
 * What Arslan looks out for and when it stays quiet. Everything here is free; the one part that spends (guessing a cause)
 * is ProactiveDiagnosisCap. Changes save as they are made: a switch that waited for a Save button would leave "look out
 * for things" looking on while the loop still saw the old value.
 */
export type ProactiveBlock = 'looking' | 'notify' | 'watches';

export default function ProactiveSection({ only }: { only?: ProactiveBlock[] } = {}) {
  const { t } = useTranslation();
  const [config, setConfig] = useState<ProactiveConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [kinds, setKinds] = useState(false);
  const fail = useCallback((cause: unknown) => setError(proactiveErrorText(t, 'settings', cause)), [t]);

  const reload = useCallback(async () => {
    try {
      setConfig(await proactiveApi.config());
    } catch (cause) { fail(cause); }
  }, [fail]);
  useEffect(() => { void reload(); }, [reload]);

  async function save(patch: Partial<ProactiveConfig>) {
    const before = config;
    setConfig((c) => (c ? { ...c, ...patch } : c)); setError(null);
    try { setConfig(await proactiveApi.saveConfig(patch)); }
    catch (cause) { setConfig(before); fail(cause); }
  }

  if (!config) return <div data-testid="settings-proactive">
    {error ? <p role="alert" className="py-2 text-[12px] text-danger">{error}</p>
      : <p role="status" className="py-2 text-[12px] text-muted-foreground">{t('companion.loading')}</p>}
  </div>;

  const sources: [keyof ProactiveConfig, string][] = [['job_followups', 'jobFollowups'], ['scheduled_problems', 'scheduledProblems'], ['watches', 'watches']];
  const chosen = sources.filter(([key]) => config[key]).length;
  // Quiet hours stand in General, looking out in Background; watches and mutes are managed on the Scheduled page (INB3).
  // Without `only`, all.
  const show = (k: ProactiveBlock) => !only || only.includes(k);
  return <div data-testid="settings-proactive">
    {error && <p role="alert" className="py-2 text-[12px] text-danger">{error}</p>}
    {show('looking') && <>
      <SettingRow name={t('proactive.settings.enabled')} short={t('settingsPage.looking')}
        full={<><p>{t('proactive.settings.enabledDesc')}</p><p>{t('proactive.settings.lede')}</p><p>{t('settings.watchesOnScheduled')}</p></>}>
        <Switch id="proactive-toggle-enabled" testId="proactive-toggle-enabled" label={t('proactive.settings.enabled')}
          checked={config.enabled} onChange={(v) => void save({ enabled: v })} />
      </SettingRow>
      <SettingRow name={t('proactive.settings.sources')} hidden={!config.enabled} belowOpen={kinds}
        below={<fieldset disabled={!config.enabled} className="flex flex-col">
          <legend className="sr-only">{t('proactive.settings.sources')}</legend>
          {sources.map(([key, label]) => <label key={key} className="set-line cursor-pointer !items-center">
            <span>{t(`proactive.settings.${label}`)}</span>
            <input type="checkbox" data-testid={`proactive-source-${key}`} checked={Boolean(config[key])} className="kit-switch"
              onChange={(e) => void save({ [key]: e.target.checked } as Partial<ProactiveConfig>)} /></label>)}
        </fieldset>}>
        <ValueButton open={kinds} onToggle={() => setKinds((v) => !v)} label={t('proactive.settings.sources')}>
          {chosen === sources.length ? t('settingsPage.allKinds') : chosen ? t('settingsPage.someKinds', { count: chosen }) : t('settingsPage.noKinds')}
        </ValueButton>
      </SettingRow>
    </>}
    {show('notify') && <SettingRow name={t('proactive.settings.quiet')} short={t('settingsPage.quiet')} full={t('proactive.settings.quietDesc')}>
      <label className="flex items-center gap-2"><span className="sr-only">{t('proactive.settings.from')}</span>
        <input type="time" data-testid="proactive-quiet-start" className="set-value" value={config.quiet_start} onChange={(e) => e.target.value && void save({ quiet_start: e.target.value })} /></label>
      <label className="flex items-center gap-2"><span className="lowercase text-muted-foreground">{t('proactive.settings.to')}</span>
        <input type="time" data-testid="proactive-quiet-end" className="set-value" value={config.quiet_end} onChange={(e) => e.target.value && void save({ quiet_end: e.target.value })} /></label>
    </SettingRow>}
    {show('watches') && <WatchesPanel watchesOn={config.enabled && config.watches} />}
  </div>;
}
