import { create } from "zustand";
import { request } from "../api/client";
import { announceProactiveChange } from "../api/proactive";
import { cutBy, withStopped } from "../lib/turnStopped";
import { summaryOf, type CommandSummary } from "../lib/commandRisk";
import { runtimeErrorTranslations, type RuntimeErrorTranslations } from "../lib/runtimeErrorText";
import { soleRunningStepKey, stepAtKey, turnsIn, useCardRecords, type CardOutcome } from "./cardRecords";
import type { ActionKind, ArslanServerMessage, BackgroundEnd, UnfinishedCommand, ArslanThreadItem, EarlierDraft, JobCard, JobOutcome, ModelCall, OpenedPage, PastedPicture, ProcessSummary, SandboxCardItem, ScheduleParts, StoredArtifact, ToolStep, TrashItem } from "../api/client.types";
import type { AttachedFile, MessageAttachment } from "../types";

let _cardSeq = 0;
/** Where a card arrived: the clock (its expiry counts from it), when it was first shown anywhere (`firstAt`: its wait counts
 *  from it, so "Waited N s" goes on over a reload or a reconnect), and its place in line, exact even for two cards that arrive
 *  in the same millisecond, whatever their kinds (`seq` rises with every card, a card sent again included). */
const _arrived = (firstAt: number) => ({ receivedAt: Date.now(), firstAt, seq: ++_cardSeq });

/** A card waiting on the user in this window, by kind (0.1.61 §A4). Each kind is a list, oldest first, keyed by `callId`: a
 *  second card of a kind (a window's own run-command card and a job's) waits behind the first and never replaces it. */
export type PendingCommand = { callId: string; pretty: string; reason: string; remoteHost: string; fingerprints: string[]; background?: boolean;
  sandbox?: "outside"; why?: string; rule?: string; rules?: string[]; summary: CommandSummary; unreadable?: string; deleteMode?: string; deleteTargets?: string[]; network?: boolean; unsandboxed?: boolean; receivedAt?: number; firstAt?: number;
  seq?: number } & CardV2;
export type PendingEnrollNode = { callId: string; name: string; host: string; user: string; fingerprints: string[]; receivedAt?: number; firstAt?: number; seq?: number;
  /** A background job's card (approvals adds `background` to every frame it opens): not the running turn's wait. */
  background?: boolean };
export type PendingWorkspaceWrite = { callId: string; workspace: string; action: string; path: string; background?: boolean;
  /** #1266: it replaces this file where undo can't put it back. */
  noUndo?: boolean; receivedAt?: number; firstAt?: number; seq?: number } & CardV2;
export type PendingSchedule = { callId: string; name: string; when: string; schedule?: ScheduleParts; prompt?: string; background?: boolean; receivedAt?: number; firstAt?: number; seq?: number } & CardV2;
export type PendingCapability = { callId: string; receivedAt?: number; firstAt?: number; seq?: number }
  & (import("../api/client.types").CapabilityCard | import("../api/client.types").AuthoredSkillCard
     | import("../api/client.types").MemoryImportCard);
export type PendingAction = { callId: string; kind: ActionKind | (string & {}); target: string; detail: string; background?: boolean;
  receivedAt?: number; firstAt?: number; seq?: number } & CardV2;
/** How a card's own apply stands in this window (0.1.61 §A4, fix round 3): an enrolment calls the REST API from the card and
 *  takes a while. It is kept here by call id, not in the card, because the card is remounted when the person pages away and back: while
 *  the apply is in flight that card's buttons stay off (never a second apply) though paging and the other cards stay available, and a
 *  card that comes back knows how the apply ended (an enrolment's error). */
export type CardApply = { busy: boolean; error?: string;
  /** The person hid the card while the apply was in flight (`hideCard`): it goes on with no card, and the chat says how it ended. */
  hidden?: boolean };

/** A message this window sent, by the id it went out with (`user_message.client_id`); `item`: where it stands in `items`. */
type Sent = { id: string; text: string; item: number };

export interface ArslanState {
  items: ArslanThreadItem[];
  /** #1266 (audit P2 on #1270): the server said mid-turn that undo is off (or back) for this conversation; `n` is new
   *  each time, so the mode strip shows it before the change it was learnt for (`usePermissionMode`). */
  undoOffPush: { n: number; undoOff: boolean } | null;
  streaming: boolean;
  streamingText: string;
  /** K8a (2026-11-03): what this reply showed and then replaced (stream_restart frames), in order. */
  streamingDrafts: EarlierDraft[];
  streamSource: "arslan" | null;
  error: string | null;
  errorTranslations: RuntimeErrorTranslations | null;
  /** SMART-3: which call the error came from, when the server said (the banner names it and offers the way out). */
  errorCall: ModelCall | null;
  /** The message whose turn the error ended, as sent (`user_message.client_id`); null: none of this window's. Not there:
   * the server didn't say. */
  errorMessage?: Sent | null;
  /** What this window sent in this conversation, in order. Apart from `items`, which a reconnect's history replaces. */
  sent: Sent[];
  lastMessageId: number;
  pending: boolean;
  // Live tool-loop steps for the in-flight turn, paired from
  // tool_call/tool_result frames; folded into the reply item on stream_end.
  activitySteps: ToolStep[];
  // Pending shell commands: one is added when a `propose_run_command` frame arrives (the same call id again replaces
  // it, a new one waits behind); a card leaves once the user confirms (sends confirm_run_command) or cancels. Every
  // kind below is such a list (0.1.61 §A4), oldest first: nothing a second card could hide stays unanswerable.
  pendingCommands: PendingCommand[];
  // 0.1.42 background jobs in this conversation, keyed by job id. Each has a
  // `kind: "job"` item in `items` marking where its live card sits.
  jobs: Record<string, JobCard>;
  // P3c: Arslan asks to enrol a machine. The card WRITES NOTHING over the socket —
  // its button calls the REST endpoint, which is what makes enrolment a human act.
  // 0.1.55: receivedAt drives the asking card's countdown; 0.1.61: a card waits 30 minutes, and counts down
  // to the frame's own expires_at when it has one.
  pendingEnrollNodes: PendingEnrollNode[];
  pendingWorkspaceWrites: PendingWorkspaceWrite[];
  pendingSchedules: PendingSchedule[];
  // 0.1.57: add a capability and retry (only this window answers; the card may carry a key).
  pendingCapabilities: PendingCapability[];
  clearPendingCapability: (callId: string) => void;
  // 0.1.45: a background job asks before it acts in the browser or on the Mac.
  pendingActions: PendingAction[];
  // 0.1.61 §A4: a card here ran out with nobody answering — "waiting for you", never "declined".
  cardExpired: boolean;
  // Which sort of card ran out, so the notice can say what is true of it: a proposal to enrol a machine never waits on the
  // server (nothing is held for it), every other card does. "ask" wins over a proposal that ran out beside it.
  cardExpiredKind: "ask" | "enroll" | null;
  /** The enrol cards' applies, by call id (see CardApply). */
  cardApply: Record<string, CardApply>;
  /** Which conversation this is: it goes up with every `resetForNewConversation`. An apply that settles after it has changed belongs to a
   *  conversation the person has left, and tells nobody in this one. */
  epoch: number;
  // True from the moment the user sends a message until the first response frame arrives.
  thinking: boolean;
  // Timestamp of the current turn's start (send/confirm) — drives the LiveActivity timer.
  workStartedAt: number | null;
  // ── HX-4 / A1 · stall watchdog ─────────────────────────────────────────────
  // Working indicators are driven ONLY by runtime WS frames — never by message
  // text. lastFrameAt is refreshed on EVERY incoming frame (and on turn start);
  // checkStall() flips `stalled` when a turn is active but no frame has arrived
  // for > STALL_MS, so the UI shows a static 「已中断」 instead of an infinite
  // spinner. Any new frame un-stalls; stream_end/error end the turn entirely.
  lastFrameAt: number | null;
  stalled: boolean;
  // 0.1.59: when the turn last moved (any frame but the server's "still working" beat) —
  // drives the live row's "Still working — a long answer can take a few minutes".
  lastStepAt: number | null;
  // 0.1.59: this window's message is waiting for the conversation's current turn to finish.
  queued: boolean;
  // 0.1.63 K9b: this window's message was added to the turn that is running (until that turn ends).
  inserted: boolean;
  // S3-M1 · cancellable runs: the recorded run id of the in-flight stream (from
  // stream_start's run_id — both host and spawn runs). The stop button POSTs
  // /runs/{activeRunId}/cancel. Cleared on stream_end/error/run_cancelled.
  activeRunId: number | null;
  /** Monotonic counter bumped on `run_cancelled` and `error` frames so listeners (such as the voice call) clear immediately. */
  turnAbortedSeq: number;
  /** The message the running turn is about, or else the last item there was as it began (0: none; null: not known). What
   *  stands after it came meanwhile, or waits. */
  turnBegan: number | null;
  // L7-5h: `/goal` is drafting its checks; `runId` is the run to stop for Cancel. Cleared when anything answers.
  goalDrafting: { runId: number | null } | null;
  /** v0.1.69: by run, its unfinished commands as last sent; a run not here shows what its history row says. */
  unfinishedCommands: Record<number, UnfinishedCommand[]>;
  taskState: import("../api/tasks").TaskFrame | null;
  taskSequences: Record<string, number>;

