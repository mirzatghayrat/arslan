import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { request } from "../../api/client";
import Markdown from "../Markdown";
import AppIdentityCard from "./AppIdentityCard";

interface About { version: string; releases: { version: string; notes: string }[] }

/** The page's last line: the version, what changed in it (the notes shipped with the app, D2) and what to copy when something is wrong. */
export default function AboutSection() {
  const { t } = useTranslation();
  const [about, setAbout] = useState<About | null>(null);
  const [open, setOpen] = useState<'new' | 'copy' | null>(null);
  useEffect(() => {
    let alive = true;
    request<About>("/about").then((a) => { if (alive) setAbout(a); }).catch(() => { /* the version card still shows */ });
    return () => { alive = false; };
  }, []);
  const newest = about?.releases?.[0];
  const part = (id: 'new' | 'copy', label: string) => (
    <button type="button" data-testid={`settings-about-${id}`} className="set-quiet" aria-expanded={open === id}
      onClick={() => setOpen((v) => (v === id ? null : id))}>{t(label)}</button>
  );
  return (
    <div className="pt-[34px] text-[13px] text-muted-foreground" data-testid="settings-about">
      <div data-foot="" className="flex flex-wrap items-baseline gap-x-5 gap-y-1">
        <span hidden data-words={t("settingsPage.about")} />
        <span>Arslan{about?.version ? ` ${about.version}` : ""}</span>
        {part('new', "settingsPage.whatsNew")}{part('copy', "settingsPage.build")}
        <span className="ml-auto text-[12px]">{t("settings.footerNote")}</span>
      </div>
      <div hidden={open !== 'new'} data-testid="settings-whats-new" className="pt-4 text-foreground">
        {newest ? <Markdown>{newest.notes}</Markdown> : <p className="text-muted-foreground">{t("settings.whatsNewEmpty")}</p>}
      </div>
      <div hidden={open !== 'copy'} className="pt-4"><AppIdentityCard /></div>
    </div>
  );
}
