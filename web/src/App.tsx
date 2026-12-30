import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { CallStrip } from './call/CallWindow';
import { useCallSends } from './call/useCallSends';
import { OPEN_SECTION_EVENT, readOpenSection, type Section } from "./lib/sections";
import { ConfirmHost, ToastHost, toast as showToast } from "./components/kit";
import LookHost from "./components/look/LookHost";
import { useTranslation } from 'react-i18next';
import { DEFAULT_SETTINGS } from './data';
import { AttachedFile, Message, MessageAttachment, AppSettings } from './types';
import { useArslanStore } from './stores/arslanStore';
import { runLaunchTests } from './lib/launchTest';
import { useSettingsStore } from './stores/settingsStore';
import { useRegistryStore, useCapabilityLabel } from './stores/registryStore';
import { api } from './api/client';
import { restoreThreads, persistThreads, consumeFreshSessionFlag, mergeServerConversations, applyServerTitles } from './lib/sessionPersistence';
import { handOverTitles, withHeld, type HeldTitle } from './lib/handOverTitles';
import { planBoot, pruneEmptyThreads } from './lib/bootSession';
import { firstLiveThread } from './lib/threadLifecycle';
import { normalizeLanguage } from './lib/languages';
import { toUiSettings, toUiMessages } from './api/adapters';
import type { ArslanServerMessage, ProviderOption, ProviderConfig } from './api/client.types';
import { listProviderConfigs, testProviderConfig, setPrimaryProviderConfig, deleteConversation, ApiError } from './api/client';
import SubDeleteDialog, { type SubDeleteTarget } from './components/SubDeleteDialog';
import SubSessionBar from './components/SubSessionBar';
import { buildForest, busyBelow, descendants } from './lib/subTree';
import { useStreamingText } from './hooks/useStreamingText';
import { useWebSocket } from './hooks/useWebSocket';
import { useBackendStatus } from './hooks/useBackendStatus';
import Sidebar from './components/Sidebar';
import OrchestratorChat from './components/OrchestratorChat';
import { composerDrafts, discardComposerDraft } from './lib/composerDrafts';
import SettingsScreen from './components/SettingsScreen';
import Capabilities from './components/Capabilities';
import { ThemeApplier } from './components/ThemeApplier';
import ActivityView from './components/ActivityView';
import MemorySection from './components/companion/MemorySection';
import ProjectsSection from './components/companion/ProjectsSection';
import { projectsApi } from './api/projects';
import { companionApi, type Project } from './api/companion';
import { useActivityStore } from './stores/activityStore';
import { OPEN_ACTIVITY_RUN_EVENT } from './components/reply/ReplyFooter';
import { TURN_UNDONE_EVENT, showUndone, type TurnUndoneDetail } from './components/reply/UndoTurnSheet';
import { UndoResultHost } from './components/reply/UndoResult';
import FirstRunWizard from './components/FirstRunWizard';
import UpdatePill from './components/UpdatePill';
import Workbench from './components/workbench/Workbench';
import PanelButton from './components/background/PanelButton';
import { useRecency } from './stores/recencyStore';
import { useSidebar } from './stores/sidebarStore';
import { resolveSection, type SettingsSectionId } from './components/settings/sectionRegistry';
import { getFirstRunSeen, setFirstRunSeen, firstRunShouldShow, restoreFirstRunSeen } from './lib/firstRun';
import { threadNavAction } from './lib/threadNav';
import type { ImagePayload } from './lib/imagePayload';
import { sideChatField, type SendOpts } from './lib/quote';
import { threadDisplayTitle, renameThread, firstMessageMayRetitle } from './lib/threadTitles';
import ConversationHeader from './components/conversation/ConversationHeader';
import { awaitName, refreshConversations, useConversationIndex } from './hooks/useConversationIndex';
import { useNotificationRoutes } from './hooks/useNotificationRoutes';
import ConversationStage from './components/conversation/ConversationStage';
import ScheduledPage from './components/scheduled/ScheduledPage';
import { useWaiting } from './hooks/useWaiting';
import { useScheduledAttention } from './hooks/useScheduledAttention';

interface ArslanThread {
  id: string;
  title: string;
  defaultTitle?: boolean;
  history: Message[];
  archived?: boolean;
  temporary?: boolean;
  /** 0.1.58 §4: started in this project (the server lists it only after its first message). */
  projectId?: string;
  /** The user named it (lib/threadTitles renameThread). */
  userTitled?: boolean;
}

