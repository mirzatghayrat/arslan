import { useCallback, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { PendingAction } from "../../stores/arslanStore";
import ActionApprovalCard from "../ActionApprovalCard";
import { EXPIRE_GRACE_MS, expires } from "../AskSlot";
import { PlacedCards } from "../cards/placement";
import { AnswerGuardScope, Notice, scopeToSend, sentScope, useAnswerGuardState } from "../kit";
import { cardDrafts } from "../kit/cardLook";
import DotMark from "../kit/DotMark";

/**
 * The cards a side chat's turn waits on, at the end of its own conversation, above its input. The card, its words, its time
 * and its guards are the main chat's (ActionApprovalCard in `PlacedCards`); an answer goes to `answer`, the side chat's own
 * socket. ⌘⏎ and Esc are a card's only while the person is in this side chat (`keys`), so they never answer it from the
 * main chat, where another card may wait.
 */
export default function SideCards({ cards, expired, keys, answer, expire, dismissExpired, onNote }: {
  cards: PendingAction[];
  /** One ran out unanswered, and none waits now. */
  expired: boolean;
  keys: boolean;
  answer: (callId: string, frame: Record<string, unknown>) => void;
  expire: (callId: string) => void;
  dismissExpired: () => void;
  /** A No was sent from the note's field, which leaves with the card: the focus needs a place. */
  onNote: () => void;
}) {
  const { t } = useTranslation();
  // Kept above the cards, so the one that comes up next is held too (kit/guard.ts).
  const guard = useAnswerGuardState();
  /** The "how long" choices each card has drawn: what a yes may carry (`sentScope`). */
  const drawn = useRef(new Map<string, string[]>());
  const next = cards.flatMap((c) => { const at = expires(c); return at === null ? [] : [{ callId: c.callId, at }]; })
    .reduce<{ callId: string; at: number } | null>((a, b) => (!a || b.at < a.at ? b : a), null);
  useEffect(() => {
    if (!next) return;
    const id = window.setTimeout(() => expire(next.callId), Math.max(0, next.at + EXPIRE_GRACE_MS - Date.now()));
    return () => window.clearTimeout(id);
  }, [next?.callId, next?.at, expire]); // eslint-disable-line react-hooks/exhaustive-deps
  const done = useCallback((callId: string, frame: Record<string, unknown>) => {
    drawn.current.delete(callId);
    cardDrafts.delete(callId);
    answer(callId, frame);
  }, [answer]);
  const yes = (c: PendingAction, scope?: string) => {
    const asked = scope === undefined ? undefined : scopeToSend(c.options, scope, c.alwaysLabel);
    const sent = asked === undefined ? undefined : sentScope(c.options, asked, drawn.current.get(c.callId) ?? [], c.alwaysLabel);
    done(c.callId, sent === undefined ? { type: "confirm_action" } : { type: "confirm_action", scope: sent });
  };
  const no = (c: PendingAction, note?: string) => {
    done(c.callId, note ? { type: "cancel_action", note } : { type: "cancel_action" });
    if (note) onNote();
  };
  return (
    <AnswerGuardScope value={guard}>
      {cards.length > 0 && <p data-testid="side-waiting" className="m-0 flex items-center gap-2 text-[13px] text-info-strong">
        <DotMark mark="wait" size={20} />{t("process.ra_waiting")}</p>}
      <PlacedCards endExtra={null} cards={cards.map((c, i) => ({
        key: `act:${c.callId}`, callId: c.callId, seq: i, keys: keys && i === 0,
        noteScope: () => {}, noteTitle: () => {}, noteDrawn: (options) => { drawn.current.set(c.callId, options); },
        node: <ActionApprovalCard kind={c.kind} target={c.target} detail={c.detail} options={c.options} alwaysLabel={c.alwaysLabel}
          title={c.title} why={c.why} permKind={c.permKind} preselect={c.preselect} serverName={c.serverName} stillAsks={c.stillAsks}
          runsCode={c.runsCode} items={c.items} background={c.background} subSession={c.subSession} expiresAt={expires(c)}
          onConfirm={(scope) => yes(c, scope)} onCancel={(note) => no(c, note)} />,
      }))} />
      {expired && <Notice testId="side-ask-expired" title={t("kit.expiredTitle")}
        action={<button type="button" onClick={dismissExpired} data-testid="side-ask-expired-close"
          className="text-[13px] text-muted-foreground hover:text-foreground">{t("kit.close")}</button>}>
        {t("kit.expiredBody")}</Notice>}
    </AnswerGuardScope>
  );
}
