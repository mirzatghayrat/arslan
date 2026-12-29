/**
 * Settings › iPhone — the iPhone companion (docs/specs/mobile-bridge-protocol.md §6.1).
 *
 * Talking to Arslan from an iPhone goes through the Arslan Bridge (a helper inside Arslan.app)
 * and the user's own iCloud, end-to-end encrypted. This pane shows whether the Bridge is
 * running, makes a one-time pairing code (QR, 10 minutes), and lists requests and paired
 * phones. Accepting a phone happens only here: a click in Arslan's window.
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Trash2 } from "lucide-react";
import { api } from "../../api/client";
import type { PhoneCode, PhoneDevice, PhoneRequest, PhoneStatus } from "../../api/client.types";
import { formatRelativeTime, parseUtcMs } from "./relativeTime";
import { confirmSheet } from "../kit";
import MarkdownLink from "../MarkdownLink";
import { SettingRow, Switch } from "./Row";

/** Arslan for iPhone on the App Store. */
export const IPHONE_APP_STORE_URL = "https://apps.apple.com/us/app/arslan-ai-agent-for-your-mac/id6819063473";

const EMPTY: PhoneStatus = { connected: false, bridge: {}, devices: [], pending: [], code: null };
/** How long an allowed phone shows as Connecting… before the Bridge's own list must take over. */
const ACCEPTED_GRACE_MS = 15_000;
/** An iPhone with Arslan open answers the Mac every minute, and the Bridge keeps that time to the minute: up to two minutes
 *  old, and a little for the way. Older than this, its app is not open. */
const HERE_MS = 3 * 60_000;

