import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { request } from "../../api/client";
import { SettingRow } from "./Row";

export default function DeletionManifestExport() {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const alive = useRef(true);
  const pending = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function download() {
    if (pending.current) return;
    pending.current = true; setBusy(true); setFailed(false);
    try {
      const manifest = await request<unknown>("/memory/deletion-manifest", { cache: "no-store" });
      if (!alive.current) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(manifest)], { type: "application/json" }));
      try {
        const anchor = document.createElement("a");
        anchor.href = url; anchor.download = "arslan-deletion-manifest.json";
        document.body.appendChild(anchor);
        try { anchor.click(); } finally { anchor.remove(); }
      } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
    } catch { if (alive.current) setFailed(true); }
    finally { pending.current = false; if (alive.current) setBusy(false); }
  }
  return <SettingRow name={t("settingsPage.deletedList")} full={t("companion.deletionManifestHint")}
    below={failed && <p role="alert" className="text-[12px] text-danger">{t("companion.deletionManifestFailure")}</p>}>
    <button type="button" disabled={busy} aria-label={t("companion.exportDeletionManifest")} className="set-value" onClick={() => void download()}>
      {t(busy ? "companion.loading" : "settingsPage.export")}</button>
  </SettingRow>;
}
