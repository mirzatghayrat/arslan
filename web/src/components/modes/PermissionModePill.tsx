import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronDown, Info } from "lucide-react";
import AnchoredPortal from "../AnchoredPortal";
import { useDismissable } from "../../hooks/useDismissable";
import { useMenuKeyboard } from "../../hooks/useMenuKeyboard";
import { usePickerPlacement } from "../models/ConversationModelChip";
import type { PermissionMode } from "../../api/permissionMode";
import { listedModes, modeInfo } from "./modes";
import type { PermissionModeControl } from "./usePermissionMode";

/** Which mode's description is showing, and how it was opened: hover and keyboard focus show it while they last, a
 *  click / tap pins it until a second click, Escape or a click outside. One at a time. */
type InfoOpen = { mode: PermissionMode; how: "hover" | "focus" | "pinned" } | null;
const HOVER_CLOSE_MS = 300;
/** AnchoredPortal's default gap, and the margin kept from the window's edge. */
const TIP_GAP = 6;
const TIP_MARGIN = 8;
const MENU_WIDTH = 320;
/** How long the name stays written after a change he made himself, and after one he did not make (or on arriving). */
const NAME_AFTER_PICK_MS = 1200;
const NAME_AFTER_CHANGE_MS = 3500;

/** With `quiet`, whether the mode's name is written beside its icon now. It is when the mode is not the one chosen (`keep`), and
 *  for a moment after the name changes, whoever changed it. While the menu is open nothing comes or goes: a change of width
 *  could wrap the row, and the menu with its rows would move under a press. */
function useNameShown({ quiet, keep, name, mode, open }: { quiet: boolean; keep: boolean; name: string; mode: PermissionMode; open: boolean }) {
  const [recent, setRecent] = useState(true);
  const said = useRef<string | null>(null);
  const picked = useRef<PermissionMode | null>(null);
  const wait = useRef(NAME_AFTER_CHANGE_MS);
  useEffect(() => {
    if (!quiet || open) return;
    if (said.current !== name) {
      said.current = name;
      wait.current = picked.current === mode ? NAME_AFTER_PICK_MS : NAME_AFTER_CHANGE_MS;
      picked.current = null;
      setRecent(true);
    }
    const timer = setTimeout(() => setRecent(false), wait.current);
    return () => clearTimeout(timer);
  }, [quiet, open, name, mode]);
  const now = !quiet || keep || recent;
  const [atOpen, setAtOpen] = useState(now);
  if (!open && atOpen !== now) setAtOpen(now);
  return { shown: open ? atOpen : now, picking: (m: PermissionMode) => { picked.current = m; } };
}

/**
 * S5a: the conversation's permission mode, by the composer (both composers). The menu picks one of the three for this
 * conversation from its next step; the label is what applies, "(for now)" while the server asks every step though
 * nobody chose that (the strip above says why).
 * Until the server answers it shows the default, dimmed, never the last conversation's mode.
 * `quiet` (a conversation under way; owner, 2026-12-23): the icon alone, its name in the tooltip and for a screen reader, and
 * written out when useNameShown says so.
 */
