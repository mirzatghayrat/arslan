import BrandMark from './BrandMark';
import HostRunResultButton from './HostRunResultButton';
import React, { useState, useRef, useEffect, useCallback, useMemo } from 'react';
import type { ImagePayload } from "../lib/imagePayload";
import {
  ArrowRight,
  CornerDownRight,
  X, Square,
  RadioTower,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import JobCard, { JobResultLabel } from './JobCard';
import { GoalChip, GoalDraftingChip } from './GoalCard';
import { BackgroundProcesses } from './BackgroundProcesses';
import RememberedLine from './RememberedLine';
import BackgroundEndLine from './BackgroundEndLine';
import CapabilityResultLine from './capabilities/CapabilityResultLine';
import PlanProposalCard from './projects/PlanProposalCard';
import SandboxCard from './SandboxCard';
import LearnedLine from "./LearnedLine";

import { formatUiTime } from '../lib/localeFormatting';
import { getIcon } from './iconMap';
import { Message, MessageAttachment, Spawn } from '../types';
import type { ProviderConfig, ProviderOption, ToolStep } from '../api/client.types';
import ConversationModelChip from './models/ConversationModelChip';
import { MODEL_CHANGED_EVENT, beginModelSave, isModelSaving, useModelSaving } from './models/useConversationModel';
import { conversationModelApi } from '../api/conversationModel';
import { withTimeout } from './models/ConversationModelChip';
import PermissionModePill from './modes/PermissionModePill';
import ModeStrip from './modes/ModeStrip';
import { usePermissionMode } from './modes/usePermissionMode';
import { lastSend, rememberSend } from '../lib/lastSend';
import { useProfileStore } from '../stores/profileStore';
import SFSymbol from './SFSymbol';
import { SpawnAvatar } from './SpawnAvatar';
import MessageBody, { HtmlDocCard } from './MessageBody';
import CopyButton from './CopyButton';
import LiveActivity, { turnWaitingSince } from './LiveActivity';
import ReplyArtifacts from './reply/ReplyArtifacts';
import ReplyFooter from './reply/ReplyFooter';
import TurnFailed from './reply/TurnFailed';
import { COMPOSER_INSERT_EVENT } from './workbench/Reader';
import SelectionBar from './SelectionBar';
import { MAIN_QUOTE_EVENT, addQuote, noteBroughtBack, takeBroughtBack, type MainQuote, type SendOpts } from '../lib/quote';
import { Dialog, Notice } from './kit';
import { useArslanStore } from '../stores/arslanStore';
import { chatTaskErrorKey } from './companion/errors';
import { runtimeErrorText } from '../lib/runtimeErrorText';
import { api } from '../api/client';
import { useSettingsStore } from '../stores/settingsStore';
import { clampEndpointSilenceMs } from '../api/adapters';
import NoModelHint from './NoModelHint';
import { readFirstTasks, clearFirstTasks, FIRST_TASKS_EVENT, type FirstTasks } from '../lib/firstRun';
import RunReplay from './RunReplay';
import PushToTalk from './PushToTalk';
import ConversationToggle from './ConversationToggle';
import { useConversationMode } from '../hooks/useConversationMode';
import { preferredVoiceLocale } from '../lib/speech';
import PastedPictures, { pastedPictures } from './PastedPictures';
import { useComposerAttach, AttachChips, AttachControl, SentAttachments, attachmentImages, attachmentDelivery, attachmentImageBudgetExceeded } from './ComposerAttach';
import { ComposerInput } from './ComposerInput';
import { composerDrafts, getAttachmentDraft, discardComposerDraft } from '../lib/composerDrafts';
import { rowsBeforeMessages, withRowsBefore } from './cards/placement';
import { useCardRecords } from '../stores/cardRecords';
import ClarifyOptionsCard from './ClarifyOptionsCard';

/** A message that renders as an Arslan reply with its footer row; the other Arslan entries return a card or a line. */
const hasReplyFooter = (m: Message) => m.sender === 'arslan' && !!m.process && m.id !== '__streaming__'
  && !(m.jobId || m.capabilityResult || m.planProposal || m.sandboxCard || m.learned || m.remembered || m.clarifyOptions);

/** Issue 1361: a learned line goes in the footer of its turn's reply: the last reply with a footer before it, with no message
 *  of yours in between. Keyed by that reply's id; a line with no such reply stays in its own place. */
export function learnedByReply(history: Message[]): Map<string, Message[]> {
  const byReply = new Map<string, Message[]>();
  let reply: string | null = null;
  for (const m of history) {
    if (m.sender === 'user') reply = null;
    else if (m.learned) { if (reply) byReply.set(reply, [...(byReply.get(reply) ?? []), m]); }
    else if (hasReplyFooter(m)) reply = m.id;
  }
  return byReply;
}

/** Issue 1361: the chat's one column (index.css .chat-column): messages and the composer share its edges. */
const COLUMN = 'chat-column';

/** S3-M1: muted "interrupted" line under a bubble whose run was cancelled
 *  mid-stream — same look as the stall indicator (⏸ + working.stalled, which
 *  reads 已中断/Interrupted in all locales). */
function RunCancelledMarker() {
  const { t } = useTranslation();
  return (
    <div data-testid="run-cancelled-marker" className="mt-2 text-[11px] font-mono text-danger/80 select-none">
      ⏸ {t('working.stalled')}
    </div>
  );
}

/** K8a (2026-11-03): text a reply showed and then replaced, because a check sent it back. Each is one quiet,
 *  collapsed line above the answer, labelled by the server in the language of the text it replaces. */
function EarlierDrafts({ drafts }: { drafts?: Message['drafts'] }) {
  if (!drafts?.length) return null;
  return (
    <div data-testid="earlier-drafts" className="mb-2 space-y-1">
      {drafts.map((draft, i) => (
        <details key={i} className="text-[11px] text-subtle-foreground">
          <summary className="cursor-pointer select-none">{draft.label}</summary>
          <div className="mt-1 pl-3 border-l border-border whitespace-pre-line opacity-80">{draft.text}</div>
        </details>
      ))}
    </div>
  );
}

/** FMT1 (0.1.64): every frame moves lastStepAt. Read in the chat, that rendered the whole history once per token. */
function TurnActivity({ steps, startedAt }: { steps: ToolStep[]; startedAt: number | null }) {
  const quietSince = useArslanStore((s) => s.lastStepAt);
  // v0.1.66 reply area (board Combined-1): a card this turn waits on turns the top row into "等你确认 · 已等 N 秒". A
  // background job's card is not this turn's.
  const waitingSince = useArslanStore(turnWaitingSince);
  const runId = useArslanStore((s) => s.activeRunId);
  return <LiveActivity steps={steps} startedAt={startedAt} quietSince={quietSince} waitingSince={waitingSince} runId={runId} />;
}

// Composer drafts by conversation — module scope so they outlive the component.

interface OrchestratorChatProps {
  chatHistory: Message[];
  setChatHistory: React.Dispatch<React.SetStateAction<Message[]>>;
  /** When provided, user prompts are sent via this callback (live WS) instead of the mock simulation.
   *  `display` echoes ALL attachments into the sent bubble (session-only); `context`/`names`
   *  carry only the text-bearing ones to the backend. */
  onSendMessage?: (text: string, attached?: { context: string; names: string[]; display?: MessageAttachment[]; images?: ImagePayload[] }, opts?: SendOpts) => void;
  /** Not read since C1c-2: its last use was the routing brief's @-mention chips. Dropping it touches every
   *  caller (App and the tests), so that is left to a follow-up. */
  spawns: Spawn[];
  currentStyle: 'quartz' | 'brutalist' | 'linear';
  setCurrentStyle: (style: 'quartz' | 'brutalist' | 'linear') => void;
  activeThread: any;
  /** True when at least one ProviderConfig exists. When false, a hint to configure a model is shown. */
  hasModel?: boolean;
  /** Navigate to the Settings screen. Used by the no-model hint. */
  onOpenSettings?: () => void;
  /** Saved model configs — drives the composer's model chip and its switcher. */
  providerConfigs?: ProviderConfig[];
  /** Provider catalog, for display labels in the switcher. */
  llmProviders?: ProviderOption[];
  /** Ids whose launch-time test is still running. */
  providerTestingIds?: Set<number>;
  /** Make the picked model the primary one. */
  onSelectModel?: (id: number) => void;
  /** The active conversation id. */
  conversationId?: string;
  /** INB5b: shown above the messages (what wasn't done while you were away) and after them (a stopped job's card), so both scroll
   *  with the conversation. Each renders nothing when there is nothing to show. */
  header?: React.ReactNode;
  footer?: React.ReactNode;
}

export default function OrchestratorChat({
  chatHistory,
  setChatHistory,
  onSendMessage,
  currentStyle,
  setCurrentStyle,
  activeThread,
  hasModel = true,
  onOpenSettings,
  providerConfigs,
  llmProviders,
  providerTestingIds,
  onSelectModel,
  conversationId,
  header,
  footer,
}: OrchestratorChatProps) {
  // SMART-3 (PR 696's review): every send goes through here and is remembered (typed, voice, a clarify answer), so a
  // retry on another model resends the newest message, never an older one.
  const sendMessage: OrchestratorChatProps['onSendMessage'] = onSendMessage
    ? (text, attached, opts) => {
        rememberSend(conversationId ?? 'main', text, attached);
        // SIDE-2 follow-up: a send holding a quote brought back from a side chat names it (PR 952's from_side_chat).
        const fromSideChat = takeBroughtBack(conversationId ?? 'main', text);
        if (fromSideChat) opts = { ...opts, fromSideChat };
        if (opts) onSendMessage(text, attached, opts); else onSendMessage(text, attached);
      }
    : undefined;
  const { t, i18n } = useTranslation();
  const settings = useSettingsStore((s) => s.settings);
  // What the recogniser should EXPECT to hear. Its own setting first, because
  // the language someone speaks is not the language their interface is in —
  // reading replies aloud already made that mistake once, giving an English
  // voice Chinese sentences.
  const voiceLocale = preferredVoiceLocale(settings?.voice_input_locale, settings?.language);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  // Which microphone control the composer shows. The setting is the user's
  // choice; the toggle below is per session — an app must not start
  // listening because a setting was flipped last week.
  const voiceMode = settings?.voice_mode === 'off' || settings?.voice_mode === 'conversation' ? settings.voice_mode : 'push_to_talk';
  const [conversationOn, setConversationOn] = useState(false);
  const conversation = useConversationMode({
    enabled: voiceMode === 'conversation' && conversationOn,
    locale: voiceLocale,
    silenceMs: clampEndpointSilenceMs(settings?.voice_endpoint_silence_ms),
    onFinal: (text) => { setVoiceError(null); sendMessage?.(text, undefined); },
    onError: (msg) => { setVoiceError(msg); setConversationOn(false); },
    // The helper is gone (it exited, or the shell lost it). The toggle is ours,
    // so put it back — a lit button over a dead session takes two presses to
    // restart, and the first one looks like it did nothing.
    onEnded: () => setConversationOn(false),
  });
  // 0.1.48: replies are spoken while a voice conversation is running, and only
  // then — the separate "read replies aloud" switch is gone. Talking to it is
  // the request to be talked back to; typing is not.
  const setVoice = useArslanStore((s) => s.setVoice);
  React.useEffect(() => {
    setVoice({ enabled: voiceMode === 'conversation' && conversationOn, lang: voiceLocale });
  }, [voiceMode, conversationOn, voiceLocale, setVoice]);
  // 0.1.42: with voice conversation on, a background job that finishes (or
  // stops to ask for a confirmation) gets ONE spoken line. The confirmation
  // itself is still a click in the window — speech never approves anything.
  const jobNotice = useArslanStore((s) => s.jobNotice);
  const speakLine = useArslanStore((s) => s.speakLine);
  const spokenSeq = React.useRef(jobNotice?.seq ?? 0);
  React.useEffect(() => {
    if (!jobNotice || jobNotice.seq <= spokenSeq.current) return;
    spokenSeq.current = jobNotice.seq;
    if (!(voiceMode === 'conversation' && conversationOn)) return;
    const goal = jobNotice.goal.length > 60 ? `${jobNotice.goal.slice(0, 60)}…` : jobNotice.goal;
    speakLine(jobNotice.kind === 'needs_approval'
      ? t('jobs.spokenApproval')
      : t('jobs.spokenFinished', { goal, outcome: t(`jobs.outcome.${jobNotice.outcome ?? 'partial'}`) }), voiceLocale);
  }, [jobNotice, voiceMode, conversationOn, speakLine, t, voiceLocale]);
  const micControl = voiceMode === 'push_to_talk' ? (
    <PushToTalk
      locale={voiceLocale}
      onPartial={(text) => { setVoiceError(null); setInputValue(text); }}
      onFinal={(text) => setInputValue(text)}
      onError={(msg) => setVoiceError(msg)}
    />
  ) : voiceMode === 'conversation' ? (
    <ConversationToggle
      active={conversationOn}
      phase={conversation.phase}
      partial={conversation.partial}
      onToggle={() => setConversationOn((v) => !v)}
    />
  ) : null;
  // Real capability display names (key → name) for equipped-capability chips.
  // Client-side user display name for the greeting + own-message sender label.
  const displayName = useProfileStore((s) => s.displayName);
  const thinking = useArslanStore((s) => (s as any).thinking as boolean);
  const liveSteps = useArslanStore((s) => (s as any).activitySteps as ToolStep[]);
  // 0.1.58 §1: the latest finished Arslan reply keeps its footer row visible; older ones on hover.
  const lastReplyId = [...chatHistory].reverse().find((m) => m.sender === 'arslan' && !m.backgroundEnd && m.id !== '__streaming__')?.id;
  const learnedAt = useMemo(() => learnedByReply(chatHistory), [chatHistory]);
  const learnedInFooter = useMemo(() => new Set([...learnedAt.values()].flat().map((m) => m.id)), [learnedAt]);
  // Issue 1369: a card answered at the end of the conversation keeps its folded row in the turn it was answered in.
  const cardRecords = useCardRecords((s) => s.records);
  const cardRowsBefore = useMemo(() => rowsBeforeMessages(chatHistory, cardRecords, conversationId), [chatHistory, cardRecords, conversationId]);
  const liveStreaming = useArslanStore((s) => (s as any).streaming as boolean);
  const workStartedAt = useArslanStore((s) => (s as any).workStartedAt as number | null);
  const queued = useArslanStore((s) => s.queued);
  const inserted = useArslanStore((s) => s.inserted);
  // HX-4/A1: stall watchdog — while a turn is active (runtime-frame flags only,
  // never message text), tick checkStall() so a turn whose frames stop arriving
  // for >90s renders a static 「已中断」 instead of an infinite pulse. Any new
  // frame un-stalls (handled in the store).
  const pendingSend = useArslanStore((s) => s.pending);
  const stalled = useArslanStore((s) => s.stalled);
  // S3-M1: the in-flight recorded run's id (spawn dispatches only) — the cancel
  // target for the composer stop button. Null ⇒ nothing cancellable ⇒ no button.
  const activeRunId = useArslanStore((s) => s.activeRunId);
  // Latch after a stop click so a second click can't double-POST; a new run
  // (activeRunId change, including → null on stream_end/run_cancelled) resets it.
  const [stopPending, setStopPending] = useState(false);
  useEffect(() => { setStopPending(false); }, [activeRunId]);
  const handleStopRun = () => {
    if (activeRunId == null || stopPending) return;
    setStopPending(true);
    // Fire-and-forget (one-shot action convention): the authoritative outcome
    // arrives as a run_cancelled frame; on failure re-enable so the user can retry.
    api.cancelRun(activeRunId).catch((err) => {
      console.error(`[cancelRun] failed for run ${activeRunId}`, err);
      setStopPending(false);
    });
  };
  const turnActive = thinking || liveStreaming || pendingSend;
  useEffect(() => {
    if (!turnActive) return;
    const iv = setInterval(() => useArslanStore.getState().checkStall(), 5_000);
    return () => clearInterval(iv);
  }, [turnActive]);
  const llmError = useArslanStore((s) => s.error);
  const llmErrorTranslations = useArslanStore((s) => s.errorTranslations);
  const clearLlmError = useArslanStore((s) => s.clearError);
  const llmErrorCall = useArslanStore((s) => s.errorCall);
  // SMART-3: when the chat's own model failed, another configured model to offer (a different provider first, since
  // a balance or key problem is the provider's).
  const switchTo = llmErrorCall?.role === 'chat'
    ? (providerConfigs ?? []).find((c) => c.provider !== llmErrorCall.provider)
      ?? (providerConfigs ?? []).find((c) => c.model !== llmErrorCall.model)
    : undefined;
  const switching = useRef(false);
  const announceModel = (id: string, choice: { config_id: number; model: string } | null) =>
    window.dispatchEvent(new CustomEvent(MODEL_CHANGED_EVENT, { detail: {
      conversationId: id, choice: choice ? { configId: choice.config_id, model: choice.model } : null } }));
  const switchAndRetry = async () => {
    if (!switchTo || switching.current) return;    // a second click while the first is saving does nothing (PR 696's review)
    switching.current = true;
    const id = conversationId ?? 'main';
    const epoch = useArslanStore.getState().epoch;
    const done = beginModelSave(id);
    try {
      // A save that never answers gives up like the chip's; if it lands later, the chips ask the server again.
      const r = await withTimeout(conversationModelApi.set(id, switchTo.id, switchTo.model), () => {
        void conversationModelApi.get(id).then((g) => announceModel(id, g.choice)).catch(() => {});
      });
      announceModel(id, r.choice);
    } catch {
      return;          // the error stays, and nothing is sent on a model the server didn't store
    } finally {
      done();
      switching.current = false;
    }
    if (useArslanStore.getState().epoch !== epoch) return;   // the user moved to another conversation meanwhile
    clearLlmError();
    // The last send as it was, attachments included (an image the first model refused must reach this one). With
    // none remembered (after a reload) the text goes back in the composer rather than going out without them.
    // Only when it is the newest user message: an unrecorded newer send must not lose out to an older one.
    const last = [...chatHistory].reverse().find((m) => m.sender === 'user');
    const sent = lastSend(id);
    if (sent && sendMessage && (!last || sent.text === last.text)) {
      sendMessage(sent.text, sent.attached);
      return;
    }
    if (last) setInputValue(last.text);
  };
  // Draft survives unmount. The composer used to hold its text in plain
  // component state, so switching to Settings (say, to fix an API key) and
  // back destroyed whatever was typed — reported from the first packaged
  // install, where that round-trip is the very first thing a new user does.
  // Module-level map keyed by conversation: deliberately NOT localStorage
  // (drafts are session-scoped, and persisting every keystroke to disk buys
  // nothing) and NOT a re-render source (read once on mount).
  const draftKey = conversationId ?? 'main';
  const savingModel = useModelSaving(conversationId ?? 'main');
  // S5a: one mode state for whichever composer shows (the empty conversation's or the thread's).
  const permissionMode = usePermissionMode(conversationId ?? 'main');
  const temporary = activeThread?.temporary === true;
  const [inputValue, _setInputValue] = useState(() => temporary ? '' : composerDrafts.get(draftKey) ?? '');
  const setInputValue = useCallback((v: string) => {
    if (!temporary) composerDrafts.set(draftKey, v);
    _setInputValue(v);
  }, [draftKey, temporary]);
  useEffect(() => {
    if (temporary) discardComposerDraft(draftKey);
    return () => { if (temporary) discardComposerDraft(draftKey); };
  }, [draftKey, temporary]);
  // 0.1.58 §2: "加进对话" from the reader or the 文件 tab appends a file's path to the composer.
  const inputRef = useRef(inputValue);
  inputRef.current = inputValue;
  useEffect(() => {
    const insert = (e: Event) => {
      const text = (e as CustomEvent<string>).detail;
      if (typeof text !== 'string' || !text) return;
      setInputValue(inputRef.current ? `${inputRef.current} ${text}` : text);
    };
    window.addEventListener(COMPOSER_INSERT_EVENT, insert);
    return () => window.removeEventListener(COMPOSER_INSERT_EVENT, insert);
  }, [setInputValue]);
  // SIDE-2: "Reply" and a side chat's "Bring back to main" put a quote here. Nothing is sent: the user decides (card, rule 1).
  useEffect(() => {
    const quote = (e: Event) => {
      const { text, from } = ((e as CustomEvent<MainQuote>).detail ?? {}) as Partial<MainQuote>;
      if (typeof text !== 'string' || !text.trim()) return;
      setInputValue(addQuote(inputRef.current, text));
      if (from) noteBroughtBack(draftKey, text, from);
      const box = (document.getElementById('chat-message-input') ?? document.getElementById('landing-message-input')) as HTMLTextAreaElement | null;
      box?.focus();
    };
    window.addEventListener(MAIN_QUOTE_EVENT, quote);
    return () => window.removeEventListener(MAIN_QUOTE_EVENT, quote);
  }, [setInputValue, draftKey]);
  const attach = useComposerAttach(() => {}, false, {
    allowUrlExtraction: !temporary,
    draft: temporary ? undefined : getAttachmentDraft(draftKey),
  });
  const attachments = attach.attachments;

  const [replayRunId, setReplayRunId] = useState<number | null>(null);

  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  const lastTopRef = useRef(0);
  const shownCardRef = useRef<HTMLElement | null>(null);

  // When user scrolls up, release the stick. When they scroll back near the bottom, re-engage. Far from the bottom without a move up
  // is something that grew after our own scroll, whose event comes a frame late: that is no reason to let go.
  const handleScrollContainerScroll = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) stickToBottomRef.current = true;
    else if (el.scrollTop < lastTopRef.current) stickToBottomRef.current = false;
    lastTopRef.current = el.scrollTop;
  };

  // Scroll container to bottom instantly (reliable during streaming). A card that waits and is taller than the view is shown from its
  // top, once: what it asks comes before its buttons, and from there the user scrolls.
  const scrollToBottom = () => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const card = el.querySelector<HTMLElement>('[data-waiting-card]');
    if (card && card !== shownCardRef.current && card.offsetHeight > el.clientHeight) {
      shownCardRef.current = card;
      el.scrollTop += card.getBoundingClientRect().top - el.getBoundingClientRect().top;
      stickToBottomRef.current = false;
    } else el.scrollTop = el.scrollHeight;
    lastTopRef.current = el.scrollTop;
  };

  // Observe the size of everything in the scroll container, also what comes later: a reply streams, and a card comes up, at its end.
  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      if (stickToBottomRef.current) scrollToBottom();
    });
    for (const child of el.children) ro.observe(child);
    const mo = new MutationObserver((changes) => {
      for (const change of changes) {
        for (const node of change.removedNodes) if (node instanceof Element) ro.unobserve(node);
        for (const node of change.addedNodes) if (node instanceof Element) ro.observe(node);
      }
    });
    mo.observe(el, { childList: true });
    return () => { ro.disconnect(); mo.disconnect(); };
  }, []);

  // When chatHistory gains a new user message (just sent), force stick to bottom.
  useEffect(() => {
    const last = chatHistory[chatHistory.length - 1];
    if (last?.sender === 'user') {
      stickToBottomRef.current = true;
      scrollToBottom();
    } else if (stickToBottomRef.current) {
      scrollToBottom();
    }
    // llmError: its notice sits in this scroller and changes no message, and SMART-3's way out of a failed model is in it.
  }, [chatHistory, llmError]);


  // 0.1.60: first things to try, from what the first run turned on — until the first message.
  const [firstTasks, setFirstTasks] = useState<FirstTasks | null>(readFirstTasks);
  useEffect(() => {
    const reread = () => setFirstTasks(readFirstTasks());
    window.addEventListener(FIRST_TASKS_EVENT, reread);
    return () => window.removeEventListener(FIRST_TASKS_EVENT, reread);
  }, []);
  const hideFirstTasks = () => { clearFirstTasks(); setFirstTasks(null); };
  const firstTaskKeys = firstTasks
    ? [...(firstTasks.folders ? ['tryFolders'] : []), ...(firstTasks.hands ? ['tryHands'] : []), 'tryWeb']
    : [];

  const handleSendMessage = (e: React.FormEvent) => {
    e.preventDefault();
    // PR 691's review (4): a model switch still being saved would race this turn; the send waits for it.
    if (!inputValue.trim() || attach.busy || isModelSaving(conversationId ?? 'main')) return;
    if (firstTasks) hideFirstTasks();
    if (attachmentImageBudgetExceeded(attachments)) {
      attach.setError(t("inputs.imageBudget"));
      return;
    }

    const text = inputValue.trim();
    setInputValue('');

    const { display, sources } = attachmentDelivery(attachments, t);
    const context = sources.map((a) => a.text).join("\n\n---\n\n");
    const names = sources.map((a) => a.name);
    // Every attachment (incl. OCR-none images) echoes into the sent bubble as a
    // thumbnail/chip. previewUrl is a session-only object-URL — kept alive by clearing
    // with { revokeUrls: false } below so the rendered message can still show it.
    // Images ride as real image blocks (vision round), separate from `context`
    // which is extracted TEXT. An image chip that failed preparation has no
    // payload; its limitation is instead carried in the text context.
    const images = attachmentImages(attachments);
    const clearAttachments = () => attach.clear({ revokeUrls: false });

    if (onSendMessage) {
      // Live WS path: delegate to parent's onSendMessage (store + WS send)
      // `images` is OMITTED when empty, not passed as []: a text-only send must
      // stay byte-identical to what it was before vision existed — the same
      // principle build_user_blocks applies on the server.
      const attached = context || display.length || images.length
        ? {
            context, names, display,
            ...(images.length ? { images: images as NonNullable<typeof images[number]>[] } : {}),
          }
        : undefined;
      sendMessage!(text, attached);
      clearAttachments();
      return;
    }

    clearAttachments();

    // Non-wired thread: append the user message only; no fabricated assistant reply.
    const userMsg: Message = {
      id: `msg-user-${Date.now()}`,
      sender: 'user',
      senderName: displayName.trim() || t('common.you'),
      senderAvatar: '🦁',
      text,
      timestamp: formatUiTime(Date.now(), i18n?.resolvedLanguage),
      ...(display.length ? { attachments: display } : {}),
    };
    setChatHistory(prev => [...prev, userMsg]);
  };

  // triggerPresetScenario and execSteps removed — preset buttons now pre-fill
  // the input box instead of auto-playing fabricated orchestration sequences.

  return (
    <div className="flex-1 min-w-0 @container flex flex-col h-full bg-background relative overflow-hidden">
      {/* Absolute Ambient Background Lights for Quartz Theme */}
      {currentStyle === 'quartz' && (
        <>
          <div className="absolute top-1/4 left-1/3 w-[30rem] h-[30rem] bg-primary/5 blur-[120px] rounded-full pointer-events-none -translate-x-1/2 -translate-y-1/2"></div>
          <div className="absolute bottom-1/4 right-0 w-[40rem] h-[40rem] bg-primary/[0.03] blur-[150px] rounded-full pointer-events-none translate-x-1/3 translate-y-1/3"></div>
        </>
      )}



      <div className="flex-1 min-w-0 flex overflow-hidden relative">
        <div className="flex-1 min-w-0 flex flex-col h-full overflow-hidden transition-all duration-300 relative w-full">
          {/* Scrollable Chat Area */}
          <div ref={scrollContainerRef} onScroll={handleScrollContainerScroll} className={`flex-1 overflow-y-auto py-6 space-y-6 ${COLUMN}`}>
        {header}
        {/* SIDE-2: the bar over a selection in a reply; a temporary conversation has no side chats (SIDE-1: 422). */}
        <SelectionBar conversationId={conversationId ?? 'main'} canBranch={!temporary && !!conversationId} />
        {chatHistory.length === 0 ? (
          <div className="min-h-full flex flex-col items-center justify-center text-center max-w-2xl mx-auto py-10 px-4 space-y-8 select-none">
            {/* Shared product typography; wraps safely with long display names. */}
            <div className="space-y-3 animate-fade-in">
              <div className="flex items-center justify-center gap-3">
                {/* Arslan mark */}
                <BrandMark alt="Arslan" className="w-11 h-11 object-contain select-none" draggable={false} data-brand-anchor="" />

                { /* Greeting */ }
                <h1 className="min-w-0 break-words text-2xl sm:text-3xl font-sans text-foreground tracking-tight font-medium leading-tight">
                  {(() => {
                    const hr = new Date().getHours();
                    const period = hr < 12 ? 'morning' : hr < 18 ? 'afternoon' : 'evening';
                    const greeting = t(`orchestrator.greeting_${period}`);
                    const name = displayName.trim();
                    return name
                      ? t('orchestrator.greeting_named', { greeting, name })
                      : greeting;
                  })()}
                </h1>
              </div>
            </div>

            {/* No-model hint — shown when zero ProviderConfigs are configured */}
            <NoModelHint hasModel={hasModel} onOpenSettings={onOpenSettings ?? (() => {})} />

            {/* 0.1.60: a click puts the text in the box — it never sends by itself. */}
            {firstTaskKeys.length > 0 && (
              <div role="group" aria-label={t('firstRun.tryLabel')} data-testid="first-tasks"
                className="w-full max-w-xl flex flex-wrap items-center justify-center gap-2 animate-fade-in">
                {firstTaskKeys.map((key) => (
                  <button key={key} type="button" data-testid={`first-task-${key}`}
                    onClick={() => { setInputValue(t(`firstRun.${key}`)); document.getElementById('landing-message-input')?.focus(); }}
                    className="h-8 px-3 rounded-full border border-border bg-surface text-[12px] text-foreground hover:border-primary/40 transition-colors">
                    {t(`firstRun.${key}`)}
                  </button>
                ))}
                <button type="button" data-testid="first-tasks-hide" aria-label={t('firstRun.tryHide')} title={t('firstRun.tryHide')}
                  onClick={hideFirstTasks}
                  className="h-8 w-8 rounded-full text-subtle-foreground hover:text-foreground flex items-center justify-center">
                  <X className="w-3.5 h-3.5" aria-hidden="true" />
                </button>
              </div>
            )}

            {/* Why the mode below says "(for now)". Only that: Start and the other notices belong to a running thread. */}
            {(permissionMode.state?.fallback || permissionMode.state?.ask_reason) && (
              <div className="w-full max-w-xl text-left"><ModeStrip pm={permissionMode} /></div>
            )}

            {/* Luxurious prompt input box resembling Claude's container design */}
            <div
              className={`relative w-full max-w-xl bg-surface border rounded-2xl p-4 flex flex-col space-y-3 focus-within:border-primary/60 focus-within:ring-1 focus-within:ring-ring/30 shadow-2xl transition-all ${attach.dragActive ? 'border-primary border-dashed' : 'border-border-strong'}`}
              {...attach.dndHandlers}
            >
              <AttachChips attachments={attachments} onRemove={attach.removeAt} />
              {/* SMART: both composers wrap and grow with what is typed, then scroll (ComposerInput). */}
              <ComposerInput
                id="landing-message-input"
                minRows={3}
                value={inputValue}
                onChange={(e) => { setInputValue(e.target.value); attach.onInputChange(e.target.value); }}
                onPaste={attach.onPaste}
                onSend={(e) => { if (inputValue.trim()) handleSendMessage(e); }}
                placeholder={t('orchestrator.placeholder_empty')}
                className="w-full bg-transparent text-sm text-foreground placeholder-subtle-foreground focus:outline-none resize-none px-2 pt-1 font-sans leading-relaxed min-h-[55px]"
              />

              {voiceError && (
                <p data-testid="voice-error" className="px-2 pb-1 text-[11px] text-danger font-sans">
                  {voiceError}
                </p>
              )}
              {/* Action options row */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/50 select-none">
                {/* Left group: attach control + model indicator */}
                <div className="flex flex-wrap items-center gap-2 min-w-0 flex-1">
                  <AttachControl busy={attach.busy} onPickFiles={attach.addFiles} />
                  {micControl}
                  {/* Which model is about to answer — and a way to change it.
                      This read `settings.llm_provider · settings.llm_model` until
                      now: two fields adapters.ts stopped mapping when the
                      multi-config list became the source of truth, so the chip
                      rendered a bare "·" forever. */}
                  {/* 0.1.58 §6: this conversation's model — any model of any provider. */}
                  <ConversationModelChip bare conversationId={conversationId ?? 'main'} configs={providerConfigs ?? []}
                    llmProviders={llmProviders ?? []} onSetDefault={(id) => onSelectModel?.(id)} onManage={onOpenSettings}
                    mode={<PermissionModePill bare pm={permissionMode} />} />
                </div>

                <button
                  type="button"
                  aria-label={t('chat.send')}
                  disabled={!inputValue.trim() || savingModel}
                  onClick={(e) => {
                    if (inputValue.trim()) {
                      handleSendMessage(e);
                    }
                  }}
                  className="shrink-0 h-8 w-8 bg-primary text-primary-foreground hover:bg-primary-hover disabled:bg-surface-raised/80 disabled:text-subtle-foreground rounded-full transition-all flex items-center justify-center ml-1"
                >
                  <ArrowRight className="w-4 h-4" />
                </button>
              </div>

              {attach.error && <Notice tone="error" testId="attach-error" className="mt-1">{attach.error}</Notice>}
              {attach.dragActive && (
                <div className="absolute inset-0 z-10 rounded-2xl flex items-center justify-center pointer-events-none bg-primary/[0.08] text-primary-text text-xs font-semibold">
                  {t('attach.drop_hint')}
                </div>
              )}
            </div>

            {/* Quick action pill suggestions inspired by Claude suggestions */}
            <div className="w-full max-w-xl text-center space-y-2">
              <span className="text-[10px] font-mono text-subtle-foreground uppercase tracking-widest block">{t('orchestrator.presets_label')}</span>
              <div className="flex flex-wrap gap-1.5 justify-center">
                {[
                  { icon: 'vuln-test', label: t('orchestrator.preset_code_audit'), prompt: "Research and summarize the latest developments in AI agent frameworks — compare key architectures, use cases, and tradeoffs." },
                  { icon: 'financial-res', label: t('orchestrator.preset_financial'), prompt: "Analyze publicly available data on a company or market sector and produce a structured research report with key metrics and outlook." },
                  { icon: 'seo-opt', label: t('orchestrator.preset_slogan'), prompt: "Write polished, on-brand copy for a product launch: tagline, three feature bullet points, and a call-to-action paragraph." },
                  { icon: 'web-search', label: t('orchestrator.preset_drive'), prompt: "Find the top trending AI and developer tool repositories on GitHub this week and summarize what each one does." }
                ].map((item, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => {
                      setInputValue(item.prompt);
                      document.getElementById('landing-message-input')?.focus();
                    }}
                    className="flex items-center gap-1.5 px-3 py-1.5 bg-surface/60 hover:bg-surface-raised border border-border/80 rounded-full text-[11px] text-muted-foreground hover:text-foreground transition-all cursor-pointer select-none font-sans"
                  >
                    {getIcon(item.icon, 'w-3.5 h-3.5')}
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          withRowsBefore(chatHistory, cardRowsBefore, chatHistory.map((msg, index) => {
            const isUser = msg.sender === 'user';
            const isArslan = msg.sender === 'arslan';
            const isSpawn = msg.sender === 'spawn';
            // A user bubble's pasted pictures and the text left around them, worked out once per bubble.
            const own = isUser ? pastedPictures(msg.text, msg.pasted) : null;

            // 0.1.42: a background job's live card sits where the job was started.
            if (msg.jobId) return <JobCard key={msg.id} jobId={msg.jobId} goalMode={settings?.goal_mode === 'true'}
              onSend={sendMessage ? (line) => sendMessage(line) : undefined} />;
            if (msg.backgroundEnd) return <BackgroundEndLine key={msg.id} end={msg.backgroundEnd} />;
            if (msg.capabilityResult) return <CapabilityResultLine key={msg.id} result={msg.capabilityResult} />;
            if (msg.planProposal) return <PlanProposalCard key={msg.id} projectId={msg.planProposal.projectId} proposal={msg.planProposal} />;
            if (msg.sandboxCard) return <SandboxCard key={msg.id} card={msg.sandboxCard} />;
            if (msg.learned) return learnedInFooter.has(msg.id) ? null : <div key={msg.id}><LearnedLine id={msg.learned.id}
              text={msg.text} status={msg.learned.status} notInEffect={msg.learned.notInEffect} /></div>;
            if (msg.remembered) return <RememberedLine key={msg.id} facts={msg.remembered} />;

            // PA-3 structured clarification card: Arslan needs the user to pick ONE of
            // 2-4 directions. Picking sends the option's LABEL as a normal user_message
            // over the same send path the composer uses, then flips the card to its
            // answered (disabled) state via the store — one click, one shot.
            if (msg.clarifyOptions) {
              const co = msg.clarifyOptions;
              return (
                <div key={msg.id} className="flex gap-3 items-start py-2">
                  <BrandMark alt="Arslan" className="w-7 h-7 object-contain select-none shrink-0 mt-0.5" draggable={false} />
                  <ClarifyOptionsCard
                    question={co.question}
                    options={co.options}
                    answered={co.answered}
                    onPick={(label) => {
                      useArslanStore.getState().markClarifyAnswered(Number(msg.id));
                      // fromClarify: answering Arslan's own question is not
                      // "moving on", so it must not implicitly decline the
                      // spawn invite sitting beside it.
                      sendMessage?.(label, undefined, { fromClarify: true });
                    }}
                  />
                </div>
              );
            }

            // Quartz Theme Rendering
            if (currentStyle === 'quartz') {
              return (
                <div
                  key={msg.id}
                  className={`flex gap-4 ${isUser ? 'justify-end' : ''}`}
                >
                  {/* Avatar left (for system) */}
                  {!isUser && (
                    <div className="flex flex-col items-center select-none">
                      <div className="relative">
                        {isArslan ? (
                          <BrandMark alt="Arslan" className="w-9 h-9 object-contain select-none" draggable={false} />
                        ) : (
                          <SpawnAvatar seed={msg.senderName} size={36} />
                        )}
                        <span className={`absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full border border-background ${
                          isArslan ? 'bg-success' : 'bg-primary'
                        }`} />
                      </div>
                      <span className="text-[9px] text-subtle-foreground font-mono mt-1 font-semibold">{msg.timestamp}</span>
                    </div>
                  )}

                  {/* Message Bubble */}
                  <div className={`space-y-3 min-w-0 ${isUser ? 'order-1 max-w-[68%]' : 'max-w-2xl'}`}>
                    {/* Sender label name (non-user only) */}
                    {!isUser && (
                      <div className="flex items-center gap-1.5 select-none">
                        <span className="text-[11px] font-semibold text-muted-foreground">{msg.senderName}</span>
                        {!isArslan && (
                          <div className="flex items-center gap-1">
                            <span className="text-[9px] bg-primary/10 text-primary-text px-2 py-0.5 rounded font-mono uppercase tracking-wider font-semibold">
                              {t('ui.expert')}
                            </span>
                          </div>
                        )}
                      </div>
                    )}

                    {/* Styled Bubble Body */}
                    <div data-reply-id={isArslan ? msg.id : undefined} className={`min-w-0 px-4 py-3 text-[12.5px] leading-relaxed relative ${
                      isUser
                        ? 'bg-fill border border-border rounded-[12px_12px_4px_12px] text-foreground text-left'
                        : isArslan
                        ? 'bg-surface/80 backdrop-blur border border-border-strong text-foreground rounded-2xl rounded-tl-none shadow-sm shadow-black/40'
                        : 'bg-background/90 backdrop-blur border border-primary/15 text-foreground rounded-2xl rounded-tl-none'
                    }`}>
                      {/* Message Content */}
                      {isUser
                        ? <>
                            <SentAttachments attachments={msg.attachments} />
                            <PastedPictures pictures={own?.pictures ?? []} />
                            <p className="whitespace-pre-line font-sans leading-relaxed [overflow-wrap:anywhere]">{own?.text ?? msg.text}</p>
                          </>
                        : <><EarlierDrafts drafts={msg.drafts} /><MessageBody text={msg.text} streaming={msg.id === '__streaming__'} hasMessageActions={isSpawn && !!msg.spawnId} footerActions={isArslan} className="text-[12.5px] leading-relaxed font-sans [&>*:first-child]:mt-0 [&>*:last-child]:mb-0" /></>
                      }
                      {msg.cancelled && <RunCancelledMarker />}
{msg.resultOfJob && <JobResultLabel outcome={msg.jobOutcome} />}
                      {(isArslan || isSpawn) && <ReplyArtifacts activity={msg.toolActivity} files={msg.files} pictures={msg.pictures} />}
{hasReplyFooter(msg) && <ReplyFooter text={msg.text} process={msg.process!} latest={msg.id === lastReplyId} onReplay={setReplayRunId} learned={learnedAt.get(msg.id)} />}

                      {/* Routed Indicator - specifically asked in prompt */}
                      {msg.routedTo && (
                        <div className="mt-3.5 pt-3 border-t border-border/50 flex items-center gap-2.5 text-[11px] font-mono bg-surface/50 p-2 rounded-lg border border-border-strong">
                          <div className="w-2 h-2 rounded-full bg-subtle-foreground" />
                          <div className="flex items-center gap-1 text-muted-foreground">
                            <span>{t('ui.routedTo')}</span>
                            <span className="text-primary-text font-semibold flex items-center gap-0.5">
                              <CornerDownRight className="w-3 h-3 inline-block" />
                              {msg.routedTo.spawnName}
                            </span>
                          </div>
                        </div>
                      )}
                    </div>

                    {/* 🔒 HTML deliverable card — artifactHtml comes ONLY from the backend
                        stream_end frame's kind:"html" artifact (HX-2), never LLM text.
                        Keep the card's own copy button here: the message row copies the
                        SUMMARY (display_content), not the source — without card-copy the
                        source would be un-copyable. (hasMessageActions only suppresses
                        card-copy on the salvage path, where row copy == card copy.) */}
                    {msg.artifactHtml && (
                      <HtmlDocCard html={msg.artifactHtml.content} title={msg.artifactHtml.title || undefined}
                                   filename={msg.artifactHtml.filename} bytes={msg.artifactHtml.bytes}
                                   truncated={!msg.artifactHtml.complete} />
                    )}

                    {/* 0.1.48: an old expert message keeps copy + its run; the expert actions went with the experts. */}
                    {isSpawn && msg.spawnId && (
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <CopyButton text={msg.text} className="flex items-center gap-1 px-2 py-1 text-subtle-foreground hover:text-primary-text text-[11px] rounded-md hover:bg-primary/10 transition-all select-none" />
                        <HostRunResultButton runId={msg.runId} onOpen={setReplayRunId} />
                      </div>
                    )}
                  </div>

                  {/* Timestamp for user bubble (right-aligned, no avatar needed — position conveys identity) */}
                  {isUser && (
                    <div className="flex flex-col items-end select-none mt-1">
                      {msg.fromPhone && <RemoteChip label={t('chat.fromPhone')} />}
                      <span className="text-[9px] text-subtle-foreground font-mono font-semibold">{msg.timestamp}</span>
                    </div>
                  )}
                </div>
              );
            }

            // Brutalist Theme Rendering (High-contrast, terminal-like blocks, retro orange elements)
            if (currentStyle === 'brutalist') {
              if (isUser) {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="min-w-0 max-w-[68%] border border-border bg-fill p-3 font-mono text-[12px] text-foreground text-left" style={{ borderRadius: '12px 12px 4px 12px' }}>
                      <SentAttachments attachments={msg.attachments} />
                      <PastedPictures pictures={own?.pictures ?? []} />
                      <p className="whitespace-pre-line leading-relaxed [overflow-wrap:anywhere]">{own?.text ?? msg.text}</p>
                      {msg.fromPhone && <div className="mt-1.5 flex justify-end"><RemoteChip label={t('chat.fromPhone')} /></div>}
                      <div className="text-[9px] text-subtle-foreground mt-2 text-right">{msg.timestamp}</div>
                    </div>
                  </div>
                );
              }
              return (
                <div
                  key={msg.id}
                  data-reply-id={isArslan ? msg.id : undefined}
                  className={`border-2 border-primary/60 p-4 font-mono text-[12px] bg-background shadow-[4px_4px_0px_var(--color-primary)] relative`}
                >
                  {/* Sender Headers */}
                  <div className="flex items-center justify-between pb-2 border-b border-dashed border-border select-none mb-3">
                    <div className="flex items-center gap-2">
                      <span className="text-primary-text font-bold flex items-center gap-1.5">
                        [<SFSymbol nameOrEmoji={msg.senderAvatar} className="w-3.5 h-3.5 inline-block" />] {msg.senderName.toUpperCase()}
                      </span>
                      <span className="text-[10px] px-2 py-0.5 bg-primary/20 text-primary-text">
                        {t(msg.sender === 'user' ? 'common.you' : msg.sender === 'arslan' ? 'app.name' : 'ui.expert')}
                      </span>
                    </div>
                    <span className="text-subtle-foreground text-[10px]">{msg.timestamp}</span>
                  </div>

                  {isUser
                    ? <p className="whitespace-pre-line text-muted-foreground font-mono leading-relaxed [overflow-wrap:anywhere]">{msg.text}</p>
                    : <><EarlierDrafts drafts={msg.drafts} /><MessageBody text={msg.text} streaming={msg.id === '__streaming__'} hasMessageActions={isSpawn && !!msg.spawnId} footerActions={isArslan} className="text-muted-foreground font-sans leading-relaxed [&>*:first-child]:mt-0 [&>*:last-child]:mb-0" /></>
                  }
                  {msg.cancelled && <RunCancelledMarker />}
{msg.resultOfJob && <JobResultLabel outcome={msg.jobOutcome} />}
                  {(isArslan || isSpawn) && <ReplyArtifacts activity={msg.toolActivity} files={msg.files} pictures={msg.pictures} />}
{hasReplyFooter(msg) && <ReplyFooter text={msg.text} process={msg.process!} latest={msg.id === lastReplyId} onReplay={setReplayRunId} learned={learnedAt.get(msg.id)} />}

                  {/* Routed branch block */}
                  {msg.routedTo && (
                    <div className="mt-3 p-2 bg-primary/5 border-2 border-primary text-[11px] text-primary-text uppercase font-bold flex items-center gap-1.5 shadow-[2px_2px_0px_black]">
                      <span>{t('ui.delegate', { name: msg.routedTo.spawnName })}</span>
                    </div>
                  )}

                  {/* 🔒 HTML deliverable card — backend stream_end kind:"html" artifact only (HX-2). */}
                  {msg.artifactHtml && (
                    <div className="mt-4">
                      <HtmlDocCard html={msg.artifactHtml.content} title={msg.artifactHtml.title || undefined}
                                   filename={msg.artifactHtml.filename} bytes={msg.artifactHtml.bytes}
                                   truncated={!msg.artifactHtml.complete} hasMessageActions />
                    </div>
                  )}

                  {/* 0.1.48: an old expert message keeps copy + its run; the expert actions went with the experts. */}
                  {isSpawn && msg.spawnId && (
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <CopyButton text={msg.text} className="flex items-center gap-1 px-2 py-1 text-subtle-foreground hover:text-primary-text text-[11px] rounded-md hover:bg-primary/10 transition-all select-none" />
                      <HostRunResultButton runId={msg.runId} onOpen={setReplayRunId} />
                    </div>
                  )}
                </div>
              );
            }

            // Linear Minimal Theme Rendering (Sleek layout, precise margins, subtle borders, thin colors)
            if (currentStyle === 'linear') {
              if (isUser) {
                return (
                  <div key={msg.id} className="flex justify-end text-[12px]">
                    <div className="min-w-0 max-w-[68%]">
                      <div
                        className="min-w-0 px-4 py-2.5 text-foreground text-[12.5px] leading-relaxed font-sans"
                        // 0.1.55: theme tokens (the white hairline vanished in the light theme).
                        style={{ background: 'var(--fill)', border: '1px solid var(--border)', borderRadius: '12px 12px 4px 12px' }}
                      >
                        <SentAttachments attachments={msg.attachments} />
                        <PastedPictures pictures={own?.pictures ?? []} />
                        <span className="block whitespace-pre-line [overflow-wrap:anywhere]">{own?.text ?? msg.text}</span>
                      </div>
                      {msg.fromPhone && <div className="mt-1 flex justify-end"><RemoteChip label={t('chat.fromPhone')} /></div>}
                      <div className="text-[9px] text-subtle-foreground font-mono mt-1 text-right select-none">{msg.timestamp}</div>
                    </div>
                  </div>
                );
              }

              return (
                <div key={msg.id} data-reply data-reply-id={isArslan ? msg.id : undefined} className="group/reply text-[12px] space-y-2">
                  {/* Sender Metadata Row */}
                  <div className="flex items-center gap-2 select-none text-[11px]">
                    {isArslan
                      ? <BrandMark alt="Arslan" className="w-5 h-5 object-contain select-none" draggable={false} />
                      : isUser
                      ? <span className="text-subtle-foreground flex items-center justify-center"><SFSymbol nameOrEmoji={msg.senderAvatar} className="w-3.5 h-3.5" /></span>
                      : <SpawnAvatar seed={msg.senderName} size={18} />}
                    <span className="font-bold text-foreground">{msg.senderName}</span>
                    <span className="text-subtle-foreground font-mono">•</span>
                    <span className="text-subtle-foreground font-mono">{msg.timestamp}</span>
                    {!isArslan && !isUser && (
                      <span className="text-[9px] bg-background text-primary-text px-2 py-0.5 rounded font-mono uppercase">
                        {t('ui.expert')}
                      </span>
                    )}
                  </div>

                  {/* Body Content */}
                  <EarlierDrafts drafts={msg.drafts} />
                  <MessageBody text={msg.text} streaming={msg.id === '__streaming__'} hasMessageActions={isSpawn && !!msg.spawnId} footerActions={isArslan} className="text-foreground font-sans leading-relaxed text-[12.5px] [&>*:first-child]:mt-0 [&>*:last-child]:mb-0" />
                  {msg.cancelled && <RunCancelledMarker />}
                  {msg.resultOfJob && <JobResultLabel outcome={msg.jobOutcome} />}
                  {(isArslan || isSpawn) && <ReplyArtifacts activity={msg.toolActivity} files={msg.files} pictures={msg.pictures} />}
{hasReplyFooter(msg) && <ReplyFooter text={msg.text} process={msg.process!} latest={msg.id === lastReplyId} onReplay={setReplayRunId} learned={learnedAt.get(msg.id)} />}

                  {/* Linear clean route badge */}
                  {msg.routedTo && (
                    <div className="text-[10px] text-subtle-foreground font-mono flex items-center gap-1.5">
                      <span className="text-subtle-foreground">→ {t('ui.routedTo')}</span>
                      <span className="text-primary-text hover:underline font-bold select-none cursor-pointer">
                        {msg.routedTo.spawnName}
                      </span>
                    </div>
                  )}

                  {/* 🔒 HTML deliverable card — backend stream_end kind:"html" artifact only (HX-2). */}
                  {msg.artifactHtml && (
                    <div className="pt-2">
                      <HtmlDocCard html={msg.artifactHtml.content} title={msg.artifactHtml.title || undefined}
                                   filename={msg.artifactHtml.filename} bytes={msg.artifactHtml.bytes}
                                   truncated={!msg.artifactHtml.complete} hasMessageActions />
                    </div>
                  )}

                  {/* 0.1.48: an old expert message keeps copy + its run; the expert actions went with the experts. */}
                  {isSpawn && msg.spawnId && (
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <CopyButton text={msg.text} className="flex items-center gap-1 px-2 py-1 text-subtle-foreground hover:text-primary-text text-[11px] rounded-md hover:bg-primary/10 transition-all select-none" />
                      <HostRunResultButton runId={msg.runId} onOpen={setReplayRunId} />
                    </div>
                  )}
                </div>
              );
            }

            return null;
          }).map((node, index) => {
            // Under the message whose turn failed (or a restart cut short). The error of the turn that just ended is in the
            // notice at the end, with the way out: never both. That turn's message is the last one, or only messages it read
            // as it ran follow it.
            const { id, turnFailed } = chatHistory[index];
            return turnFailed && !(llmError && chatHistory.slice(index + 1).every((m) => m.sender === 'user' && m.runId != null))
              ? <React.Fragment key={id}>{node}<TurnFailed failure={turnFailed} /></React.Fragment> : node;
          }))
        )}
        {footer}
        {/* LLM error banner: shown when the backend emits an error frame (e.g. LLM timeout, auth failure) */}
        {llmError && (() => {
          // 0.1.44: a task-status code (a check to make, a budget used up…) is not a
          // failure; it gets its own neutral title instead of "This turn failed" (TurnFailed, after a reopen, reads the same).
          const taskKey = chatTaskErrorKey(llmError);
          // 0.1.55: the kit's Notice — warn for a task status, error for a model failure.
          return (
          <div className="flex gap-3 items-start py-2 select-none" data-testid="chat-error" data-kind={taskKey ? 'task' : 'model'}>
            <BrandMark alt="Arslan" className="w-7 h-7 object-contain select-none shrink-0 mt-0.5" draggable={false} />
            <Notice className="max-w-2xl flex-1" tone={taskKey ? 'warn' : 'error'} testId="chat-error-notice"
              title={t(taskKey ? 'ui.needsYourCheck' : 'ui.turnFailed')}
              action={<button onClick={clearLlmError} aria-label={t('errors.dismiss')}
                className="shrink-0 self-start rounded p-0.5 text-muted-foreground hover:text-foreground"><X className="h-3 w-3" /></button>}>
              <span className={`break-words ${taskKey ? '' : 'font-mono text-[12px]'}`}>
                {taskKey ? t(taskKey) : runtimeErrorText(llmError, llmErrorTranslations, i18n?.resolvedLanguage)}</span>
              {/* SMART-3: which call failed, and the way out. */}
              {!taskKey && llmErrorCall && (
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[12px]">
                  <span data-testid="chat-error-call" className="text-muted-foreground">
                    {t(`ui.errorRole_${['chat', 'vision'].includes(llmErrorCall.role) ? llmErrorCall.role : 'helper'}`)}: {llmErrorCall.provider} · {llmErrorCall.model}
                  </span>
                  {llmErrorCall.role === 'chat' && switchTo && (
                    <button type="button" data-testid="chat-error-switch" onClick={() => void switchAndRetry()} disabled={savingModel}
                      className="rounded-md bg-fill px-2 py-1 font-medium text-foreground hover:bg-fill-strong">
                      {t('ui.errorSwitchRetry', { model: `${switchTo.label} · ${switchTo.model}` })}</button>
                  )}
                  {llmErrorCall.role !== 'chat' && onOpenSettings && (
                    <button type="button" data-testid="chat-error-settings" onClick={onOpenSettings}
                      className="rounded-md bg-fill px-2 py-1 font-medium text-foreground hover:bg-fill-strong">
                      {t('ui.errorOpenSettings')}</button>
                  )}
                </div>
              )}
            </Notice>
          </div>
          );
        })()}
        {/* Thinking indicator: shown from send until first real content chunk.
            We no longer gate on !streaming because stream_start begins streaming
            with empty text (slow models like Gemini 2.5 Pro have a long delay
            before the first token). thinking stays true until stream_chunk clears
            it, so the dots show through the blank gap. */}
        {(thinking || liveStreaming) && (
          <div className="flex gap-3 items-start py-2 select-none">
            <BrandMark alt="Arslan" className="w-7 h-7 object-contain select-none shrink-0" draggable={false} />
            {/* LiveActivity carries its own motion (✳ pulse + per-step spinner) — the old
                bouncing-dots trio beside it was redundant noise (user-flagged). */}
            {/* 0.1.58 §1: no box — the steps sit where the reply will be. */}
            {/* All the width there is: a card in it (`kit/AskCard`) takes its own from here, never the other way round. */}
            <div className="min-w-0 flex-1 py-1">
              {stalled ? (
                /* HX-4/A1: >90s without any runtime frame — everything goes still.
                   Static muted marker, no spinner/pulse/scramble. */
                <span data-testid="stalled-indicator" className="text-[11px] font-mono text-danger/80 select-none">
                  ⏸ {t('working.stalled')}
                </span>
              ) : (
                <TurnActivity steps={liveSteps} startedAt={workStartedAt} />
              )}
            </div>
          </div>
        )}
        {/* 0.1.59: a message sent while a reply runs waits its turn — said, not lost. */}
        {queued && (
          <p className="pl-10 text-[11px] text-muted-foreground select-none" data-testid="queued-notice">
            {t('working.queued')}</p>
        )}
        {/* 0.1.63 K9b: …or it was added to the reply that is running, which reads it at its next step. */}
        {inserted && !queued && (
          <p className="pl-10 text-[11px] text-muted-foreground select-none" data-testid="inserted-notice">
            {t('working.inserted')}</p>
        )}

      </div>

      {/* Input Message Form Panel */}
      {chatHistory.length > 0 && (
        <footer className={`py-4 border-t border-border bg-background/80 backdrop-blur shrink-0 z-10 select-none ${COLUMN}`}>
          <ModeStrip pm={permissionMode} />
          <form onSubmit={handleSendMessage}>
            <div
              className={`composer-box${attach.dragActive ? ' composer-box--drop' : ''}`}
              {...attach.dndHandlers}
            >
              <GoalChip />
              <GoalDraftingChip />
              <AttachChips attachments={attachments} onRemove={attach.removeAt} />
              <ComposerInput
                id="chat-message-input"
                autoComplete="off"
                value={inputValue}
                onChange={(e) => { setInputValue(e.target.value); attach.onInputChange(e.target.value); }}
                onPaste={attach.onPaste}
                onSend={handleSendMessage}
                placeholder={t('orchestrator.placeholder_chat')}
                className="block w-full bg-transparent text-xs text-foreground placeholder-subtle-foreground focus:outline-none resize-none font-sans leading-relaxed px-1 py-1.5"
              />
              <div className="composer-row flex-wrap gap-2">
                {/* Wrapped upwards: in a narrow window the "N running" chip takes a line of its own when a command starts,
                    and it must not push the mode button, with its menu open, under a press aimed at another mode. */}
                <div data-testid="composer-input-tools" className="flex flex-wrap-reverse items-center gap-2 min-w-0 flex-1">
                  <AttachControl busy={attach.busy} onPickFiles={attach.addFiles} />
                  {micControl}
                  {/* 0.1.58 §6: the model picker sits under EVERY composer, not only the empty one. */}
                  <ConversationModelChip bare conversationId={conversationId ?? 'main'} configs={providerConfigs ?? []}
                    llmProviders={llmProviders ?? []} onSetDefault={(id) => onSelectModel?.(id)} onManage={onOpenSettings}
                    mode={<PermissionModePill bare pm={permissionMode} />} />
                  <BackgroundProcesses conversationId={conversationId ?? 'main'} />
                </div>
                {/* Right-side action group: composer-row is space-between, so stop
                    must share a wrapper with send to sit NEXT to it (not centered). */}
                <div className="flex shrink-0 items-center gap-1.5">
                  {/* S3-M1 stop button: only while a recorded run is in flight
                      (activeRunId set from stream_start). Renders NEXT to send —
                      the send button's disabled-while-active behavior is untouched. */}
                  {activeRunId != null && (
                    <button
                      type="button"
                      data-testid="stop-run-button"
                      title={t('chat.stopRun')}
                      aria-label={t('chat.stopRun')}
                      disabled={stopPending}
                      onClick={handleStopRun}
                      className="flex h-8 w-8 items-center justify-center bg-danger/15 text-danger hover:bg-danger/25 disabled:opacity-50 rounded-full transition-all"
                    >
                      <Square className="w-4 h-4" fill="currentColor" />
                    </button>
                  )}
                  <button
                    id="chat-send-submit"
                    type="submit"
                    disabled={!inputValue.trim() || savingModel}
                    className="flex h-8 w-8 items-center justify-center bg-primary text-primary-foreground hover:bg-primary-hover disabled:bg-surface-raised disabled:text-subtle-foreground disabled:opacity-50 font-bold uppercase rounded-full transition-all"
                  >
                    <ArrowRight className="w-4 h-4" />
                  </button>
                </div>
              </div>
              {attach.dragActive && <div className="composer-drop-hint">{t('attach.drop_hint')}</div>}
            </div>
            {attach.error && <div className="attach-error mt-1.5" role="alert">{attach.error}</div>}
          </form>
        </footer>
      )}
    </div>

  </div>

  {replayRunId != null && (
    // 0.1.55: the kit Dialog (role=dialog, aria-modal, esc, focus kept inside).
    <Dialog open bare width={960} title={t('replay.title', { defaultValue: 'Run' })} testId="run-replay-dialog"
      onClose={() => setReplayRunId(null)}>
      <RunReplay runId={replayRunId} onClose={() => setReplayRunId(null)} />
    </Dialog>
  )}
</div>
);
}

/** The Remote trace on a message the paired iPhone sent: visible, not a 9px footnote. */
function RemoteChip({ label }: { label: string }) {
  const { t } = useTranslation();
  return (
    <span data-testid="from-phone" className="inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary-text">
      <RadioTower size={11} aria-hidden />{t('sidebar.remote')} · {label}
    </span>
  );
}