export default function App() {
  const { t, i18n } = useTranslation();
  // Resolve equipped-capability keys to their REAL registry names (raw key when unknown).
  const capabilityLabel = useCapabilityLabel();
  const loadRegistry = useRegistryStore((s) => s.loadRegistry);
  // Backend reachability — polled every 10s, drives honest offline states
  const backendStatus = useBackendStatus();
  // INB5: what is waiting on you, counted once by the server, for the badge on Progress (the Inbox and its badge are gone).
  const waiting = useWaiting();
  const scheduledAttention = useScheduledAttention(waiting.scheduled);

  const [activeSection, setActiveSection] = useState<Section>('arslan');
  const [settingsInitialSection, setSettingsInitialSection] = useState<SettingsSectionId | string | undefined>();
  const [panelView, setPanelView] = useState<'default' | 'editor'>('default');
  // SUB5a: the task a clicked notification asked the Scheduled page to show (`n` tells a second click of the same task apart).
  const [scheduledFocus, setScheduledFocus] = useState<{ taskId: number; n: number } | null>(null);

  // Custom states for style variations (specifically asked in prompt)
  const [currentChatStyle, setCurrentChatStyle] = useState<'quartz' | 'brutalist' | 'linear'>('linear');

  // 0.1.48: the context panel beside a conversation (what runs, what was saved, where).

  // ── Orchestrator threads — declared early so activeThreadId is available for
  // the WS hook below (hooks must be called in a consistent order).
  // Restore the persisted thread list on init. The thread list is resumed; the
  // ACTIVE thread is not — launching the app opens a new session (see bootPlan
  // below). Never reintroduce a literal "thread-default"; on first run /
  // post-wipe restore hands back one fresh "New Session" and says so.
  const restoredInit = useRef(restoreThreads()).current;
  // Detect a FRESH app session (absent on a brand-new tab/app launch, present
  // across same-tab reloads). Declared here because the boot plan below needs
  // it; it also scopes the session-ephemeral spawn roster further down.
  const freshSession = useRef(consumeFreshSessionFlag()).current;
  // Launching the app opens a NEW session; a same-tab reload does not. Empty
  // sessions do not accumulate because the recovery effect below prunes the
  // ones the server has never heard of — see lib/bootSession.ts for why there
  // is no "is this session empty" flag anywhere.
  const bootPlan = useRef(
    planBoot(restoredInit, { freshLaunch: freshSession, now: Date.now() }),
  ).current;
  const [threads, setThreads] = useState<ArslanThread[]>(bootPlan.threads);
  const [activeThreadId, setActiveThreadId] = useState<string>(bootPlan.activeThreadId);
  // The recovery effect runs once with [] deps but must prune against whichever
  // thread is active when its fetch RESOLVES, not the one that was active when
  // it started.
  const activeThreadIdRef = useRef(activeThreadId);
  activeThreadIdRef.current = activeThreadId;

  // A clicked desktop notification (0.1.41), or a link to an earlier conversation in a reply (0.1.52 S3), opens a conversation the
  // user has and has not archived (useNotificationRoutes).
  useNotificationRoutes({ threads, selectConversation, openScheduledTask: (taskId) => {
    setScheduledFocus((was) => ({ taskId, n: (was?.n ?? 0) + 1 })); setActiveSection('scheduled'); setPanelView('default');
  } });
  useEffect(() => {
    const onOpen = (event: Event) => {
      const asked = readOpenSection((event as CustomEvent<unknown>).detail);
      if (!asked) return;
      // S6: as asked, so a part of a section (SECTION_ANCHORS: 'remembered') still opens there; Settings resolves it.
      if (asked.section === 'settings') setSettingsInitialSection(asked.sub);
      setActiveSection(asked.section); setPanelView('default');
    };
    window.addEventListener(OPEN_SECTION_EVENT, onOpen);
    return () => window.removeEventListener(OPEN_SECTION_EVENT, onOpen);
  }, []);


  // Rename from the sidebar or the conversation header: shown at once, kept by the server, taken back when that fails.
  // `renaming`: the names on their way, which a list asked for before them must not undo, and what the server had before.
  const renaming = useRef(new Map<string, { name: string; was: ArslanThread }>());
  const handleRenameThread = async (threadId: string, title: string) => {
    const shown = threads.find((th) => th.id === threadId);
    const name = title.trim();
    if (!shown || !name) return;
    const mine = { name, was: renaming.current.get(threadId)?.was ?? shown };
    renaming.current.set(threadId, mine);
    setThreads((prev) => renameThread(prev, threadId, name));
    const latest = () => renaming.current.get(threadId);              // another one after a second rename meanwhile
    try {
      const kept = (await api.renameConversation(threadId, name)).title;
      if (latest() !== mine) { latest()!.was = { ...mine.was, title: kept, defaultTitle: undefined, userTitled: true }; return; }
      setThreads((prev) => renameThread(prev, threadId, kept));
      await refreshConversations().catch(() => { /* the next poll brings it */ });
    } catch {
      if (latest() !== mine) return;
      const { title: old, defaultTitle, userTitled } = mine.was;
      setThreads((prev) => prev.map((th) => (th.id === threadId ? { ...th, title: old, defaultTitle, userTitled } : th)));
      showToast(t('sidebar.renameFailed'));
    } finally {
      if (latest() === mine) renaming.current.delete(threadId);
    }
  };

  // The names this window kept itself go to the server before its list is taken in (lib/handOverTitles): null until then,
  // then those it still doesn't have. DELETE-BY: v0.1.75.
  const [held, setHeld] = useState<Map<string, HeldTitle> | null>(null);
  useEffect(() => { void handOverTitles(restoredInit.threads, api.handOverTitles).then(setHeld); }, [restoredInit]);

  // Gate item ⑦ — recover conversations from the SERVER on boot.
  //
  // localStorage was the only record of which conversations existed, and the
  // packaged app wipes it every launch (ephemeral sidecar port -> new origin ->
  // fresh partition), so every restart orphaned the previous conversation while
  // its rows sat untouched in the database. Runs once; failure is silent by
  // design — a backend still booting must not look like an empty history.
  useEffect(() => {
    if (!held) return;
    let cancelled = false;
    void (async () => {
      try {
        const rows = withHeld(await api.listConversations(), held);
        if (cancelled || !rows.length) return;
        // A row exists server-side only once a conversation has at least one
        // message, so "the server has never heard of it" IS "it has no
        // messages" — the only emptiness signal that cannot go stale. Pruning
        // here rather than at boot is also what keeps it fail-open: offline,
        // still booting, or 401 prunes nothing.
        const serverIds = new Set(rows.map((r) => r.conversation_id));
        setThreads((prev) =>
          pruneEmptyThreads(mergeServerConversations(prev, rows), {
            serverIds,
            activeThreadId: activeThreadIdRef.current,
          }),
        );
      } catch {
        /* offline / still booting — keep whatever localStorage had */
      }
    })();
    return () => { cancelled = true; };
  }, [held]);

  // The server's conversation list kept fresh: glyphs for each conversation, and conversations
  // started elsewhere (a task handed over from the iPhone), or named there, appear without a restart.
  const conversationIndex = useConversationIndex(8000, activeSection, activeThreadId);
  useEffect(() => {
    if (!held || !conversationIndex.rows.length) return;
    const rows = withHeld(conversationIndex.rows, held).map(row => {
      const name = renaming.current.get(row.conversation_id)?.name;
      return name ? { ...row, title: name } : row;
    });
    setThreads(prev => {
      const known = new Set(prev.map(thread => thread.id));
      return rows.some(row => !known.has(row.conversation_id)) ? mergeServerConversations(prev, rows) as typeof prev : applyServerTitles(prev, rows);
    });
  }, [conversationIndex.rows, held]);
  const replyEnded = useRef<(id: string) => void>(() => {});
  replyEnded.current = (id) => {
    const row = conversationIndex.rows.find((r) => r.conversation_id === id);
    // A temporary one, a sub-session and a scheduled task's own get none.
    if (threads.find((th) => th.id === id)?.temporary || row?.title_by || row?.parent_id || row?.kind === 'scheduled') return;
    void awaitName(id);
  };

  // Persist threads + active id whenever either changes (history is dropped).
  useEffect(() => {
    persistThreads(threads, activeThreadId);
  }, [threads, activeThreadId]);

  // ── Stage B: Orchestrator chat live WS ─────────────────────────────────────
  // The store holds all thread items; we derive UI messages from it.
  const arslanItems = useArslanStore((s) => s.items);
  const dockTaskFrame = useArslanStore((s) => s.taskState);
  const arslanStreaming = useArslanStore((s) => s.streaming);
  const arslanStreamingText = useStreamingText();
  const arslanStreamingDrafts = useArslanStore((s) => s.streamingDrafts);

  // Handler for incoming WS frames — routes to the proven store logic
  const handleArslanFrame = useCallback((raw: unknown) => {
    useArslanStore.getState().handleFrame(raw as ArslanServerMessage);
    // SB1: a reply that finished, or a result a job posted, moves this conversation to the top now.
    const type = (raw as { type?: unknown } | null)?.type;
    if ((type === 'stream_end' || type === 'message') && activeThreadIdRef.current) useRecency.getState().touch(activeThreadIdRef.current);
    if (type === 'stream_end' && activeThreadIdRef.current) replyEnded.current(activeThreadIdRef.current);
  }, []);

  // Connect to the live orchestrator WebSocket using the active thread's id as
  // the conversation_id. useWebSocket reconnects automatically when the URL
  // changes (path is in its effect dep array), so switching threads reconnects.
  const { send: wsSend } = useWebSocket(`/ws/arslan/${activeThreadId}`, handleArslanFrame);

  // Derived UI messages from the live store. The same objects until the items change, so a finished reply's footer can sit out a frame.
  const liveOrchestratorHistory: Message[] = useMemo(() => toUiMessages(arslanItems), [arslanItems]);

  // Append an optimistic streaming bubble while a reply is streaming
  // K8a: a reply whose earlier text was replaced keeps its bubble (the drafts) until the new text arrives.
  const orchestratorChatHistory: Message[] = arslanStreaming && (arslanStreamingText || arslanStreamingDrafts.length > 0)
    ? [
        ...liveOrchestratorHistory,
        {
          id: '__streaming__',
          sender: 'arslan' as const,
          senderName: 'Arslan',
          senderAvatar: '🦁',
          text: arslanStreamingText,
          timestamp: '',
          ...(arslanStreamingDrafts.length > 0 ? { drafts: arslanStreamingDrafts } : {}),
        },
      ]
    : liveOrchestratorHistory;

  // Send a user message to the live backend
  const sendOrchestratorMessage = useCallback((text: string, attached?: { context: string; display?: MessageAttachment[]; images?: ImagePayload[] }, opts?: SendOpts) => {
    // display = session-only echo for the sent bubble (image thumbnails / doc chips);
    // only text-bearing attachments ride to the backend as attached_context below.
    const clientId = crypto.randomUUID();        // an error says by it which message failed
    useArslanStore.getState().addUserMessage(text, attached?.display, clientId);
    useArslanStore.getState().setThinking(true);
    useRecency.getState().touch(activeThreadIdRef.current);      // SB1: a sent message moves it to the top
    const sent = wsSend({
      type: 'user_message',
      content: text,
      client_id: clientId,
      // When it was sent: with no connection it waits in the outbox, and a memory deleted meanwhile must not come back
      // from it (server: presence.said_at).
      sent_at: new Date().toISOString(),
      ...(attached?.context ? { attached_context: attached.context } : {}),
      // Every attachment, as its chip says it: kept with the message, so a reload draws the same ones. No model reads it.
      ...(attached?.display?.length ? { attached: attached.display.map((a): AttachedFile =>
        ({ name: a.name, ...(a.extractionStatus ? { status: a.extractionStatus } : {}) })) } : {}),
      // Real image blocks, not text. D4 (v0.1.66 beta.4): the server saves them with the conversation
      // and sends the newest ones again on later turns; the transcript shows the file's name.
      ...(attached?.images?.length ? { images: attached.images } : {}),
      // SIDE-2 follow-up (PR 952): a quote brought back from this side chat is in it.
      ...sideChatField(opts),
      ...opts?.cameIn,
    });
    if (sent === false) useArslanStore.getState().lastSentAheadOfHistory();
  }, [wsSend]);

  useCallSends(activeThreadId, sendOrchestratorMessage);

  // Best-effort: flush a session_ended for the active thread if the page is closed/hidden
  // without an explicit thread switch, so the server can let go of it (a temporary
  // conversation's state is cleared on it; session-end distillation went in C8-4).
  // pagehide fires on tab close and bfcache navigation; the WS send is best-effort.
  useEffect(() => {
    const onPageHide = () => {
      if (activeThreadId) wsSend({ type: 'session_ended', conversation_id: activeThreadId });
    };
    window.addEventListener('pagehide', onPageHide);
    return () => window.removeEventListener('pagehide', onPageHide);
  }, [wsSend, activeThreadId]);

  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [settingsReady, setSettingsReady] = useState(false);

  // Stage B: provider/search-provider catalogs for Settings dropdowns (live from backend)
  const [llmProviders, setLlmProviders] = useState<ProviderOption[]>([]);
  const [searchProviders, setSearchProviders] = useState<string[]>([]);
  const [providerConfigs, setProviderConfigs] = useState<ProviderConfig[]>([]);
  // First-run onboarding: only decide once the provider list has actually loaded
  // (avoids a wizard flash before the backend responds) and the wizard hasn't
  // been seen/dismissed before.
  const [providerConfigsReady, setProviderConfigsReady] = useState(false);
  /** Configs with a launch-time test still in flight — the only status that
   *  cannot come from the persisted rows. */
  const [providerTestingIds, setProviderTestingIds] = useState<Set<number>>(new Set());
  const [firstRunSeen, setFirstRunSeenState] = useState<boolean>(getFirstRunSeen());

  // Settings and model catalogs from the backend on mount
  useEffect(() => {
    // Load settings from backend; merge into UI state, preserving UI-only fields
    api.getSettings().then(async (backendSettings) => {
      setFirstRunSeenState(await restoreFirstRunSeen(
        backendSettings.first_run_seen,
        () => api.updateSettings({ first_run_seen: true }),
      ));
      const mapped = toUiSettings(backendSettings);
      setSettings((prev) => ({ ...prev, ...mapped }));
      // Apply the saved UI language on load — reconciles any legacy label value
      // stored before the selector switched to i18next codes.
      i18n.changeLanguage(normalizeLanguage(mapped.language));
      // Also push into settingsStore so child components can read live settings
      useSettingsStore.getState().setSettings(backendSettings);
    }).catch(() => {
      // backend unavailable — keep DEFAULT_SETTINGS
    }).finally(() => setSettingsReady(true));

    // Load LLM provider catalog
    api.listProviders().then(setLlmProviders).catch(() => {});

    // Load search provider catalog
    api.listSearchProviders().then(setSearchProviders).catch(() => {});

    // Load multi-model provider configs. Mark "ready" only on success so the
    // first-run wizard never shows while the backend is unreachable.
    listProviderConfigs()
      .then(async (cfgs) => {
        setProviderConfigs(cfgs);
        setProviderConfigsReady(true);

        // Launch-time verification. Every configured model is asked, once, the
        // only question worth asking: can it answer a message? The backend
        // persists each verdict, so we re-read the rows afterwards rather than
        // holding a parallel copy — one source of truth, and it survives a
        // remount. Only the in-flight spinner lives in memory.
        if (cfgs.length === 0) return;
        setProviderTestingIds(new Set(cfgs.map((c) => c.id)));
        await runLaunchTests(cfgs, {
          test: (id) => testProviderConfig(id),
          onStart: () => {},
          onResult: (id) => {
            setProviderTestingIds((prev) => {
              const next = new Set(prev);
              next.delete(id);
              return next;
            });
          },
        });
        // Re-read the persisted verdicts (including each failure's reason).
        listProviderConfigs().then(setProviderConfigs).catch(() => {});
      })
      .catch(() => {});
  }, []);

  // Real capability display-name map — fetched once so equipped-capability chips
  // resolve keys to their true names instead of fabricated placeholders.
  useEffect(() => { loadRegistry(); }, [loadRegistry]);

  // Handle addition of a brand new Orchestrator thread context
  const handleAddArslanThread = (threadId = `thread-${crypto.randomUUID()}`, projectId?: string) => {
    const newThread: ArslanThread = {
      id: threadId,
      title: 'New Session',
      defaultTitle: true,
      history: [],
      ...(projectId ? { projectId } : {}),
    };

    // Signal the OLD conversation ended (the server clears a temporary conversation's state on it).
    // wsSend targets the still-current /ws/arslan/${activeThreadId} connection.
    if (activeThreadId) wsSend({ type: 'session_ended', conversation_id: activeThreadId });

    // Clear the store so the new conversation starts with empty history (the
    // backend will send an empty `history` frame for the new conversation_id).
    useArslanStore.getState().resetForNewConversation();
    setThreads(prev => [...prev.filter(thread => !(thread.id === activeThreadId && thread.temporary)), newThread]);
    useRecency.getState().touch(threadId);                       // SB1: a new conversation goes to the top
    setActiveThreadId(threadId);
    setActiveSection('arslan');
    setPanelView('default');
  };

  /** A new conversation in the project. `prefill` (0.1.56 "交给 Arslan 起头") is typed into the
   *  composer for the user to send — nothing is sent on their behalf. */
  const handleStartProject = async (project: Project, prefill?: string, checkpointId?: string) => {
    const conversationId = `thread-${crypto.randomUUID()}`;
    if (prefill) composerDrafts.set(conversationId, prefill);
    await companionApi.saveContext({ conversation_id: conversationId, version: 0, project_id: null,
      no_memory: false, no_learning: false, temporary: false },
    { project_id: project.id });
    // 0.1.56 §4.4: link the conversation to the checkpoint; best-effort — the chat opens either way.
    if (checkpointId) await projectsApi.handoff(project.id, checkpointId, conversationId).catch(() => undefined);
    handleAddArslanThread(conversationId, project.id);
  };

  // 0.1.58 §4: the projects the sidebar groups conversations under — active ones, refreshed
  // when the section changes (a project made or finished elsewhere shows up on the way back).
  const [sidebarProjects, setSidebarProjects] = useState<Project[]>([]);
  useEffect(() => {
    companionApi.projects(false)
      .then((all) => setSidebarProjects(all.filter((p) => p.status === 'active' && p.stage !== 'done' && p.stage !== 'dropped')))
      .catch(() => { /* offline: keep the last list */ });
  }, [activeSection]);
  const [openProjectId, setOpenProjectId] = useState<string | null>(null);
  // 0.1.58 §1: "See this turn in Progress" in a reply's menu, or a scheduled run, opens Progress on that task.
  useEffect(() => {
    const open = (e: Event) => {
      const runId = (e as CustomEvent<number>).detail;
      if (typeof runId !== 'number') return;
      useActivityStore.getState().setPickedRun(runId);
      setActiveSection('progress');
    };
    window.addEventListener(OPEN_ACTIVITY_RUN_EVENT, open);
    return () => window.removeEventListener(OPEN_ACTIVITY_RUN_EVENT, open);
  }, []);
  // 0.1.63 S3b: an undone turn's conversation, as the server now has it, replaces the open one's messages.
  useEffect(() => {
    const undone = (e: Event) => { showUndone((e as CustomEvent<TurnUndoneDetail>).detail, activeThreadId); };
    window.addEventListener(TURN_UNDONE_EVENT, undone);
    return () => window.removeEventListener(TURN_UNDONE_EVENT, undone);
  }, [activeThreadId]);

  /** 移到项目… / 移出项目: the conversation's context carries the project (refused while it runs). */
  const handleMoveToProject = async (threadId: string, projectId: string | null) => {
    try {
      const context = await companionApi.context(threadId);
      await companionApi.saveContext(context, { project_id: projectId });
      setThreads(prev => prev.map(thread => thread.id === threadId
        ? { ...thread, projectId: projectId ?? undefined } : thread));
      const name = sidebarProjects.find(p => p.id === projectId)?.name ?? '';
      showToast(projectId ? t('sidebar.movedTo', { name }) : t('sidebar.movedOut'));
    } catch {
      showToast(t('sidebar.moveFailed'));
    }
  };

  /** SB1-2: pin or unpin. Shown at once; stored on the server's conversation record; a failure takes it back. */
  const handlePinThread = async (threadId: string, pinned: boolean) => {
    useSidebar.getState().setPin(threadId, pinned);
    try {
      await companionApi.pin(threadId, pinned);
    } catch {
      useSidebar.getState().setPin(threadId, null);
      showToast(t('sidebar.pinFailed'));
    }
  };

  // ── Conversation row overflow actions (Archive / Delete) ──────────

  // Archive is purely client-side (persisted via sessionPersistence). If the
  // archived thread was active, hop to the first remaining non-archived thread
  // so we never leave an active-but-hidden conversation.
  const handleArchiveThread = (id: string) => {
    setThreads((prev) => prev.map((th) => (th.id === id ? { ...th, archived: true } : th)));
    if (id === activeThreadId) {
      useArslanStore.getState().resetForNewConversation();
      const next = firstLiveThread(threads, id);
      if (next) {
        setActiveThreadId(next.id);
      } else {
        // Archived the only non-archived thread — mirror delete's "nothing left" case
        // and mint a fresh session so the main pane never shows an archived thread.
        const fresh: ArslanThread = {
          id: `thread-${Date.now()}`,
          title: 'New Session',
      defaultTitle: true,
              history: [],
        };
        setThreads((prev) => [...prev, fresh]);
        setActiveThreadId(fresh.id);
      }
      setActiveSection('arslan');
      setPanelView('default');
    }
  };

  const handleUnarchiveThread = (id: string) => {
    setThreads((prev) => prev.map((th) => (th.id === id ? { ...th, archived: false } : th)));
  };

  // Delete: remove the thread locally + fire the backend delete (fire-and-forget,
  // best-effort like other calls). If it was the active thread, select the first
  // remaining non-archived thread; if none remain, mint a fresh session. The
  // persisted active-thread key is rewritten by the persistThreads effect.
  // SUB5d: a conversation with sub-sessions asks first in its own dialog (what happens to them, SubDeleteDialog), and a
  // sub-session is deleted as one (`?sub_session=true`); both wait for the server, which refuses while one runs.
  const [subDelete, setSubDelete] = useState<SubDeleteTarget | null>(null);
  const handleDeleteThread = (id: string) => {
    const forest = buildForest(threads.map((th) => th.id), conversationIndex.meta);
    const below = descendants(id, forest);
    const thread = threads.find((th) => th.id === id);
    const title = thread ? threadDisplayTitle(thread, t) : id;
    // A sub-session is named as one, at any level (the PR review: one with sub-sessions of its own got 404).
    const subSession = Boolean(conversationIndex.meta[id]?.parentId);
    if (below.length) {
      setSubDelete({ id, title, count: below.length, running: busyBelow(id, forest, conversationIndex.meta), subSession });
      return;
    }
    if (subSession) {
      deleteConversation(id, { subSession: true }).then(() => removeThreads([id]),
        (err) => showToast(err instanceof ApiError && err.status === 409 ? t('subTree.delete.stopFirst') : t('subTree.delete.failed')));
      return;
    }
    // Waited for, so a conversation whose sub-sessions the window doesn't know yet (before the first poll) gets the
    // dialog, with the server's count, instead of vanishing until the next poll.
    deleteConversation(id).then(() => removeThreads([id]), (err) => {
      const detail = err instanceof ApiError ? err.detail as { code?: string; sub_sessions?: number } | undefined : undefined;
      if (err instanceof ApiError && err.status === 422 && detail?.code === 'sub_sessions_choice_required') {
        setSubDelete({ id, title, count: detail.sub_sessions ?? 0, running: false });
        return;
      }
      if (err instanceof ApiError && err.status === 409) { showToast(t('subTree.delete.stopFirst')); return; }
      // Best-effort, as before: a failed server-side purge must be observable rather than silently swallowed.
      console.error(`[deleteConversation] backend purge failed for ${id}`, err);
      removeThreads([id]);
    });
  };
  const removeThreads = (ids: string[]) => {
    ids.forEach(discardComposerDraft);
    const remaining = threads.filter((th) => !ids.includes(th.id));
    const wasActive = ids.includes(activeThreadId);
    const id = ids[0];
    if (wasActive) {
      useArslanStore.getState().resetForNewConversation();
      const next = firstLiveThread(remaining, id);
      if (next) {
        setThreads(remaining);
        setActiveThreadId(next.id);
      } else {
        const fresh: ArslanThread = {
          id: `thread-${Date.now()}`,
          title: 'New Session',
      defaultTitle: true,
              history: [],
        };
        setThreads([...remaining, fresh]);
        setActiveThreadId(fresh.id);
      }
      setActiveSection('arslan');
      setPanelView('default');
    } else {
      setThreads((prev) => prev.filter((th) => !ids.includes(th.id)));   // after an awaited delete, from the latest list
    }
  };

  // Live updater that routes SetStateAction into the currently selected Arslan thread
  const setChatHistoryForActiveThread = (valueOrFn: React.SetStateAction<Message[]>) => {
    setThreads(prevThreads => {
      return prevThreads.map(t => {
        if (t.id === activeThreadId) {
          let newHistory: Message[];
          if (typeof valueOrFn === 'function') {
            newHistory = (valueOrFn as (prev: Message[]) => Message[])(t.history);
          } else {
            newHistory = valueOrFn;
          }

          // Rename thread if empty/default title when receiving first message from user
          let updatedTitle = t.title;
          if (firstMessageMayRetitle(t)) {
            const userMsg = newHistory.find(m => m.sender === 'user');
            if (userMsg) {
              const cleaned = userMsg.text.replace(/[#*`_]/g, '').trim();
              updatedTitle = cleaned.length > 22 ? cleaned.substring(0, 22) + '...' : cleaned;
            }
          }

          return { ...t, history: newHistory, title: updatedTitle, defaultTitle: updatedTitle === t.title ? t.defaultTitle : undefined };
        }
        return t;
      });
    });
  };

  // Calculate current active histories
  const activeThread = threads.find(t => t.id === activeThreadId) || threads[0];

  // All orchestrator threads now use the live WS; history comes from the store.
  const isThreadEmpty = activeSection === 'arslan' && orchestratorChatHistory.length === 0;
  function selectConversation(id: string) {
    const nav = threadNavAction(activeThreadId, id);
    if (nav.endPrevious) wsSend({ type: 'session_ended', conversation_id: activeThreadId });
    if (nav.resetStore) useArslanStore.getState().resetForNewConversation();
    if (nav.endPrevious) setThreads(prev => prev.filter(thread => !(thread.id === activeThreadId && thread.temporary)));
    setActiveThreadId(id); setActiveSection('arslan'); setPanelView('default');
  }
  // A reminder's 「接着做」 was clicked (in a conversation or on the Scheduled page): the job reports into `conversationId`. A
  // conversation the app does not have yet (or no longer has) is created first, so its job card has somewhere to appear.
  function openCardConversation(conversationId: string, created: boolean) {
    if (created || !threads.some(thread => thread.id === conversationId)) { handleAddArslanThread(conversationId); return; }
    setThreads(old => old.map(thread => thread.id === conversationId ? { ...thread, archived: false } : thread));
    selectConversation(conversationId);
  }



  return (
    <div className="flex w-screen h-screen bg-background text-foreground overflow-hidden font-sans antialiased">
      <ThemeApplier />
      <UpdatePill />

      {/* Sidebar with macOS window decorations */}
      {activeSection !== 'settings' && <Sidebar
        threads={threads}
        activeThreadId={activeThreadId}
        onSelectThread={selectConversation}
        onOpenConversation={conversationId => {
          setThreads(old => old.map(thread => thread.id === conversationId ? { ...thread, archived: false } : thread));
          selectConversation(conversationId);
          setActiveSection('arslan');
        }}
        onAddThread={() => handleAddArslanThread()}
        scheduledDot={scheduledAttention.any}
        activeSection={activeSection}
        onChangeSection={(section) => {
          if (section === 'settings') setSettingsInitialSection(undefined);
          setActiveSection(section);
          setPanelView('default');
        }}
        onArchiveThread={handleArchiveThread}
        onUnarchiveThread={handleUnarchiveThread}
        onDeleteThread={handleDeleteThread}
        onRenameThread={(id, title) => void handleRenameThread(id, title)}
        backendStatus={backendStatus}
        meta={conversationIndex.meta}
        projects={sidebarProjects}
        onStartInProject={(projectId) => {
          const project = sidebarProjects.find(p => p.id === projectId);
          if (project) void handleStartProject(project);
        }}
        onOpenProject={(projectId) => { setOpenProjectId(projectId); setActiveSection('projects'); }}
        onMoveToProject={(threadId, projectId) => void handleMoveToProject(threadId, projectId)}
        onPinThread={(threadId, pinned) => void handlePinThread(threadId, pinned)}
      />}

      {/* Main Workspace Frame container with glass window feel */}
      {/* min-w-0: without it a flex child refuses to shrink below its content's
          min width, and one wide unwrappable row (M7-#1: the Skills chips) pushes
          the whole main pane past the right edge of the window. */}
      <main className="flex-1 min-w-0 flex flex-col h-full bg-background relative">
      {/* Redesigned Grand Multi-column Frame layout */}
      <div className="flex-1 min-w-0 flex h-full relative">

        {/* Main Workspace Frame container */}
        <main className="flex-1 min-w-0 flex flex-col h-full bg-background relative overflow-hidden">
          {/* Top Bar for overall macro layout */}
          {/* Shared by EVERY section, which is what makes the window draggable
              everywhere rather than only in chat. "deep" covers the labels
              inside; Tauri's drag script skips real controls on its own. */}
          <div data-tauri-drag-region="deep" data-testid="workspace-bar"
            className={`h-14 shrink-0 gap-3 border-b border-border px-4 lg:px-6 flex items-center justify-between bg-background/40 backdrop-blur-md z-30 ${activeSection === 'settings' ? '' : '!pl-8'}`}>
            {activeSection === 'settings' && <span className="absolute left-1/2 -translate-x-1/2 text-sm text-muted-foreground pointer-events-none">Arslan</span>}
            {/* The label is a CONVERSATION thing, so it appears only there.
                The BAR itself stays on every section, and that is not tidiness:
                it carries data-tauri-drag-region, and it is the only region the
                window can be dragged by under titleBarStyle Overlay. Removing
                it outside chat would reintroduce the bug fixed in v0.1.8 —
                every non-chat screen becomes unmovable. Empty, same height, no
                layout shift (decision A). */}
            <div className="flex flex-1 items-center gap-2 min-w-0">
              {activeSection === 'arslan' ? (
                /* The conversation's line: the status dot and the title, which renames the conversation on click. */
                <ConversationHeader title={threadDisplayTitle(activeThread, t)}
                  onRename={activeThread && !activeThread.temporary ? title => void handleRenameThread(activeThread.id, title) : undefined} />
              ) : (
                /* 🔴 The bar itself must stay on EVERY section — it carries
                   data-tauri-drag-region, and v0.1.7 shipped with it only on
                   chat: "The window could only be dragged from the chat view"
                   (bab6273). Deleting it outside chat, which is what "remove
                   this empty strip" literally asks for, brings that back.
                   So the strip stops being EMPTY instead: each section's own
                   title moves up into it, which is what made the space read as
                   dead in the first place. */
                <span className={`text-xs font-sans text-foreground font-medium truncate ${activeSection === 'settings' ? 'invisible' : ''}`}>
                  {t(`nav.${activeSection}`)}
                </span>
              )}
            </div>

            <div className={`flex shrink-0 items-center gap-3 ${activeSection === 'settings' ? 'hidden' : ''}`}>


              {activeSection === 'arslan' && <PanelButton conversationId={activeThreadId} />}
              {/* WB1 (user, 2026-10-30: leave only one button in the title bar): the globe button is gone; Browser is a fixed tab in the workbench. */}
            </div>
          </div>

          <div className="flex-1 flex flex-col overflow-hidden relative">
            {/* 0.1.55: every pending ask in ONE slot, queued "‹ 1 / 3 ›" (they used to
                render into the same absolute spot and overlap). Same frames, same answers. */}
            {/* INB5b: the slot and the conversation in one answer guard, with what waited on top and the stopped jobs after the
                messages (ConversationStage; a temporary conversation has neither). */}
            {activeSection === 'arslan' && (
              <ConversationStage send={wsSend} conversationId={activeThreadId} temporary={activeThread?.temporary === true}
                onOpenConversation={openCardConversation}
                onOpenModelSettings={() => { setSettingsInitialSection('models'); setActiveSection('settings'); }}>
              {({ header, footer }) => (
              <div className="flex h-full min-h-0 flex-col">
              <OrchestratorChat
                key={`chat:${activeThreadId}:${activeThread?.temporary === true}`}
                chatHistory={orchestratorChatHistory}
                setChatHistory={setChatHistoryForActiveThread}
                onSendMessage={sendOrchestratorMessage}
                spawns={[]}
                currentStyle={currentChatStyle}
                setCurrentStyle={setCurrentChatStyle}
                activeThread={activeThread}
                hasModel={providerConfigs.length > 0}
                providerConfigs={providerConfigs}
                llmProviders={llmProviders}
                providerTestingIds={providerTestingIds}
                onSelectModel={async (id) => {
                  await setPrimaryProviderConfig(id);
                  listProviderConfigs().then(setProviderConfigs).catch(() => {});
                }}
                onOpenSettings={() => {
                  setActiveSection('settings');
                  setPanelView('default');
                }}
                conversationId={activeThreadId}
                header={<><SubSessionBar conversationId={activeThreadId} threads={threads} meta={conversationIndex.meta}
                  onOpen={(id) => openCardConversation(id, false)} />{header}</>}
                footer={footer}
              />
              </div>
              )}
              </ConversationStage>
            )}

            {activeSection !== 'arslan' && <CallStrip floating />}
            {activeSection === 'capabilities' && (
              // The primary config is the one that answers; falling back to the
              // first is for the window before a primary is assigned, not a
              // guess about which one runs.
              <Capabilities
                provider={
                  (providerConfigs.find((c) => c.is_primary) ?? providerConfigs[0])?.provider
                }
              />
            )}

            {activeSection === 'projects' && <ProjectsSection onStart={handleStartProject}
              openProjectId={openProjectId} onOpenedProject={() => setOpenProjectId(null)} />}
            {activeSection === 'scheduled' && <ScheduledPage attention={scheduledAttention} waitingTasks={waiting.scheduled} onOpenConversation={openCardConversation}
              focus={scheduledFocus}
              onOpenModelSettings={() => { setSettingsInitialSection('models'); setActiveSection('settings'); }} />}
            {activeSection === 'brain' && <MemorySection />}
            {activeSection === 'progress' && <ActivityView waiting={waiting} threads={threads} projects={sidebarProjects}
              onOpenConversation={(conversationId) => openCardConversation(conversationId, false)}
              onOpenProject={(projectId) => { setOpenProjectId(projectId); setActiveSection('projects'); }} />}

            {activeSection === 'settings' && (
              <SettingsScreen
                initialSection={settingsInitialSection}
                settings={settings}
                setSettings={setSettings}
                llmProviders={llmProviders}
                searchProviders={searchProviders}
                backendStatus={backendStatus}
                providerConfigs={providerConfigs}
                onProviderConfigsChange={setProviderConfigs}
                onBack={() => setActiveSection('arslan')}
                conversationTitles={Object.fromEntries(threads.filter(thread => thread.title && !thread.defaultTitle)
                  .map(thread => [thread.id, thread.title]))}
                onOpenConversation={conversationId => openCardConversation(conversationId, false)}
              />
            )}
          </div>
        </main>
        {activeSection === 'arslan' && <Workbench conversationId={activeThreadId}
          taskId={dockTaskFrame?.conversation_id === activeThreadId ? dockTaskFrame.task_id : null}
          temporary={Boolean(activeThread.temporary)} configs={providerConfigs} />}
      </div>
      </main>

      {/* First-run onboarding — shown once when no provider/model is configured.
          The bare NoModelHint remains the inline nudge for later visits. */}
      {firstRunShouldShow({
        ready: providerConfigsReady && settingsReady,
        hasProvider: providerConfigs.length > 0,
        seen: firstRunSeen,
      }) && (
        <FirstRunWizard
          llmProviders={llmProviders}
          onLanguageChange={(language) => {
            setSettings((prev) => ({ ...prev, language }));
            const store = useSettingsStore.getState();
            if (store.settings) store.setSettings({ ...store.settings, language });
          }}
          onAdded={(cfg) => setProviderConfigs((prev) => [...prev, cfg])}
          onClose={() => {
            setFirstRunSeen();
            setFirstRunSeenState(true);
            api.updateSettings({ first_run_seen: true }).catch(() => {});
          }}
        />
      )}

      {/* 0.1.55 surface kit: the one toast stack and the one confirm sheet. */}
      <ToastHost />
      <LookHost />
      <ConfirmHost />
      <UndoResultHost />
      <SubDeleteDialog target={subDelete} onClose={() => setSubDelete(null)} onDeleted={(id, choice) => {
        setSubDelete(null);
        removeThreads(choice === 'delete' ? [id, ...descendants(id, buildForest(threads.map((th) => th.id), conversationIndex.meta))] : [id]);
      }} />

    </div>
  );
}
