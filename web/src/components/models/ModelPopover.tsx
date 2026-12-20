import { useEffect, useMemo, useState, type KeyboardEvent, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { Check, ChevronRight, Star } from "lucide-react";
import type { ModelInfo, ProviderConfig } from "../../api/client.types";
import { providerStatus } from "../../lib/providerStatus";
import { favKey, fmtContext, loadFavourites, priceParts, toggleFavourite, unusableWhy, type ModelChoice, type ModelNeed } from "./ModelPicker";
import UnpricedNote from "./UnpricedNote";
import { providerCatalog } from "./catalogCache";

/** At most this many rows: the current model, then favourites, then each provider's own model as a fill-in. */
export const POPOVER_ROWS = 6;

/** The rows, in order. Fill-ins are never stored and carry no star; a favourite takes the place of one. */
export function popoverRows(configs: ProviderConfig[], current: ModelChoice | null, favourites: string[]): { choice: ModelChoice; fill: boolean }[] {
  const seen = new Set<string>();
  const out: { choice: ModelChoice; fill: boolean }[] = [];
  const add = (choice: ModelChoice, fill: boolean) => {
    if (out.length >= POPOVER_ROWS || seen.has(favKey(choice)) || !configs.some((c) => c.id === choice.configId)) return;
    seen.add(favKey(choice));
    out.push({ choice, fill });
  };
  if (current) add(current, false);
  for (const k of favourites) {
    const [id, ...rest] = k.split("::");
    add({ configId: Number(id), model: rest.join("::") }, false);
  }
  for (const c of configs) add({ configId: c.id, model: c.model }, true);
  return out;
}

/**
 * The main popover under the composer and in Overview: a few models, a price line that follows the pointer and
 * keyboard focus, and "All N" for the full list. Catalogs are asked for only now, for the providers shown.
 */
export default function ModelPopover({ configs, current, need, onPick, onAll, label, menuRef, onMenuKeyDown }: {
  configs: ProviderConfig[]; current: ModelChoice | null; need: ModelNeed;
  onPick: (c: ModelChoice) => void; onAll: () => void; label: (c: ProviderConfig) => string;
  menuRef: RefObject<HTMLDivElement | null>; onMenuKeyDown: (e: KeyboardEvent) => void;
}) {
  const { t } = useTranslation();
  const [favs, setFavs] = useState<string[]>(loadFavourites);
  const [hot, setHot] = useState<ModelChoice | null>(null);
  const [cats, setCats] = useState<Record<number, ModelInfo[] | "failed">>({});
  const rows = useMemo(() => popoverRows(configs, current, favs), [configs, current, favs]);
  const ids = [...new Set(rows.map((r) => r.choice.configId))].join(",");

  useEffect(() => {
    let alive = true;
    for (const id of ids ? ids.split(",").map(Number) : []) {
      providerCatalog(id).then((ms) => alive && setCats((c) => ({ ...c, [id]: ms })), () => alive && setCats((c) => ({ ...c, [id]: "failed" })));
    }
    return () => { alive = false; };
  }, [ids]);

  const info = (c: ModelChoice) => { const cat = cats[c.configId]; return Array.isArray(cat) ? cat.find((m) => m.id === c.model) : undefined; };
  const cfgOf = (id: number) => configs.find((c) => c.id === id)!;
  const total = configs.every((c) => Array.isArray(cats[c.id])) ? configs.reduce((n, c) => n + (cats[c.id] as ModelInfo[]).length, 0) : null;
  // Empty while loading, after a failure, or when the model has no known price: no placeholder, no error.
  const shown = hot ?? current;
  const price = shown ? priceParts(info(shown)) : null;
  const sameConfig = (c: ModelChoice) => (r: { choice: ModelChoice }) => r.choice.configId === c.configId;

  return (
    <div className="flex min-h-0 w-[380px] max-w-full flex-1 flex-col gap-1" data-testid="model-popover">
      <div role="menu" ref={menuRef} onKeyDown={onMenuKeyDown} className="min-h-0 flex-1 overflow-y-auto">
        {rows.map(({ choice, fill }, i) => {
          const m = info(choice);
          const why = unusableWhy(m, need, t);
          const selected = current?.configId === choice.configId && current.model === choice.model;
          const cfg = cfgOf(choice.configId);
          const health = providerStatus(cfg);
          const firstOfProvider = rows.findIndex(sameConfig(choice)) === i;
          const fav = favs.includes(favKey(choice));
          return (
            <div key={favKey(choice)} data-testid={`model-row-${choice.configId}-${choice.model}`}>
              <div className={`flex items-center gap-1 rounded-lg px-1 ${selected ? "bg-primary/10" : why ? "opacity-50" : "hover:bg-foreground/[0.04]"}`}
                onMouseLeave={() => setHot((h) => (h && favKey(h) === favKey(choice) ? null : h))}>
                <button type="button" role="menuitemradio" aria-checked={selected} disabled={!!why} onClick={() => onPick(choice)}
                  onMouseEnter={() => setHot(choice)} onFocus={() => setHot(choice)} onBlur={() => setHot(null)}
                  className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-1.5 py-1.5 text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:cursor-not-allowed">
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5 text-[12.5px] font-medium">
                      <span className="truncate">{m?.display_name || choice.model}</span>
                      {selected && <Check size={12} className="shrink-0 text-primary-text" aria-hidden />}</span>
                    <span className="block truncate font-mono text-[10.5px] text-subtle-foreground">{label(cfg)}{m?.display_name ? ` · ${choice.model}` : ""}</span>
                    {why && <span className="block text-[11px] text-danger" data-testid="model-why">{why}</span>}
                  </span>
                  <span className="shrink-0 font-mono text-[10.5px] text-muted-foreground">{fmtContext(m?.context_window)}</span>
                </button>
                {!fill && <button type="button" onClick={() => setFavs(toggleFavourite(choice))} aria-label={t(fav ? "models.unstar" : "models.star")}
                  aria-pressed={fav} className={`shrink-0 rounded-md p-1 ${fav ? "text-warning" : "text-subtle-foreground hover:text-foreground"}`}>
                  <Star size={13} fill={fav ? "currentColor" : "none"} /></button>}
              </div>
              {firstOfProvider && health.status === "failed" && <p className="line-clamp-2 px-2 pb-0.5 text-[11px] text-danger" title={health.reason ?? undefined}
                data-testid={`model-provider-failed-${cfg.id}`}>{health.reason || t("models.providerFailed")}</p>}
            </div>
          );
        })}
        <button type="button" role="menuitem" onClick={onAll} data-testid="model-all"
          className="mt-0.5 flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-[12px] text-muted-foreground hover:bg-foreground/[0.04] hover:text-foreground focus:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
          {total == null ? t("models.allPlain") : t("models.allN", { count: total })}<ChevronRight size={12} aria-hidden /></button>
      </div>
      <p className="min-h-[16px] shrink-0 px-2 font-mono text-[10.5px] text-muted-foreground" data-testid="model-price-line">
        {price ? t("models.priceLine", price) : ""}</p>
      {current && <UnpricedNote className="shrink-0 px-2" provider={cfgOf(current.configId)?.provider ?? ""} model={current.model} />}
    </div>
  );
}
