import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError, request } from '../../api/client';
import { toast } from '../kit';
import { isolate } from '../../lib/outsideText';
import { SECTION_ANCHORS } from './sectionRegistry';
import { AddLine, Searching, SettingRow, Switch, ValueButton } from './Row';

type Device = { address: string; host?: string };
/** One row of the list: a device added by name, with every address it was pinned to, or one IP. */
type Row = { key: string; host?: string; addresses: string[] };
type Translate = (key: string, options?: Record<string, unknown>) => string;

function rows(devices: Device[]): Row[] {
  const out: Row[] = [];
  for (const d of devices) {
    const named = d.host ? out.find((r) => r.host === d.host) : undefined;
    if (named) named.addresses.push(d.address);
    else out.push({ key: d.host ?? d.address, ...(d.host ? { host: d.host } : {}), addresses: [d.address] });
  }
  return out;
}

/** What the server said when it refused a device (trusted_devices.Refused), in the user's words. */
export function refusalText(t: Translate, e: unknown, typed: string): string {
  const detail = e instanceof ApiError && e.detail && typeof e.detail === 'object'
    ? e.detail as { code?: string; value?: string } : {};
  const value = detail.value || typed;
  switch (detail.code) {
    case 'not_found': return t('sandboxNet.notFound', { value });
    case 'not_lan': return t('sandboxNet.notLan', { value });
    case 'own_address': return t('sandboxNet.ownAddress');
    case 'listed': return t('sandboxNet.listed');
    default: return t('sandboxNet.failed');
  }
}

interface Props {
  /** "Allow system certificate checks in the sandbox" (default off). */
  systemCertificates: boolean;
  onSystemCertificatesChange?: (value: boolean) => void;
}

/**
 * What a command in the sandbox may reach: the trusted local devices, the sites, and macOS's certificate checks. The
 * switch saves through the settings form like its neighbours; each list has its own routes, where the server resolves and
 * checks what is typed. Only the server decides what can be trusted.
 */
export default function SandboxNetworkPanel({ systemCertificates, onSystemCertificatesChange }: Props) {
  const { t } = useTranslation();
  return (
    <>
      <TrustedDevices />
      <AllowedSites />
      {/* The certificate card's deep link (SECTION_ANCHORS.sandbox_certificates) brings this row to the top. */}
      <SettingRow id={SECTION_ANCHORS.sandbox_certificates.elementId} name={t('sandboxNet.certificatesTitle')} short={t('settingsPage.certificates')}
        full={t('sandboxNet.certificatesDesc')} changed={systemCertificates}>
        <Switch testId="settings-sandbox-certificates-toggle" label={t('sandboxNet.certificatesTitle')} checked={systemCertificates}
          onChange={onSystemCertificatesChange} />
      </SettingRow>
    </>
  );
}

/** NET-b: `sandbox_allowed_sites` is one JSON-list string; the server (net_policy.parse_sites) refuses what no list can hold. */
function parseSites(raw: unknown): string[] {
  try {
    const list = typeof raw === 'string' && raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((s): s is string => typeof s === 'string') : [];
  } catch {
    return [];
  }
}

/** The sites of `net_policy.KNOWN_FOR`, each with what the user should know of it (its card says the same). */
const KNOWN_FOR: Record<string, string> = {
  'proxy.golang.org': 'sandboxNet.siteRelay', 'sum.golang.org': 'sandboxNet.siteRelay',
  'storage.googleapis.com': 'sandboxNet.siteAnybody',
};

function KnownFor({ site }: { site: string }) {
  const { t } = useTranslation();
  const key = KNOWN_FOR[site.replace(/:\d+$/, '')];
  return key ? <span data-testid="site-known-for" className="ml-2 text-[12px] text-muted-foreground">{t(key)}</span> : null;
}

