import { useEffect, useId, useSyncExternalStore } from "react";
import { windowGuard } from "./guard";

/**
 * 0.1.55 surface kit: which surface owns the keyboard.
 *
 * Every kit surface that answers to keys (an asking card, a dialog, a confirm
 * sheet) registers a layer while it is shown; only the TOP layer reacts. Without
 * this, Esc in a dialog opened over a waiting card would also decline the card.
 * A dialog is above every card, also one that comes up behind it later: cards join below the first dialog.
 */
const stack: { id: string; dialog: boolean }[] = [];
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function useStacked(active: boolean, dialog: boolean): boolean {
  const id = useId();
  useEffect(() => {
    if (!active) return;
    const above = dialog ? -1 : stack.findIndex((l) => l.dialog);
    stack.splice(above < 0 ? stack.length : above, 0, { id, dialog });
    emit();
    return () => {
      const at = stack.findIndex((l) => l.id === id);
      if (at >= 0) stack.splice(at, 1);
      // A card behind it gets the keys now: a second quick Esc was meant for the dialog.
      if (dialog) windowGuard.hold();
      emit();
    };
  }, [id, active, dialog]);
  return useSyncExternalStore(subscribe, () => active && stack[stack.length - 1]?.id === id, () => false);
}

/** A card's layer while `active`; returns whether it is the top one. */
export const useLayer = (active = true): boolean => useStacked(active, false);

/** A dialog's layer while `active`: above every card, and leaving it holds the window's answers as a card that leaves does. */
export const useDialogLayer = (active = true): boolean => useStacked(active, true);

export type KeyHandlers = { onAllow?: () => void; onDecline?: () => void };

/** A field the user types words into (not a checkbox, a radio or a button of any kind). */
function typingField(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target instanceof HTMLTextAreaElement) return true;
  if (target instanceof HTMLInputElement) {
    return !["checkbox", "radio", "button", "submit", "reset", "image", "range", "color", "file"].includes(target.type);
  }
  return target.closest(
    '[contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"], [role="textbox"], [role="combobox"]',
  ) !== null;
}

/** Another card or dialog (the native <dialog> too): a surface with keys of its own. */
export const SURFACE = '[role="alertdialog"], [role="dialog"], dialog';

/** The last Esc that came through to be an answer. Outside the hook, since a render can fall within one press. */
let heard: Event | null = null;

/**
 * ⌘⏎ (Ctrl+⏎ elsewhere) allows, Esc declines — user decision 2, 2026-10-05.
 * Plain ⏎ NEVER answers: it would while typing in the composer. Keys typed during
 * an input-method composition (Chinese, Japanese) are ignored, and so is a HELD key: a
 * repeat of the press that answered one card must never answer the card that moves up.
 * 0.1.61 §A4: typing while a card waits is how the user says No, so ⌘⏎ from a text field
 * OUTSIDE the surface (the composer) never allows; a field on the surface itself (a key it
 * asks for) still does. Esc declines from anywhere, as before — except from inside ANOTHER
 * card or dialog, whose keys they are (`within` is this surface's own panel, `null` if it has
 * none). Required, so that a caller who forgets it fails tsc rather than a person.
 * An Esc that something else took (a search it cleared, a rename or a menu it closed: the event was stopped, or its default
 * prevented) is not an answer, and neither is a quick second one: it starts the window's hold.
 */
export function useAnswerKeys(enabled: boolean, { onAllow, onDecline }: KeyHandlers,
                              within: { current: HTMLElement | null } | null) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229 || e.repeat) return;
      if (e.key === "Escape") { if (e.defaultPrevented) return; heard = e; }
      const target = e.target;
      const inside = target instanceof Node && !!within?.current?.contains(target);
      if (!inside && within?.current && target instanceof Element && target.closest(SURFACE)) return;
      if (e.key === "Escape" && onDecline) {
        e.preventDefault();
        onDecline();
      } else if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && onAllow) {
        if (typingField(target) && !inside) return;
        e.preventDefault();
        onAllow();
      }
    };
    const onStart = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.repeat) setTimeout(() => { if (heard !== e) windowGuard.hold(); });
    };
    window.addEventListener("keydown", onStart, true);
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onStart, true); window.removeEventListener("keydown", onKey); };
  }, [enabled, onAllow, onDecline, within]);
}
