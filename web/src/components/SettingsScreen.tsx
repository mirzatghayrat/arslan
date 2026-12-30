import React, { useState, useEffect, useRef } from 'react';
import type { CryptoHealth } from '../lib/cryptoHealth';
import { useTranslation } from 'react-i18next';
import { toast as showToast } from './kit';
import { AppSettings } from '../types';
import { api, listProviderConfigs, setPrimaryProviderConfig, updateProviderConfig } from '../api/client';
import type { ProviderOption, ProviderConfig } from '../api/client.types';
import type { BackendStatus } from '../hooks/useBackendStatus';
import { Loader2 } from 'lucide-react';
import ProviderConfigList from './ProviderConfigList';
import AccessTokenSettings from './AccessTokenSettings';
import SettingsShell from './settings/SettingsShell';
import SearchToolsSection from './settings/SearchToolsSection';
import ModelRolesSection from './settings/ModelRolesSection';
import AppearanceSection from './settings/AppearanceSection';
import MemoryDataSection from './settings/MemoryDataSection';
import AdvancedSection from './settings/AdvancedSection';
import { SECTION_ANCHORS, resolveSection, type SettingsSectionId } from './settings/sectionRegistry';
import RememberedAnswers from './settings/RememberedAnswers';
import { MoreSettings, OpenedAt, SettingRow, Switch } from './settings/Row';
import OcrLanguagePicker from './settings/OcrLanguagePicker';
import AboutSection from './settings/AboutSection';
import SectionGuard from './settings/SectionGuard';
import type { AdvancedBlock } from './settings/AdvancedSection';
import type { MemoryBlock } from './settings/MemoryDataSection';
import { useDebouncedSettingsSave } from '../hooks/useDebouncedSettingsSave';
import AutomationSection from './settings/AutomationSection';
import CallLanguage from './settings/CallLanguage';
import CallVoice from './settings/CallVoice';
import CallModelRow from './settings/CallModelRow';
import EnglishVoices from './settings/EnglishVoices';
import { callLocale } from '../lib/speech';
import DesktopSection from './settings/DesktopSection';
import DesktopCat from './settings/DesktopCat';
import HandsSection from './settings/HandsSection';
import PhoneSection from './settings/PhoneSection';
import ProactiveSection from './settings/ProactiveSection';
import { normalizeLanguage } from '../lib/languages';

interface SettingsScreenProps {
  settings: AppSettings;
  setSettings: React.Dispatch<React.SetStateAction<AppSettings>>;
  llmProviders: ProviderOption[];
  searchProviders: string[];
  backendStatus: BackendStatus;
  /** Multi-model provider configurations loaded from backend. */
  providerConfigs?: ProviderConfig[];
  /** Called when the configs list changes (add/update/delete/set-primary). */
  onProviderConfigsChange?: (configs: ProviderConfig[]) => void;
  /** A section id — including one from before 0.1.55 (mapped to its new home). */
  initialSection?: SettingsSectionId | string;
  onBack?: () => void;
  /** S6: the sidebar's titles by conversation id, and opening one ("Remembered answers"). */
  conversationTitles?: Record<string, string>;
  onOpenConversation?: (conversationId: string) => void;
}

/** S6: how long the group a deep link opened at stays highlighted. */
const HIGHLIGHT_MS = 1600;

