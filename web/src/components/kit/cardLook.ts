import { createContext, useContext } from "react";

/**
 * 0.1.66-final (spec D, board "卡 2"): how a card is drawn where it is. The Mac window draws its cards in the conversation ("step"):
 * at their step, or at the end as a block of their own. The island, the phone and the Inbox keep their cards ("float", the
 * default): nothing here changes them.
 *
 * `keys`: whether this card answers to ⌘⏎ / esc. Several cards can be on screen at once in the conversation, and the keys
 * belong to one only: the oldest waiting (MUST NOT REGRESS). `callId`: the card's identity. `tag`: where a card with no step came from ("后台作业").
 */
export interface CardLook {
  look: "float" | "step"; keys: boolean; callId?: string; tag?: string;
  /** The ticked "how long" row's words, told as they change: a yes records them for its folded row (D6). */
  noteScope?: (words: string) => void;
  /** The "how long" choices drawn on the card now (none when it draws no rows): a yes goes out with a scope longer than
   *  this time only if it was among them (`sentScope`). */
  noteDrawn?: (options: string[]) => void;
  /** The card's title as drawn, told after each render, for the same row. */
  noteTitle?: (title: string) => void;
  /** Whether the card is wholly on screen now, and the way to bring it there (P1: a key never answers a card not fully seen). */
  inView?: () => boolean;
  reveal?: () => void;
}

const FLOAT: CardLook = { look: "float", keys: true };
const LookContext = createContext<CardLook>(FLOAT);

export const CardLookScope = LookContext.Provider;
export const useCardLook = (): CardLook => useContext(LookContext);

/** Whether an element is wholly on screen: in the window, and in what scrolls around it. One drawn at no size (collapsed,
 *  display:none) is not. */
export function whollyOnScreen(el: Element): boolean {
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return false;
  let top = 0, bottom = window.innerHeight;
  for (let p = el.parentElement; p; p = p.parentElement) {
    const o = getComputedStyle(p).overflowY;
    if ((o === "auto" || o === "scroll") && p.scrollHeight > p.clientHeight) {
      const b = p.getBoundingClientRect(); top = Math.max(top, b.top); bottom = Math.min(bottom, b.bottom); break;
    }
  }
  return r.top >= top - 1 && r.bottom <= bottom + 1;
}

/** What was typed or ticked on a card, by its call id, so a card that is drawn again elsewhere (its step row appears, the list opens
 *  or closes) keeps it. Taken out when the card ends (AskSlot). */
export const cardDrafts = new Map<string, { note?: string; scope?: string }>();
