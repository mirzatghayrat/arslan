/** When a card on screen runs out: one rule for the slot that shows it and for a call that it holds open. */
import { CARD_MS } from '../components/kit/Countdown';

/** A card goes by the clock here this long after its expiry, so the server, which says when one ran out, has closed it first. */
export const EXPIRE_GRACE_MS = 2_000;

/** An expires_at more than this long before the card arrived is not a time (a duration sent as an epoch, `1800`): it counts
 *  as none. One a little in the past is a real time that has gone by — a card the server has already closed. */
const MAX_PAST_MS = 86_400_000;

/** 0.1.61 §A4: the server's own expiry (the frame's expires_at, so a reload shows the time really left). A frame without one waits
 *  approvals.TIMEOUT_S like every card the Mac waits on: its arrival + 30 minutes.
 *  Capped at arrival + 30 minutes (what the Mac waits): a frame's far-off or zero expires_at must neither overflow
 *  setTimeout (> 24.8 days fires at once) nor close the card at once. */
export function expires(p: { receivedAt?: number; expiresAt?: number }): number | null {
  const wait = p.receivedAt ? p.receivedAt + CARD_MS : null;
  const own = p.expiresAt && p.expiresAt > 0 && (!p.receivedAt || p.expiresAt >= p.receivedAt - MAX_PAST_MS) ? p.expiresAt : null;
  return own === null ? wait : wait === null ? own : Math.min(own, wait);
}
