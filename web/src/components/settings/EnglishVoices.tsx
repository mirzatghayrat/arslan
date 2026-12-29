/** The voice of a call in English: a speech server of his own while it is there and he said yes to it, which is the default, or
 *  one of the four made on this Mac. Picking one of those plays a sentence of it. That sentence stops when another is picked,
 *  when Settings is left and when a call begins; during a call it is only picked. */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useCall } from '../../call/store';
import { ENGLISH_VOICES, playSample } from '../../lib/callModels';
import { useOwnVoice } from '../../lib/ownVoice';
import { SettingRow } from './Row';

export default function EnglishVoices({ value, onChange }: { value: string; onChange: (voice: string) => void }) {
  const { t } = useTranslation();
  const calling = useCall((s) => s.call !== null);
  const own = useOwnVoice(({ server }) => (server?.up && server.said ? server.name : null));       // CallVoice, above it, looks
  const [failed, setFailed] = useState(false);
  const stop = useRef(() => { /* nothing plays */ });
  useEffect(() => () => stop.current(), []);
  useEffect(() => { if (calling) stop.current(); }, [calling]);
  const chosen = ENGLISH_VOICES.some((v) => v.id === value) ? value : own ? '' : ENGLISH_VOICES[0].id;
  const pick = (id: string) => {
    stop.current();
    setFailed(false);
    onChange(id);
    if (id && !calling) stop.current = playSample(id, (how) => setFailed(how === 'failed'));
  };
  return (
    <SettingRow inner name={t('mouth.english')} short={failed ? <span role="status">{t('mouth.noSample')}</span> : undefined}>
      <select data-testid="english-voice" aria-label={t('mouth.english')} className="set-value" value={chosen} onChange={(e) => pick(e.target.value)}>
        {own ? <option value="">{own}</option> : null}
        {ENGLISH_VOICES.map((v) => <option key={v.id} value={v.id}>{`${t(`mouth.voices.${v.id}`)} · ${t(`mouth.${v.accent}`)}`}</option>)}
      </select>
    </SettingRow>
  );
}
