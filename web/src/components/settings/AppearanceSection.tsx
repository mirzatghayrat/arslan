/**
 * General, first rows: the name (kept in this window's localStorage through profileStore), the interface language, light
 * or dark, and the app icon. The host's `onLanguageChange` keeps the code and calls i18n.changeLanguage.
 */
import { useTranslation } from 'react-i18next';
import Select from '../Select';
import { AppearanceSettings } from '../AppearanceSettings';
import { LANGUAGE_OPTIONS, normalizeLanguage } from '../../lib/languages';
import IconPicker from './IconPicker';
import { SettingRow } from './Row';
import { useProfileStore } from '../../stores/profileStore';

export default function AppearanceSection({ language, onLanguageChange }: {
  /** Current UI language code (or legacy label). */
  language: string;
  onLanguageChange: (code: string) => void;
}) {
  const { t } = useTranslation();
  const displayName = useProfileStore((s) => s.displayName);
  const setDisplayName = useProfileStore((s) => s.setDisplayName);
  return <>
    <SettingRow name={<label htmlFor="settings-display-name">{t('settings.labelDisplayName')}</label>} full={t('settings.displayNameHint')}>
      <input id="settings-display-name" type="text" value={displayName} onChange={(e) => setDisplayName(e.target.value)}
        className="set-value" placeholder={t('settings.displayNamePlaceholder')} />
    </SettingRow>
    <SettingRow name={<label htmlFor="settings-language">{t('settings.labelLanguage')}</label>} full={t('settings.language_i18n_note')}>
      <Select onRow id="settings-language" value={normalizeLanguage(language)} onChange={(code) => onLanguageChange(code)}
        options={LANGUAGE_OPTIONS.map((o) => ({ value: o.code, label: o.label }))} ariaLabel={t('settings.labelLanguage')} />
    </SettingRow>
    <AppearanceSettings />
    <IconPicker />
  </>;
}
