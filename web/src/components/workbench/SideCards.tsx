import { useEffect, useLayoutEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import type { PendingAction } from "../../stores/arslanStore";
import ActionApprovalCard from "../ActionApprovalCard";
import { EXPIRE_GRACE_MS, expires } from "../../lib/cardExpiry";
import { PlacedCards } from "../cards/placement";
import { useWorkbench, type SideEnd } from "../../stores/workbenchStore";
import { AnswerGuardScope, Notice, scopeToSend, sentScope, windowGuard } from "../kit";
import DotMark from "../kit/DotMark";

/** A clock that rings this long after its time was held up: the Mac slept, and what happened meanwhile was not heard. */
const LATE_MS = 5_000;

/**
 * The cards a side chat's turn waits on, at the end of its own conversation, above its input. The card, its words, its time
 * and its guards are the main chat's (ActionApprovalCard in `PlacedCards`); an answer goes to `answer`, the side chat's own
 * socket. ⌘⏎ and Esc are a card's only while the person is in this side chat and it is on screen (`keys`), so they never
 * answer it from the main chat; while they are its own they are no card's of the main chat (`sideHasKeys`), whenever that
 * one came. What holds an answer after a card leaves is the window's: the next card may be the main chat's.
 */
export default function SideCards({ cards, ended, keys, covered, answer, expire, dismissEnded, onNote }: {
  cards: PendingAction[];
  /** How the last one ended when nobody here answered it, and none waits now. */
  ended: SideEnd | undefined;
  keys: boolean;
  /** A file lies over the side chat. */
  covered: boolean;
  answer: (callId: string, frame: Record<string, unknown>) => void;
  expire: (callId: string, late: boolean) => void;
  dismissEnded: () => void;
  /** A No was sent from the note's field, which leaves with the card: the focus needs a place. */
  onNote: () => void;
}) {
  const { t } = useTranslation();
  const setHasKeys = useWorkbench((s) => s.setSideHasKeys);
  const hasKeys = keys && !covered && cards.length > 0;
  useLayoutEffect(() => { setHasKeys(hasKeys); return () => setHasKeys(false); }, [hasKeys, setHasKeys]);
  // A card a file covers has left the screen as one that is answered has: a press meant for it is not the next one's.
  const was = useRef(covered);
  useLayoutEffect(() => { if (was.current !== covered && cards.length) windowGuard.hold(); was.current = covered; }, [covered, cards.length]);
  /** The "how long" choices each card has drawn: what a yes may carry (`sentScope`). */
  const drawn = useRef(new Map<string, string[]>());
  const next = cards.flatMap((c) => { const at = expires(c); return at === null ? [] : [{ callId: c.callId, at }]; })
    .reduce<{ callId: string; at: number } | null>((a, b) => (!a || b.at < a.at ? b : a), null);
  useEffect(() => {
    if (!next) return;
    const due = next.at + EXPIRE_GRACE_MS;
    const id = window.setTimeout(() => expire(next.callId, Date.now() - due > LATE_MS), Math.max(0, due - Date.now()));
    return () => window.clearTimeout(id);
  }, [next?.callId, next?.at, expire]); // eslint-disable-line react-hooks/exhaustive-deps
  const done = (callId: string, frame: Record<string, unknown>) => { drawn.current.delete(callId); answer(callId, frame); };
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
    <AnswerGuardScope value={windowGuard}>
      {cards.length > 0 && <p data-testid="side-waiting" className="m-0 flex items-center gap-2 text-[13px] text-info-strong">
        <DotMark mark="wait" size={20} />{t("process.ra_waiting")}</p>}
      <PlacedCards endExtra={null} cards={cards.map((c, i) => ({
        key: `act:${c.callId}`, callId: c.callId, seq: i, keys: hasKeys && i === 0,
        noteScope: () => {}, noteTitle: () => {}, noteDrawn: (options) => { drawn.current.set(c.callId, options); },
        node: <ActionApprovalCard kind={c.kind} target={c.target} detail={c.detail} options={c.options} alwaysLabel={c.alwaysLabel}
          title={c.title} why={c.why} permKind={c.permKind} preselect={c.preselect} serverName={c.serverName} stillAsks={c.stillAsks}
          runsCode={c.runsCode} items={c.items} background={c.background} subSession={c.subSession} expiresAt={expires(c)}
          onConfirm={(scope) => yes(c, scope)} onCancel={(note) => no(c, note)} />,
      }))} />
      {ended && <Notice testId={`side-ask-${ended}`} title={t(ended === "expired" ? "kit.expiredTitle" : "sideChat.cardGoneTitle")}
        action={<button type="button" onClick={dismissEnded} data-testid={`side-ask-${ended}-close`}
          className="text-[13px] text-muted-foreground hover:text-foreground">{t("kit.close")}</button>}>
        {t(ended === "expired" ? "kit.expiredBody" : "sideChat.cardGoneBody")}</Notice>}
    </AnswerGuardScope>
  );
}
