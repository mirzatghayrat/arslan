/** Why the call is over, above the message box, when he did not end it himself; and the one thing to do about it. */
import { useTranslation } from 'react-i18next';
import { tellCall } from '../lib/shell';
import type { Why } from './machine';
import { useCall } from './store';

const SETTINGS: Partial<Record<Why, string>> = { denied: 'microphone', deniedSpeech: 'speech', noAnswer: 'microphone', noDictation: 'dictation' };

export default function CallEnded({ conversationId, locale, onAgain }: { conversationId: string; locale: string; onAgain: () => void }) {
  const { t, i18n } = useTranslation();
  const ended = useCall((s) => s.ended);
  if (!ended || (ended.conversationId !== conversationId && ended.why !== 'moved')) return null;
  const pane = SETTINGS[ended.why];
  let language = locale;
  try { language = new Intl.DisplayNames([i18n?.resolvedLanguage ?? 'en'], { type: 'language' }).of(locale.split('-')[0]!) ?? locale; } catch { /* the tag */ }
  const open = () => {
    void tellCall('voice_open_settings', { pane }).catch((e) => console.error('[call] the settings did not open', e));
  };
  return (
    <p className="call-ended" data-testid="call-ended" data-why={ended.why} role="status">
      <span>{t(`call.ended.${ended.why}`, { language })}</span>
      {pane ? <button type="button" className="call-link" onClick={open}>{t('call.openSettings')}</button>
        : ended.why !== 'moved' && ended.why !== 'idle' && <button type="button" className="call-link" onClick={onAgain}>{t('call.again')}</button>}
    </p>
  );
}
