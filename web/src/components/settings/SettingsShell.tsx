import { useCallback, useContext, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft } from 'lucide-react';
import { SETTINGS_SECTIONS, type SettingsSectionId } from './sectionRegistry';
import { OpenedAt, Searching } from './Row';
import { OLD_NAMES } from './oldNames';
import SectionGuard from './SectionGuard';

interface SettingsShellProps {
  /** The section on screen: a tab's click brings it to the top, scrolling the page tells which it is. */
  activeSection: SettingsSectionId;
  onSectionChange: (id: SettingsSectionId) => void;
  onBack?: () => void;
  /** Section id → its rows. */
  children: Partial<Record<SettingsSectionId, ReactNode>>;
  /** Saving, saved, not saved. */
  status?: ReactNode;
  /** The page's last line. */
  foot?: ReactNode;
}

/** What a row says, its folded explanation and the choices of a closed menu (`data-words`) with it. */
const words = (row: HTMLElement) => [row.textContent, ...Array.from(row.querySelectorAll<HTMLElement>('[data-words]'), (e) => e.dataset.words)]
  .join(' ').toLowerCase();
const sectionId = (id: SettingsSectionId) => `settings-section-${id}`;

/**
 * Settings (the mock the owner agreed to on 2026-12-26): a search field, six tabs, and one page with every setting on it.
 *
 * The search reads the rows that are in the page (`data-setting`: name, short line, whole explanation, choices), not a
 * list of its own that could go stale. A row that does not match is only marked (`data-miss`), so what is typed in a
 * field survives a search.
 */
