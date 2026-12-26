import { useTranslation } from 'react-i18next';
import { SettingRow, Switch } from './Row';

/**
 * How Arslan behaves while its window is closed (0.1.41). Closing the window does not quit: Arslan stays in the menu bar
 * and scheduled tasks keep running. All three are on by default and none of them spends anything.
 */
export default function DesktopSection({
  keepAwakeEnabled, onKeepAwakeChange, notificationsEnabled, onNotificationsChange, islandEnabled = true, onIslandChange, only,
}: {
  keepAwakeEnabled: boolean;
  onKeepAwakeChange?: (v: boolean) => void;
  notificationsEnabled: boolean;
  onNotificationsChange?: (v: boolean) => void;
  islandEnabled?: boolean;
  onIslandChange?: (v: boolean) => void;
  only?: ('keepAwake' | 'notifications' | 'island')[];
}) {
  const { t } = useTranslation();
  const row = (id: string, label: string, desc: string, checked: boolean, onChange?: (v: boolean) => void, short?: string, more?: string) => (
    <SettingRow key={id} name={t(label)} short={short && t(short)} full={<><p>{t(desc)}</p>{more && <p>{t(more)}</p>}</>}>
      <Switch id={id} testId={id} label={t(label)} checked={checked} onChange={onChange} />
    </SettingRow>
  );
  const show = (k: 'keepAwake' | 'notifications' | 'island') => !only || only.includes(k);
  return <>
    {show('notifications') && row('settings-desktop-notifications-toggle', 'settings.labelDesktopNotifications',
      'settings.desktopNotificationsDesc', notificationsEnabled, onNotificationsChange, 'settingsPage.notify')}
    {show('island') && row('settings-island-toggle', 'settings.labelIsland', 'settings.islandDesc', islandEnabled, onIslandChange)}
    {show('keepAwake') && row('settings-keep-awake-toggle', 'settings.labelKeepAwake', 'settings.keepAwakeDesc',
      keepAwakeEnabled, onKeepAwakeChange, undefined, 'settings.desktopLede')}
  </>;
}
