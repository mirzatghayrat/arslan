import { useCallback, useEffect, useRef, type ReactElement, type ReactNode } from "react";
import { announceProactiveChange } from "../api/proactive";
import { useTranslation } from "react-i18next";
import { useArslanStore } from "../stores/arslanStore";
import ActionApprovalCard from "./ActionApprovalCard";
import CapabilityProposeCard from "./capabilities/CapabilityProposeCard";
import EnrollNodeCard from "./EnrollNodeCard";
import MemoryImportCard from "./capabilities/MemoryImportCard";
import RunCommandCard from "./RunCommandCard";
import ScheduleGrantCard from "./ScheduleGrantCard";
import SkillSaveCard from "./capabilities/SkillSaveCard";
import WorkspaceWriteCard from "./WorkspaceWriteCard";
import { AnswerGuardScope, CARD_MS, Notice, scopeToSend, sentScope } from "./kit";
import { cardDrafts } from "./kit/cardLook";
import { CardHostsProvider, FoldedCardRow, PlacedCards, WaitingJump, useCardHosts, type PlacedCard } from "./cards/placement";
import { recordCardEnd } from "../stores/arslanStore";
import { turnsIn, useCardRecords } from "../stores/cardRecords";
import { useQueueGuard } from "./kit/guard";
import { useWorkbench } from "../stores/workbenchStore";

/** A window's own card gets no word from the server when it runs out; it leaves this slot
 *  this long after its expiry, so the server has closed it first. */
export const EXPIRE_GRACE_MS = 2_000;

/** An expires_at more than this long before the card arrived is not a time (a duration sent as an epoch, `1800`): it counts
 *  as none. One a little in the past is a real time that has gone by — a card the server has already closed. */
const MAX_PAST_MS = 86_400_000;

/** When a card runs out. 0.1.61 §A4: the countdown is the server's own expiry (the frame's expires_at, so a reload
 *  shows the time really left). A frame without one waits approvals.TIMEOUT_S like every card
 *  the Mac waits on: its arrival + 30 minutes.
 *  Capped at arrival + 30 minutes (what the Mac waits): a frame's far-off or zero expires_at must neither overflow
 *  setTimeout (> 24.8 days fires at once) nor close the card at once. */
export function expires(p: { receivedAt?: number; expiresAt?: number }): number | null {
  const wait = p.receivedAt ? p.receivedAt + CARD_MS : null;
  const own = p.expiresAt && p.expiresAt > 0 && (!p.receivedAt || p.expiresAt >= p.receivedAt - MAX_PAST_MS) ? p.expiresAt : null;
  return own === null ? wait : wait === null ? own : Math.min(own, wait);
}

/** The cards that waited in this slot when it was last drawn. Kept outside it: a card can end while another section is open. */
let waitedHere = new Set<string>();

/** The chat's message box (OrchestratorChat): the one under an open conversation, or the first-run one. */
function focusComposer() {
  (document.getElementById("chat-message-input") ?? document.getElementById("landing-message-input"))?.focus();
}

/**
 * The one place asking cards appear in the chat (0.1.55 S2): every pending ask,
 * oldest first, in one AskQueue ("‹ 1 / 3 ›"). They used to render six overlays
 * into the same absolute spot, so two waiting at once sat on top of each other.
 * Same frames in, same confirm / cancel frames out — and, for a card from the
 * permission layer (0.1.61 §A4), its scope on a yes and the user's note on a No.
 *
 * An answer here is a socket write and its card leaves in the same tick: nothing is in flight to wait
 * for, except on the card that calls the REST API itself (enrolling a machine).
 * Its apply is the store's, by call id (`cardApply`), so while it is in flight that card's own buttons
 * stay off but paging and every other card stay available, and a card paged back to is still busy. (The
 * queue keys each ask by its identity: what one card had picked or typed never reaches the ask that moves
 * up into its place.)
 *
 * One gesture answers one card (0.1.61 §A4, fix round 2): for 500 ms after a card leaves the top — answered,
 * resolved elsewhere, run out or paged away — nothing answers the one that comes up (kit/guard.ts).
 *
 * Every pending card of every kind is in that queue (0.1.61 §A4, fix round 1): the store keeps a list per kind
 * keyed by call id, so a second card of a kind — a window's own and a job's — waits behind the first and never
 * hides it. An answer, a `card_resolved` and an expiry take a card out by its id, and each runs out on its own clock.
 */