export default function SettingsShell({ activeSection, onSectionChange, onBack, children, status, foot }: SettingsShellProps) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [none, setNone] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const column = useRef<HTMLDivElement>(null);
  const lastLine = useRef<HTMLDivElement>(null);
  // The element kept at the top until the person scrolls: parts of the page above it draw themselves only once the
  // server has answered, and would push it away.
  const kept = useRef<string | null>(sectionId(activeSection));
  const q = query.trim().toLowerCase();
  // A link that opens at one row (OpenedAt) keeps that row, not the section's top.
  const openedAt = useContext(OpenedAt);
  useLayoutEffect(() => { if (openedAt) kept.current = openedAt; }, [openedAt]);

  const hold = useCallback(() => {
    const box = page.current;
    const el = kept.current ? document.getElementById(kept.current) : null;
    if (!box || !el?.getClientRects().length) return;   // folded away: it has no place yet
    if (kept.current === sectionId(SETTINGS_SECTIONS[0].id)) { box.scrollTop = 0; return; }
    const room = kept.current?.startsWith(sectionId('' as SettingsSectionId)) ? 0 : 8;
    box.scrollTop += el.getBoundingClientRect().top - box.getBoundingClientRect().top - room;
  }, []);
  const bringUp = useCallback((id: SettingsSectionId, smooth: boolean) => {
    const box = page.current;
    const section = document.getElementById(sectionId(id));
    if (!box || !section) return;
    const top = id === SETTINGS_SECTIONS[0].id ? 0 : section.offsetTop;
    if (smooth && box.scrollTo && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) box.scrollTo({ top, behavior: 'smooth' });
    else box.scrollTop = top;
  }, []);

  useLayoutEffect(() => { if (!openedAt) bringUp(activeSection, false); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!column.current || typeof ResizeObserver === 'undefined') return;
    const watch = new ResizeObserver(hold);
    watch.observe(column.current);
    return () => watch.disconnect();
  }, [hold]);

  // The search: marks what does not match, again whenever rows come or go while something is typed.
  useLayoutEffect(() => {
    const root = column.current;
    if (!root) return;
    const wasCalled = new Set(q ? Object.entries(OLD_NAMES).filter(([, was]) => t(`settingsPage.was_${was}`).toLowerCase().includes(q))
      .map(([name]) => t(name)) : []);
    const mark = () => {
      let found = 0;
      for (const section of root.querySelectorAll<HTMLElement>('[data-section]')) {
        const name = section.querySelector('h2')?.textContent ?? '';
        const whole = !q || name.toLowerCase().includes(q) || wasCalled.has(name);
        let here = 0;
        for (const row of section.querySelectorAll<HTMLElement>('[data-setting]')) {
          const hit = whole || words(row).includes(q) || wasCalled.has(row.querySelector('h4')?.textContent ?? '');
          row.toggleAttribute('data-miss', !hit);
          if (hit) here += 1;
        }
        section.toggleAttribute('data-miss', !whole && here === 0);
        found += here;
      }
      // The last line counts by its own few words: what its unfolded parts say is not a setting.
      const last = lastLine.current;
      const line = last?.querySelector<HTMLElement>('[data-foot]');
      const lastHit = !q || Boolean(line && words(line).includes(q));
      last?.toggleAttribute('data-miss', !lastHit);
      setNone(Boolean(q) && found === 0 && !lastHit);
    };
    mark();
    if (!q || typeof MutationObserver === 'undefined') return;
    const watch = new MutationObserver(mark);
    watch.observe(root, { childList: true, subtree: true });
    return () => watch.disconnect();
  }, [q, t]);

  // What matches is shown from the top; an emptied field brings back the section the person was in.
  const was = useRef(q);
  useLayoutEffect(() => {
    if (was.current === q) return;
    was.current = q;
    if (q) { kept.current = null; if (page.current) page.current.scrollTop = 0; } else bringUp(activeSection, false);
  }, [q, activeSection, bringUp]);

  const release = () => { kept.current = null; };
  const onScroll = () => {
    const box = page.current;
    if (!box || q || kept.current) return;
    let here = SETTINGS_SECTIONS[0].id;
    for (const s of SETTINGS_SECTIONS) {
      const el = document.getElementById(sectionId(s.id));
      if (el && el.offsetTop <= box.scrollTop + 60) here = s.id;
    }
    if (here !== activeSection) onSectionChange(here);
  };
  const open = (id: SettingsSectionId) => {
    setQuery('');
    kept.current = sectionId(id);
    onSectionChange(id);
    if (!q) bringUp(id, true);   // after a search the page is drawn whole again first, and the emptied field brings it up
  };

  return (
    <Searching.Provider value={Boolean(q)}>
      <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="mx-auto w-full max-w-[700px] shrink-0 px-[30px] pb-3 pt-7">
          {onBack && <button type="button" data-testid="settings-back" onClick={onBack}
            className="mb-3 flex items-center gap-2 text-[13px] text-muted-foreground hover:text-foreground min-[1080px]:absolute min-[1080px]:left-5 min-[1080px]:top-[33px] min-[1080px]:mb-0">
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden />{t('settings.backToWorkspace')}
          </button>}
          <input id="settings-search" data-testid="settings-search" value={query} autoComplete="off" spellCheck={false}
            aria-label={t('settings.searchPlaceholder')} placeholder={t('settings.searchPlaceholder')}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Escape' && query) { e.preventDefault(); e.stopPropagation(); setQuery(''); } }}
            className="block w-full bg-transparent pb-3 pt-0.5 text-[20px] font-semibold text-foreground placeholder:text-border-strong focus:outline-none" />
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <nav aria-label={t('settings.navRegion')} className="-ml-[11px] flex flex-wrap gap-0.5">
              {SETTINGS_SECTIONS.map((s) => {
                const active = !q && s.id === activeSection;
                return <button key={s.id} type="button" data-testid={`settings-nav-${s.id}`} aria-current={active ? 'page' : undefined}
                  onClick={() => open(s.id)}
                  className={`rounded-[9px] px-[11px] py-[5px] text-[13px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/20 ${
                    active ? 'bg-fill text-foreground [box-shadow:var(--set-in)]' : 'text-muted-foreground hover:text-foreground'}`}>
                  {t(s.labelKey)}</button>;
              })}
            </nav>
            <div className="ml-auto flex items-center gap-1.5 text-[12px] text-muted-foreground">{status}</div>
          </div>
        </div>

        {/* The one scrolling region. */}
        <div ref={page} data-testid="settings-content" onScroll={onScroll} onWheel={release} onTouchMove={release} onPointerDown={release} onKeyDown={release}
          className="relative min-h-0 w-full flex-1 overflow-y-auto overscroll-contain">
          <div ref={column} className="set-page mx-auto w-full max-w-[700px] px-[30px]">
            {SETTINGS_SECTIONS.map((s, i) => children[s.id] && (
              <section key={s.id} id={sectionId(s.id)} data-section="" data-testid={`settings-${s.id}`} aria-labelledby={`${sectionId(s.id)}-name`}
                className="set-section" style={i === 0 ? { paddingTop: 12 } : undefined}>
                <h2 id={`${sectionId(s.id)}-name`}>{t(s.labelKey)}</h2>
                <SectionGuard>{children[s.id]}</SectionGuard>
              </section>
            ))}
            {none && <p role="status" data-testid="settings-search-empty" className="py-[30px] text-[13px] text-muted-foreground">{t('settings.searchNoHits')}</p>}
            <div ref={lastLine}><SectionGuard>{foot}</SectionGuard></div>
          </div>
          {/* Room under the last section, so its tab can bring it to the top too. */}
          {!q && <div aria-hidden className="h-[46vh]" />}
        </div>
      </div>
    </Searching.Provider>
  );
}