export default function PermissionModePill({ pm, bare, quiet = false }: { pm: PermissionModeControl; bare?: boolean; quiet?: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  // The rows are fixed when the menu opens: an answer that arrives while it is open must not move another mode (Full
  // access has no confirmation) under a press already on its way.
  const [rows, setRows] = useState<ReturnType<typeof listedModes>>([]);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const onMenuKey = useMenuKeyboard(open, anchorRef, floatingRef);
  // The menu is 20rem wide: placed and shifted so a narrow window never cuts it.
  const placement = usePickerPlacement(open, anchorRef, false, MENU_WIDTH);
  const [info, setInfo] = useState<InfoOpen>(null);
  const { anchorRef: infoAnchorRef, floatingRef: infoFloatingRef } =
    useDismissable<HTMLButtonElement, HTMLDivElement>(info !== null, () => setInfo(null));
  // A mouse press focuses the button before its click: that focus is the pointer's, not the keyboard's.
  const pointerDown = useRef(false);
  const baseId = useId();
  useEffect(() => { if (!open) setInfo(null); }, [open]);
  // WCAG 1.4.13: leaving the info button closes a hovered description only after a short delay, which entering the
  // description cancels, so the pointer can move onto it.
  const closeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const cancelClose = () => { clearTimeout(closeTimer.current); closeTimer.current = undefined; };
  const closeHoverSoon = (mode: PermissionMode) => {
    cancelClose();
    closeTimer.current = setTimeout(() => {
      closeTimer.current = undefined;
      setInfo((c) => c?.mode === mode && c.how === "hover" ? null : c);
    }, HOVER_CLOSE_MS);
  };
  useEffect(() => () => clearTimeout(closeTimer.current), []);
  // While a description shows, Escape closes it and only it, wherever focus is (a row, or nowhere after a click that
  // WKWebView does not turn into focus). Capture phase on the document runs before the menu's own Escape listener
  // (a bubble-phase document listener), and stopImmediatePropagation keeps that one from also closing the menu.
  const infoOpen = info !== null;
  // AnchoredPortal flips above only when the tip fits there and never clamps top or bottom, so in a short window the
  // long Full access line could run off it. Cap the tip to the larger space by the button (where AnchoredPortal will
  // then put it) and let it scroll, so the whole text stays readable.
  const tipMaxHeight = () => {
    const r = infoAnchorRef.current?.getBoundingClientRect();
    if (!r) return undefined;
    const space = Math.max(window.innerHeight - r.bottom, r.top) - TIP_GAP - TIP_MARGIN;
    return `${Math.max(space, 48)}px`;
  };
  useEffect(() => {
    if (!infoOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopImmediatePropagation();
      e.preventDefault();
      setInfo(null);
    };
    document.addEventListener("keydown", onKey, true);
    return () => document.removeEventListener("keydown", onKey, true);
  }, [infoOpen]);
  const { state, defaultMode, saveFailed } = pm;
  const chosen = state?.chosen ?? defaultMode;
  const unread = !!state?.ask_reason;
  const forNow = !!state?.fallback || unread;
  // The line that says why comes and goes with this, and in a new conversation it moves the composer and the open menu
  // with it (48 px, more than a row): close the menu, for the same reason as above.
  const [wasForNow, setWasForNow] = useState(forNow);
  if (wasForNow !== forNow) { setWasForNow(forNow); setOpen(false); }
  const label = forNow ? t("modes.askForNow") : t(modeInfo(chosen).name);
  const { icon: ModeIcon, tone } = modeInfo(forNow ? "ask" : chosen);
  // A sub-session never runs wider than the one that started it (Q4).
  const narrowed = state?.own != null && state.own !== state.chosen && !unread;
  // Its line sits under the rows and moves them too (the menu hangs from its bottom).
  const [wasNarrowed, setWasNarrowed] = useState(narrowed);
  if (wasNarrowed !== narrowed) { setWasNarrowed(narrowed); setOpen(false); }
  const { shown: named, picking } = useNameShown({ quiet, keep: forNow || narrowed, name: label, mode: chosen, open });
  // In the composer's shared label the mode has no border or fill of its own (the label draws them).
  const pillClass = `flex ${bare ? "min-h-[28px]" : "min-h-[44px] rounded-full border border-border bg-background/40"} min-w-0 max-w-full items-center gap-1.5 rounded-full px-2.5 text-[11px] text-muted-foreground${state ? "" : " opacity-60"}`;

  // SIDE-1 (user decision): a side chat only inherits its parent's mode, so it shows it with no menu to change it.
  if (pm.inherited) {
    return (
      <span className="relative flex min-w-0 max-w-full items-center gap-1.5">
        <span role="img" aria-label={t("modes.pillAria", { label })} title={t("modes.inherited")}
          data-testid="permission-mode-pill" className={pillClass}>
          <ModeIcon className={`h-3.5 w-3.5 shrink-0 ${tone}`} aria-hidden />
          <span className="truncate" aria-hidden>{label}</span>
        </span>
        <span data-testid="permission-mode-inherited" className="sr-only">{t("modes.inherited")}</span>
      </span>
    );
  }

  return (
    <span className="relative flex min-w-0 max-w-full items-center gap-1.5">
      <button ref={anchorRef} type="button" onClick={() => { setRows(listedModes(chosen, unread)); setOpen((v) => !v); }} aria-haspopup="menu" aria-expanded={open}
        aria-label={t("modes.pillAria", { label })} title={label} data-testid="permission-mode-pill"
        className={`${pillClass} ${named ? "" : "!gap-0 !px-[7px]"} transition-[padding,gap] duration-200 motion-reduce:transition-none ${bare ? "hover:text-foreground" : "hover:border-primary/40"}`}>
        <ModeIcon className={`h-3.5 w-3.5 shrink-0 ${tone}`} aria-hidden />
        <span className="mode-name" data-named={named}><span className="flex min-w-0 items-center gap-1.5 overflow-hidden">
          <span className="truncate">{label}</span><ChevronDown className="h-2.5 w-2.5 shrink-0 opacity-60" /></span></span>
      </button>
      {saveFailed && <span role="alert" className="text-[10px] text-danger">{t("modes.saveFailed")}</span>}
      {open && <div ref={floatingRef} role="menu" onKeyDown={onMenuKey} data-placement={placement.openBelow ? "below" : "above"}
        style={{ maxHeight: placement.maxHeight, left: placement.shiftX }}
        className={`absolute ${placement.openBelow ? "top-full mt-2" : "bottom-full mb-2"} z-50 w-80 max-w-[calc(100vw-24px)] overflow-y-auto rounded-xl border border-border bg-background p-1.5 shadow-lg`}>
        {rows.map((m, index) => {
          const ids = `${baseId}-${m.mode}`;
          const showing = info?.mode === m.mode;
          // Owner request (12-14): the description sits behind an info button by the name, not under it. The info
          // button is a sibling of the row's select button, not inside it (a button in a button is invalid and a
          // click on it must never pick the mode): the select button fills the row behind the visible layer, whose
          // text lets clicks through to it.
          return (
            <div key={m.mode} role="none" className="relative flex min-h-[44px] items-start gap-2 px-2 py-2">
              <button type="button" role="menuitemradio" aria-checked={m.mode === chosen}
                aria-labelledby={m.mode === chosen ? `${ids}-name ${ids}-current` : `${ids}-name`}
                aria-describedby={`${ids}-line`}
                onClick={() => { setOpen(false); if (m.mode !== chosen && m.mode !== "ask") { picking(m.mode); void pm.pick(m.mode); } }}
                className="absolute inset-0 min-h-[44px] w-full rounded-lg hover:bg-fill focus:bg-fill focus:outline-none" />
              <m.icon className={`pointer-events-none relative mt-0.5 h-3.5 w-3.5 shrink-0 ${m.tone || "text-muted-foreground"}`} aria-hidden />
              <span className="pointer-events-none relative flex min-w-0 flex-1 items-start gap-1">
                <span id={`${ids}-name`} className="text-[12.5px] font-medium text-foreground">{t(m.name)}</span>
                {/* #1361: a press a few px beside the 20px info button lands on this margin round it, not on the select
                    button behind, and counts as a press on the info button: it shows the description and never switches
                    the mode (Full access included). Its left edge stops at the name, which still picks the mode. */}
                <span data-testid="mode-info-zone" className="pointer-events-auto -my-2 -ml-1 -mr-2 inline-flex shrink-0 py-2 pl-1 pr-2"
                  onMouseDown={(e) => { if (e.target === e.currentTarget) e.stopPropagation(); }}
                  onClick={(e) => { if (e.target === e.currentTarget) (e.currentTarget.firstElementChild as HTMLElement | null)?.click(); }}>
                  <button type="button" aria-label={t("modes.aboutMode", { name: t(m.name) })}
                    aria-expanded={showing} aria-controls={showing ? `${ids}-tip` : undefined}
                    aria-describedby={`${ids}-line`}
                    ref={showing ? infoAnchorRef : undefined}
                    onMouseEnter={(e) => {
                      cancelClose();
                      infoAnchorRef.current = e.currentTarget;
                      setInfo((c) => c?.mode === m.mode ? c : { mode: m.mode, how: "hover" });
                    }}
                    onMouseLeave={() => { pointerDown.current = false; closeHoverSoon(m.mode); }}
                    onMouseDown={() => { pointerDown.current = true; }}
                    onMouseUp={() => { pointerDown.current = false; }}
                    onPointerCancel={() => { pointerDown.current = false; }}
                    onFocus={(e) => {
                      infoAnchorRef.current = e.currentTarget;
                      const how = pointerDown.current ? "hover" : "focus";
                      setInfo((c) => c?.mode === m.mode ? c : { mode: m.mode, how });
                    }}
                    onBlur={() => setInfo((c) => c?.mode === m.mode && c.how === "focus" ? null : c)}
                    onClick={(e) => {
                      pointerDown.current = false;
                      infoAnchorRef.current = e.currentTarget;
                      setInfo((c) => c?.mode === m.mode && c.how !== "hover" ? null : { mode: m.mode, how: "pinned" });
                    }}
                    onKeyDown={(e) => {
                      // The info button is not a menu item, so the menu's arrow keys would start from the top; from
                      // here they go to the next / previous row instead. (Escape: the capture listener above.)
                      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
                      const items = Array.from(floatingRef.current?.querySelectorAll<HTMLElement>(
                        '[role="menuitemradio"]') ?? []);
                      if (items.length === 0) return;
                      const next = e.key === "ArrowDown" ? (index + 1) % items.length
                        : (index - 1 + items.length) % items.length;
                      e.preventDefault();
                      e.stopPropagation();
                      items[next].focus();
                    }}
                    className="pointer-events-auto -my-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-subtle-foreground hover:text-foreground focus-visible:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40">
                    <Info className="h-3 w-3" aria-hidden />
                  </button>
                </span>
                <span id={`${ids}-line`} hidden>{t(m.line)}</span>
              </span>
              {m.mode === chosen && <span id={`${ids}-current`}
                className="pointer-events-none relative text-[10.5px] text-subtle-foreground">{t("modes.current")}</span>}
              {showing && <AnchoredPortal open anchorRef={infoAnchorRef} floatingRef={infoFloatingRef} align="left">
                {/* A press inside the description is not a click outside the menu: stop it before the menu's
                    document listener (the portal is not inside the menu's DOM). */}
                <div id={`${ids}-tip`} role="tooltip" style={{ maxHeight: tipMaxHeight(), overflowY: "auto" }} onMouseDown={(e) => e.stopPropagation()}
                  onMouseEnter={cancelClose} onMouseLeave={() => closeHoverSoon(m.mode)}
                  onTouchStart={(e) => e.stopPropagation()}
                  className="w-72 max-w-[calc(100vw-1rem)] rounded-lg border border-border bg-background px-3 py-2 text-[11.5px] leading-snug text-muted-foreground shadow-lg">
                  {t(m.line)}
                </div>
              </AnchoredPortal>}
            </div>
          );
        })}
        <div className="mt-1 border-t border-border px-2 pb-1 pt-2 text-[11px] text-subtle-foreground">
          {narrowed && <div data-testid="permission-mode-narrowed">{t("modes.narrowed")}</div>}
          {t("modes.footnote")}
        </div>
      </div>}
    </span>
  );
}
