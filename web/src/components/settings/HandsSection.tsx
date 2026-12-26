import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { request } from '../../api/client';
import { AddLine, Searching, SettingRow, Switch } from './Row';

/**
 * Arslan Hands (0.1.53) — Mac apps through a helper that alone holds the
 * Accessibility permission. Its own endpoint and settings file, so 0.1.52's
 * settings changes and this one never collide. The never-list shown here is the
 * list the helper enforces (one shared file); the user can only add to it.
 * Hands v2 (spec 2026-10-08-0157 §7.4): Screen Recording, the screenshot /
 * borrow / away switches, apps allowed for good (kept by bundle id, so only a
 * running app can be added) and apps never screenshotted.
 */
export interface HandsState {
  available: boolean;
  enabled: boolean;
  cursor: boolean;
  never: string[];
  built_in: { never: string[]; look_only: string[]; click_only: string[] };
  screenshots: boolean;
  borrow: boolean;
  away: boolean;
  always: { bundle_id: string; name: string; since: string }[];
  no_screenshots: string[];
  running?: boolean;
  accessibility?: boolean;
  screen_recording?: boolean;
}

type Settable = 'enabled' | 'cursor' | 'never' | 'screenshots' | 'borrow' | 'away' | 'no_screenshots';

export const getHands = () => request<HandsState>('/hands');
export const putHands = (body: Partial<Pick<HandsState, Settable>>) =>
  request<HandsState>('/hands', { method: 'PUT', body: JSON.stringify(body) });
export const checkHands = () =>
  request<{ running: boolean; accessibility?: boolean; screen_recording?: boolean }>('/hands/check', { method: 'POST' });
export const askHandsPermission = (kind: 'accessibility' | 'screen' = 'accessibility') =>
  request<{ accessibility?: boolean; screen_recording?: boolean }>('/hands/permission',
    { method: 'POST', body: JSON.stringify({ kind }) });
type AlwaysReply = Partial<HandsState> & { ok: boolean; code?: string };
export const addAlways = (app: string) =>
  request<AlwaysReply>('/hands/always', { method: 'POST', body: JSON.stringify({ app }) });
export const removeAlways = (bundleId: string) =>
  request<AlwaysReply>(`/hands/always/${encodeURIComponent(bundleId)}`, { method: 'DELETE' });