  setThinking: (v: boolean) => void;
  addUserMessage: (content: string, attachments?: MessageAttachment[], clientId?: string) => void;
  lastSentAheadOfHistory: () => void;
  handleFrame: (frame: ArslanServerMessage) => void;
  // PA-3: flip a clarify card to its answered (disabled) state once the user picked
  // an option — a stale re-click can never send a second user_message.
  markClarifyAnswered: (itemId: number) => void;
  /** SBX settings: how the sandbox card `cardId` stands in this window (trusted, put away). */
  setSandboxCardState: (cardId: string, state: SandboxCardItem["state"]) => void;
  clearPendingCommand: (callId: string) => void;
  clearPendingEnrollNode: (callId: string) => void;
  clearPendingWorkspaceWrite: (callId: string) => void;
  clearPendingSchedule: (callId: string) => void;
  clearPendingAction: (callId: string) => void;
  /** The card `callId` has started its apply (and forgets how the last one ended). */
  beginCardApply: (callId: string) => void;
  /** Its apply ended, with how: nothing or an enrolment's error. A card that is gone keeps nothing. Returns whether the card had
   *  been hidden (`hideCard`): then there is no card to show how it ended, and whoever ended it says so in the chat (`addCardNote`). */
  endCardApply: (callId: string, outcome?: { error?: string }) => boolean;
  /** The card `callId`, an enrolment whose apply is in flight, leaves the slot; the apply goes on. Nothing else can be hidden: a card
   *  that is not busy is answered. */
  hideCard: (callId: string) => void;
  /** A plain note in the chat (the way a hidden apply ends). */
  addCardNote: (text: string) => void;
  /** 0.1.61 §A4: the card `callId` ran out unanswered (the server tells a window nothing for its
   *  own card): it leaves the slot, and the slot says it is waiting for you. */
  expireCard: (callId: string) => void;
  dismissCardExpired: () => void;
  clearError: () => void;
  resetForNewConversation: () => void;
  // Watchdog tick: marks the current turn `stalled` if it is active and no frame
  // has arrived for > STALL_MS. No-op on an idle store. Called on an interval by
  // the chat view while a turn is running.
  checkStall: () => void;
}

// A turn is "stalled" (server went quiet mid-turn) after this many ms without
// any incoming frame. Indicators then show 「已中断」 instead of animating.
export const STALL_MS = 90_000;

// Where in `items` what came after the running turn's beginning starts; -1: it isn't known.
function turnStart({ items, turnBegan }: { items: ArslanThreadItem[]; turnBegan: number | null }): number {
  return turnBegan === 0 ? 0 : items.findIndex((it) => it.id === turnBegan) + 1 || -1;
}

// When the reply now on screen started, or now if none is streaming.
function runningSince(s: { streaming: boolean; workStartedAt: number | null }): number {
  return s.streaming && s.workStartedAt != null ? s.workStartedAt : Date.now();
}

// Negative, decrementing ids for client-only items (user echoes, fact chips)
// so they never collide with server message ids.
let clientSeq = -1;
const nextClientId = () => clientSeq--;

// Data-only initial state. Actions are attached separately and merged in so a
// `setState(initialArslanState(), true)` full-replace (used by tests) keeps the
// action methods intact.
/** 0.1.61 §A4: what a card from the permission layer adds to a pending card. */
type CardV2 = { options?: string[]; alwaysLabel?: string; title?: string; permKind?: string; why?: string; expiresAt?: number;
                subSession?: boolean; preselect?: "conversation"; serverName?: string; stillAsks?: string; runsCode?: boolean;
                items?: TrashItem[] };

/** The v2 fields of a card frame (permissions._ask): its choices, its literal "Always" scope, its
 *  question (the server's English title, and the model's own why when it gave one: that is the question,
 *  §A4), its permission kind and the server's own expiry (Unix s → ms). An old frame has none and is
 *  shown and answered exactly as before. */
export function _cardV2(frame: { options?: unknown; always_label?: unknown; title?: unknown; perm_kind?: unknown; why?: unknown; expires_at?: unknown;
                          sub_session?: unknown; preselect?: unknown; server_name?: unknown; still_asks?: unknown; runs_code?: unknown; items?: unknown }): CardV2 {
  const options = Array.isArray(frame.options) ? frame.options.filter((o): o is string => typeof o === "string") : [];
  return {
    ...(options.length ? { options } : {}),
    ...(typeof frame.always_label === "string" && frame.always_label ? { alwaysLabel: frame.always_label } : {}),
    ...(typeof frame.title === "string" && frame.title.trim() ? { title: frame.title.trim() } : {}),
    ...(typeof frame.perm_kind === "string" && frame.perm_kind ? { permKind: frame.perm_kind } : {}),
    ...(typeof frame.why === "string" && frame.why.trim() ? { why: frame.why.trim() } : {}),
    ...(typeof frame.expires_at === "number" && Number.isFinite(frame.expires_at)
      ? { expiresAt: Math.round(frame.expires_at * 1000) } : {}),
    ...(frame.sub_session === true ? { subSession: true } : {}),     // SUB3: a sub-session's card, asked here
    ...(frame.preselect === "conversation" ? { preselect: frame.preselect } : {}),     // the server's; never "always"
    ...(typeof frame.server_name === "string" && frame.server_name.trim() ? { serverName: frame.server_name.trim() } : {}),
    ...(typeof frame.still_asks === "string" && frame.still_asks.trim() ? { stillAsks: frame.still_asks.trim() } : {}),
    ...(frame.runs_code === true ? { runsCode: true } : {}),
    // One line it can't draw, and the card has no list at all: it then offers no yes.
    ...(Array.isArray(frame.items) && frame.items.every((i) => typeof i?.path === "string" && typeof i.size === "string" && typeof i.date === "string")
      ? { items: frame.items as TrashItem[] } : {}),
  };
}

/** Every list of cards waiting on the user in this window: a card of any of them runs out, or is resolved elsewhere, by its id. */
const CARD_LISTS = ["pendingCommands", "pendingEnrollNodes", "pendingWorkspaceWrites", "pendingSchedules", "pendingActions",
                    "pendingCapabilities"] as const;
type CardLists = Pick<ArslanState, typeof CARD_LISTS[number]>;

/** The list with `card` added at the end — the newest — replacing the card of the same call id if it is sent again. */
function _added<T extends { callId: string }>(list: T[], card: T): T[] {
  return [...list.filter((c) => c.callId !== card.callId), card];
}

/** Whether the card `id` is one of the pending ones here. */
function _shows(state: CardLists, id: string): boolean {
  return !!id && CARD_LISTS.some((k) => state[k].some((c) => c.callId === id));
}

