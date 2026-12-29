/** One quiet line in the first call: Arslan can hear better with a download (docs/specs/2026-12-23-voice.md, 6b). It is no card,
 *  the call goes on whether he looks at it or not, and no later call shows it again. */
import { useEffect, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { gigabytes, percent, useWatched, useEarModel } from '../lib/callModels';
import type { Call } from './machine';

export default function EarOffer({ call }: { call: Call }) {
  const { t, i18n } = useTranslation();
  const ear = useWatched(useEarModel, call.on);
  const { offeredIn, takenIn, offer, close, download } = useEarModel();
  const open = call.on && ear?.state === 'absent' && !ear.offered;
  useEffect(() => {
    if (!open || offeredIn === call.id) return;
    const seen = () => { if (document.visibilityState === 'visible') offer(call.id); };        // only what was in sight counts
    seen();
    document.addEventListener('visibilitychange', seen);
    return () => document.removeEventListener('visibilitychange', seen);
  }, [open, offeredIn, call.id, offer]);
  if (!call.on || !ear) return null;

  const line = (state: string, children: ReactNode) =>
    <div className="call-offer" data-testid="call-offer" data-state={state}>{children}</div>;
  if (takenIn === call.id) {
    if (ear.state === 'downloading') return line('downloading', <>
      <span>{t('ear.going')}</span>
      <span className="call-progress" role="progressbar" aria-label={t('ear.title')} aria-valuenow={percent(ear)}><i style={{ width: `${percent(ear)}%` }} /></span>
      <span className="tabular-nums">{percent(ear)}%</span>
    </>);
    if (ear.state === 'ready') return line('ready', <b>{t('ear.here')}</b>);
    if (ear.state === 'stopped') return line('stopped', <span>{t({ space: 'ear.noRoom', failed: 'ear.failed', wrong: 'ear.failed', network: 'ear.cut' }[ear.why ?? 'network'])}</span>);
  }
  if (offeredIn !== call.id || ear.state !== 'absent') return null;
  return line('offer', <>
    <b>{t('ear.ask')}</b><span>{t('ear.why')}</span><span className="flex-1" />
    <button type="button" className="call-button" data-testid="call-offer-get" onClick={() => void download(call.id)}>
      {t('ear.getSize', { size: gigabytes(ear.total, i18n.resolvedLanguage ?? 'en') })}</button>
    <button type="button" className="call-offer-close" data-testid="call-offer-close" aria-label={t('ear.close')} onClick={close}><X size={15} aria-hidden /></button>
  </>);
}