export default function AskSlot({ send }: { send: (frame: Record<string, unknown>) => void }) {
  // What holds an answer for a moment after a card leaves (kit/guard.ts) is kept here, above the queue: the queue is not on screen
  // while no card waits, and the card that comes up in that gap — the next command of the turn — must be held too. INB5b: the scope
  // above it when there is one: App puts the slot and the conversation in one, so a card leaving the slot holds what wasn't done while
  // you were away under the pointer, and a change in that list holds the slot (one gesture answers one thing, as in the Inbox).
  const guard = useQueueGuard();
  // #605 review F4: an answer can clear what waits on you, so the badge on Progress is told at once. A window's own card ends with no
  // `card_resolved`, so the answer itself is the signal; the badge reads again a moment later, after the server has applied it.
  const answer = useCallback((frame: Record<string, unknown>) => { send(frame); announceProactiveChange(); }, [send]);
  return <AnswerGuardScope value={guard}><AskCards send={answer} /></AnswerGuardScope>;
}

function AskCards({ send }: { send: (frame: Record<string, unknown>) => void }) {
  const { t } = useTranslation();
  const pendingCommands = useArslanStore((s) => s.pendingCommands);
  const pendingEnrollNodes = useArslanStore((s) => s.pendingEnrollNodes);
  const pendingWorkspaceWrites = useArslanStore((s) => s.pendingWorkspaceWrites);
  const pendingSchedules = useArslanStore((s) => s.pendingSchedules);
  const pendingActions = useArslanStore((s) => s.pendingActions);
  const pendingCapabilities = useArslanStore((s) => s.pendingCapabilities);
  const clearPendingCapability = useArslanStore((s) => s.clearPendingCapability);
  const hideCard = useArslanStore((s) => s.hideCard);
  const clearPendingCommand = useArslanStore((s) => s.clearPendingCommand);
  const clearPendingEnrollNode = useArslanStore((s) => s.clearPendingEnrollNode);
  const clearPendingWorkspaceWrite = useArslanStore((s) => s.clearPendingWorkspaceWrite);
  const clearPendingAction = useArslanStore((s) => s.clearPendingAction);
  const clearPendingSchedule = useArslanStore((s) => s.clearPendingSchedule);
  const cardExpired = useArslanStore((s) => s.cardExpired);
  const cardExpiredKind = useArslanStore((s) => s.cardExpiredKind);
  const expireCard = useArslanStore((s) => s.expireCard);
  const dismissCardExpired = useArslanStore((s) => s.dismissCardExpired);
  // CAP8b: what each import card has ticked, by call id. Paging re-mounts a card, and a line unticked must stay unticked.
  const importTicks = useRef(new Map<string, string[]>());
  // D6: the words of the "how long" row each card has ticked, for the row a yes folds into.
  const scopeWords = useRef(new Map<string, string>());
  // The "how long" choices each card has drawn, by call id: what a yes may carry (`sentScope`).
  const drawnScopes = useRef(new Map<string, string[]>());
  const records = useCardRecords((s) => s.records);
  const openConversation = useCardRecords((s) => s.conversationId);
  const turns = useArslanStore((s) => turnsIn(s.items));
  const hostsApi = useCardHosts();
  const hosted = hostsApi !== null;
  // The keys are one card's in the whole window: not this list's while a side chat's card has them (workbench/SideCards).
  const sideHasKeys = useWorkbench((s) => s.sideHasKeys);

  // Every card here runs out on its own clock (the Mac waits 30 minutes: approvals.TIMEOUT_S; a proposal to enrol a
  // machine is held as long). The soonest to run out leaves the slot then.
  const next = [...pendingCommands, ...pendingEnrollNodes, ...pendingWorkspaceWrites, ...pendingSchedules, ...pendingActions,
                ...pendingCapabilities]
    .flatMap((p) => { const at = expires(p); return at != null ? [{ callId: p.callId, at }] : []; })
    .reduce<{ callId: string; at: number } | null>((a, b) => (!a || b.at < a.at ? b : a), null);
  useEffect(() => {
    if (!next) return;
    const id = window.setTimeout(() => expireCard(next.callId), Math.max(0, next.at + EXPIRE_GRACE_MS - Date.now()));
    return () => window.clearTimeout(id);
  }, [next?.callId, next?.at, expireCard]);

  /** A yes: with its scope (one the card offered, and drew when it lasts longer than this time); a card without choices answers with none. */
  const yes = (type: string, callId: string, card: { options?: string[]; alwaysLabel?: string }, scope: string | undefined) => {
    const asked = scope === undefined ? undefined : scopeToSend(card.options, scope, card.alwaysLabel);
    const s = asked === undefined ? undefined : sentScope(card.options, asked, drawnScopes.current.get(callId) ?? [], card.alwaysLabel);
    send(s !== undefined ? { type, call_id: callId, scope: s } : { type, call_id: callId });
    const words = asked !== undefined && (s ?? asked) === asked ? scopeWords.current.get(callId) : undefined;
    recordCardEnd(callId, "approved", words ? { scopeText: words } : undefined);
  };
  /** A No: with the user's note when there is one, else exactly as before. A note is typed in a field on the
   *  card, which leaves with the card: the composer takes the focus the field held. */
  const no = (type: string, callId: string, note?: string) => {
    send(note ? { type, call_id: callId, note } : { type, call_id: callId });
    recordCardEnd(callId, "declined");
    if (note) focusComposer();
  };

  // 0.1.55 S2: the pending asks, oldest first, for the one AskQueue slot. Keyed by the ask (kind and call id). Oldest is exact:
  // by the sequence number each card got on arrival, so two that arrive in one millisecond keep their order whatever their
  // kinds.
  const items: { seq: number; key: string; callId: string; background?: boolean; render: (queue: undefined) => ReactElement }[] = [
    ...pendingCommands.map((c) => ({ seq: c.seq ?? 0, key: `cmd:${c.callId}`, callId: c.callId, background: c.background, render: (queue: undefined) => (
      <RunCommandCard callId={c.callId} pretty={c.pretty} reason={c.reason}
        remoteHost={c.remoteHost} fingerprints={c.fingerprints}
        background={c.background} sandbox={c.sandbox} why={c.why} rule={c.rule} rules={c.rules} summary={c.summary} unreadable={c.unreadable} deleteMode={c.deleteMode} deleteTargets={c.deleteTargets} network={c.network}
        unsandboxed={c.unsandboxed}
        options={c.options} alwaysLabel={c.alwaysLabel} permKind={c.permKind} subSession={c.subSession}
        expiresAt={expires(c)} queue={queue}
        onConfirm={(callId, scope) => { yes('confirm_run_command', callId, c, scope); clearPendingCommand(c.callId); }}
        onCancel={(callId, note) => { no('cancel_run_command', callId, note); clearPendingCommand(c.callId); }} />) })),
    ...pendingEnrollNodes.map((n) => ({ seq: n.seq ?? 0, key: `node:${n.callId}`, callId: n.callId, background: n.background, render: (queue: undefined) => (
      <EnrollNodeCard callId={n.callId} name={n.name} host={n.host}
        user={n.user} fingerprints={n.fingerprints}
        expiresAt={expires(n)} queue={queue} onHide={() => { hideCard(n.callId); useCardRecords.getState().gone([n.callId]); }}
        onDone={(answer) => { recordCardEnd(n.callId, answer ?? "approved"); clearPendingEnrollNode(n.callId); }} />) })),
    ...pendingWorkspaceWrites.map((w) => ({ seq: w.seq ?? 0, key: `ws:${w.callId}`, callId: w.callId, background: w.background, render: (queue: undefined) => (
      <WorkspaceWriteCard callId={w.callId} workspace={w.workspace}
        action={w.action} path={w.path} background={w.background} noUndo={w.noUndo}
        options={w.options} alwaysLabel={w.alwaysLabel} subSession={w.subSession}
        expiresAt={expires(w)} queue={queue}
        onConfirm={(callId, scope) => { yes('confirm_workspace_write', callId, w, scope); clearPendingWorkspaceWrite(w.callId); }}
        onCancel={(callId, note) => { no('cancel_workspace_write', callId, note); clearPendingWorkspaceWrite(w.callId); }} />) })),
    ...pendingActions.map((a) => ({ seq: a.seq ?? 0, key: `act:${a.callId}`, callId: a.callId, background: a.background, render: (queue: undefined) => (
      <ActionApprovalCard kind={a.kind} target={a.target} detail={a.detail}
        options={a.options} alwaysLabel={a.alwaysLabel} title={a.title} why={a.why}
        permKind={a.permKind} preselect={a.preselect} serverName={a.serverName} stillAsks={a.stillAsks} runsCode={a.runsCode} items={a.items} background={a.background} subSession={a.subSession}
        expiresAt={expires(a)} queue={queue}
        onConfirm={(scope) => { yes('confirm_action', a.callId, a, scope); clearPendingAction(a.callId); }}
        onCancel={(note) => { no('cancel_action', a.callId, note); clearPendingAction(a.callId); }} />) })),
    ...pendingSchedules.map((s) => ({ seq: s.seq ?? 0, key: `sched:${s.callId}`, callId: s.callId, background: s.background, render: (queue: undefined) => (
      <ScheduleGrantCard callId={s.callId} name={s.name} when={s.when} schedule={s.schedule} prompt={s.prompt}
        background={s.background} options={s.options} alwaysLabel={s.alwaysLabel} subSession={s.subSession}
        expiresAt={expires(s)} queue={queue}
        onConfirm={(callId, scope) => { yes('confirm_schedule', callId, s, scope); clearPendingSchedule(s.callId); }}
        onCancel={(callId, note) => { no('cancel_schedule', callId, note); clearPendingSchedule(s.callId); }} />) })),
    ...pendingCapabilities.map((k) => ({ seq: k.seq ?? 0, key: `cap:${k.callId}`, callId: k.callId, render: (queue: undefined) => k.kind === "memory_import" ? (
      // v0.1.64 CAP8b: what the user pasted; the yes names the lines it keeps.
      <MemoryImportCard card={k} callId={k.callId} ticks={importTicks.current.get(k.callId)}
        onTicks={(kept) => importTicks.current.set(k.callId, kept)}
        expiresAt={expires(k)} queue={queue}
        onConfirm={(callId, kept) => { send({ type: 'confirm_capability', call_id: callId, kept }); recordCardEnd(callId, 'approved'); clearPendingCapability(k.callId); }}
        onCancel={(callId) => { send({ type: 'cancel_capability', call_id: callId }); recordCardEnd(callId, 'declined'); clearPendingCapability(k.callId); }} />
    ) : k.kind === "authored" ? (
      // v0.1.64 CAP2a: a skill Arslan wrote, to save; the same frame and answers, with nothing to carry.
      <SkillSaveCard card={k} callId={k.callId}
        expiresAt={expires(k)} queue={queue}
        onConfirm={(callId) => { send({ type: 'confirm_capability', call_id: callId }); recordCardEnd(callId, 'approved'); clearPendingCapability(k.callId); }}
        onCancel={(callId) => { send({ type: 'cancel_capability', call_id: callId }); recordCardEnd(callId, 'declined'); clearPendingCapability(k.callId); }} />
    ) : (
      <CapabilityProposeCard card={k} callId={k.callId}
        expiresAt={expires(k)} queue={queue}
        onConfirm={(callId, keys, folders) => { send({ type: 'confirm_capability', call_id: callId, keys, folders }); recordCardEnd(callId, 'approved'); clearPendingCapability(k.callId); }}
        onCancel={(callId) => { send({ type: 'cancel_capability', call_id: callId }); recordCardEnd(callId, 'declined'); clearPendingCapability(k.callId); }} />) })),
  ].sort((a, b) => a.seq - b.seq);

  // 0.1.61 §A4: a card that ran out unanswered is "waiting for you", never "declined". A proposal to enrol a machine never waited
  // on the server, so "it was not done… Arslan will tell you what is waiting" is not true of it: it has its own line.
  // Said once nothing waits any more, as before.
  const expiredNotice = cardExpired && !items.length ? (
    <Notice testId="ask-expired" title={t("kit.expiredTitle")}
      action={<button type="button" onClick={dismissCardExpired} data-testid="ask-expired-close"
        className="text-[13px] text-muted-foreground hover:text-foreground">{t("kit.close")}</button>}>
      {t(cardExpiredKind === "enroll" ? "kit.expiredEnrollBody" : "kit.expiredBody")}
    </Notice>
  ) : null;
  // 0.1.66-final D1/D6: every waiting card at once, each where it belongs (at its step, else at the end of the conversation), oldest
  // first. ⌘⏎ / esc belong to the oldest only. A card that ended leaves one folded row at the end of the conversation it was asked in
  // (one that ended at its step is a mark on that step's line instead: CardMark, reply/ProcessList `answeredAt`).
  // A card keeps its place while it waits: one sent again (a replay after a reconnect) does not jump to the end under the pointer.
  const placedOrder = [...items].sort((a, b) => (records[a.callId]?.seq ?? a.seq) - (records[b.callId]?.seq ?? b.seq));
  const cards: PlacedCard[] = placedOrder.map((item, i) => {
    const record = records[item.callId];
    return {
      key: item.key, callId: item.callId, seq: item.seq, stepKey: record?.stepKey, keys: i === 0 && !sideHasKeys,
      tag: item.background ? t("kit.step.fromJob") : undefined,
      noteScope: (words: string) => { scopeWords.current.set(item.callId, words); },
      noteDrawn: (options: string[]) => { drawnScopes.current.set(item.callId, options); },
      noteTitle: (title: string) => { useCardRecords.getState().titled(item.callId, title); },
      node: item.render(undefined),
    };
  });
  const waiting = new Set(items.map((item) => item.callId));
  // What was typed or ticked on a card is kept while it waits (it may be drawn again elsewhere), and dropped when it ends. Only of
  // cards that waited here: a side chat's are its own (hooks/useSideChat).
  const waitingIds = [...waiting].sort().join(" ");
  useEffect(() => { for (const id of waitedHere) if (!waiting.has(id)) cardDrafts.delete(id); waitedHere = waiting; }, [waitingIds]); // eslint-disable-line react-hooks/exhaustive-deps
  const folded = hosted ? Object.values(records)
    .filter((r) => r.outcome && !waiting.has(r.callId) && r.placedAt === "end" && r.conversationId === openConversation)
    .filter((r) => r.turn === undefined || r.turn >= turns)   // #1369: an earlier turn's row stays in that turn (cards/placement `rowsBeforeMessages`)
    .sort((a, b) => a.seq - b.seq) : [];
  const endExtra: ReactNode = folded.length || expiredNotice ? <>
    {folded.map((r) => <FoldedCardRow key={r.callId} record={r} />)}
    {expiredNotice}
  </> : null;
  // Where each card is drawn now: the off-screen line looks at the cards again whenever one is mounted somewhere else.
  const placementKey = cards.map((c) => `${c.callId}@${c.stepKey && hostsApi?.hosts.steps.get(c.stepKey)?.length ? c.stepKey : "end"}`).join("|");
  if (!cards.length && !endExtra) return null;
  return (
    <>
      <PlacedCards cards={cards} endExtra={endExtra} />
      {/* D2: nothing floats above the composer, except this one line while a waiting card is off screen. */}
      {hosted && cards.length ? <div className="ask-slot" data-testid="ask-slot"><WaitingJump callIds={cards.map((c) => c.callId)} placement={placementKey} /></div> : null}
      {!hosted ? <span hidden data-testid="ask-slot" /> : null}
    </>
  );
}

export { CardHostsProvider };
