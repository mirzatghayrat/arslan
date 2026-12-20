import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, Cpu } from "lucide-react";
import { updateProviderConfig } from "../../api/client";
import { conversationModelApi } from "../../api/conversationModel";
import type { ContextParts, ProviderConfig, ProviderOption } from "../../api/client.types";
import { useDismissable } from "../../hooks/useDismissable";
import { useMenuKeyboard } from "../../hooks/useMenuKeyboard";
import { providerStatus, type ProviderStatus } from "../../lib/providerStatus";
import ModelPicker, { type ModelChoice } from "./ModelPicker";
import ModelPopover from "./ModelPopover";
import { beginModelSave, useConversationModel } from "./useConversationModel";

export { _resetChipCatalogs } from "./useConversationModel";

/** PR 691's review: how long a save may take before the chip stops waiting (send is held meanwhile). */
export const SAVE_TIMEOUT_MS = 15_000;

/** Issue 1374: clear the 56px workspace header bar plus breathing room, and keep a bottom/edge margin. */
export const PICKER_TOP_SAFE = 60;
export const PICKER_MARGIN = 12;
export const PICKER_GAP = 8;
export const PICKER_DIALOG_WIDTH = 456;
const POPOVER_WIDTH = 380;

export interface PickerPlacement {
  openBelow: boolean;
  maxHeight: number;
  shiftX: number;
}

/**
 * Issue 1374: place the model picker on whichever side has more room (respecting `preferBelow` when
 * there is enough space below) and cap its height to the available space on that side so it never
 * clips past the window header or bottom edge.
 */
export function computePickerPlacement(
  anchorRect: Pick<DOMRect, "top" | "bottom" | "left" | "right">,
  viewportWidth: number,
  viewportHeight: number,
  preferBelow = false,
  width = PICKER_DIALOG_WIDTH,
): PickerPlacement {
  const vh = Math.max(200, viewportHeight);
  const vw = Math.max(240, viewportWidth);
  const cap = Math.floor(vh * 0.6);
  // Unmeasured rect (e.g., jsdom without layout mocks): preserve default direction and 60vh cap.
  if (anchorRect.top === 0 && anchorRect.bottom === 0 && anchorRect.left === 0 && anchorRect.right === 0) {
    return { openBelow: preferBelow, maxHeight: cap, shiftX: 0 };
  }
  const spaceAbove = Math.max(0, anchorRect.top - PICKER_TOP_SAFE - PICKER_GAP);
  const spaceBelow = Math.max(0, vh - anchorRect.bottom - PICKER_MARGIN - PICKER_GAP);
  const openBelow = preferBelow
    ? (spaceBelow >= 200 || spaceBelow >= spaceAbove)
    : spaceBelow > spaceAbove;
  const available = openBelow ? spaceBelow : spaceAbove;
  const maxHeight = Math.max(120, Math.min(cap, Math.floor(available)));

  const dialogW = Math.min(width, vw - PICKER_MARGIN * 2);
  const overflowRight = anchorRect.left + dialogW - (vw - PICKER_MARGIN);
  const shiftX = overflowRight > 0 ? Math.max(PICKER_MARGIN - anchorRect.left, -overflowRight) : 0;

  return { openBelow, maxHeight, shiftX: Math.round(shiftX) };
}

/** Where a popover of this width opens, kept up to date while it is open (resize, scroll): the side with more room,
 *  its height capped, and shifted in from either edge so a narrow window never cuts it. */
export function usePickerPlacement(open: boolean, anchorRef: RefObject<HTMLElement | null>, below: boolean, width: number): PickerPlacement {
  const [placement, setPlacement] = useState<PickerPlacement>(() => ({
    openBelow: below, maxHeight: Math.floor((typeof window !== "undefined" ? window.innerHeight : 800) * 0.6), shiftX: 0,
  }));
  useLayoutEffect(() => {
    if (!open) return;
    const measure = () => {
      const el = anchorRef.current;
      if (el) setPlacement(computePickerPlacement(el.getBoundingClientRect(), window.innerWidth, window.innerHeight, below, width));
    };
    measure();
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);
    return () => {
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
    };
  }, [open, below, width, anchorRef]);
  return placement;
}

/** The request, or a "timeout" error after SAVE_TIMEOUT_MS. When the timeout wins, `whenSettled` still runs once the
 *  request does settle, since a save that lands late changes what the server has (PR 691's review). */
