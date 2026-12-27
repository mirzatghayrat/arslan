/**
 * McpTokenControl — generate + show-once reveal/copy for the dedicated inbound
 * MCP-server token (Task 10, modeled on AccessTokenSettings).
 *
 * Self-contained and self-fetching: it only calls api.generateMcpToken() on an
 * explicit click. The freshly minted token is kept in LOCAL component state
 * only — it is NOT written to the auth store, since it is not the app's own
 * bearer token (that's AccessTokenSettings' concern). A page refresh forgets
 * it, matching the backend's show-once semantics (GET /settings/mcp-token
 * never returns the plaintext).
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Eye, EyeOff } from "lucide-react";
import { api } from "../../api/client";

export default function McpTokenControl() {
  const { t } = useTranslation();
  const [token, setToken] = useState<string | null>(null);
  const [reveal, setReveal] = useState(false);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  const generate = async () => {
    setBusy(true);
    setError(false);
    try {
      const res = await api.generateMcpToken();
      setToken(res.token);
      setReveal(true);
    } catch {
      setError(true); // localhost-gated: a remote caller / offline gets an error
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!token) return;
    try {
      await navigator.clipboard.writeText(token);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked — no-op */
    }
  };

  return (
    <div className="flex flex-col items-start gap-2">
      <button type="button" data-testid="mcp-token-generate" onClick={generate} disabled={busy} className="set-value">
        {busy ? t("settings.mcpToken.generating") : t("settings.mcpToken.generate")}</button>
      {token && <div className="flex w-full gap-2">
        <div className="relative min-w-0 flex-1">
          <input data-testid="mcp-token-value" type={reveal ? "text" : "password"} readOnly value={token} className="set-value set-wide select-all !pr-9 font-mono" />
          <button type="button" onClick={() => setReveal((r) => !r)} className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            title={reveal ? t("settings.accessToken.hide") : t("settings.accessToken.reveal")}>
            {reveal ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
        </div>
        <button type="button" data-testid="mcp-token-copy" onClick={copy} className="set-value shrink-0">
          {copied ? t("settings.accessToken.copied") : t("settings.accessToken.copy")}</button>
      </div>}
      {error && <span className="text-[12px] text-danger">{t("settings.mcpToken.generateError")}</span>}
    </div>
  );
}
