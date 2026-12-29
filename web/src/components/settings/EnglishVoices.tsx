/** The four English voices made on this Mac: a click picks one for the next call and plays a sentence of it. That sentence stops
 *  when another is picked, when Settings is left and when a call begins; during a call a click only picks. */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Play, Volume2 } from 'lucide-react';

import { useCall } from '../../call/store';
import { ENGLISH_VOICES, playSample } from '../../lib/callModels';

export default function EnglishVoices({ value, onChange }: { value: string; onChange: (voice: string) => void }) {
  const { t } = useTranslation();
  const calling = useCall((s) => s.call !== null);
  const [sample, setSample] = useState<{ id: string; how: 'coming' | 'playing' | 'failed' } | null>(null);
  const stop = useRef(() => { /* nothing plays */ });
  useEffect(() => () => stop.current(), []);
  useEffect(() => { if (calling) stop.current(); }, [calling]);
  const chosen = ENGLISH_VOICES.some((v) => v.id === value) ? value : ENGLISH_VOICES[0].id;
  const press = (id: string) => {
    stop.current();
    setSample(null);                                                  // also the note that the last one failed
    if (id !== chosen) onChange(id);
    if (calling) return;
    setSample({ id, how: 'coming' });
    stop.current = playSample(id, (how) => setSample(how && { id, how }));
  };
  return (
    <div className="flex flex-col gap-2">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2" role="group" aria-label={t('mouth.title')}>
        {ENGLISH_VOICES.map((v) => {
          const how = sample?.id === v.id ? sample.how : undefined;
          const Mark = how === 'coming' || how === 'playing' ? Volume2 : v.id === chosen ? Check : Play;
          return (
            <button key={v.id} type="button" data-testid={`english-voice-${v.id}`} data-sample={how} aria-pressed={v.id === chosen} onClick={() => press(v.id)}
              className={`flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left transition-colors hover:bg-accent ${v.id === chosen ? 'border-foreground' : 'border-border'}`}>
              <span className="min-w-0">
                <span className="block text-[13px] text-foreground">{t(`mouth.voices.${v.id}`)}</span>
                <span className="block text-[12px] text-muted-foreground">{t(`mouth.${v.accent}`)}</span>
              </span>
              <Mark size={14} aria-hidden className={how === 'coming' || how === 'playing' ? 'motion-safe:animate-pulse' : ''} />
            </button>
          );
        })}
      </div>
      {sample?.how === 'failed' ? <p role="status" className="text-[12px] text-muted-foreground">{t('mouth.noSample')}</p> : null}
    </div>
  );
}
