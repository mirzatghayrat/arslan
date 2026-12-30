/**
 * SshIdentityPanel — Arslan's own SSH public key, and how to put it on a machine.
 *
 * Deliberately not show-once (unlike McpTokenControl): a public key is meant to
 * be read again every time the user sets up another machine, and hiding it would
 * only push people toward passwords, which this product does not implement.
 *
 * The copy says what removal does and does not do. Forgetting the identity here
 * cannot reach into the other machine and delete the authorized_keys line — a
 * dialog that implied otherwise would leave a live key the user believes is gone.
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import { confirmSheet } from "../kit";

export default function SshIdentityPanel() {
  const { t } = useTranslation();
  const [publicKey, setPublicKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    api.getSshIdentity()
      .then((r) => { if (alive) setPublicKey(r.public_key); })
      .catch(() => { /* absent identity is a normal state, not an error to shout about */ });
    return () => { alive = false; };
  }, []);

  const create = async () => {
    setBusy(true);
    setError("");
    try {
      setPublicKey((await api.createSshIdentity()).public_key);
    } catch {
      setError(t("settings.sshKeyError"));
    } finally {
      setBusy(false);
    }
  };

  const forget = async () => {
    if (!(await confirmSheet({ title: t("confirm.sshIdentityTitle"), body: t("confirm.sshIdentityBody"), action: t("confirm.forget") }))) return;
    setBusy(true);
    try {
      setPublicKey((await api.deleteSshIdentity()).public_key);
    } catch {
      setError(t("settings.sshKeyError"));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    await navigator.clipboard.writeText(publicKey);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="space-y-2"
         data-testid="ssh-identity-panel">
      <div className="flex items-center gap-2">
        <h5 className="text-[13px] text-foreground">
          {t("settings.sshKeyTitle")}
        </h5>
      </div>
      {publicKey ? (
        <>
          <p className="text-[12px] text-muted-foreground">
            {t("settings.sshKeyHowto")}
          </p>
          <code data-testid="ssh-public-key"
                className="block break-all rounded-lg bg-fill px-3 py-2 font-mono text-[11px] text-foreground">
            {publicKey}
          </code>
          <div className="flex items-center gap-2">
            <button type="button" onClick={copy} disabled={busy}
                    data-testid="ssh-copy"
                    className="set-value">
              {copied ? t("settings.sshKeyCopied") : t("settings.sshKeyCopy")}
            </button>
            <button type="button" onClick={forget} disabled={busy}
                    data-testid="ssh-forget"
                    className="set-quiet shrink-0 text-[13px] hover:!text-danger">
              {t("settings.sshKeyForget")}
            </button>
          </div>
          <p className="text-[12px] text-muted-foreground">
            {t("settings.sshKeyForgetHint")}
          </p>
        </>
      ) : (
        <>
          <p className="text-[12px] text-muted-foreground">
            {t("settings.sshKeyNone")}
          </p>
          <button type="button" onClick={create} disabled={busy}
                  data-testid="ssh-create"
                  className="set-value">
            {t("settings.sshKeyCreate")}
          </button>
        </>
      )}
      {error ? <p className="text-[12px] text-danger">{error}</p> : null}
    </div>
  );
}
