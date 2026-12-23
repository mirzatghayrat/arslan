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

/** In the conversation: the choice `ScopeChoice` drew as chosen, told to the card around it, whose yes says it ("Allow in this chat").
 *  Null when the card offers no choice. */
export const ChosenScopeContext = createContext<((scope: string | null) => void) | null>(null);

/** The top and bottom of what can be seen around an element: the window, and what scrolls around it. */
export function viewOf(el: Element): [number, number] {
  let top = 0, bottom = window.innerHeight;
  for (let p = el.parentElement; p; p = p.parentElement) {
    const o = getComputedStyle(p).overflowY;
    if ((o === "auto" || o === "scroll") && p.scrollHeight > p.clientHeight) {
      const b = p.getBoundingClientRect(); top = Math.max(top, b.top); bottom = Math.min(bottom, b.bottom); break;
    }
  }
  return [top, bottom];
}

/** What was typed or ticked on a card, by its call id, so a card that is drawn again elsewhere (its step row appears, the list opens
 *  or closes) keeps it. Taken out when the card ends (AskSlot). */
export const cardDrafts = new Map<string, { note?: string; scope?: string }>();
