/** The one language of a call: Arslan hears it and answers in it, from the beginning to the end (docs/specs/2026-12-23-voice.md,
 *  section 5). It is settled when a call begins, so a change here is for the next one. */
import { useTranslation } from 'react-i18next';

import { LANGUAGE_OPTIONS, normalizeLanguage } from '../../lib/languages';
import { callLocale, VOICE_LOCALE_BY_CODE } from '../../lib/speech';
import { SettingRow } from './Row';

export default function CallLanguage({ value, appLanguage, onChange }: { value: string; appLanguage: string; onChange: (locale: string) => void }) {
  const { t } = useTranslation();
  const app = LANGUAGE_OPTIONS.find((o) => o.code === normalizeLanguage(appLanguage));
  return (
    <SettingRow testId="call-language-setting" name={t('settings.labelCallLanguage')} short={t('settings.callLanguageDesc')} changed={value !== ''}>
      <select data-testid="call-language" aria-label={t('settings.labelCallLanguage')} className="set-value" value={callLocale(value, appLanguage) === value ? value : ''}
        onChange={(e) => onChange(e.target.value)}>
        <option value="">{t('settings.callLanguageApp', { language: app?.label ?? '' })}</option>
        {LANGUAGE_OPTIONS.map((o) => <option key={o.code} value={VOICE_LOCALE_BY_CODE[o.code] ?? o.code}>{o.label}</option>)}
      </select>
    </SettingRow>
  );
}
