import { useTranslation } from "react-i18next";

export function FindBox({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return <div className="shrink-0 px-3.5 pb-2 pt-0.5"><input type="search" value={value} onChange={(e) => onChange(e.target.value)} placeholder={label} aria-label={label}
    data-testid="panel-find" className="h-[30px] w-full rounded-[9px] bg-fill px-3 text-[13px] text-foreground placeholder-subtle-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring" /></div>;
}

/** One of a few, side by side; the one picked is pressed in. */
export function Choice<T extends string>({ value, options, onPick, label }: { value: T; options: { id: T; name: string }[]; onPick: (id: T) => void; label: string }) {
  return <div role="group" aria-label={label} className="flex shrink-0 gap-0.5 overflow-x-auto px-3 pb-2 [scrollbar-width:none]">{options.map(({ id, name }) =>
    <button key={id} type="button" aria-pressed={value === id} onClick={() => onPick(id)} data-testid={`pick-${id}`}
      className={`h-7 shrink-0 whitespace-nowrap rounded-lg px-2.5 text-[12px] tabular-nums transition-colors ${value === id ? "bg-fill text-foreground" : "text-muted-foreground hover:text-foreground"}`}>{name}</button>)}</div>;
}

export function NoneFound() {
  const { t } = useTranslation();
  return <p className="py-10 text-center text-[13px] text-muted-foreground">{t("panelHome.none")}</p>;
}