export function withTimeout<T>(p: Promise<T>, whenSettled: (landed: boolean) => void): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      p.then(() => whenSettled(true), () => whenSettled(false));
      reject(new Error("timeout"));
    }, SAVE_TIMEOUT_MS);
  });
  return Promise.race([p, late]).finally(() => clearTimeout(timer));
}

const DOT: Record<ProviderStatus, string> = {
  ok: "bg-success", failed: "bg-danger", untested: "bg-subtle-foreground/50", testing: "bg-subtle-foreground/50 animate-pulse",
};

/** The chip names the provider short — "OpenRouter", not "OpenRouter (Claude, Gemini and more)" —
 *  so the model stays readable (0.1.59). The picker keeps the full label. */
export function shortProvider(label: string): string {
  return label.replace(/\s*[(\uFF08][^()\uFF08\uFF09]*[)\uFF09]\s*$/, "").trim() || label;
}

/** 0.1.63 K4b: the ring's breakdown, in this order, with user-facing labels. */
const RING_PARTS = ["system", "tools", "context", "history", "turn"] as const;
export const PART_LABEL: Record<(typeof RING_PARTS)[number], string> = {
  system: "models.partSystem", tools: "models.partTools", context: "models.partContext",
  history: "models.partHistory", turn: "models.partTurn",
};

/** The server's estimated parts scaled to the provider's total (⓪Plan Q8): each row is its share of the
 *  estimate times last_input, and the rounding remainder goes to the biggest row, so the rows add up to
 *  the total shown. Empty when there is nothing to split. */
export function ringRows(parts: ContextParts | null | undefined, total: number | null | undefined) {
  if (!parts || !total) return [];
  const sum = RING_PARTS.reduce((acc, key) => acc + Math.max(0, parts[key] ?? 0), 0);
  if (sum <= 0) return [];
  const rows = RING_PARTS.map((key) => {
    const share = Math.max(0, parts[key] ?? 0) / sum;
    return { key, tokens: Math.round(share * total), pct: Math.round(share * 100) };
  });
  const drift = total - rows.reduce((acc, row) => acc + row.tokens, 0);
  if (drift) rows.reduce((big, row) => (row.tokens > big.tokens ? row : big)).tokens += drift;
  return rows;
}

function Ring({ pct }: { pct: number }) {
  const r = 7, c = 2 * Math.PI * r;
  return <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden>
    <circle cx="9" cy="9" r={r} fill="none" stroke="var(--border)" strokeWidth="2.5" />
    <circle cx="9" cy="9" r={r} fill="none" stroke={pct > 80 ? "var(--warning)" : "var(--muted-foreground)"} strokeWidth="2.5"
      strokeDasharray={`${(c * Math.min(100, pct)) / 100} ${c}`} transform="rotate(-90 9 9)" />
  </svg>;
}

/**
 * The model under the composer (0.1.58 §6, decision 6): which model THIS conversation runs on —
 * any model of any provider, OpenRouter's whole catalog included — chosen from the next
 * message; "设为默认" makes it the default for new conversations. Beside it, how full the
 * context is (the last call's input against the model's context window).
 */
