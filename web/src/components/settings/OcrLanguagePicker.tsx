/**
 * OcrLanguagePicker — which languages the system recogniser should look for.
 *
 * A BOUNDED picker over what THIS machine can do, and both halves of that are
 * deliberate:
 *
 *  - the options come from the host at request time, never from a list in this
 *    file. The set grows with the OS version, so a baked-in list would offer
 *    the user languages their system cannot read.
 *
 *  - there is a ceiling, because recognition gets WORSE as the request widens
 *    and CJK is the first thing lost. Measured: a mixed Chinese/English image
 *    returns both lines for (zh-Hans, en-US) and only the English one when all
 *    thirty supported languages are asked for; Japanese disappears entirely.
 *    Without the cap this control would let someone destroy the capability
 *    they were trying to improve, which is the opposite of what a settings
 *    screen is for.
 *
 * Unset is a real state, not a placeholder: it means "follow the interface
 * language, plus English", which is what most people want and what the app did
 * before this control existed.
 */
import { useContext, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { api } from '../../api/client';
import { Searching, SettingRow, ValueButton } from './Row';

interface Props {
  /** Comma-separated BCP-47 tags; '' means follow the interface language. */
  value: string;
  onChange: (next: string) => void;
}

interface HostLanguages {
  available: string[];
  max_selectable: number;
  platform_supported: boolean;
}


/**
 * The selection rule, as a pure function.
 *
 * Separate from the button's `disabled` attribute on purpose: that attribute
 * is an AFFORDANCE (it tells you not to), this is the INVARIANT (it makes sure
 * you cannot). Mutation showed why both are needed — with the rule inlined in
 * the click handler, removing the cap from it changed nothing observable,
 * because the disabled button meant no test could ever reach the code.
 *
 * Turning a selected language OFF is always allowed, even at the cap;
 * otherwise the ceiling becomes a trap with no way back out.
 */
export function nextSelection(selected: string[], tag: string, max: number): string[] {
  if (selected.includes(tag)) return selected.filter((s) => s !== tag);
  if (selected.length >= max) return selected;
  return [...selected, tag];
}

export default function OcrLanguagePicker({ value, onChange }: Props) {
  const { t } = useTranslation();
  const [host, setHost] = useState<HostLanguages | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  const searching = useContext(Searching);

  useEffect(() => {
    let alive = true;
    // Wrapped so a SYNCHRONOUS failure (an old client, a stubbed api in a
    // test, a method that simply is not there) degrades to the honest
    // "no recognition here" state instead of throwing during render and
    // taking the whole Settings screen down with it. One endpoint being
    // unavailable must not cost the user every other setting on the page.
    Promise.resolve()
      .then(() => api.listOcrLanguages())
      .then((h) => { if (alive) setHost(h); })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, []);

  const selected = value.split(',').map((s) => s.trim()).filter(Boolean);

  // A host that cannot recognise anything is told plainly rather than shown an empty list of choices: say the capability
  // is absent instead of presenting controls that would do nothing.
  const none = failed || Boolean(host && !host.platform_supported);
  if (!none && !host) return null;
  const atCap = selected.length >= (host?.max_selectable ?? 0);
  const toggle = (tag: string) => host && onChange(nextSelection(selected, tag, host.max_selectable).join(','));

  return (
    <SettingRow testId="ocr-languages" name={t('settings.ocrLanguagesLabel')} changed={selected.length > 0}
      short={none ? t('settings.ocrLanguagesUnavailable') : undefined} full={none ? undefined : t('settings.ocrLanguagesFollowsUi')}
      belowOpen={open || searching}
      below={!none && host && <>
        <div className="flex flex-wrap gap-1.5 pt-1">
          {host.available.map((tag) => {
            const on = selected.includes(tag);
            return (
              <button key={tag} type="button" aria-pressed={on} disabled={!on && atCap} onClick={() => toggle(tag)}
                className={`rounded-lg px-2 py-0.5 text-[12px] disabled:opacity-40 ${
                  on ? 'bg-fill text-foreground [box-shadow:var(--set-in)]' : 'text-muted-foreground hover:text-foreground'}`}>
                {tag}
              </button>
            );
          })}
        </div>
        {selected.length > 0 && <p className="pt-1 text-[12px] text-muted-foreground">
          {t('settings.ocrLanguagesCapHint', { max: host.max_selectable })}</p>}
      </>}>
      {!none && <ValueButton open={open} onToggle={() => setOpen((v) => !v)} label={t('settings.ocrLanguagesLabel')}>
        {selected.length ? selected.join(', ') : t('settingsPage.sameAsInterface')}</ValueButton>}
    </SettingRow>
  );
}
