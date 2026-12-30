/** A model of a call in Settings: download, cancel, go on, remove (docs/specs/2026-12-23-voice.md, 3 and 6b). `kind`: the second
 *  ear or the voice; what both say of a download stands under `ear` in the texts. */
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { gigabytes, percent, useEarModel, useVoiceModel, useWatched, type ModelStore } from '../../lib/callModels';
import { SettingRow } from './Row';

const STORES = { ear: useEarModel as unknown as ModelStore, mouth: useVoiceModel };

/** `children` stand under the row once the model is here. */
export default function CallModelRow({ kind, children }: { kind: keyof typeof STORES; children?: ReactNode }) {
  const { t, i18n } = useTranslation();
  const model = useWatched(STORES[kind]);
  const { download, remove } = STORES[kind]();
  if (!model) return null;
  const size = gigabytes(model.total, i18n.resolvedLanguage ?? 'en'), done = gigabytes(model.done, i18n.resolvedLanguage ?? 'en');
  const stopped = model.why === 'space' ? 'ear.stoppedRoom' : model.why === 'wrong' ? 'ear.stoppedWrong' : !(model.done > 0) ? 'ear.stoppedFailed'
    : model.why === 'network' ? 'ear.stoppedNetwork' : 'ear.stopped';
  const says = { absent: `${kind}.about`, downloading: 'ear.sofar', stopped, ready: `${kind}.has`, unfit: `${kind}.unfit` }[model.state];
  const off = { downloading: 'ear.cancel', ready: 'ear.remove', stopped: model.done > 0 ? 'ear.discard' : '', absent: '', unfit: '' }[model.state];
  return (
    <div data-testid={`${kind}-model`} data-state={model.state}>
      <SettingRow name={t(`${kind}.title`)} full={kind === 'mouth' ? t('mouth.why') : undefined}
        short={kind === 'ear' ? <>{t('ear.why')} {t(says, { size, done })}</> : t(says, { size, done })}
        below={model.state === 'downloading' ? (
          <div role="progressbar" aria-label={t(`${kind}.title`)} aria-valuenow={percent(model)} className="h-1 rounded-full bg-border overflow-hidden">
            <div className="h-full min-w-1 bg-foreground transition-[width] duration-1000 ease-linear motion-safe:animate-pulse" style={{ width: `${percent(model)}%` }} />
          </div>
        ) : model.state === 'ready' ? children : null}>
        {off ? <button type="button" data-testid={`${kind}-remove`} className="set-value" onClick={() => void remove()}>{t(off)}</button> : null}
        {model.state === 'absent' || model.state === 'stopped' ? (
          <button type="button" data-testid={`${kind}-get`} className="set-value" onClick={() => void download()}>{t(model.done > 0 ? 'ear.goOn' : 'ear.get')}</button>
        ) : null}
      </SettingRow>
    </div>
  );
}