/** The change that says the card `id` ran out (it is one of the pending ones): "waiting for you", and which sort of card it was. A proposal to
 *  enrol a machine has a line of its own; any other card says the usual one, and keeps it when a proposal runs out
 *  after it (the card the server waited on is the one to tell about). */
function _ranOut(state: CardLists & { cardExpired: boolean; cardExpiredKind: "ask" | "enroll" | null }, id: string):
    { cardExpired: true; cardExpiredKind: "ask" | "enroll" } {
  const kind = state.pendingEnrollNodes.some((c) => c.callId === id) ? "enroll" : "ask";
  return { cardExpired: true, cardExpiredKind: state.cardExpired && state.cardExpiredKind === "ask" ? "ask" : kind };
}

/** The change that lets go of the applies of the cards `ids` — a card that leaves takes its own entry and no other's; nothing to change if none has one. */
function _dropApply(state: { cardApply: Record<string, CardApply> }, ids: string[]): { cardApply?: Record<string, CardApply> } {
  if (!ids.some((id) => id in state.cardApply)) return {};
  return { cardApply: Object.fromEntries(Object.entries(state.cardApply).filter(([id]) => !ids.includes(id))) };
}

/** The lists that hold the card `id`, without it — only that card, never another of its kind — and without its apply entry, if it has one. */
function _withoutCard(state: CardLists & { cardApply: Record<string, CardApply> }, id: string): Partial<CardLists & { cardApply: Record<string, CardApply> }> {
  const out: Record<string, unknown> = {};
  if (!id) return out;                                  // a frame that names no card resolves none
  for (const k of CARD_LISTS) if (state[k].some((c) => c.callId === id)) out[k] = state[k].filter((c) => c.callId !== id);
  return { ...out, ..._dropApply(state, [id]) } as Partial<CardLists & { cardApply: Record<string, CardApply> }>;
}

/** 0.1.66-final D1: a card that arrives is placed — at the one tool step running now when it is this window's own turn's, else at the end of
 *  the conversation (cardRecords.ts). Its frame is never changed. */
function _place(state: { activitySteps: ToolStep[]; activeRunId: number | null; items: ArslanThreadItem[] }, callId: string,
                frame: { background?: unknown; sub_session?: unknown }) {
  const own = frame.background !== true && frame.sub_session !== true;
  useCardRecords.getState().arrived(callId, { stepKey: own ? soleRunningStepKey(state.activitySteps, state.activeRunId) : null,
                                              background: frame.background === true, turn: turnsIn(state.items) });
}

/** D6: how a card ended, for its folded row; and a yes marks its step `confirmed` (U1's step row reads it: "你确认过"). */
export function recordCardEnd(callId: string, outcome: CardOutcome, extra?: { scopeText?: string; by?: string }, fromServer = false) {
  // #1369: the turn it ended in, when its conversation is the one open (the store's messages are that conversation's).
  const cards = useCardRecords.getState();
  const own = cards.records[callId] && cards.records[callId].conversationId === cards.conversationId;
  cards.ended(callId, outcome, { ...extra, ...(own ? { turn: turnsIn(useArslanStore.getState().items) } : {}) }, fromServer);
  const record = useCardRecords.getState().records[callId];
  const key = record?.stepKey;
  if (!key) return;
  const steps = useArslanStore.getState().activitySteps;
  const at = stepAtKey(steps, key);                               // by the key the card was bound with, not today's run id
  const confirmed = record.outcome === "approved";               // what the record says now (the server's word wins)
  if (at >= 0 && !!steps[at].confirmed !== confirmed) {
    useArslanStore.setState({ activitySteps: steps.map((step, i) => (i === at ? { ...step, confirmed: confirmed || undefined } : step)) });
  }
}

/** The fallback when the server cannot be asked: how long after a (re)connect's `history` frame the server's replay of the waiting cards is taken to be
 *  over. The replay is sent right behind it (ws/arslan.py: history, the journaled frames, the jobs, then `approvals.pending_cards`), in one burst;
 *  there is no frame that ends it. */
export const REPLAY_SETTLE_MS = 3_000;
/** How long the request that asks the server which cards wait is given. `request` has no timeout of its own, and one that never answered would leave
 *  a dead card on screen until its own expiry: past this it counts as a failure, and the fallback applies. */
export const REPLAY_ASK_TIMEOUT_MS = 10_000;
/** The cards that are replayed to a socket that connects: the shared ones, which `approvals.pending_cards` lists. A proposal to enrol a machine is never
 *  registered there, and a capability card is the asking window's own. */
const REPLAYED = new Set(["propose_run_command", "propose_workspace_write", "propose_schedule", "propose_action"]);
/** After a `history` frame: the shared cards that were on screen, which the replay has not listed (yet). Nothing is waiting when there were none. */
let _replay: { stale: Set<string>; timer: ReturnType<typeof setTimeout>; giveUp: ReturnType<typeof setTimeout>; due: boolean; failed: boolean } | null = null;
function _stopReplay() {
  if (_replay) { clearTimeout(_replay.timer); clearTimeout(_replay.giveUp); }
  _replay = null;
}
/** A socket has (re)connected: the shared cards on screen are at stake. One whose `card_resolved` went missing while the socket was down is not listed
 *  by the replay and would stay as a dead "1 / 2" entry (an answer to it is swallowed) until its own expiry. But a replay that does not list a card does
 *  not say it is gone: a window's own card is private until the server sees its old socket close, and is never replayed, though the server still waits on
 *  it. So the window asks the server which cards wait (GET /approvals/pending: private and shared, none that is done) and drops the stale ones it does
 *  not list — exactly, and at once. The timer is only the fallback when that request fails (or is not answered in `REPLAY_ASK_TIMEOUT_MS`): then the
 *  cards the replay did not list go when it is up (at once, if its time has passed already).
 *  Never before: a card the replay does list is never taken away and brought back, and a card it brings after all, late, is added again like any other. */
function _beginReplay(get: GetState, set: SetState) {
  _stopReplay();
  const s = get();
  const stale = new Set([...s.pendingCommands, ...s.pendingWorkspaceWrites, ...s.pendingSchedules, ...s.pendingActions].map((c) => c.callId));
  if (!stale.size) return;
  /** Drop the stale cards that are not in `waiting` (the server's list), from the four lists. */
  const drop = (mine: NonNullable<typeof _replay>, waiting?: Set<string>) => {
    const now = get();
    const gone = (c: { callId: string }) => mine.stale.has(c.callId) && !waiting?.has(c.callId);
    if (![...now.pendingCommands, ...now.pendingWorkspaceWrites, ...now.pendingSchedules, ...now.pendingActions].some(gone)) return;
    const kept = <T extends { callId: string }>(list: T[]) => list.filter((c) => !gone(c));
    // They left with no end known here (resolved while the socket was down): no longer waiting, and no folded row.
    useCardRecords.getState().gone([...now.pendingCommands, ...now.pendingWorkspaceWrites, ...now.pendingSchedules, ...now.pendingActions]
      .filter(gone).map((c) => c.callId));
    set({ pendingCommands: kept(now.pendingCommands), pendingWorkspaceWrites: kept(now.pendingWorkspaceWrites),
          pendingSchedules: kept(now.pendingSchedules), pendingActions: kept(now.pendingActions) });
  };
  const asking = new AbortController();
  /** The request failed, was not answered in time, or answered no list: what the replay did not list goes when its time is up (now, if it is). */
  const fail = () => {
    if (_replay !== mine) return;
    mine.failed = true;
    if (mine.due) { _replay = null; drop(mine); }
  };
  const mine: NonNullable<typeof _replay> = {
    stale, due: false, failed: false,
    timer: setTimeout(() => {
      if (_replay !== mine) return;
      mine.due = true;                                  // the replay is over; what it did not list goes if the server cannot say better
      if (mine.failed) { _replay = null; drop(mine); }
    }, REPLAY_SETTLE_MS),
    giveUp: setTimeout(() => { asking.abort(); fail(); }, REPLAY_ASK_TIMEOUT_MS),
  };
  _replay = mine;
  // (An answer that is no list throws below, and is a failure like any other.)
  void request<{ call_id?: unknown }[]>("/approvals/pending", { signal: asking.signal }).then((rows) => {
    if (_replay !== mine) return;                       // another reconnect, a new conversation, a new store or the time given came first
    const waiting = new Set(rows.flatMap((r) => (typeof r?.call_id === "string" ? [r.call_id] : [])));
    _stopReplay();                                      // exact: no timer left to fire
    drop(mine, waiting);
  }).catch(fail);
}

