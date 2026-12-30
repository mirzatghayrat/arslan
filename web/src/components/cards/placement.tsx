import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { ArrowDown } from "lucide-react";
import { useCardRecords, type CardRecord } from "../../stores/cardRecords";
import { CardLookScope, viewOf } from "../kit/cardLook";
import { StepSlotContext, type StepSlotInfo } from "../reply/stepSlot";
import { eitherGuard, useAnswerGuardState, useQueueGuard, useScrollHold, AnswerGuardScope } from "../kit/guard";

/**
 * 0.1.66-final spec D (boards "卡 2" 5a and "合 1"): the Mac window's cards live in the conversation. A card whose call is a step of the open
 * conversation is drawn at that step (U1's step rows give each step a slot, keyed by its step key); any other card is drawn at the
 * end of the conversation, as a block of its own with a tag for where it came from. Nothing floats above the composer any more,
 * except one line when a waiting card is off screen.
 *
 * Every card is rendered by AskSlot, in one list, and only *placed* here (a portal into its host): the answers, the guard, the
 * keys and the expiry stay in one place. A card that moves to another host (its step row appears, the list opens or closes) is
 * mounted again there, and that counts as moving up: the guard holds it for 500 ms.
 */
export type { StepSlotInfo };

interface Hosts {
  /** Hosts for step keys (several rows may draw the same step: the newest mounted wins), and the end block. */
  steps: Map<string, { id: number; el: HTMLElement }[]>;
  end: { id: number; el: HTMLElement } | null;
  /** While a call fills the window: what waits is drawn there, whatever its place in the conversation. */
  front?: { id: number; el: HTMLElement } | null;
}
interface HostsApi {
  hosts: Hosts;
  addStep: (key: string, id: number, el: HTMLElement) => () => void;
  setEnd: (id: number, el: HTMLElement | null) => void;
  setFront: (id: number, el: HTMLElement | null) => void;
}
const HostsContext = createContext<HostsApi | null>(null);
let _hostId = 0;

/** Provided by the window around the conversation (ConversationStage). Without it (a card rendered alone) AskSlot draws its cards
 *  in its own place, one under the other. */
export function CardHostsProvider({ children }: { children: ReactNode }) {
  const [hosts, setHosts] = useState<Hosts>({ steps: new Map(), end: null });
  const addStep = useCallback((key: string, id: number, el: HTMLElement) => {
    setHosts((h) => { const steps = new Map(h.steps); steps.set(key, [...(steps.get(key) ?? []), { id, el }]); return { ...h, steps }; });
    return () => setHosts((h) => {
      const steps = new Map(h.steps);
      const left = (steps.get(key) ?? []).filter((x) => x.id !== id);
      if (left.length) steps.set(key, left); else steps.delete(key);
      return { ...h, steps };
    });
  }, []);
  const setEnd = useCallback((id: number, el: HTMLElement | null) => {
    setHosts((h) => (el ? { ...h, end: { id, el } } : h.end?.id === id ? { ...h, end: null } : h));
  }, []);
  const setFront = useCallback((id: number, el: HTMLElement | null) => {
    setHosts((h) => (el ? { ...h, front: { id, el } } : h.front?.id === id ? { ...h, front: null } : h));
  }, []);
  const api = useMemo(() => ({ hosts, addStep, setEnd, setFront }), [hosts, addStep, setEnd, setFront]);
  return <HostsContext.Provider value={api}>{children}</HostsContext.Provider>;
}

export const useCardHosts = () => useContext(HostsContext);

/** Where a card goes: its step's newest host, else the end block, else nowhere (AskSlot draws it in place). */
export function hostFor(hosts: Hosts | undefined, stepKey: string | undefined): { id: number; el: HTMLElement } | null {
  if (!hosts) return null;
  const at = stepKey ? hosts.steps.get(stepKey) : undefined;
  return at?.length ? at[at.length - 1] : hosts.end;
}

/** The call's place for what waits for him (call/CallWindow). */
export function CardsInFront({ className }: { className?: string }) {
  const api = useContext(HostsContext);
  const ref = useRef<HTMLDivElement>(null);
  const id = useRef(++_hostId).current;
  const setFront = api?.setFront;
  useLayoutEffect(() => {
    setFront?.(id, ref.current);
    return () => setFront?.(id, null);
  }, [setFront, id]);
  return <div ref={ref} data-testid="cards-front" className={className} />;
}

