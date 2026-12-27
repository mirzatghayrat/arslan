import { useTranslation } from 'react-i18next';
import { ICON_STYLES, useIconStore } from '../../stores/iconStore';
import { shellAvailable } from '../../lib/shell';
import { SettingRow } from './Row';

export default function IconPicker() {
  const { t } = useTranslation();
  const { style, select, pending, error } = useIconStore();
  return <SettingRow name={<span id="app-icon-label">{t('settings.appIcon')}</span>}
    full={t(shellAvailable() ? 'settings.appIconDesktopHint' : 'settings.appIconBrowserHint')}
    below={error && <p role="alert" className="text-[12px] text-danger">{t('settings.appIconError')}</p>}>
    <div role="radiogroup" aria-labelledby="app-icon-label" aria-busy={pending} className={`set-segments ${pending ? 'opacity-60' : ''}`}>
      {ICON_STYLES.map(option => <label key={option} className="flex items-center gap-1.5">
        <input type="radio" name="app-icon" value={option} checked={style === option} disabled={pending}
          onChange={() => void select(option)} className="sr-only" />
        <img src={`/brand/${option}.png?v=20260923`} alt="" draggable={false} className="h-[18px] w-[18px] object-contain" />
        <span>{t(`settings.appIcon_${option}`)}</span>
      </label>)}
    </div>
  </SettingRow>;
}