const JOB_TOOLS = new Set(["start_background_work", "background_status", "stop_background_work"]);

let _undoOffPushes = 0;

function initialData() {
  return {
    items: [] as ArslanThreadItem[],
    undoOffPush: null as { n: number; undoOff: boolean } | null,
    streaming: false,
    streamingText: "",
    streamingDrafts: [] as EarlierDraft[],
    streamSource: null as "arslan" | null,
    error: null as string | null,
    errorTranslations: null as RuntimeErrorTranslations | null,
    errorCall: null as ModelCall | null,
    errorMessage: undefined as ArslanState["errorMessage"],
    sent: [] as Sent[],
    lastMessageId: 0,
    pending: false,
    activitySteps: [] as ToolStep[],
    pendingCommands: [] as PendingCommand[],
    jobs: {} as Record<string, JobCard>,
    pendingEnrollNodes: [] as PendingEnrollNode[],
    pendingWorkspaceWrites: [] as PendingWorkspaceWrite[],
    pendingCapabilities: [] as PendingCapability[],
    pendingSchedules: [] as PendingSchedule[],
    pendingActions: [] as PendingAction[],
    cardApply: {} as Record<string, CardApply>,
    epoch: 0,
    thinking: false,
    workStartedAt: null as number | null,
    lastFrameAt: null as number | null,
    stalled: false,
    lastStepAt: null as number | null,
    queued: false,
    inserted: false,
    cardExpired: false,
    cardExpiredKind: null as "ask" | "enroll" | null,
    activeRunId: null as number | null,
    turnAbortedSeq: 0,
    turnBegan: null as number | null,
    goalDrafting: null as { runId: number | null } | null,
    unfinishedCommands: {} as Record<number, UnfinishedCommand[]>,
    taskState: null as import("../api/tasks").TaskFrame | null,
    taskSequences: {} as Record<string, number>,
  };
}

type SetState = (partial: Partial<ArslanState>) => void;

// L7-5h: the frames after which `/goal` is no longer drafting.
const DRAFT_OVER = new Set(["stream_chunk", "stream_end", "run_cancelled", "error", "message"]);
type GetState = () => ArslanState;

