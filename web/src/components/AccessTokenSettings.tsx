/**
 * AccessTokenSettings — the "Access token" section of the Settings screen.
 *
 * On mount it asks the backend (GET /settings/access-token) whether a bearer
 * token is required and, when the caller is a direct localhost one that already
 * presents it (the desktop shell injects it from the token file), what the
 * active token is. Three states:
 *   - token NOT required (dev + localhost) → a subtle, non-nagging note.
 *   - token required + we have it (localhost bootstrap, or already stored) →
 *     show it (masked, copyable) + a Reset button that rotates it.
 *   - token required + we don't have it (remote, unauthenticated) → a field to
 *     paste the token, which is written into the auth store for API/WS auth.
 *
 * Degrades gracefully: any failed call just leaves the section quiet.
 */

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Eye, EyeOff } from "lucide-react";
import { api } from "../api/client";
import { useAuthStore } from "../stores/authStore";
import type { BackendStatus } from "../hooks/useBackendStatus";
import McpTokenControl from './settings/McpTokenControl';
import { confirmSheet } from "./kit";
import { SettingRow, Switch } from "./settings/Row";

interface AccessTokenSettingsProps {
  /** Inbound MCP server — moved here from Advanced. It belongs beside the
   *  token that guards it: the toggle opens a door and the token is its key,
   *  and having them on different screens meant you could turn one on without
   *  ever meeting the other. */
  mcpServerEnabled?: boolean;
  onMcpServerChange?: (v: boolean) => void;
  backendStatus: BackendStatus;
}

export default function AccessTokenSettings({
  backendStatus, mcpServerEnabled = false, onMcpServerChange,
}: AccessTokenSettingsProps) {
  const { t } = useTranslation();
  const storedToken = useAuthStore((s) => s.token);
  const setToken = useAuthStore((s) => s.setToken);

  const [loaded, setLoaded] = useState(false);
  const [required, setRequired] = useState(false);
  // The token the server handed back to a localhost caller (null otherwise).
  const [serverToken, setServerToken] = useState<string | null>(null);
  const [pasteValue, setPasteValue] = useState("");
  const [reveal, setReveal] = useState(false);
  const [copied, setCopied] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [resetError, setResetError] = useState(false);

  useEffect(() => {
    let active = true;
    api
      .getAccessToken()
      .then((info) => {
        if (!active) return;
        setRequired(info.token_required);
        setServerToken(info.token);
        // localhost bootstrap: hydrate the store so auth "just works" if empty.
        if (info.token && !useAuthStore.getState().token) setToken(info.token);
        setLoaded(true);
      })
      .catch(() => {
        if (active) setLoaded(true);
      });
    return () => {
      active = false;
    };
  }, [setToken]);

  // Prefer the localhost-returned token; fall back to whatever is stored.
  const shownToken = serverToken ?? storedToken;
  const offline = backendStatus === "offline";

  const handleCopy = async () => {
    if (!shownToken) return;
    try {
      await navigator.clipboard.writeText(shownToken);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked — no-op */
    }
  };

  const handleReset = async () => {
    // 0.1.55: a reset breaks every paired client; it asks first.
    if (!(await confirmSheet({ title: t("confirm.tokenTitle"), body: t("confirm.tokenBody"), action: t("confirm.reset") }))) return;
    setResetting(true);
    setResetError(false);
    try {
      const res = await api.resetAccessToken();
      setServerToken(res.token);
      setToken(res.token);
    } catch {
      // Reset is localhost-gated; a remote caller (or offline) gets an error.
      setResetError(true);
    } finally {
      setResetting(false);
    }
  };

  const handleSavePaste = () => {
    const v = pasteValue.trim();
    if (!v) return;
    setToken(v);
    setPasteValue("");
  };

  const have = loaded && required && Boolean(shownToken);
  return <>
    <SettingRow name={t('settings.labelMcpServer')} short={t('settingsPage.inbound')} full={t('settings.mcpServerDesc')} changed={mcpServerEnabled}
      below={/* The token guards THAT endpoint: offering to mint one while it is off asks about something that is not running. */
        mcpServerEnabled && <McpTokenControl />}>
      <Switch id="settings-mcp-server-toggle" label={t('settings.labelMcpServer')} checked={mcpServerEnabled} onChange={onMcpServerChange} />
    </SettingRow>
    <SettingRow testId="access-token-section" name={t("settings.accessToken.section")}
      short={!loaded ? t("settings.accessToken.checking") : !required ? t("settings.accessToken.notRequired") : have ? t("settingsPage.token") : undefined}
      full={have ? t("settings.accessToken.shownHint") : undefined}
      needed={loaded && required && !shownToken}
      below={have ? <div className="flex flex-col gap-2">
        <div className="relative">
          <input data-testid="access-token-value" type={reveal ? "text" : "password"} readOnly value={shownToken ?? ""}
            aria-label={t("settings.accessToken.yourToken")} className="set-value set-wide select-all !pr-9 font-mono" />
          <button type="button" onClick={() => setReveal((r) => !r)} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            title={reveal ? t("settings.accessToken.hide") : t("settings.accessToken.reveal")}>
            {reveal ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
        </div>
        {resetError && <p role="alert" className="text-[12px] text-danger">{t("settings.accessToken.resetError")}</p>}
      </div> : loaded && required && <div className="flex flex-col gap-2">
        {/* Required, and there is none: it has to be pasted. */}
        <div className="flex gap-2">
          <input id="access-token-paste" data-testid="access-token-paste" type="password" value={pasteValue} aria-label={t("settings.accessToken.pasteLabel")}
            onChange={(e) => setPasteValue(e.target.value)} placeholder={t("settings.accessToken.placeholder")} className="set-value set-wide"
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); handleSavePaste(); } }} />
          <button type="button" data-testid="access-token-save" onClick={handleSavePaste} disabled={!pasteValue.trim()} className="set-value shrink-0">
            {t("settings.accessToken.save")}</button>
        </div>
        <p className="text-[12px] text-muted-foreground">{t("settings.accessToken.requiredHint")}</p>
      </div>}>
      {have && <>
        <button type="button" data-testid="access-token-copy" onClick={handleCopy} className="set-value">
          {copied ? t("settings.accessToken.copied") : t("settings.accessToken.copy")}</button>
        <button type="button" data-testid="access-token-reset" onClick={handleReset} disabled={resetting || offline} className="set-value">
          {resetting ? t("settings.accessToken.resetting") : t("settings.accessToken.reset")}</button>
      </>}
    </SettingRow>
  </>;
}