export default function PhoneSection({ pollMs = 3000, enabled = false, onEnabledChange }: {
  pollMs?: number;
  /** "Use Arslan from your iPhone": the desktop shell runs the Bridge only while this is on. */
  enabled?: boolean;
  onEnabledChange?: (value: boolean) => void;
}) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<PhoneStatus>(EMPTY);
  const [code, setCode] = useState<PhoneCode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  // Phones just allowed here, shown as Connecting… until the Bridge's list names them (a poll later).
  const [accepted, setAccepted] = useState<{ request: PhoneRequest; at: number }[]>([]);

  const load = async () => {
    try { setStatus({ ...EMPTY, ...await api.phoneStatus() }); } catch { setStatus(EMPTY); }
  };
  useEffect(() => { void load(); }, []);
  // A request can arrive any time while the Bridge runs. With the switch off and no Bridge there is nothing to wait for,
  // and this row is on the page for as long as Settings is open.
  const live = enabled || status.connected;
  useEffect(() => {
    if (!live) return;
    void load();
    const timer = setInterval(() => void load(), pollMs);
    return () => clearInterval(timer);
  }, [live, pollMs]);

  const listed = new Set(status.devices.map(d => d.device_id));
  const waiting: PhoneDevice[] = accepted
    .filter(({ request, at }) => request.phone_id && !listed.has(request.phone_id) && Date.now() - at < ACCEPTED_GRACE_MS)
    .map(({ request }) => ({ device_id: request.phone_id!, name: request.phone_name || "iPhone", state: "connecting" }));
  const devices = [...status.devices, ...waiting];

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true); setError(false);
    try { await work(); await load(); } catch { setError(true); } finally { setBusy(false); }
  };

  return (
    <SettingRow testId="settings-phone" name={t("settings.phoneEnable")}
      full={<><p data-testid="phone-app-about">{t("settings.phoneAppAvailable")}</p><p>{t("settings.phoneIntro")}</p><p>{t("settings.phoneEnableDesc")}</p></>}
      below={<div className="space-y-3 pb-1">
      {/* The iPhone app is on the App Store. The link goes through MarkdownLink: in the packaged app it opens in the
          default browser (open_external, https only); the window itself may not navigate away (main_navigation_allowed). */}
      <p data-testid="phone-app-link" className="text-[12px] text-muted-foreground">
        <MarkdownLink href={IPHONE_APP_STORE_URL}>{t("settings.phoneAppLink")}</MarkdownLink></p>

      {enabled && !status.connected && <p data-testid="phone-offline" className="text-[12px] text-muted-foreground">{t("settings.phoneBridgeOffline")}</p>}

      {status.connected && <div className="space-y-3">
        <button type="button" className="set-value" disabled={busy}
          onClick={() => void act(async () => setCode(await api.phoneNewCode()))}>{t("settings.phoneAdd")}</button>
        {code && <div data-testid="phone-code" className="flex items-start gap-4">
          <img src={`data:image/png;base64,${code.qr_png}`} alt={t("settings.phoneScan")} width={180} height={180}
            className="rounded-lg bg-white p-2 [image-rendering:pixelated]" />
          <p className="max-w-xs text-[12px] text-muted-foreground">{t("settings.phoneScan")}</p>
        </div>}
      </div>}

      {status.pending.map(request => <div key={request.request_id} data-testid={`phone-request-${request.request_id}`}
        className="flex flex-wrap items-center gap-3 rounded-lg bg-info-soft px-3 py-2.5">
        <span className="flex-1">{t("settings.phoneRequest", { name: request.phone_name || "iPhone" })}</span>
        <button type="button" className="rounded-[9px] bg-foreground px-3 py-[5px] text-background disabled:opacity-50" disabled={busy}
          onClick={() => void act(async () => {
            await api.phoneDecide(request.request_id, true);
            setAccepted(list => [...list, { request, at: Date.now() }]);
          })}>{t("settings.phoneAccept")}</button>
        <button type="button" className="set-value" disabled={busy}
          onClick={() => void act(() => api.phoneDecide(request.request_id, false))}>{t("settings.phoneDecline")}</button>
      </div>)}

      {(enabled || status.connected || devices.length > 0) && <div>
        <p className="text-[12px] text-muted-foreground">{t("settings.phoneDevices")}</p>
        {!devices.length && <p className="pt-1 text-[12px] text-muted-foreground">{t("settings.phoneNone")}</p>}
        {devices.map(device => <div key={device.device_id} data-testid={`phone-device-${device.device_id}`}
          className="flex items-center gap-3 py-[7px]">
          <span className="flex-1">{device.name}</span>
          <DeviceState device={device} />
          {device.paired_at && <span className="text-[11px] text-muted-foreground">{t("settings.phonePairedAt", { when: new Date(device.paired_at).toLocaleDateString() })}</span>}
          {/* Only a phone the Bridge lists can be removed; a just-allowed one is not on its list yet. */}
          {listed.has(device.device_id) && <button type="button" aria-label={t("settings.phoneRemove")} title={t("settings.phoneRemove")} disabled={busy}
            className="text-muted-foreground hover:text-danger disabled:opacity-50"
            onClick={() => void (async () => {
              if (await confirmSheet({ title: t("confirm.phoneTitle", { name: device.name }), body: t("confirm.phoneBody"),
                action: t("confirm.remove") })) await act(() => api.phoneRevoke(device.device_id));
            })()}><Trash2 size={14} /></button>}
        </div>)}
      </div>}
      {error && <p role="alert" className="text-[12px] text-danger">{t("settings.phoneError")}</p>}
      </div>}>
      <Switch id="settings-phone-enabled" testId="settings-phone-enabled" label={t("settings.phoneEnable")} checked={enabled} onChange={onEnabledChange} />
    </SettingRow>
  );
}

/** "Connecting…" until the Bridge has read a message from the phone (mobile-bridge-protocol §3.3). From then on the Bridge
 *  calls it connected for good, so the time it was last heard decides: "Connected" now, or when it was last seen. An older
 *  Bridge sends no state, and nothing is shown. */
function DeviceState({ device }: { device: PhoneDevice }) {
  const { t } = useTranslation();
  const lastSeen = device.state === "connected" ? device.last_seen : null;
  const until = lastSeen ? parseUtcMs(lastSeen) + HERE_MS : null;
  const state = until !== null && Date.now() >= until ? "away" : device.state;
  // It turns by itself when the time is over, whether or not a new answer comes.
  const [, turn] = useState(0);
  useEffect(() => {
    const left = until === null ? 0 : until - Date.now();
    if (!(left > 0)) return;
    const timer = setTimeout(() => turn((n) => n + 1), left);
    return () => clearTimeout(timer);
  }, [until]);
  if (state !== "connecting" && state !== "connected" && state !== "away") return null;
  return (
    <span data-testid={`phone-device-state-${device.device_id}`} data-state={state}
      className="flex items-center gap-1.5 text-[11px] text-muted-foreground whitespace-nowrap">
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${state === "connected" ? "bg-foreground" : state === "away" ? "bg-border-strong" : "bg-border-strong animate-pulse"}`} />
      {state === "away" ? t("settings.phoneLastSeen", { when: formatRelativeTime(lastSeen!, t) })
        : t(state === "connected" ? "settings.phoneConnected" : "settings.phoneConnecting")}
    </span>
  );
}