function makeActions(set: SetState, get: GetState) {
  return {
    // Turn start also arms the stall watchdog (lastFrameAt baseline) so a
    // dispatch that never produces a single frame still times out into 「已中断」.
    // A message sent while a reply is still streaming (0.1.59: it waits its turn) keeps that reply's timer.
    setThinking: (v: boolean) =>
      set(v ? { thinking: true, workStartedAt: runningSince(get()), lastFrameAt: Date.now(), lastStepAt: Date.now(),
        stalled: false } : { thinking: false }),

    // attachments = session-only display echo (image thumbnails via object-URL, doc chips);
    // never persisted — history-restored items simply won't carry them.
    addUserMessage: (content: string, attachments?: MessageAttachment[], clientId?: string) => {
      const item = nextClientId();
      set({
        items: [...get().items, { id: item, kind: "message", role: "user", content, ...(attachments?.length ? { attachments } : {}) }],
        ...(clientId ? { sent: [...get().sent, { id: clientId, text: content, item }] } : {}),
        pending: true,
        cardExpired: false,               // the user is back: the "waiting for you" line has done its job
        cardExpiredKind: null,
        workStartedAt: runningSince(get()),
        lastFrameAt: Date.now(),
        lastStepAt: Date.now(),
        stalled: false,
      });
    },

    /** The message just added waits for a connection and its history (`ReconnectingSocket.send` said false). */
    lastSentAheadOfHistory: () => {
      const items = get().items;
      const at = items.map((it) => it.kind === "message" && it.role === "user").lastIndexOf(true);
      set({ items: items.map((it, i) => (i === at ? { ...it, aheadOfHistory: true } : it)) });
    },

    markClarifyAnswered: (itemId: number) =>
      set({
        items: get().items.map((it) =>
          it.id === itemId && it.clarifyOptions && !it.clarifyOptions.answered
            ? { ...it, clarifyOptions: { ...it.clarifyOptions, answered: true } }
            : it),
      }),
    setSandboxCardState: (cardId: string, state: SandboxCardItem["state"]) =>
      set({
        items: get().items.map((it) =>
          it.sandboxCard?.cardId === cardId ? { ...it, sandboxCard: { ...it.sandboxCard, state } } : it),
      }),
    clearPendingCommand: (callId: string) => set({ pendingCommands: get().pendingCommands.filter((c) => c.callId !== callId) }),
    clearPendingEnrollNode: (callId: string) => set({ pendingEnrollNodes: get().pendingEnrollNodes.filter((c) => c.callId !== callId), ..._dropApply(get(), [callId]) }),
    clearPendingWorkspaceWrite: (callId: string) => set({ pendingWorkspaceWrites: get().pendingWorkspaceWrites.filter((c) => c.callId !== callId) }),
    clearPendingSchedule: (callId: string) => set({ pendingSchedules: get().pendingSchedules.filter((c) => c.callId !== callId) }),
    clearPendingCapability: (callId: string) => set({ pendingCapabilities: get().pendingCapabilities.filter((c) => c.callId !== callId) }),
    clearPendingAction: (callId: string) => set({ pendingActions: get().pendingActions.filter((c) => c.callId !== callId) }),
    beginCardApply: (callId: string) => set({ cardApply: { ...get().cardApply, [callId]: { busy: true } } }),
    endCardApply: (callId: string, outcome = {}) => {
      const entry = get().cardApply[callId];
      if (!entry) return false;                                                        // its card is gone: nothing to keep
      if (entry.hidden) {                                                              // no card to come back to: let go, and tell the caller to say how it ended
        set(_dropApply(get(), [callId]));
        return true;
      }
      set({ cardApply: { ...get().cardApply, [callId]: { busy: false, ...outcome } } });
      return false;
    },
    hideCard: (callId: string) => {
      const s = get();
      const entry = s.cardApply[callId];
      if (!entry?.busy || entry.hidden) return;                                        // only an apply in flight can be hidden
      set({
        pendingEnrollNodes: s.pendingEnrollNodes.filter((c) => c.callId !== callId),
        cardApply: { ...s.cardApply, [callId]: { ...entry, hidden: true } },
      });
    },
    addCardNote: (text: string) => {
      if (text) set({ items: [...get().items, { id: nextClientId(), kind: "system", role: "arslan", content: text }] });
    },
    expireCard: (callId: string) => {
      const s = get();
      if (_shows(s, callId)) { set({ ..._withoutCard(s, callId), ..._ranOut(s, callId) }); recordCardEnd(callId, "expired"); }
    },
    dismissCardExpired: () => set({ cardExpired: false, cardExpiredKind: null }),
    clearError: () => set({ error: null, errorTranslations: null, errorCall: null, errorMessage: undefined }),

    // Clear all conversation state so the incoming `history` frame for the new
    // conversation_id repopulates from scratch with no stale carry-over.
    resetForNewConversation: () => {
      _stopReplay();
      // The cards on screen leave with the conversation (a replay brings back what still waits): none of them waits at a step now.
      const s = get();
      useCardRecords.getState().gone(CARD_LISTS.flatMap((k) => s[k].map((c) => c.callId)));
      set({ ...initialData(), epoch: get().epoch + 1 });
    },

    checkStall: () => {
      const s = get();
      // "Active" = any runtime-frame-driven working flag. Message text NEVER
      // counts (A1 invariant) — an idle store can never stall.
      const active = s.thinking || s.streaming || s.pending;
      if (!active) {
        if (s.stalled) set({ stalled: false });
        return;
      }
      if (!s.stalled && s.lastFrameAt != null && Date.now() - s.lastFrameAt > STALL_MS) {
        set({ stalled: true });
      }
    },

    handleFrame: (frame: ArslanServerMessage) => {
      const state = get();
      // Another run's end is not this turn's, nor one of an idle chat.
      if (frame.type === "run_cancelled" && (state.activeRunId != null ? state.activeRunId !== frame.run_id : !state.streaming)) return;
      // Every incoming frame proves the server is alive: refresh the watchdog
      // baseline and un-stall. stream_end/error additionally clear the activity
      // flags below, ending the turn entirely. 0.1.59: the server's "working" beat
      // (every 15 s of a turn) is alive but not a step — it never resets lastStepAt. Nor does a background job's card or
      // progress: it isn't this turn's.
      const now = Date.now();
      // A background job's steps and its result (`task_id`, `job_id`: the job's) are not the chat's turn: its card shows
      // them. In a sub-session's own window its jobs are the turns.
      const { task_id: task, job_id: result } = frame as { task_id?: string; job_id?: string };
      const job = state.jobs[task ?? result ?? ""];
      const aside = job != null && !job.ownTurn;
      // When it happened, on this window's clock. What a reload or a reconnect brings back (the running turn's frames, its
      // cards) says how long ago that was; an age, not a time, so a clock that differs from the Mac's changes nothing.
      const at = now - ((frame as { age_ms?: number }).age_ms ?? 0);
      // The replay lists a card by proposing it again: it is no longer at stake (see _beginReplay).
      if (_replay && REPLAYED.has(frame.type)) _replay.stale.delete((frame as { call_id?: string }).call_id ?? "");
      set(frame.type === "working" || frame.type === "queued" || frame.type === "job_update" || aside
        || (frame as { background?: boolean }).background
        ? { lastFrameAt: now, stalled: false }
        : { lastFrameAt: now, lastStepAt: Math.max(state.lastStepAt ?? 0, at), stalled: false });   // an old card is no step back
      // Clear thinking on the first frame that signals Arslan is responding with
      // real content or a card. Otherwise thinking persists and clears in
      // stream_chunk (first real token) or on card frames below.
      // NOTE: "stream_start" is intentionally excluded — it starts streaming but
      // delivers no content yet. Slow models (e.g. Gemini 2.5 Pro) have a long
      // delay between stream_start and the first token, so we keep the thinking
      // indicator alive until stream_chunk (first real content) clears it.
      // K2b: fact_saved is not here: facts are looked for after the turn and may arrive during the next one.
      const RESPONDING_TYPES = new Set(["message", "error", "propose_run_command", "propose_enroll_node", "propose_workspace_write", "propose_schedule", "propose_capability", "clarify_options"]);
      if (aside && (frame.type === "tool_call" || frame.type === "tool_result" || frame.type === "note")) return;
      if (RESPONDING_TYPES.has(frame.type) && !aside) {
        set({ thinking: false });
      }
      // L7-5h: the draft is over once the turn answers, ends or is stopped.
      if (state.goalDrafting && DRAFT_OVER.has(frame.type)) set({ goalDrafting: null });
      // Maps a server row (history row or `message` frame — same field names,
      // `spawn_id` optional) to a renderable thread item.
      const rowToItem = (row: {
        message_id: number;
        role: string;
        content: string;
        spawn_id?: number | null;
        run_id?: number | null;
        job_outcome?: JobOutcome | null;
        source?: string | null;
        background_end?: BackgroundEnd;
        process?: ProcessSummary;
        files?: StoredArtifact[];
        pictures?: StoredArtifact[];
        opened_pages?: OpenedPage[];
        attached?: AttachedFile[];
        pasted?: PastedPicture[];
        turn_failed?: ArslanThreadItem["turnFailed"];
      }): ArslanThreadItem => {
        // C7c-5c: migration 0103 turned the old experts' `spawn_summary` rows into plain `arslan` replies.
        const reply = row.role === "arslan";
        return {
          id: row.message_id,
          kind: "message",
          role: reply ? "arslan" : "user",
          content: row.content,
          runId: row.run_id ?? undefined,
          ...(row.process && reply ? { processSummary: row.process } : {}),
          ...(row.files?.length && reply ? { files: row.files } : {}),
          ...(row.pictures?.length && reply ? { pictures: row.pictures } : {}),
          ...(row.opened_pages?.length && reply ? { openedPages: row.opened_pages } : {}),
          // 0.1.42: a background job's result keeps its label across reloads.
          ...(row.job_outcome ? { jobId: `message-${row.message_id}`, jobOutcome: row.job_outcome } : {}),
          ...(row.role === "user" && row.source === "phone" ? { fromPhone: true } : {}),
          ...(row.role === "user" && row.attached?.length ? { attached: row.attached } : {}),
          ...(row.role === "user" && row.pasted?.length ? { pasted: row.pasted } : {}),
          ...(row.turn_failed ? { turnFailed: row.turn_failed } : {}),
          // 0110: a background command's end is one quiet line, also after a reload.
          ...(row.background_end && reply ? { backgroundEnd: row.background_end } : {}),
        };
      };
      switch (frame.type) {
        case "task_state":
          if ((state.taskSequences[frame.task_id] ?? -1) >= frame.sequence) break;
          set({ taskState: frame, taskSequences: { ...state.taskSequences, [frame.task_id]: frame.sequence } });
          break;
        case "history": {
          const items: ArslanThreadItem[] = withStopped(frame.messages, rowToItem, (cut) => ({
            id: nextClientId(), kind: "message", role: "arslan", content: cut.text, runId: cut.run_id, cancelled: cutBy(cut.by),
            ...(cut.cut ? { textCut: true } : {}),
            ...(cut.process ? { processSummary: cut.process } : {}),
            ...(cut.files?.length ? { files: cut.files } : {}),
            ...(cut.pictures?.length ? { pictures: cut.pictures } : {}),
          }));
          const turnBegan = items[items.length - 1]?.id ?? 0;
          const lastId = items.reduce((max, it) => (it.id > max ? it.id : max), 0);
          // A reconnect replays history; the live job cards are not in it.
          items.push(...state.items.filter((it) => it.kind === "job"));
          // Nor is what was sent while there was no connection: it goes out now. When its turn, or one that still runs, began: its frames say.
          const ahead = state.items.filter((it) => it.aheadOfHistory).map(({ aheadOfHistory: _, ...it }) => it);
          items.push(...ahead);
          const waits = ahead.length > 0;
          // 0.1.59: history is the truth; a run still in flight is rebuilt by the replay that
          // follows it (run_in_progress + its journal). A live stream left over from before the
          // socket dropped — a replay cut by a second drop — used to survive here as a frozen
          // half copy of the answer plus a "working" row whose timer never stopped.
          set({
            items, turnBegan, lastMessageId: lastId, activitySteps: [], activeRunId: null, goalDrafting: null, unfinishedCommands: {},
            streaming: false, streamingText: "", streamingDrafts: [], thinking: waits, workStartedAt: null,
            lastStepAt: null, queued: false, inserted: false, streamSource: null,
          });
          _beginReplay(get, set);
          break;
        }
        case "message": {
          const item = rowToItem(frame);
          if (frame.job_id) { item.jobId = frame.job_id; item.jobOutcome = frame.outcome ?? null; }
          set({
            items: [...state.items, item],
            lastMessageId: Math.max(state.lastMessageId, frame.message_id),
          });
          break;
        }
        case "job_update": {
          const card: JobCard = {
            jobId: frame.job_id, goal: frame.goal, phase: frame.phase, step: frame.step,
            outcome: frame.outcome, detail: frame.detail, budget: frame.budget ?? null, criteria: frame.criteria,
            ...(frame.goal_state ? { goalState: frame.goal_state } : {}),   // L7-6: a goal's card only
            ...(frame.conversation_id?.startsWith("sub-") ? { ownTurn: true } : {}),
          };
          const known = state.items.some((it) => it.kind === "job" && it.jobId === frame.job_id);
          set({
            jobs: { ...state.jobs, [frame.job_id]: card },
            items: known ? state.items
              : [...state.items, { id: nextClientId(), kind: "job", role: "arslan", content: "", jobId: frame.job_id }],
            // Nothing else ends a sub-session's turn (a stopped one posts no message). A message that waits goes on waiting.
            ...(card.ownTurn && card.phase === "finished" && state.activeRunId == null && !state.streaming
              ? { activitySteps: [], ...(state.pending ? {} : { thinking: false, workStartedAt: null }) } : {}),
          });
          break;
        }
        case "goal_drafting":
          set({ goalDrafting: { runId: frame.run_id ?? null }, thinking: true,
                workStartedAt: state.workStartedAt ?? at, activeRunId: frame.run_id ?? state.activeRunId });
          break;
        case "unfinished_commands":
          set({ unfinishedCommands: { ...state.unfinishedCommands, [frame.run_id]: frame.commands } });
          break;
        case "run_in_progress":
          // S3-M2 reattach: the server announces an in-flight run right after the
          // history push, before replaying its journaled frames. Arm the stop
          // button (activeRunId) and revive the thinking pulse; create NO item —
          // the replayed stream_start/chunk frames rebuild the live view through
          // the existing cases below.
          set({
            thinking: true,
            workStartedAt: state.workStartedAt ?? at,
            activeRunId: frame.run_id,
          });
          break;
        case "stream_start": {
          // The turn's own message, which others may wait behind; else, or once a history replaced it, what is there last.
          const own = state.sent.find((it) => it.id === frame.answers)?.item;
          const began = state.items.find((it) => it.id === own) ?? state.items[state.items.length - 1];
          set({
            pending: false,
            streaming: true,
            streamingText: "", streamingDrafts: [],
            // 0.1.58 §1: a turn the window did not start (a fire, a reconnect) still gets its length.
            workStartedAt: state.workStartedAt ?? at,
            // C1c-2: every live stream is Arslan's own; no expert streams to the chat any more.
            streamSource: "arslan",
            // S3-M1: recorded runs carry their run id — the cancel target.
            activeRunId: frame.run_id ?? null,
            // A turn that `run_in_progress` announced began before what the window added to its history.
            ...(frame.run_id != null && frame.run_id === state.activeRunId ? {}
              : { turnBegan: began?.id ?? 0 }),
          });
          break;
        }
        case "stream_chunk":
          if (!state.streaming) break;
          // First real content arrived — clear thinking so the indicator hands
          // off seamlessly to the streaming bubble (no blank gap).
          set({ thinking: false, streamingText: state.streamingText + frame.content });
          break;
        case "stream_restart": {
          // K8a: a guard sent back a step's text that went out. The reply starts over from `keep` (earlier steps'
          // text, which stays); the rest is kept as a collapsed earlier draft. The stored message is the same.
          if (!state.streaming) break;
          const keep = frame.keep ?? "";
          const shown = state.streamingText;
          let draft = (shown.startsWith(keep) ? shown.slice(keep.length) : shown).trim();
          // #1128: a tool step's working text, taken back here, already went out as a note row in the steps (the
          // server sends the note before the restart); it stays there only, as after a reload, never also as a draft.
          // Matched on the note's own text: a line the host added after it (unverified links) stays a draft.
          const note = state.activitySteps.find((s) => s.kind === "note" && s.text && draft.startsWith(s.text));
          if (note?.text) draft = draft.slice(note.text.length).trim();
          set({ streamingText: keep,
                streamingDrafts: draft ? [...state.streamingDrafts, { label: frame.label, text: draft }]
                  : state.streamingDrafts });
          break;
        }
        case "stream_end": {
          if (state.inserted) set({ inserted: false });     // K9b: the turn it was added to has ended
          if (!state.streaming) break;
          // A stream can end without persisting a message: the server sends
          // message_id: null and no reply text. With nothing to show, just reset
          // the streaming state — appending an item would create a ghost entry
          // with a null id (duplicate React keys).
          const hasContent = state.streamingText.length > 0;
          const hasSteps = state.activitySteps.length > 0;
          if (frame.message_id == null && !hasContent && !hasSteps) {
            set({
              thinking: false,
              streaming: false,
              streamingText: "", streamingDrafts: [],
              streamSource: null,
              activitySteps: [],
              activeRunId: null,
            });
            break;
          }
          const item: ArslanThreadItem = {
            id: frame.message_id ?? nextClientId(),
            kind: "message",
            role: "arslan",
            content: state.streamingText,
            ...(state.streamingDrafts.length > 0 ? { drafts: state.streamingDrafts } : {}),
            runId: frame.temporary ? null : frame.run_id ?? state.activeRunId ?? null,
            toolSteps: state.activitySteps.length > 0 ? state.activitySteps : undefined,
            ...(state.workStartedAt ? { elapsedMs: Date.now() - state.workStartedAt } : {}),
            // S3-M3: the turn's usage rides the terminal stream_end frame — land it
            // on the created item so the bubble can render its usage chip.
            // (run_cancelled finalization deliberately never sets this.)
            ...(frame.usage ? { usage: frame.usage } : {}),
            ...(frame.opened_pages?.length ? { openedPages: frame.opened_pages } : {}),
            // 🔒 SECURITY: artifactHtml comes ONLY from the backend stream_end frame's
            // artifact (HX-2 HTML deliverable channel — sniffed/stored server-side),
            // NEVER from LLM message text. Same invariant as artifactSvg/Chart/Pptx.
            ...(frame.artifact?.kind === "html" && frame.artifact.content
              ? {
                  artifactHtml: {
                    // Empty title → the rendering HtmlDocCard falls back to its
                    // own i18n generic label (msg.html_doc). The store must not
                    // bake in a display string (stores stay i18n-free).
                    title: frame.artifact.title ?? "",
                    filename: frame.artifact.filename ?? "document.html",
                    content: frame.artifact.content,
                    complete: frame.artifact.complete ?? true,
                    bytes: frame.artifact.bytes ?? frame.artifact.content.length,
                  },
                }
              : {}),
          };
          // 0.1.59: a replayed stream_end for a message already shown adds no second copy.
          const shown = frame.message_id != null
            && state.items.some((it) => it.kind === "message" && it.id === frame.message_id);
          set({
            thinking: false,
            workStartedAt: null,
            items: shown ? state.items : [...state.items, item],
            streaming: false,
            streamingText: "", streamingDrafts: [],
            streamSource: null,
            lastMessageId:
              frame.message_id != null ? Math.max(state.lastMessageId, frame.message_id) : state.lastMessageId,
            activitySteps: [],
            activeRunId: null,
          });
          break;
        }
        case "run_cancelled": {
          // S3-M1: this run was cut short. What it had said and done stays, as a history brings it back (`turn_stopped`: the
          // server stores no message for it), unless that already did.
          const kept = !frame.erased && (state.streamingText.length > 0 || state.activitySteps.some((step) => step.kind !== "note"))
            && !state.items.some((it) => it.cancelled && it.runId === frame.run_id);
          const item: ArslanThreadItem = {
            id: frame.message_id ?? nextClientId(),
            kind: "message",
            role: "arslan",
            content: state.streamingText,
            runId: frame.run_id > 0 ? frame.run_id : null,          // a temporary conversation's has no record to open
            ...(state.streamingDrafts.length > 0 ? { drafts: state.streamingDrafts } : {}),
            // A step still open when the run stopped never finishes: it must not spin on the reply for ever.
            toolSteps: state.activitySteps.length > 0
              ? state.activitySteps.map((step) => (step.status === "running" ? { ...step, status: "error" as const } : step))
              : undefined,
            ...(state.workStartedAt ? { elapsedMs: Date.now() - state.workStartedAt } : {}),
            cancelled: cutBy(frame.by),
          };
          // Before a message sent meanwhile that waits for its own turn; one it read as it ran has its run.
          const from = turnStart(state);
          const next = from >= 0 ? state.items.findIndex((it, i) => i >= from && it.kind === "message"
            && it.role === "user" && it.runId !== frame.run_id) : -1;
          const at = next < 0 ? state.items.length : next;
          set({
            thinking: false,
            workStartedAt: null,
            pending: false,
            streaming: false,
            streamingText: "", streamingDrafts: [],
            streamSource: null,
            activitySteps: [],
            activeRunId: null,
            turnAbortedSeq: state.turnAbortedSeq + 1,
            inserted: false,               // K9b: the reply it was added to is gone
            ...(kept
              ? {
                  items: [...state.items.slice(0, at), item, ...state.items.slice(at)],
                  lastMessageId:
                    frame.message_id != null
                      ? Math.max(state.lastMessageId, frame.message_id)
                      : state.lastMessageId,
                }
              : {}),
          });
          break;
        }
        case "run_erased":
          set({ items: state.items.filter((it) => !(it.cancelled && it.runId != null && frame.run_ids.includes(it.runId))) });
          break;
        case "tool_call":
          set({
            activitySteps: [
              ...state.activitySteps,
              { tool: frame.tool, argsSummary: frame.args_summary, status: "running", startedAt: at,
                ...(typeof frame.call === "number" ? { call: frame.call } : {}),
                ...(typeof frame.why === "string" && frame.why ? { why: frame.why } : {}) },
            ],
          });
          break;
        case "note": {
          // 0.1.58 §1: Arslan's narration before its next tool call — a line between steps.
          const text = (frame.text ?? "").trim();
          if (text) set({ activitySteps: [...state.activitySteps, { kind: "note", tool: "", argsSummary: "", status: "ok", text }] });
          break;
        }
        case "tool_result": {
          // The loop is sequential per tool: resolve the most recent unresolved
          // step with the same tool name (v0.1.66: the step with the same call serial, when the frames carry one).
          const steps = [...state.activitySteps];
          const byCall = typeof frame.call === "number" && steps.some((s) => s.call === frame.call && s.status === "running");
          for (let i = steps.length - 1; i >= 0; i--) {
            if (steps[i].tool === frame.tool && steps[i].status === "running" && (!byCall || steps[i].call === frame.call)) {
              steps[i] = {
                ...steps[i],
                ...(frame.sandbox_denied ? { sandboxDenied: true } : {}),
                ...(frame.refused ? { refused: frame.refused } : {}),
                ...(typeof frame.exit_code === "number" ? { exitCode: frame.exit_code } : {}),
                ...(steps[i].startedAt ? { ms: at - steps[i].startedAt! } : {}),
                status: frame.ok ? "ok" : "error",
                resultSummary: frame.summary,
                ...(Array.isArray(frame.plan) ? { plan: frame.plan } : {}),
                ...(frame.pictures?.length ? { pictures: frame.pictures } : {}),
                // 0.1.58 §2: a file the step wrote rides as the singular `artifact` (kind "file",
                // write_file / edit_file); it was dropped here, so written files never showed.
                artifacts: [...(frame.artifacts ?? []), ...(frame.artifact?.kind === "file" ? [frame.artifact as StoredArtifact] : [])],
                // 🔒 SECURITY: artifactSvg / artifactChart / artifactPptx come ONLY from the backend
                // render_chart/render_deck tool_result frame's artifact, NEVER from LLM message text.
                ...(frame.artifact?.kind === "svg" ? { artifactSvg: frame.artifact.content } : {}),
                ...(frame.artifact?.kind === "echarts" ? { artifactChart: frame.artifact.spec } : {}),
                ...(frame.artifact?.kind === "pptx" ? { artifactPptx: {
                  filename: frame.artifact.filename ?? "deck.pptx",
                  bytesB64: frame.artifact.bytes_b64 ?? "",
                  slides: frame.artifact.slides ?? 0,
                } } : {}),
              };
              break;
            }
          }
          // 0.1.42: a successful start/status/stop of background work is shown by
          // the job card itself; only a failure stays in the tool trail.
          const shown = JOB_TOOLS.has(frame.tool)
            ? steps.filter((step) => !(step.tool === frame.tool && step.status === "ok")) : steps;
          set({ activitySteps: shown, thinking: true });
          break;
        }
        case "plan_proposed":
          set({
            items: [...state.items, { id: nextClientId(), kind: "plan", role: "arslan", content: frame.reason,
              planProposal: { projectId: frame.project_id, id: frame.proposal_id, diff: frame.diff, reason: frame.reason,
                cleared: frame.cleared } }],
          });
          break;
        case "permission_mode_changed":
          set({ undoOffPush: { n: ++_undoOffPushes, undoOff: frame.undo_off } });
          break;
        case "lesson_learned":
          set({
            items: [
              ...state.items,
              { id: nextClientId(), kind: "lesson", role: "arslan", content: frame.lesson.text,
                lesson: { id: frame.lesson.id, status: frame.lesson.status,
                  notInEffect: frame.lesson.not_in_effect ?? null } },
            ],
          });
          break;
        case "fact_saved":
        case "memory_proposed": {
          // D1 (0.1.55): everything remembered after one turn becomes ONE quiet line.
          // Facts arrive after the answer, back to back; a new item starts the next turn.
          // K2b: they are looked for after the turn, so the next message may be in by then. The
          // line goes under the reply its turn ended with (the frame's reply_message_id); without
          // one, or that reply not shown here, last.
          const fact = {
            content: frame.content, sensitive: frame.sensitive,
            entryId: frame.entry_id ?? null, version: frame.version ?? null,
            status: frame.type === "memory_proposed" ? "proposed" as const : "active" as const,
            ...(frame.type === "fact_saved" && frame.replaced ? { replaced: true } : {}),
            ...(frame.type === "fact_saved" && frame.out_of_view ? { outOfView: true } : {}),
            ...(frame.type === "fact_saved" && frame.taken_out ? { takenOut: true } : {}),
            // INB2: which proposal it waits as, and why, so the line asks about exactly that one.
            ...(frame.type === "memory_proposed" ? { proposalId: frame.proposal_id ?? null, reason: frame.reason ?? null,
              waitsBecause: (frame as { waits_because?: string | null }).waits_because ?? null } : {}),
          };
          const replyId = typeof frame.reply_message_id === "number" ? frame.reply_message_id : null;
          const reply = replyId == null ? -1
            : state.items.findIndex((it) => it.kind === "message" && it.role !== "user" && it.id === replyId);
          const items = [...state.items];
          const at = reply >= 0 ? reply + 1 : items.length;    // where this turn's line is, or goes
          const line = reply >= 0 ? items[at] : items[at - 1];
          if (line && line.kind === "fact" && (reply < 0 || line.replyMessageId === replyId)) {
            const facts = [...(line.facts ?? []), fact];
            items[items.indexOf(line)] = { ...line, facts, content: facts.map((f) => f.content).join(" · ") };
          } else {
            items.splice(at, 0, { id: nextClientId(), kind: "fact", role: "arslan", content: frame.content,
              sensitive: frame.sensitive, facts: [fact], replyMessageId: replyId });
          }
          set({ items });
          break;
        }
        case "clarify_options":
          // PA-3 structured clarification card: rendered as a thread ITEM (question +
          // one-click option buttons). A pick sends the label as a normal user_message
          // and markClarifyAnswered disables the card. 🔒 question/options come ONLY
          // from the backend clarify_options frame (validated/clamped 2-4 server-side),
          // NEVER from LLM message text.
          set({
            pending: false,
            items: [
              ...state.items,
              {
                id: nextClientId(),
                kind: "message",
                role: "arslan",
                content: frame.question,
                clarifyOptions: { question: frame.question, options: frame.options, answered: false },
              },
            ],
          });
          break;
        case "sandbox_card": {
          // SBX settings: a card in the chat for a command the sandbox stopped. One per card id (a replayed frame
          // adds none), and one certificate card open at a time. 🔒 From the backend frame only.
          const id = typeof frame.card_id === "string" ? frame.card_id : "";
          const lan = frame.kind === "lan_device";
          const addresses = Array.isArray(frame.addresses) ? frame.addresses.filter((a): a is string => typeof a === "string") : [];
          const open = (c?: SandboxCardItem) => c?.state === "open" && c.kind === "certificates";
          if (!id || (!lan && frame.kind !== "certificates") || (lan && !addresses.length)
              || state.items.some((it) => it.sandboxCard?.cardId === id)
              || (!lan && state.items.some((it) => open(it.sandboxCard)))) break;
          const card: SandboxCardItem = lan
            ? { cardId: id, kind: "lan_device", addresses, ...(typeof frame.host === "string" && frame.host ? { host: frame.host } : {}), state: "open" }
            : { cardId: id, kind: "certificates", state: "open" };
          set({ items: [...state.items, { id: nextClientId(), kind: "sandbox", role: "arslan", content: "", sandboxCard: card }] });
          break;
        }
        case "propose_run_command":
          set({ pendingCommands: _added(state.pendingCommands, { callId: frame.call_id, pretty: frame.pretty,
                                  reason: frame.reason || "",
                                  // Present only for P3b: this command runs on ANOTHER
                                  // machine, and the card has to lead with that.
                                  remoteHost: frame.remote_host || "",
                                  fingerprints: frame.fingerprints || [],
                                  background: frame.background === true,
                                  // 0.1.51 P3: the card is about leaving the sandbox.
                                  ...(frame.sandbox === "outside" ? { sandbox: frame.sandbox } : {}),
                                  // SMART-8: Arslan's reason for any command (its purpose line), and what the server decided
                                  // about it (the 「风险」 row): the rule it matched, the network, no sandbox around it.
                                  why: frame.why || "", rule: frame.rule || undefined,
                                  rules: Array.isArray(frame.rules) ? frame.rules.filter((r): r is string => typeof r === "string") : undefined,
                                  // LOOP1 d1: what it is for and touches, read by the server (card_purpose.summarize).
                                  summary: summaryOf(frame.summary, frame.pretty),
                                  unreadable: typeof frame.unreadable === "string" ? frame.unreadable : undefined,
                                  deleteMode: typeof frame.delete_mode === "string" ? frame.delete_mode : undefined,
                                  deleteTargets: Array.isArray(frame.delete_targets)
                                    ? frame.delete_targets.filter((x: unknown): x is string => typeof x === "string") : undefined,
                                  network: frame.network === true,
                                  unsandboxed: frame.unsandboxed === true,
                                  ..._cardV2(frame),
                                  ..._arrived(at) }) });
          _place(state, frame.call_id, frame);
          break;
        case "propose_enroll_node":
          // A proposal is journaled and replayed to a socket that re-attaches: one whose apply the person hid is not brought back (it would be a card
          // with a live button over an apply that goes on, and a second apply on the next click).
          if (state.cardApply[frame.call_id]?.hidden) break;
          set({ pendingEnrollNodes: _added(state.pendingEnrollNodes, { callId: frame.call_id, name: frame.name,
                                     host: frame.host, user: frame.user,
                                     fingerprints: frame.fingerprints || [], background: frame.background === true,
                                     ..._arrived(at) }) });
          _place(state, frame.call_id, frame);
          break;
        case "propose_schedule":
          set({ pendingSchedules: _added(state.pendingSchedules, { callId: frame.call_id, name: frame.name,
                                   when: frame.when, schedule: frame.schedule, prompt: frame.prompt, background: frame.background === true, ..._cardV2(frame),
                                   ..._arrived(at) }) });
          _place(state, frame.call_id, frame);
          break;
        case "propose_capability": {
          const { type: _t, call_id, ...card } = frame;
          void _t;
          set({ pendingCapabilities: _added(state.pendingCapabilities, { callId: call_id, ...card, ..._arrived(at) }) });
          _place(state, call_id, {});
          break;
        }
        case "capability_result":
          set({
            items: [...state.items, { id: nextClientId(), kind: "capability", role: "arslan", content: frame.name,
              capabilityResult: { state: frame.state, name: frame.name, tools: frame.tools, sourceId: frame.source_id,
                stage: frame.stage, code: frame.code, detail: frame.detail } }],
          });
          break;
        case "propose_action":
          set({ pendingActions: _added(state.pendingActions, { callId: frame.call_id, kind: frame.kind, target: frame.target, detail: frame.detail,
                                 background: frame.background === true, ..._cardV2(frame), ..._arrived(at) }) });
          _place(state, frame.call_id, frame);
          break;
        case "card_resolved": {
          // Whoever answered first (another window, the phone, the Inbox, the island, a message
          // typed here) decided; a copy still open here closes. Only the card with this call_id —
          // never another of its kind. 0.1.61 §A4: one that ran out says "waiting for you".
          const id = frame.call_id;
          set({ ..._withoutCard(state, id), ...(frame.outcome === "expired" && _shows(state, id) ? _ranOut(state, id) : {}) });
          if (frame.outcome === "approved" || frame.outcome === "declined" || frame.outcome === "expired") {
            recordCardEnd(id, frame.outcome, typeof frame.by === "string" ? { by: frame.by } : undefined, true);
          }
          announceProactiveChange();                 // #605 review F4: a card answered anywhere can clear what waits on you
          break;
        }
        case "propose_workspace_write":
          set({ pendingWorkspaceWrites: _added(state.pendingWorkspaceWrites, {
            callId: frame.call_id, workspace: frame.workspace,
            action: frame.action, path: frame.path, background: frame.background === true,
            ...(frame.no_undo === true ? { noUndo: true } : {}), ..._cardV2(frame),
            ..._arrived(at) }) });
          _place(state, frame.call_id, frame);
          break;
        case "error":
          set({
            error: frame.message,
            errorTranslations: runtimeErrorTranslations(frame.message_i18n),
            errorCall: frame.call ?? null,
            errorMessage: frame.answers === undefined ? undefined : state.sent.find((it) => it.id === frame.answers) ?? null,
            pending: false,
            streaming: false,
            streamingText: "", streamingDrafts: [],
            streamSource: null,
            activitySteps: [],
            activeRunId: null,
            turnAbortedSeq: state.turnAbortedSeq + 1,
            inserted: false,               // K9b: the reply it was added to ended
          });
          break;
        // 0.1.59: a long answer is not "Interrupted" — the beat above kept the watchdog quiet.
        case "working":
          break;
        // 0.1.59: this window's message waits for the conversation's current turn…
        case "queued":
          set({ queued: true });
          break;
        // …and its own turn has started now.
        case "dequeued":
          // K9b: added to the turn that is running — that turn goes on, timer and all.
          if (frame.inserted) {
            // That turn's run on it, as its history row has it: the oldest message sent since the turn began that has none.
            const from = turnStart(state);
            const read = state.items.findIndex((it, i) => i >= from && it.kind === "message" && it.role === "user" && it.runId == null);
            set({ queued: false, inserted: true, pending: false,        // no `stream_start` of its own will say so
              ...(from >= 0 && read >= 0 && state.activeRunId != null
                ? { items: state.items.map((it, i) => (i === read ? { ...it, runId: state.activeRunId } : it)) } : {}) });
            break;
          }
          set({ queued: false, thinking: true, workStartedAt: Date.now(), lastStepAt: Date.now() });
          break;
        default:
          break;
      }
    },
  };
}

export const useArslanStore = create<ArslanState>((set, get) => ({
  ...initialData(),
  ...makeActions(set, get),
}));

// Returns a full state object (data + actions) so it can be used with
// `setState(initialArslanState(), true)` without dropping the action methods.
export function initialArslanState(): ArslanState {
  _stopReplay();                       // a reset is a fresh store: no reconnect from before it is still settling
  return {
    ...initialData(),
    ...makeActions(
      (partial) => useArslanStore.setState(partial),
      () => useArslanStore.getState(),
    ),
  };
}