export default function ConversationModelChip({ conversationId, configs, llmProviders, onSetDefault, onManage, below, noRing, bare, mode }: {
  conversationId: string; configs: ProviderConfig[]; llmProviders: ProviderOption[];
  /** Make this config primary (App refreshes the list). */
  onSetDefault: (configId: number) => Promise<void> | void;
  onManage?: () => void;
  /** WB1-2: the picker opens downward (the chip sits at the top of the workbench's Overview). */
  below?: boolean;
  /** WB1-2: no ring beside the chip (Overview shows the context as its own section). */
  noRing?: boolean;
  /** The composer: no border of its own, it sits in the shared model + mode label. */
  bare?: boolean;
  /** With `bare`: the permission mode, drawn in the same small label after the model. */
  mode?: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [ringOpen, setRingOpen] = useState(false);
  const ringFloat = useDismissable<HTMLButtonElement, HTMLDivElement>(ringOpen, () => setRingOpen(false));
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const { choice, setChoice, refresh, current, lastInput, parts, pct: ringPct } = useConversationModel(conversationId, configs);
  // v0.1.64: a switch the server didn't store is never shown as made; the chip says why instead.
  const [saveError, setSaveError] = useState<string | null>(null);
  const ringPlace = usePickerPlacement(ringOpen, ringFloat.anchorRef, false, 256);
  const [layer, setLayer] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const onMenuKey = useMenuKeyboard(open, anchorRef, menuRef, layer);
  const placement = usePickerPlacement(open, anchorRef, Boolean(below), layer ? PICKER_DIALOG_WIDTH : POPOVER_WIDTH);
  const toggle = () => { setLayer(false); setOpen((v) => !v); };

  const label = (c: ProviderConfig) => llmProviders.find((p) => p.key === c.provider)?.label ?? c.label ?? c.provider;

  // The shared label: model, a thin divider, mode, in one rounded border. Outside the composer it adds nothing.
  const labelClass = bare ? "flex min-w-0 max-w-full items-center rounded-full border border-border bg-background/40" : "contents";
  const modeSlot = bare && mode ? <><span className="h-3.5 w-px shrink-0 bg-border" aria-hidden />{mode}</> : null;
  if (!current) {
    return <span className={labelClass} data-testid={bare ? "composer-label" : undefined}><button type="button" onClick={onManage} data-testid="model-chip-empty"
      className={`flex items-center gap-1.5 px-2.5 py-1 font-mono text-[10px] text-subtle-foreground ${bare ? "rounded-full" : "rounded-full border border-border"}`}>
      <Cpu className="h-3 w-3" />{t("settings.modelSwitcherNone")}</button>{modeSlot}</span>;
  }
  const cfg = configs.find((c) => c.id === current.configId)!;
  const pct = noRing ? null : ringPct;
  const rows = ringRows(parts, lastInput);
  const fmt = (n: number) => n.toLocaleString(i18n.resolvedLanguage || undefined);
  const health = providerStatus(cfg);

  /** A save that timed out has settled after all: ask the server what it has, and if it landed, the timeout's
   *  "couldn't switch" no longer holds (PR 691's review). */
  const lateSettled = (landed: boolean) => {
    if (landed) setSaveError(null);
    refresh();
  };
  const failed = (e: unknown) => {
    setSaveError(t("models.saveFailed", { reason: e instanceof Error ? e.message : String(e) }));
    // A save with no answer may still have landed: show what the server has, not a guess.
    if (e instanceof Error && e.message === "timeout") refresh();
  };
  /** A pick is stored for this conversation, the primary's own model included: a stored pick stays put when the
   *  primary changes later, so "same as primary" is no reason to clear. Only "use the default" clears. */
  async function save(next: ModelChoice) {
    const r = await withTimeout(conversationModelApi.set(conversationId, next.configId, next.model), lateSettled);
    setChoice({ configId: r.choice.config_id, model: r.choice.model }, r.effective);
  }
  async function pick(next: ModelChoice) {
    setOpen(false);
    setSaveError(null);
    const done = beginModelSave(conversationId);
    try {
      await save(next);
    } catch (e) {
      failed(e);
    } finally {
      done();
    }
  }
  async function useDefault() {
    setOpen(false);
    setSaveError(null);
    const done = beginModelSave(conversationId);
    try {
      const r = await withTimeout(conversationModelApi.clear(conversationId), lateSettled);
      setChoice(null, r.effective);
    } catch (e) {
      failed(e);
    } finally {
      done();
    }
  }
  /** "Set as default" on a model means "this one here, and as the default": the config becomes primary and this
   *  conversation keeps the pick. Clearing it instead (as before PR 691's review) left it on whatever the server
   *  resolved as the default, which then was not always this config. */
  async function makeDefault() {
    if (!current) return;
    const pickNow = current;
    setSaveError(null);
    const done = beginModelSave(conversationId);
    try {
      const target = configs.find((c) => c.id === pickNow.configId);
      if (target && target.model !== pickNow.model) await updateProviderConfig(pickNow.configId, { model: pickNow.model });
      await onSetDefault(pickNow.configId);
      await save(pickNow);
    } catch (e) {
      failed(e);
    } finally {
      done();
    }
    setOpen(false);
  }
  const isDefault = !choice;

  return (
    <span className="relative flex min-w-0 max-w-full items-center gap-1.5">
      <span className={labelClass} data-testid={bare ? "composer-label" : undefined}>
        <button ref={anchorRef} type="button" onClick={toggle} aria-haspopup="dialog" aria-expanded={open}
          data-testid="model-chip"
          title={health.status === "failed" && health.reason ? health.reason : `${label(cfg)} · ${current.model} — ${t("models.pick")}`}
          className={`flex min-w-0 items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-[10px] text-muted-foreground ${bare ? "max-w-[200px] @[520px]:max-w-[260px] hover:text-foreground" : "max-w-[160px] @[520px]:max-w-[260px] border border-border bg-background/40 hover:border-primary/40"}`}>
          <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT[health.status]}`} data-testid="model-chip-dot" data-status={health.status} />
          <span className="truncate">{shortProvider(label(cfg))} · {current.model}</span><ChevronDown className="h-2.5 w-2.5 shrink-0 opacity-60" />
        </button>
        {modeSlot}
      </span>
      {saveError && <span role="alert" data-testid="model-chip-error" className="max-w-[260px] truncate text-[10px] text-danger" title={saveError}>
        {saveError}</span>}
      {pct != null && rows.length === 0 && <span className="flex items-center gap-1 text-[10px] text-subtle-foreground" title={t("models.context", { pct })} data-testid="context-ring">
        <Ring pct={pct} />{pct}%</span>}
      {pct != null && rows.length > 0 && <span className="relative flex items-center">
        <button ref={ringFloat.anchorRef} type="button" onClick={() => setRingOpen((v) => !v)} aria-haspopup="dialog"
          aria-expanded={ringOpen} title={t("models.context", { pct })} data-testid="context-ring"
          className="flex items-center gap-1 rounded-full text-[10px] text-subtle-foreground hover:text-foreground">
          <Ring pct={pct} />{pct}%</button>
        {ringOpen && <div ref={ringFloat.floatingRef} role="dialog" data-testid="context-breakdown"
          style={{ left: ringPlace.shiftX, maxHeight: ringPlace.maxHeight }}
          className="absolute bottom-full z-50 mb-2 w-64 overflow-y-auto rounded-xl border border-border bg-background p-3 text-[11.5px] shadow-lg">
          <div className="font-medium text-foreground">{t("models.contextParts")}</div>
          <div className="mb-2 text-muted-foreground">{t("models.contextTotal", { tokens: fmt(lastInput!) })}</div>
          <ul className="space-y-1">
            {rows.map((row) => <li key={row.key} data-testid={`context-part-${row.key}`} className="flex items-center gap-2">
              <span className="flex-1 text-foreground">{t(PART_LABEL[row.key])}</span>
              <span className="font-mono text-muted-foreground">{t("models.about", { value: fmt(row.tokens) })}</span>
              <span className="w-9 text-right font-mono text-subtle-foreground">{row.pct}%</span>
            </li>)}
          </ul>
          <div className="mt-2 text-[10.5px] text-subtle-foreground">{t("models.contextEstimated")}</div>
        </div>}
      </span>}
      {open && <div ref={floatingRef} role="dialog" data-placement={placement.openBelow ? "below" : "above"}
        style={{ maxHeight: placement.maxHeight, left: placement.shiftX }}
        className={`absolute ${placement.openBelow ? "top-full mt-2" : "bottom-full mb-2"} z-50 flex max-w-[calc(100vw-24px)] flex-col rounded-xl border border-border bg-background p-2 shadow-lg`}>
        {layer
          ? <ModelPicker constrained configs={configs} current={current} need="tools" onPick={(c) => void pick(c)} label={label} onBack={() => setLayer(false)} />
          : <ModelPopover configs={configs} current={current} need="tools" onPick={(c) => void pick(c)} label={label}
            onAll={() => setLayer(true)} menuRef={menuRef} onMenuKeyDown={onMenuKey} />}
        <div className="mt-1 flex shrink-0 items-center gap-2 border-t border-border px-2 pt-2 text-[11.5px] text-muted-foreground">
          <span className="flex-1">{t("models.thisConvOnly")}</span>
          {!isDefault && <button type="button" onClick={() => void useDefault()}
            className="hover:text-foreground" data-testid="model-use-default">{t("models.useDefault")}</button>}
          <button type="button" onClick={() => void makeDefault()} data-testid="model-set-default"
            className="rounded-md bg-fill px-2 py-1 font-medium text-foreground hover:bg-fill-strong">{t("models.setDefault")}</button>
        </div>
      </div>}
    </span>
  );
}
