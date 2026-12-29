import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { invoke } from '@tauri-apps/api/core';
import { shellAvailable } from '../../lib/shell';
import { Segments, SettingRow, Switch } from './Row';

const COATS = ['icon', 'ink', 'gold'] as const;
interface Choice { on: boolean; coat: typeof COATS[number] }

/** The cat on the desktop: on or off, and his coat. The shell keeps the choice (desktop/src-tauri/src/cat.rs); in a browser, or a build without him, there is no row. */
export default function DesktopCat() {
  const { t } = useTranslation();
  const [choice, setChoice] = useState<Choice | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!shellAvailable()) return;
    let gone = false;
    invoke<Choice | null>('get_desktop_cat').then((c) => { if (!gone) setChoice(c); }, () => { /* an older shell has no cat */ });
    return () => { gone = true; };
  }, []);
  if (!choice) return null;
  const save = (next: Choice) => {
    setChoice(next);
    setFailed(false);
    invoke('set_desktop_cat', { choice: next }).catch(() => { setChoice(choice); setFailed(true); });
  };
  return <>
    <SettingRow name={t('desktopCat.name')} full={<><p>{t('desktopCat.what')}</p><p>{t('desktopCat.sees')}</p></>}
      below={failed && <p role="alert" className="text-[12px] text-danger">{t('desktopCat.failed')}</p>}>
      <Switch id="settings-desktop-cat" testId="settings-desktop-cat" label={t('desktopCat.name')} checked={choice.on} onChange={(on) => save({ ...choice, on })} />
    </SettingRow>
    <SettingRow name={t('desktopCat.coat')} hidden={!choice.on}>
      <Segments label={t('desktopCat.coat')} value={choice.coat} onChange={(coat) => save({ ...choice, coat })}
        options={COATS.map((value) => ({ value, label: t(`desktopCat.coat_${value}`) }))} />
    </SettingRow>
  </>;
}
