import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import { composing } from '../ComposerInput';

/** True while something is typed in the search field: the folded rows and those of a switch that is off are looked through too. */
export const Searching = createContext(false);
/** The element a link into Settings opens at, for the moment it is highlighted: a fold that holds it opens. */
export const OpenedAt = createContext<string | null>(null);
/** A fold's own count of its rows: `undefined` takes the row off, true says it is not at its default. */
export const Fold = createContext<{ report: (id: string, changed: boolean | undefined) => void; open: () => void } | null>(null);

/**
 * One setting: its name, at most one short line, and its control at the right edge. The whole explanation is one click
 * away behind "Details" and always in the page, so the search finds a setting by any word of it (SettingsShell).
 */
export function SettingRow({ name, short, full, warning, changed = false, hidden = false, inner = false, needed = false, id, testId, below, belowOpen = true, children }: {
  name: ReactNode;
  short?: ReactNode;
  full?: ReactNode;
  /** Said in red, never behind "Details". */
  warning?: ReactNode;
  /** Not at its default: counted on the fold the row is in. */
  changed?: boolean;
  /** Belongs to a switch that is off. */
  hidden?: boolean;
  /** A row inside another row's unfolded part: the search and the fold's count take the outer one. */
  inner?: boolean;
  /** Nothing works until this is filled in: the fold it is in opens. */
  needed?: boolean;
  /** A link into Settings can open here (`OpenedAt`): the row is lit for that moment. */
  id?: string;
  testId?: string;
  /** What stands under the row, over its whole width; kept in the page while closed, for the search. */
  below?: ReactNode;
  belowOpen?: boolean;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const searching = useContext(Searching);
  const [open, setOpen] = useState(false);
  const key = useId();
  const fold = useContext(Fold);
  const lit = useContext(OpenedAt) === id && id !== undefined;
  useEffect(() => {
    if (hidden || inner) return;
    fold?.report(key, changed);
    return () => fold?.report(key, undefined);
  }, [fold, key, changed, hidden, inner]);
  useEffect(() => { if (needed) fold?.open(); }, [fold, needed]);
  return (
    <div data-setting={inner ? undefined : ''} id={id} data-testid={testId} hidden={hidden && !searching} className="set-row" data-highlighted={lit || undefined}>
      <div className="min-w-0">
        <div className="flex items-baseline gap-2.5">
          <h4 className={`${inner ? 'text-[13px]' : 'text-[14px]'} text-foreground`} id={`${key}-name`}>{name}</h4>
          {full && <button type="button" id={`${key}-explain`} aria-labelledby={`${key}-explain ${key}-name`} className="set-explain" aria-expanded={open} aria-controls={`${key}-full`}
            onClick={() => setOpen((v) => !v)}>{t(open ? 'settingsPage.collapse' : 'settingsPage.explain')}</button>}
        </div>
        {short && !warning && <div className="text-[12px] text-muted-foreground">{short}</div>}
        {warning && <div className="text-[12px] text-danger">{warning}</div>}
      </div>
      <div className="set-control">{children}</div>
      {full && <div id={`${key}-full`} hidden={!open} className="set-full">{full}</div>}
      {below && <div className="set-below" hidden={!belowOpen}>{below}</div>}
    </div>
  );
}

/** The settings of a section that are rarely touched, folded under one line that says how many differ from their defaults. */
export function MoreSettings({ children, testId }: { children: ReactNode; testId?: string }) {
  const { t } = useTranslation();
  const searching = useContext(Searching);
  const openedAt = useContext(OpenedAt);
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Record<string, boolean>>({});
  const box = useRef<HTMLDivElement>(null);
  const [fold] = useState(() => ({
    open: () => setOpen(true),
    report: (id: string, changed: boolean | undefined) => setRows((all) => {
      if (all[id] === changed) return all;
      const next = { ...all };
      if (changed === undefined) delete next[id]; else next[id] = changed;
      return next;
    }),
  }));
  useEffect(() => {
    if (openedAt && box.current?.contains(document.getElementById(openedAt))) setOpen(true);
  }, [openedAt]);
  // Once it is open, the row the link names is brought up: before that it had no place on the page.
  useLayoutEffect(() => {
    const row = openedAt ? document.getElementById(openedAt) : null;
    if (open && row && box.current?.contains(row)) row.scrollIntoView?.({ block: 'start' });
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const count = Object.keys(rows).length;
  const changed = Object.values(rows).filter(Boolean).length;
  return (
    <div>
      {!searching && count > 0 && (
        <button type="button" data-testid={testId} className="set-more" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <ChevronRight size={12} aria-hidden />
          {changed ? t('settingsPage.moreChanged', { count, changed }) : t('settingsPage.moreDefault', { count })}
        </button>
      )}
      <div ref={box} hidden={!open && !searching}><Fold.Provider value={fold}>{children}</Fold.Provider></div>
    </div>
  );
}

/** A value that opens what stands under its row (`below`). */
export function ValueButton({ open, onToggle, children, testId, label }: {
  open: boolean; onToggle: () => void; children: ReactNode; testId?: string; label?: string;
}) {
  return <button type="button" className="set-value" aria-expanded={open} aria-label={label} data-testid={testId} onClick={onToggle}>{children}</button>;
}

/** On or off. A native checkbox, so its role and keys are the system's. */
export function Switch({ id, testId, label, checked, disabled, onChange }: {
  id?: string; testId?: string; label: string; checked: boolean; disabled?: boolean; onChange?: (value: boolean) => void;
}) {
  return <input id={id} data-testid={testId} type="checkbox" aria-label={label} checked={checked} disabled={disabled}
    onChange={(e) => onChange?.(e.target.checked)} className="kit-switch" />;
}

/** One of a few, all on screen; the chosen one is pressed in. The keys are a radio group's: Tab reaches the chosen one,
 * the arrows choose the next. */
export function Segments<T extends string>({ label, value, options, onChange, testId, id }: {
  label: string; value: T; options: { value: T; label: string }[]; onChange: (value: T) => void; testId?: string; id?: string;
}) {
  const chosen = Math.max(0, options.findIndex((o) => o.value === value));
  const move = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = (chosen + step + options.length) % options.length;
    (e.currentTarget.children[next] as HTMLElement).focus();
    onChange(options[next].value);
  };
  return <div role="radiogroup" id={id} aria-label={label} data-testid={testId} className="set-segments" onKeyDown={move}>
    {options.map((o, i) => <button key={o.value} type="button" role="radio" aria-checked={o.value === value} tabIndex={i === chosen ? 0 : -1} data-value={o.value}
      onClick={() => onChange(o.value)}>{o.label}</button>)}
  </div>;
}

/** The typing line under a list: what is typed is added by the button or by Return. */
export function AddLine({ testId, value, onValue, onAdd, label, placeholder, add, disabled, maxLength }: {
  testId: string; value: string; onValue: (value: string) => void; onAdd: () => void;
  label: string; placeholder: string; add: string; disabled?: boolean; maxLength?: number;
}) {
  return <div className="flex gap-2 pt-1">
    <input data-testid={`${testId}-input`} value={value} autoComplete="off" maxLength={maxLength} aria-label={label} placeholder={placeholder}
      onChange={(e) => onValue(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !composing(e)) onAdd(); }} className="set-value set-wide" />
    <button type="button" data-testid={`${testId}-add`} disabled={disabled} onClick={onAdd} className="set-value shrink-0">{add}</button>
  </div>;
}