function AllowedSites() {
  const { t } = useTranslation();
  const [sites, setSites] = useState<string[] | null>(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  /** The saved list was read: until then a PUT of the whole list would overwrite the saved one with what is shown. */
  const [loaded, setLoaded] = useState(false);
  const [unread, setUnread] = useState(false);
  /** #1103 review: the sites remembered from a site card ("Always", `network:<host>` rules), counted like these;
   * shown here, taken back in Remembered answers. */
  const [remembered, setRemembered] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const searching = useContext(Searching);

  useEffect(() => {
    let alive = true;
    request<{ kind: string; target: string }[]>('/permissions/rules')
      .then((rows) => { if (alive && Array.isArray(rows)) setRemembered(rows.filter((r) => r.kind === 'network')
        .map((r) => r.target.replace(/^network:/, ''))); })
      .catch(() => undefined);
    request<{ sandbox_allowed_sites?: string }>('/settings')
      .then((body) => { if (alive) { setSites(parseSites(body?.sandbox_allowed_sites)); setLoaded(true); } })
      .catch(() => { if (alive) { setSites([]); setUnread(true); } });
    return () => { alive = false; };
  }, []);

  /** Saves the whole list through PUT /settings; the list shown changes only once the server took it. Never before
   * the saved list was read (`loaded`). */
  const save = async (next: string[], typed: string): Promise<boolean> => {
    if (!loaded) return false;
    setBusy(true);
    setError('');
    try {
      await request('/settings', { method: 'PUT', body: JSON.stringify({ sandbox_allowed_sites: JSON.stringify(next) }) });
      setSites(next);
      return true;
    } catch (e) {
      setError(e instanceof ApiError && e.status === 422 ? t('sandboxNet.sitesRefused', { value: typed }) : refusalText(t, e, typed));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const add = async () => {
    const typed = text.trim().toLowerCase();
    if (!typed || busy || !sites || !loaded) return;
    if (sites.includes(typed)) { setError(t('sandboxNet.listed')); return; }
    if (await save([...sites, typed], typed)) setText('');
  };

  if (sites == null) return null;
  const count = sites.length + remembered.length;
  return (
    <SettingRow testId="allowed-sites" name={t('sandboxNet.sitesTitle')} short={t('settingsPage.sitesElse')} full={t('sandboxNet.sitesDesc')} changed={count > 0}
      belowOpen={open || searching}
      below={<>
        {sites.length === 0 ? <p className="text-[12px] text-muted-foreground">{t('sandboxNet.sitesEmpty')}</p>
          : <ul className="set-list">
            {sites.map((site) => (
              <li key={site} data-testid="allowed-site" className="set-line">
                <span className="min-w-0 break-words">{site}<KnownFor site={site} /></span>
                <button type="button" data-testid={`allowed-site-remove-${site}`} disabled={busy || !loaded}
                  onClick={() => void save(sites.filter((s) => s !== site), site)} className="set-quiet shrink-0">
                  {t('sandboxNet.remove')}</button>
              </li>
            ))}
          </ul>}
        {remembered.length > 0 && <div data-testid="remembered-sites" className="pt-2">
          <p className="text-[12px] text-muted-foreground">{t('sandboxNet.sitesRemembered')}</p>
          <ul className="set-list">
            {remembered.map((site) => <li key={site} data-testid="remembered-site" title={isolate(site)} className="min-w-0 break-words py-[7px]">{site}<KnownFor site={site} /></li>)}
          </ul>
        </div>}
        <p className="pt-2 text-[12px] text-muted-foreground">{t('settingsPage.sitesPorts')}</p>
        <AddLine testId="allowed-site" value={text} onValue={setText} onAdd={() => void add()} label={t('sandboxNet.sitesInputLabel')}
          placeholder={t('sandboxNet.sitesPlaceholder')} add={t('sandboxNet.sitesAdd')} disabled={busy || !loaded} />
        {(error || unread) && <p role="alert" className="pt-1 text-[12px] text-danger" data-testid="allowed-site-error">
          {error || t('sandboxNet.failed')}</p>}
      </>}>
      <ValueButton open={open} onToggle={() => setOpen((v) => !v)} label={t('sandboxNet.sitesTitle')}>
        {unread ? t('settingsPage.unread') : count ? t('settingsPage.count', { count }) : t('settingsPage.none')}</ValueButton>
    </SettingRow>
  );
}

function TrustedDevices() {
  const { t } = useTranslation();
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const searching = useContext(Searching);

  useEffect(() => {
    let alive = true;
    request<{ devices: Device[] }>('/settings/sandbox/trusted-devices')
      .then((body) => { if (alive) setDevices(Array.isArray(body?.devices) ? body.devices : []); })
      .catch(() => { if (alive) setDevices([]); });
    return () => { alive = false; };
  }, []);

  const add = async () => {
    const typed = text.trim().toLowerCase();
    if (!typed || busy) return;
    setBusy(true);
    setError('');
    try {
      const body = await request<{ devices: Device[] }>('/settings/sandbox/trusted-devices',
        { method: 'POST', body: JSON.stringify({ device: typed }) });
      setDevices(body.devices);
      setText('');
      toast(t('sandboxNet.trustedToast', { name: typed }));
    } catch (e) {
      setError(refusalText(t, e, typed));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (row: Row) => {
    const query = row.host ? `host=${encodeURIComponent(row.host)}` : `address=${encodeURIComponent(row.addresses[0])}`;
    setError('');
    try {
      const body = await request<{ devices: Device[] }>(`/settings/sandbox/trusted-devices?${query}`, { method: 'DELETE' });
      setDevices(body.devices);
      toast(t('sandboxNet.untrustedToast'));
    } catch {
      setError(t('sandboxNet.failed'));
    }
  };

  if (devices == null) return null;
  const listed = rows(devices);
  return (
    <SettingRow testId="trusted-devices" name={t('sandboxNet.devicesTitle')} short={t('settingsPage.devices')} full={t('sandboxNet.devicesDesc')} changed={listed.length > 0}
      belowOpen={open || searching}
      below={<>
        {listed.length === 0 ? <p className="text-[12px] text-muted-foreground" data-testid="trusted-devices-empty">{t('sandboxNet.devicesEmpty')}</p>
          : <ul className="set-list">
            {listed.map((row) => (
              <li key={row.key} data-testid="trusted-device" className="set-line">
                <span className="min-w-0 truncate">{row.host ?? row.addresses[0]}{row.host && <small>{row.addresses.join(', ')}</small>}</span>
                <button type="button" data-testid={`trusted-device-remove-${row.key}`} onClick={() => void remove(row)} className="set-quiet shrink-0">
                  {t('sandboxNet.remove')}</button>
              </li>
            ))}
          </ul>}
        <AddLine testId="trusted-device" value={text} onValue={setText} onAdd={() => void add()} label={t('sandboxNet.inputLabel')}
          placeholder={t('sandboxNet.placeholder')} add={t('sandboxNet.add')} disabled={busy} />
        {error && <p role="alert" className="pt-1 text-[12px] text-danger" data-testid="trusted-device-error">{error}</p>}
      </>}>
      <ValueButton testId="trusted-toggle" open={open} onToggle={() => setOpen((v) => !v)} label={t('sandboxNet.devicesTitle')}>
        {listed.length ? t('settingsPage.count', { count: listed.length }) : t('settingsPage.none')}</ValueButton>
    </SettingRow>
  );
}
