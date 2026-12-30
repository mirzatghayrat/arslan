/** Arslan's voice in a call: the default, which is a speech server of his own if he said yes to one and else this Mac's, or
 *  Google's with one of the user's own Gemini keys (docs/specs/2026-12-23-voice.md, sections 3 and 5). Without a key there is
 *  nothing to pick. What would leave the Mac is said before it is chosen, so the text is always there. The keys
 *  come from the server, which offers only those that talk to Google itself, and so does the choice that holds: the stored number alone may be of a key that is gone. When the server doesn't say,
 *  neither does this, and the way back to the default is open all the same. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { api } from '../../api/client';
import type { VoiceOptions } from '../../api/client.types';
import { speaksOnThisMac, useVoiceModel } from '../../lib/callModels';
import { useLookedFor, useOwnVoice } from '../../lib/ownVoice';
import { SettingRow } from './Row';

interface Props {
  /** The provider config whose key Google's voice uses; '' is the default. */
  configId: string;
  voice: string;
  /** The provider configs as they are now: when one is added, changed or deleted while Settings is open the keys are asked for again. */
  configs?: unknown;
  onChange: (next: { voiceGoogleConfigId?: string; voiceGoogleVoice?: string }) => void;
  /** The language of a call and the English voice he picked, for the line that says who speaks. */
  locale?: string;
  english?: string;
}

const UNKNOWN = '?';

/** Who speaks now, in one line, and the way to change what he said to his speech server. While Google speaks (`google`) only a yes
 *  is shown, so that he can take it back. */
function Default({ google = false, locale, english }: { google?: boolean; locale: string; english: string }) {
  const { t } = useTranslation();
  const mac = speaksOnThisMac(locale, english, useVoiceModel((s) => s.model));
  const server = useLookedFor(), { ask } = useOwnVoice();
  const [asking, setAsking] = useState(false);
  if (google && !server?.said) return null;
  if (server?.too_long) return <>{t('settings.callVoiceTooLong')}</>;
  if (!server?.name) return null;
  const { name, up, said } = server;
  const line = google ? 'Kept' : !up ? 'Down' : !said ? 'NotOwn' : mac?.his ? 'Beside' : 'Own';
  const press = () => { setAsking(true); void ask(said ? 'off' : 'use').finally(() => setAsking(false)); };
  return <span data-testid="call-voice-own">
    {t(`settings.callVoice${line}`, { name, voice: mac ? t(`mouth.voices.${mac.id}`) : t('settings.callVoiceMac') })}{' '}
    <button type="button" className="underline underline-offset-2 hover:text-foreground" disabled={asking} onClick={press}>
      {t(said ? 'settings.callVoiceDont' : 'settings.callVoiceUse')}</button>
  </span>;
}

export default function CallVoice({ configId, voice, configs, onChange, locale = '', english = '' }: Props) {
  const { t } = useTranslation();
  const [options, setOptions] = useState<VoiceOptions | 'failed' | null>(null);
  // What was stored before his first pick here, and his last pick.
  const [picks, setPicks] = useState<{ before: string; last: string } | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.resolve()
      .then(() => api.getVoiceOptions())
      .then((o) => {
        if (!alive) return;
        setOptions(Array.isArray(o?.keys) ? o : 'failed');
        // His pick is over when its key is gone.
        setPicks((p) => (p?.last && Array.isArray(o?.keys) && !o.keys.some((k) => String(k.id) === p.last) ? null : p));
      })
      .catch(() => { if (alive) setOptions('failed'); });
    return () => { alive = false; };
  }, [configs]);

  const { keys, voices, chosen, changed } = options && options !== 'failed' ? options : { keys: [], voices: [], chosen: UNKNOWN, changed: null };
  // A pick that was saved holds; without one, or when the save failed and `configId` went back, what the server says does.
  const holds = picks !== null && (configId !== picks.before || configId === picks.last);
  const shown = holds ? configId : String(chosen ?? '');
  const google = keys.some((k) => String(k.id) === shown);
  const pick = (id: string) => {
    setPicks({ before: picks?.before ?? configId, last: id });
    onChange({ voiceGoogleConfigId: id });
  };
  const onlyDefault = shown === '' && chosen !== UNKNOWN && !keys.length;
  return (
    <SettingRow testId="call-voice-setting" name={t('settings.labelCallVoice')} short={<Default google={google} locale={locale} english={english} />} changed={shown !== '' && shown !== UNKNOWN}
      full={onlyDefault ? <><p>{t('settings.callVoiceDesc')}</p><p>{t('settings.callVoiceNoKey')}</p></> : undefined}
      below={onlyDefault ? undefined : <div className="flex flex-col gap-2 text-[12px] leading-snug text-muted-foreground">
        {google && changed ? <p data-testid="call-voice-changed" className="text-foreground">
          {t(changed === 'limit' ? 'settings.callVoiceLimit' : 'settings.callVoiceFailed')}</p> : null}
        <p>{t('settings.callVoiceWhen')}</p>
        <p>{t('settings.callVoiceDesc')}</p>
        <p>{t('settings.callVoiceTerms')}</p>
        {google ? (
          <SettingRow inner name={t('settings.labelCallVoiceName')}>
            <select data-testid="call-voice-name" aria-label={t('settings.labelCallVoiceName')} className="set-value"
              value={voices.includes(voice) ? voice : voices[0]}
              onChange={(e) => onChange({ voiceGoogleVoice: e.target.value })}>
              {voices.map((v) => <option key={v} value={v}>{v}</option>)}
            </select>
          </SettingRow>
        ) : null}
      </div>}>
      {onlyDefault ? <span data-testid="call-voice-default" className="set-value">{t('settings.callVoiceDefault')}</span> : <select data-testid="call-voice" aria-label={t('settings.labelCallVoice')} className="set-value"
        value={shown} onChange={(e) => pick(e.target.value)}>
        {shown === UNKNOWN ? <option value={UNKNOWN} disabled>{options ? t('settings.callVoiceUnknown') : '…'}</option> : null}
        <option value="">{t('settings.callVoiceDefault')}</option>
        {keys.map((k) => (
          <option key={k.id} value={String(k.id)}>{t('settings.callVoiceGoogle', { label: k.label })}</option>
        ))}
      </select>}
    </SettingRow>
  );
}
