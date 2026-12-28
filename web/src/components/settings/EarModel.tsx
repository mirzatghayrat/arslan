/** The second ear of a call in Settings: download, cancel, go on, remove (docs/specs/2026-12-23-voice.md, 6b). */
import { useTranslation } from 'react-i18next';
import { gigabytes, percent, useEar, useEarModel } from '../../lib/earModel';
import { SettingRow } from './Row';

export default function EarModel() {
  const { t, i18n } = useTranslation();
  const ear = useEar();
  const { download, remove } = useEarModel();
  if (!ear) return null;
  const size = gigabytes(ear.total, i18n.resolvedLanguage ?? 'en'), done = gigabytes(ear.done, i18n.resolvedLanguage ?? 'en');
  const stopped = ear.why === 'space' ? 'ear.stoppedRoom' : !(ear.done > 0) ? 'ear.stoppedFailed'
    : ear.why === 'network' ? 'ear.stoppedNetwork' : 'ear.stopped';
  const says = { absent: 'ear.about', downloading: 'ear.sofar', stopped, ready: 'ear.has', unfit: 'ear.unfit' }[ear.state];
  return (
    <div data-testid="ear-model" data-state={ear.state}>
      <SettingRow name={t('ear.title')} short={<>{t('ear.why')} {t(says, { size, done })}</>}
        below={ear.state === 'downloading' ? (
          <div role="progressbar" aria-label={t('ear.title')} aria-valuenow={percent(ear)} className="h-1 rounded-full bg-border overflow-hidden">
            <div className="h-full bg-foreground transition-[width] duration-1000 ease-linear" style={{ width: `${percent(ear)}%` }} />
          </div>
        ) : null}>
        {ear.state === 'downloading' ? <button type="button" data-testid="ear-remove" className="set-value" onClick={() => void remove()}>{t('ear.cancel')}</button> : null}
        {ear.state === 'ready' ? <button type="button" data-testid="ear-remove" className="set-value" onClick={() => void remove()}>{t('ear.remove')}</button> : null}
        {ear.state === 'stopped' && ear.done > 0 ? <button type="button" data-testid="ear-remove" className="set-value" onClick={() => void remove()}>{t('ear.discard')}</button> : null}
        {ear.state === 'absent' || ear.state === 'stopped' ? (
          <button type="button" data-testid="ear-get" className="set-value" onClick={() => void download()}>{t(ear.done > 0 ? 'ear.goOn' : 'ear.get')}</button>
        ) : null}
      </SettingRow>
    </div>
  );
}