/** A step row's slot: an empty element the card is placed into. */
function StepHost({ stepKey }: { stepKey: string }) {
  const api = useContext(HostsContext);
  const ref = useRef<HTMLDivElement>(null);
  const id = useRef(++_hostId).current;
  useLayoutEffect(() => (api && ref.current ? api.addStep(stepKey, id, ref.current) : undefined), [api?.addStep, stepKey, id]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div ref={ref} data-testid="card-step-host" data-step-key={stepKey} className="w-full" />;
}

/**
 * The interface for U1's step rows (StepSlotContext's value): given a step, its card's slot when a card waits at it, else null (the
 * row keeps its own look). Once the card ends, the step's line carries its mark (CardMark), in the order the cards came (reply/ProcessList
 * `answeredAt`, from the record: drawn at the step and ended).
 */
export function useCardStepSlot(): (info: StepSlotInfo) => ReactNode {
  const records = useCardRecords((s) => s.records);
  const waiting = useWaitingStepKeys(records);
  return useCallback((info: StepSlotInfo) => (waiting.has(info.stepKey) ? <StepHost key={info.stepKey} stepKey={info.stepKey} /> : null), [waiting]);
}

/** The step keys a card waits at. A card is waiting while it has a record without an end. */
function useWaitingStepKeys(records: Record<string, CardRecord>): Set<string> {
  // Not one that left this window with no end known here (dropped on a reconnect, another conversation opened).
  const keys = Object.values(records).flatMap((r) => (r.stepKey && !r.outcome && !r.gone ? [r.stepKey] : [])).sort().join("\n");
  return useMemo(() => new Set(keys ? keys.split("\n") : []), [keys]);
}

/** Gives U1's step rows (the running block, an opened list) their slot. Inside CardHostsProvider (ConversationStage). A row
 *  that is not rendered (a closed list, a folded "前面 N 步") has no host: its card goes to the end block, never to a hidden place. */
export function CardStepSlots({ children }: { children: ReactNode }) {
  const slot = useCardStepSlot();
  return <StepSlotContext.Provider value={slot}>{children}</StepSlotContext.Provider>;
}

/** The end of the conversation: the block the cards with no step sit in (D1, 5a), and their folded rows (D6). In ConversationStage's footer. */
export function CardsEnd({ conversationId }: { conversationId?: string }) {
  const api = useContext(HostsContext);
  const ref = useRef<HTMLDivElement>(null);
  const id = useRef(++_hostId).current;
  useLayoutEffect(() => {
    if (!api) return;
    api.setEnd(id, ref.current);
    return () => api.setEnd(id, null);
  }, [api?.setEnd, id]); // eslint-disable-line react-hooks/exhaustive-deps
  return <div ref={ref} data-testid="cards-end" data-conversation={conversationId} className="mx-auto flex w-full max-w-3xl flex-col gap-2 empty:hidden" />;
}

/** A card in the list AskSlot renders. */
export interface PlacedCard { key: string; callId: string; seq: number; stepKey?: string; tag?: string; keys: boolean;
                              noteScope: (words: string) => void; noteDrawn: (options: string[]) => void; noteTitle: (title: string) => void; node: ReactNode }

/** Places each card in its host, in one answer guard: 500 ms after any card appears, leaves, or moves (to another host, or up the
 *  list), nothing answers any of them; a scroll or a change in size of the conversation around them holds them too. */
export function PlacedCards({ cards, endExtra }: { cards: PlacedCard[]; endExtra: ReactNode }) {
  const api = useContext(HostsContext);
  const scope = useQueueGuard();
  const own = useAnswerGuardState();
  const doors = useMemo(() => eitherGuard(scope, own), [scope, own]);
  const placed = cards.map((c) => ({ card: c, home: hostFor(api?.hosts, c.stepKey), host: api?.hosts.front ?? hostFor(api?.hosts, c.stepKey) }));
  const signature = placed.map(({ card, host }) => `${card.key}@${host?.id ?? 0}`).join("|");
  const place = useRef({}).current;
  useLayoutEffect(() => { scope.shown(signature || null, place); }, [scope, signature, place]);
  useLayoutEffect(() => () => scope.shown(null, place), [scope, place]);
  const markPlaced = useCardRecords((s) => s.placed);
  const where = placed.map(({ card, home }) => `${card.callId}:${home && home === api?.hosts.end ? "end" : home ? "step" : ""}`).join(" ");
  useEffect(() => {
    for (const pair of where.split(" ")) {
      const [callId, at] = pair.split(":");
      if (callId && (at === "end" || at === "step")) markPlaced(callId, at);
    }
  }, [where, markPlaced]);
  const endRef = useRef<HTMLElement | null>(null);
  endRef.current = api?.hosts.end?.el ?? null;
  useScrollHold(endRef, own);
  // Each card's own element, to see where it is on screen.
  const els = useRef(new Map<string, HTMLElement>());
  const keep = (callId: string) => (el: HTMLElement | null) => { if (el) els.current.set(callId, el); else els.current.delete(callId); };
  // P2 (review): a card pushed down or up by what changes above it (a reply streaming in while the conversation is scrolled up) moved
  // under the pointer as surely as one that came up the list: every frame while cards wait, a card whose place on screen changed holds
  // them all for 500 ms. A scroll moves them too, and holds them as a scroll does.
  const ids = cards.map((c) => c.callId).join(" ");
  useEffect(() => {
    if (!ids || typeof requestAnimationFrame === "undefined") return;
    const last = new Map<string, number>();
    let frame = requestAnimationFrame(function look() {
      for (const [id, el] of els.current) {
        const top = el.getBoundingClientRect().top;
        const was = last.get(id);
        if (was !== undefined && Math.abs(top - was) >= 1) own.hold();
        last.set(id, top);
      }
      frame = requestAnimationFrame(look);
    });
    return () => cancelAnimationFrame(frame);
  }, [ids, own]);
  // P1 (review, the owner's rule): what is not wholly on screen can be looked at, not allowed. The keys ask first; a key aimed at a
  // card that is partly hidden scrolls it into view (a move: held again) and does nothing else.
  const inView = useCallback((callId: string) => {
    const el = els.current.get(callId);
    if (!el) return true;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return false;                 // drawn at no size (collapsed, display:none): not seen, so not answerable
    const [top, bottom] = viewOf(el);
    return r.top >= top - 1 && r.bottom <= bottom + 1;
  }, []);
  const reveal = useCallback((callId: string) => {
    els.current.get(callId)?.scrollIntoView?.({ block: "nearest" });
    own.hold();
  }, [own]);
  const draw = (card: PlacedCard) => (
    <div key={card.key} ref={keep(card.callId)} data-waiting-card={card.callId} className="w-full">
      <CardLookScope value={{ look: "step", keys: card.keys, callId: card.callId, tag: card.tag, noteScope: card.noteScope, noteDrawn: card.noteDrawn,
        noteTitle: card.noteTitle, inView: () => inView(card.callId), reveal: () => reveal(card.callId) }}>
        {card.node}
      </CardLookScope>
    </div>
  );
  const inPlace = placed.filter((p) => !p.host).map((p) => draw(p.card));
  const byHost = new Map<HTMLElement, ReactNode[]>();
  for (const p of placed) if (p.host) byHost.set(p.host.el, [...(byHost.get(p.host.el) ?? []), draw(p.card)]);
  const endEl = api?.hosts.end?.el ?? null;
  return (
    <AnswerGuardScope value={doors}>
      {inPlace.length || (!endEl && endExtra) ? <div className="flex w-full flex-col gap-2">{inPlace}{endEl ? null : endExtra}</div> : null}
      {[...byHost.entries()].map(([el, nodes]) => createPortal(<>{nodes}</>, el, `host-${[...placed].find((p) => p.host?.el === el)?.host?.id}`))}
      {endEl && endExtra ? createPortal(endExtra, endEl, "end-extra") : null}
    </AnswerGuardScope>
  );
}

/** D6: a card that ended, folded into one row where it stood: its title, and on the right what was chosen, from the record. */
export function FoldedCardRow({ record }: { record: CardRecord }) {
  const { t } = useTranslation();
  const by = record.by === "phone";
  const result = record.outcome === "approved"
    ? (by ? t("kit.step.approvedByPhone") : record.scopeText ? t("kit.step.approvedWith", { scope: record.scopeText }) : t("kit.step.approved"))
    : record.outcome === "declined" ? (by ? t("kit.step.declinedByPhone") : t("kit.step.declined"))
    : t("kit.step.expired");
  return (
    <div data-testid="card-folded" data-outcome={record.outcome} data-call={record.callId}
      className="flex min-h-[38px] items-center gap-3 px-1 text-[14px]">
      <span className="min-w-0 flex-1 truncate">{record.title ?? ""}</span>
      <span data-testid="card-folded-result" className={`whitespace-nowrap text-[12.5px] text-muted-foreground`}>
        {result}</span>
    </div>
  );
}

/** #1369: the end block is drawn after the newest message, so a row folded there belongs to it only during the turn the card was
 *  answered in. Once you send the next message the row stays at the end of its own turn, just before that message: these are the
 *  rows of the open conversation's earlier turns, by the id of the message that follows them. The end block keeps the rest. */
export function rowsBeforeMessages(history: { id: string; sender: string }[], records: Record<string, CardRecord>,
                                   conversationId: string | undefined): Map<string, CardRecord[]> {
  const byTurn = new Map<number, CardRecord[]>();
  for (const r of Object.values(records)) {
    if (!r.outcome || r.placedAt !== "end" || r.turn === undefined || r.conversationId !== conversationId) continue;
    byTurn.set(r.turn, [...(byTurn.get(r.turn) ?? []), r]);
  }
  const out = new Map<string, CardRecord[]>();
  if (!byTurn.size) return out;
  let turn = 0;
  for (const m of history) {
    if (m.sender !== "user") continue;
    const rows = byTurn.get(turn++);
    if (rows) out.set(m.id, rows.sort((a, b) => a.seq - b.seq));
  }
  return out;
}

/** #1369: the conversation's messages, each earlier turn's folded rows drawn before the message that ended it. */
export function withRowsBefore(history: { id: string }[], rows: Map<string, CardRecord[]>, nodes: ReactNode[]): ReactNode[] {
  if (!rows.size) return nodes;
  return history.flatMap((m, i) => {
    const at = rows.get(m.id);
    return at ? [<div key={`cards-turn-end:${m.id}`} data-testid="cards-turn-end" className="flex w-full flex-col gap-2">
      {at.map((r) => <FoldedCardRow key={r.callId} record={r} />)}</div>, nodes[i]] : [nodes[i]];
  });
}

/** D2: when a waiting card is off screen, one line above the composer: "有 N 步在等你确认"; a click scrolls to the oldest. */
export function WaitingJump({ callIds, placement }: { callIds: string[]; placement?: string }) {
  const { t } = useTranslation();
  const [off, setOff] = useState<string[]>([]);
  const ids = callIds.join(" ");
  useEffect(() => {
    if (!ids || typeof IntersectionObserver === "undefined") { setOff([]); return; }
    const seen = new Map<string, boolean>();
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) seen.set((e.target as HTMLElement).dataset.waitingCard ?? "", e.isIntersecting);
      setOff([...seen.entries()].filter(([, v]) => !v).map(([k]) => k));
    });
    document.querySelectorAll<HTMLElement>("[data-waiting-card]").forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [ids, placement]);                // a card mounted somewhere else is a new element: look at it again
  const shown = off.filter((id) => callIds.includes(id));
  if (!shown.length) return null;
  const toOldest = () => [...document.querySelectorAll<HTMLElement>("[data-waiting-card]")]
    .find((el) => el.dataset.waitingCard === callIds[0])?.scrollIntoView({ block: "center", behavior: "smooth" });
  return (
    <button type="button" data-testid="cards-waiting-jump" onClick={toOldest}
      className="mx-auto flex min-h-8 items-center gap-2 rounded-full bg-info-soft px-3.5 text-[13px] text-info-strong">
      <ArrowDown size={12} aria-hidden="true" />{t("kit.step.waiting", { count: shown.length })}
    </button>
  );
}