export default function SettingsScreen({ settings, setSettings, llmProviders, searchProviders, backendStatus, providerConfigs = [], onProviderConfigsChange, initialSection, onBack, conversationTitles, onOpenConversation }: SettingsScreenProps) {
  const { t, i18n } = useTranslation();
  const [localSettings, setLocalSettings] = useState<AppSettings>({ ...settings });
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(resolveSection(initialSection) ?? 'general');
  // S6: a link to a part of a section (SECTION_ANCHORS) brings it to the top and lights it for a moment.
  const anchor = initialSection ? SECTION_ANCHORS[initialSection] : undefined;
  const [highlighted, setHighlighted] = useState<string | null>(anchor?.elementId ?? null);
  // Until its lists have loaded the page may be too short to bring the row to the top: it is brought up once more when they have.
  const unsettled = useRef<string | null>(null);
  useEffect(() => {
    if (!anchor) return;
    const row = document.getElementById(anchor.elementId);
    // A row still folded away has no place yet: its fold brings it up once it is open (MoreSettings).
    if (!row?.parentElement?.closest('[hidden]')) row?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
    unsettled.current = anchor.elementId;
    const timer = setTimeout(() => { setHighlighted(null); unsettled.current = null; }, HIGHLIGHT_MS);
    return () => clearTimeout(timer);
  }, [anchor]);
  const rememberedLoaded = () => {
    if (unsettled.current) document.getElementById(unsettled.current)?.scrollIntoView?.({ block: 'start' });
  };
  // A failed save rolls localSettings back. Keep the visible language aligned
  // with that rollback rather than caching an unsaved language until reload.
  useEffect(() => {
    const language = normalizeLanguage(localSettings.language);
    if (i18n?.language && normalizeLanguage(i18n.language) !== language) {
      void i18n.changeLanguage(language);
    }
  }, [localSettings.language, i18n]);
  // The crypto diagnosis. Starts null and STAYS null on failure: a notice is only
  // shown when the backend actually said something is wrong. Guessing while the
  // request is in flight would put a data-loss warning on every cold start.
  const [cryptoHealth, setCryptoHealth] = useState<CryptoHealth | null>(null);

  // ── Persistence (Task 6) ───────────────────────────────────────────────────
  // Instant auto-save replaces the old top Save button + <form onSubmit>.
  // Non-key fields debounce through saveField; the two key-type fields (search
  // key / GitHub token) persist on BLUR only via flushField (user's constraint).
  // While offline the change is buffered and flushed on reconnect; the optimistic
  // display still updates so controls stay live.
  const { saveField, editKeyField, flushField, getEditingKeyFields, status: saveStatus, error: saveError } =
    useDebouncedSettingsSave({
      settings: localSettings,
      setLocalSettings,
      // Merge only the fields the hook actually persisted (a patch) so a masked
      // key never round-trips back through the parent onto a field the user is
      // still editing.
      onPersisted: (patch) => setSettings((prev) => ({ ...prev, ...patch })),
      enabled: backendStatus !== 'offline',
      // A save sent as the user leaves has no screen left to show a failure.
      onLeaveSaveFailed: () => showToast(t('settings.saveFailed')),
    });

  // Sync local form when parent settings update (e.g. after initial backend fetch),
  // but never clobber a key field the user is actively editing — that would revert
  // an in-progress secret back to its mask when a background save resolves.
  useEffect(() => {
    let live = true;
    // Optional-chained and caught: this endpoint is BEST EFFORT. A frontend newer
    // than its backend gets a 404 here, and Settings must still render — a missing
    // diagnosis shows no notice, which is exactly right, whereas a screen that
    // cannot open without it turns a nice-to-have into a hard dependency.
    void api.getCryptoHealth?.()
      .then((h) => { if (live) setCryptoHealth(h); })
      .catch(() => { /* stay null — no diagnosis is better than a guessed one */ });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    setLocalSettings((prev) => {
      const next: AppSettings = { ...prev, ...settings };
      const mutableNext = next as unknown as Record<string, unknown>;
      const prevRec = prev as unknown as Record<string, unknown>;
      for (const f of getEditingKeyFields()) {
        mutableNext[f as string] = prevRec[f as string];
      }
      return next;
    });
  }, [settings, getEditingKeyFields]);

  // ── Sections: six of them, each a list of rows, the rarely touched ones folded at its end ──────────────────────────
  const advanced = (only: AdvancedBlock[]) => <AdvancedSection
        orchestratorShellEnabled={localSettings.orchestratorShellEnabled ?? true}
        onOrchestratorShellChange={(v) => saveField({ orchestratorShellEnabled: v })}
        defaultPermissionMode={localSettings.defaultPermissionMode}
        defaultPermissionModeUnread={localSettings.defaultPermissionModeUnread}
        onDefaultPermissionModeChange={(v) => saveField({ defaultPermissionMode: v })}
        terminalSandboxEnabled={localSettings.terminalSandboxEnabled ?? true}
        onTerminalSandboxChange={(v) => saveField({ terminalSandboxEnabled: v })}
        sandboxSystemCertificates={localSettings.sandboxSystemCertificates ?? false}
        onSandboxSystemCertificatesChange={(v) => saveField({ sandboxSystemCertificates: v })}
        backgroundJobBudget={localSettings.backgroundJobBudget ?? 'standard'}
        onBackgroundJobBudgetChange={(v) => saveField({ backgroundJobBudget: v })}
        workspaceDir={localSettings.workspaceDir ?? ''}
        workspaceOtherVolume={localSettings.workspaceOtherVolume}
        onWorkspaceDirChange={(v) => saveField({ workspaceDir: v })}
        lanDiscoveryEnabled={localSettings.lanDiscoveryEnabled ?? false}
        onLanDiscoveryChange={(v) => saveField({ lanDiscoveryEnabled: v })}
        defaultReadEnabled={localSettings.defaultReadEnabled ?? true}
        onDefaultReadChange={(v) => saveField({ defaultReadEnabled: v })}
        folderRulesEnabled={localSettings.folderRulesEnabled ?? true}
        onFolderRulesChange={(v) => saveField({ folderRulesEnabled: v })}
        goalMode={localSettings.goalMode ?? false}
        onGoalModeChange={(v) => saveField({ goalMode: v })}
        voiceInputLocale={localSettings.voiceInputLocale ?? ''}
        onVoiceInputLocaleChange={(v) => saveField({ voiceInputLocale: v })}
        voiceMode={localSettings.voiceMode ?? 'push_to_talk'}
        onVoiceModeChange={(v) => saveField({ voiceMode: v })}
        voiceEndpointSilenceMs={localSettings.voiceEndpointSilenceMs ?? 900}
        onVoiceEndpointSilenceChange={(v) => saveField({ voiceEndpointSilenceMs: v })}
        toolTimeoutS={localSettings.toolTimeoutS ?? 20}
        onToolTimeoutChange={(v) => saveField({ toolTimeoutS: v })}
        sshEnabled={localSettings.sshEnabled ?? false}
        onSshChange={(v) => saveField({ sshEnabled: v })}
        only={only}
      />;
  const desktop = (only: ('keepAwake' | 'notifications' | 'island')[]) => <SectionGuard><DesktopSection
          keepAwakeEnabled={localSettings.keepAwakeEnabled ?? true}
          onKeepAwakeChange={(v) => saveField({ keepAwakeEnabled: v })}
          notificationsEnabled={localSettings.desktopNotificationsEnabled ?? true}
          onNotificationsChange={(v) => saveField({ desktopNotificationsEnabled: v })}
          islandEnabled={localSettings.islandEnabled ?? true}
          onIslandChange={(v) => saveField({ islandEnabled: v })}
        only={only}
      /></SectionGuard>;
  const memoryData = (only: MemoryBlock[]) => <SectionGuard><MemoryDataSection
        retentionDays={localSettings.runDebugRetentionDays ?? 30}
        onRetentionDaysChange={(v) => saveField({ runDebugRetentionDays: v })}
        memoryInConversations={localSettings.memoryInConversations ?? true}
        onMemoryInConversationsChange={(v) => saveField({ memoryInConversations: v })}
        sensitiveMemoryInConversations={localSettings.sensitiveMemoryInConversations ?? false}
        onSensitiveMemoryChange={(v) => saveField({ sensitiveMemoryInConversations: v })}
        learnedPracticesTakeEffect={localSettings.learnedPracticesTakeEffect ?? true}
        onLearnedPracticesChange={(v) => saveField({ learnedPracticesTakeEffect: v })}
        only={only}
      /></SectionGuard>;
  const searchTools = (only: 'search' | 'github') => <SectionGuard><SearchToolsSection only={only}
        cryptoHealth={cryptoHealth}
        searchProvider={localSettings.searchProvider}
        searchProviders={searchProviders}
        onSearchProviderChange={(v) => saveField({ searchProvider: v })}
        searchKey={localSettings.apiKeySearch}
        // Key-type field: typing only updates what is shown and marks it; it is saved when the field is left, and only
        // if it was edited.
        onSearchKeyChange={(v) => editKeyField('apiKeySearch', v)}
        onSearchKeyBlur={(v) => flushField({ apiKeySearch: v })}
        githubToken={localSettings.githubToken}
        onGithubTokenChange={(v) => editKeyField('githubToken', v)}
        onGithubTokenBlur={(v) => flushField({ githubToken: v })}
        searchBaseUrl={localSettings.searchBaseUrl}
        onSearchBaseUrlChange={(v) => saveField({ searchBaseUrl: v })}
      /></SectionGuard>;
  const sections: Partial<Record<SettingsSectionId, React.ReactNode>> = {
    general: <>
      <SectionGuard><AppearanceSection
        language={localSettings.language}
        onLanguageChange={(code) => {
          // Language must persist before a quick Back navigation unmounts this
          // screen and cancels its debounce timer. Only this non-secret patch
          // is flushed; unblurred keys remain excluded by the save hook.
          i18n.changeLanguage(code);
          flushField({ language: code });
        }}
      /></SectionGuard>
      {desktop(['notifications'])}
      <SectionGuard><ProactiveSection only={['notify']} /></SectionGuard>
      {desktop(['island'])}
      <SectionGuard><DesktopCat /></SectionGuard>
      {desktop(['keepAwake'])}
      {advanced(['voice'])}
      <SectionGuard><CallLanguage value={localSettings.callLanguage ?? ''} appLanguage={localSettings.language}
        onChange={(callLanguage) => saveField({ callLanguage })} /></SectionGuard>
      <SectionGuard><CallVoice configs={providerConfigs} configId={localSettings.voiceGoogleConfigId ?? ''}
        voice={localSettings.voiceGoogleVoice ?? ''} onChange={saveField}
        locale={callLocale(localSettings.callLanguage, localSettings.language)} english={localSettings.voiceEnglish ?? ''} /></SectionGuard>
      <SectionGuard><CallModelRow kind="mouth">
        <EnglishVoices value={localSettings.voiceEnglish ?? ''} onChange={(voiceEnglish) => saveField({ voiceEnglish })} />
      </CallModelRow></SectionGuard>
      <SectionGuard><CallModelRow kind="ear" /></SectionGuard>
      <MoreSettings testId="settings-general-more">
        {advanced(['voiceLocale'])}
        <SectionGuard><OcrLanguagePicker value={localSettings.ocrLanguages ?? ''} onChange={(next) => saveField({ ocrLanguages: next })} /></SectionGuard>
        {/* 0.1.58 §1: raw tool data under a reply's steps — off for everyone who does not ask. */}
        <SettingRow name={t('process.techTitle')} full={t('process.techBody')} changed={localSettings.showTechnicalDetails ?? false}>
          <Switch id="settings-technical-details" testId="settings-technical-details" label={t('process.techTitle')}
            checked={localSettings.showTechnicalDetails ?? false} onChange={(v) => saveField({ showTechnicalDetails: v })} />
        </SettingRow>
      </MoreSettings>
    </>,
    models: <>
      <SectionGuard><ProviderConfigList
        startCollapsed
        llmProviders={llmProviders}
        providerConfigs={providerConfigs}
        onConfigsChange={(updated) => onProviderConfigsChange?.(updated)}
      /></SectionGuard>
      <SectionGuard><ModelRolesSection
        values={{
          routerConfigId: localSettings.routerConfigId ?? '',
          visionConfigId: localSettings.visionConfigId ?? '',
          routerModel: localSettings.routerModel ?? '',
          visionModel: localSettings.visionModel ?? '',
        }}
        onMainChange={async (configId, model) => {
          // 0.1.58 §6: the default = the primary config on the chosen model.
          const target = (providerConfigs ?? []).find((c) => c.id === configId);
          if (target && target.model !== model) await updateProviderConfig(configId, { model });
          await setPrimaryProviderConfig(configId);
          onProviderConfigsChange?.(await listProviderConfigs());
        }}
        onChange={(key, v) => saveField({ [key]: v } as Partial<AppSettings>)}
        providerConfigs={providerConfigs ?? []}
      /></SectionGuard>
    </>,
    abilities: <>
      {advanced(['mode', 'defaultRead', 'workspace', 'terminal'])}
      <SectionGuard><HandsSection /></SectionGuard>
      <SectionGuard><RememberedAnswers titles={conversationTitles} onOpenConversation={onOpenConversation} onLoaded={rememberedLoaded} /></SectionGuard>
      <MoreSettings testId="settings-abilities-more">{advanced(['folderRules', 'network', 'lan', 'ssh', 'timeout'])}</MoreSettings>
    </>,
    background: <>
      <SectionGuard><ProactiveSection only={['looking']} /></SectionGuard>
      <SectionGuard><AutomationSection
        heartbeatEnabled={localSettings.heartbeatEnabled ?? false}
        onHeartbeatEnabledChange={(v) => saveField({ heartbeatEnabled: v })}
        heartbeatChecklist={localSettings.heartbeatChecklist ?? ''}
        onHeartbeatChecklistChange={(v) => saveField({ heartbeatChecklist: v })}
      /></SectionGuard>
      {advanced(['budget', 'goalMode'])}
    </>,
    memory: <>
      {memoryData(['remember', 'practices', 'record', 'backup'])}
      <MoreSettings testId="settings-memory-more">{memoryData(['retention', 'deletions'])}</MoreSettings>
    </>,
    connections: <>
      <SectionGuard><PhoneSection enabled={localSettings.phoneBridgeEnabled ?? false} onEnabledChange={(v) => saveField({ phoneBridgeEnabled: v })} /></SectionGuard>
      {searchTools('search')}
      <MoreSettings testId="settings-connections-more">
        {searchTools('github')}
        <SectionGuard><AccessTokenSettings
          backendStatus={backendStatus}
          mcpServerEnabled={localSettings.mcpServerEnabled ?? false}
          onMcpServerChange={(v) => saveField({ mcpServerEnabled: v })}
        /></SectionGuard>
      </MoreSettings>
    </>,
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background select-none relative">
      {/* Header bar */}
      <div className="sr-only">
        {/* Was a hardcoded English string naming the Diagnostics screen — wrong
            twice over: untranslatable, and describing a different page than the
            one it sat on. The old wording is deliberately not quoted here: the
            guard for this greps the source, and unlike the backend's AST guard
            it cannot tell a comment from a rendered string. A strict guard that
            costs one reworded comment is the better trade. */}
        <h1 className="sr-only">{t('settings.pageTitle')}</h1>
        <p className="text-xs text-muted-foreground font-sans mt-1.5 leading-relaxed">
          {t('settings.headerLore')}
        </p>
      </div>

      {/* Arslan cannot be reached: nothing on this page can be saved. */}
      {backendStatus === 'offline' && (
        <div role="status" className="mx-auto w-full max-w-[700px] shrink-0 px-[30px] pt-5 text-[13px]">
          <p className="text-danger">{t('ledger.empty_backend_offline')}</p>
          <p className="text-[12px] text-muted-foreground">{t('settings.offlineBody')}</p>
        </div>
      )}

      {/* Every change is saved by itself: no Save button, only what happened to the last one. */}
      <OpenedAt.Provider value={highlighted}>
        <SettingsShell activeSection={activeSection} onSectionChange={setActiveSection} onBack={onBack} foot={<AboutSection />}
          status={saveStatus === 'error' ? <span role="alert" className="text-danger">{saveError ?? t('settings.saveFailed')}</span>
            : saveStatus === 'saving' ? <><Loader2 aria-hidden className="h-3 w-3 animate-spin" />{t('settings.savingLabel')}</>
            : saveStatus === 'saved' ? <span id="settings-saved-tick">{t('settings.savedTick')}</span> : null}>
          {sections}
        </SettingsShell>
      </OpenedAt.Provider>
    </div>
  );
}