export default function HandsSection() {
  const { t } = useTranslation();
  const [state, setState] = useState<HandsState | null>(null);
  const [draft, setDraft] = useState('');
  const [alwaysDraft, setAlwaysDraft] = useState('');
  const [alwaysError, setAlwaysError] = useState(false);
  const [shotsDraft, setShotsDraft] = useState('');
  const [open, setOpen] = useState(false);
  const searching = useContext(Searching);

  useEffect(() => {
    getHands().then(setState).catch(() => setState(null));
  }, []);

  if (!state) return null;
  const save = (body: Parameters<typeof putHands>[0]) =>
    putHands(body).then((next) => setState((s) => ({ ...(s ?? next), ...next })));
  const access = state.accessibility === true ? 'granted' : state.accessibility === false ? 'notGranted' : 'unknown';
  const screen = state.screen_recording === true ? 'screenGranted'
    : state.screen_recording === false ? 'screenNotGranted' : 'unknown';
  const merge = (next: Partial<HandsState>) => setState((p) => p && { ...p, ...next });
  const list = (testid: string, items: { key: string; label: string }[], remove: (key: string) => void) => (
    <ul data-testid={testid}>
      {items.map(({ key, label }) => (
        <li key={key} className="set-line">
          <span className="min-w-0 break-words">{label}</span>
          <button type="button" className="set-quiet shrink-0" aria-label={`${t('hands.settings.remove')} ${label}`} onClick={() => remove(key)}>
            {t('hands.settings.remove')}</button>
        </li>
      ))}
    </ul>
  );
  const adder = (testid: string, value: string, onValue: (v: string) => void, label: string, placeholder: string, onAdd: (v: string) => void) => (
    <AddLine testId={testid} value={value} onValue={onValue} label={t(label)} placeholder={t(placeholder)} add={t('hands.settings.add')}
      maxLength={120} onAdd={() => { if (value.trim()) onAdd(value.trim()); }} />
  );
  const permission = (label: string, testid: string, text: string, missing: boolean, kind: 'accessibility' | 'screen') => (
    <SettingRow inner name={t(label)} short={<span data-testid={testid}>{t(`hands.settings.${text}`)}</span>}>
      {kind === 'accessibility' && <button type="button" className="set-value" data-testid="hands-check"
        onClick={() => checkHands().then(merge)}>{t('hands.settings.check')}</button>}
      {missing && <button type="button" className="set-value" data-testid={kind === 'screen' ? 'hands-ask-screen' : 'hands-ask'}
        onClick={() => askHandsPermission(kind).then(merge)}>{t('hands.settings.ask')}</button>}
    </SettingRow>
  );
  const toggle = (id: string, label: string, desc: string, checked: boolean, onChange: (v: boolean) => void) => (
    <SettingRow inner name={t(label)} full={t(desc)}><Switch id={id} testId={id} label={t(label)} checked={checked} onChange={onChange} /></SettingRow>
  );
  const builtIn = (label: string, items: string[]) => <SettingRow inner name={t(label)} short={items.join(' · ')} />;
  if (!state.available) return (
    <SettingRow testId="settings-hands" name={t('hands.settings.enabled')} full={t('hands.settings.lede')}
      short={<span data-testid="hands-unavailable">{t('hands.settings.unavailable')}</span>} />
  );
  const shown = open || searching;
  // Switches that are not at what the server starts them with (hands_service).
  const changed = [!state.screenshots, !state.borrow, state.away, !state.cursor].filter(Boolean).length;
  return (
    <SettingRow testId="settings-hands" name={t('hands.settings.enabled')}
      warning={state.enabled && state.accessibility === false && t('settingsPage.appsNoAccess')}
      short={state.enabled && state.screenshots && state.screen_recording === false ? t('settingsPage.appsNoScreen') : t('settingsPage.apps', { always: state.always.length, never: state.built_in.never.length + state.never.length })}
      full={<><p>{t('hands.settings.lede')}</p><p>{t('hands.settings.enabledDesc')}</p></>}
      below={<>
        <button type="button" className="set-quiet" data-testid="hands-more" aria-expanded={shown} onClick={() => setOpen((v) => !v)}>
          {open ? t('settingsPage.collapse') : changed ? t('settingsPage.appsOpenChanged', { changed }) : t('settingsPage.appsOpen')}</button>
        <div hidden={!shown} className="set-list !max-h-[380px] pl-4 pr-1 pt-1">
          {permission('hands.settings.access', 'hands-access', access, state.accessibility === false, 'accessibility')}
          {permission('hands.settings.screen', 'hands-screen', screen, state.screen_recording === false, 'screen')}
          <SettingRow inner name={t('hands.settings.always')} full={t('hands.settings.alwaysDesc')} below={<>
            {list('hands-always', state.always.map((a) => ({ key: a.bundle_id, label: a.name || a.bundle_id })),
              (bundleId) => removeAlways(bundleId).then(merge))}
            {adder('hands-always', alwaysDraft, (v) => { setAlwaysDraft(v); setAlwaysError(false); }, 'hands.settings.always',
              'hands.settings.alwaysPlaceholder', (app) => addAlways(app).then((r) => {
                if (r.ok) { merge(r); setAlwaysDraft(''); } else setAlwaysError(true);
              }))}
            {alwaysError && <p className="pt-1 text-[12px] text-muted-foreground" data-testid="hands-always-error">
              {t('hands.settings.alwaysNotRunning')}</p>}
          </>} />
          {builtIn('hands.settings.never', state.built_in.never)}
          <SettingRow inner name={t('hands.settings.mine')} below={<>
            {list('hands-never-mine', state.never.map((n) => ({ key: n, label: n })),
              (app) => save({ never: state.never.filter((n) => n !== app) }))}
            {adder('hands-never', draft, setDraft, 'hands.settings.mine', 'hands.settings.placeholder',
              (app) => save({ never: [...state.never, app] }).then(() => setDraft('')))}
          </>} />
          {builtIn('hands.settings.lookOnly', state.built_in.look_only)}
          {builtIn('hands.settings.clickOnly', state.built_in.click_only)}
          {toggle('hands-screenshots-toggle', 'hands.settings.screenshots', 'hands.settings.screenshotsDesc',
            state.screenshots, (v) => save({ screenshots: v }))}
          <SettingRow inner name={t('hands.settings.noShots')} full={t('hands.settings.noShotsDesc')} below={<>
            {list('hands-no-shots', state.no_screenshots.map((n) => ({ key: n, label: n })),
              (name) => save({ no_screenshots: state.no_screenshots.filter((n) => n !== name) }))}
            {adder('hands-no-shots', shotsDraft, setShotsDraft, 'hands.settings.noShots', 'hands.settings.placeholder',
              (name) => save({ no_screenshots: [...state.no_screenshots, name] }).then(() => setShotsDraft('')))}
          </>} />
          {toggle('hands-borrow-toggle', 'hands.settings.borrow', 'hands.settings.borrowDesc', state.borrow, (v) => save({ borrow: v }))}
          {toggle('hands-away-toggle', 'hands.settings.away', 'hands.settings.awayDesc', state.away, (v) => save({ away: v }))}
          {toggle('hands-cursor-toggle', 'hands.settings.cursor', 'hands.settings.cursorDesc', state.cursor, (v) => save({ cursor: v }))}
        </div>
      </>}>
      <Switch id="hands-enabled-toggle" testId="hands-enabled-toggle" label={t('hands.settings.enabled')} checked={state.enabled}
        onChange={(v) => save({ enabled: v })} />
    </SettingRow>
  );
}
