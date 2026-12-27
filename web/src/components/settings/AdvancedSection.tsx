/**
 * The settings that save through the host's one form: permissions, commands, other computers, voice, background work.
 * Each block is one or two rows and stands where SettingsScreen puts it (`only`). It owns no persistence.
 */

import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { LANGUAGE_OPTIONS } from '../../lib/languages';
import { VOICE_LOCALE_BY_CODE } from '../../lib/speech';
import Select from '../Select';
import SshIdentityPanel from './SshIdentityPanel';
import SshNodesPanel from './SshNodesPanel';
import SandboxNetworkPanel from './SandboxNetworkPanel';
import { Segments, SettingRow, Switch } from './Row';
import SectionGuard from './SectionGuard';
import type { VoiceMode } from '../../types';
import type { ChoosableMode, PermissionMode } from '../../api/permissionMode';
import { MODES, modeInfo } from '../modes/modes';

export type BackgroundJobBudget = 'lean' | 'standard' | 'ample';
// Mirrors arslan/execution_budget.TIERS (the soft limits; K4a: a chat turn's too). A backend test
// pins the same numbers, so the two cannot drift silently.
export const JOB_TIER_NUMBERS: Record<BackgroundJobBudget, { requests: number; tools: number; tokens: string; minutes: number }> = {
  lean: { requests: 60, tools: 40, tokens: '300k', minutes: 15 },
  standard: { requests: 120, tools: 80, tokens: '1.2M', minutes: 30 },
  ample: { requests: 240, tools: 160, tokens: '2.4M', minutes: 60 },
};

export interface AdvancedSectionProps {
  /** Whether Arslan may use the terminal (0.1.48: on by default). */
  orchestratorShellEnabled: boolean;
  onOrchestratorShellChange: (value: boolean) => void;
  /** S5a: the permission mode a new conversation starts in. */
  defaultPermissionMode: PermissionMode;
  onDefaultPermissionModeChange: (value: ChoosableMode) => void;
  /** The stored default can't be read, so the server asks every step until one is chosen. */
  defaultPermissionModeUnread?: boolean;
  /** 0.1.51 P3: commands run in the workspace sandbox (on by default). Optional so older hosts still render. */
  terminalSandboxEnabled?: boolean;
  onTerminalSandboxChange?: (value: boolean) => void;
  /** SBX settings: sandboxed commands may use macOS's certificate checks (default off). */
  sandboxSystemCertificates?: boolean;
  onSandboxSystemCertificatesChange?: (value: boolean) => void;
  /** 0.1.43: where a background job wraps up. Optional so older hosts still render. */
  backgroundJobBudget?: BackgroundJobBudget;
  onBackgroundJobBudgetChange?: (value: BackgroundJobBudget) => void;
  /** Directory the file tools may work in. Empty = unset = tools not offered. */
  workspaceDir: string;
  onWorkspaceDirChange: (value: string) => void;
  /** S3b: the workspace is on another volume than Arslan's data: its changes can't be undone. */
  workspaceOtherVolume?: boolean;
  /** May Arslan look at what is on the local network? Default OFF. */
  lanDiscoveryEnabled: boolean;
  onLanDiscoveryChange: (value: boolean) => void;
  defaultReadEnabled: boolean;
  onDefaultReadChange: (value: boolean) => void;
  /** K10-1 / L11-0: read a folder's AGENTS.md (or CLAUDE.md) each turn; default on. */
  folderRulesEnabled?: boolean;
  onFolderRulesChange?: (value: boolean) => void;
  /** L7: goal mode (mock item 8); default off. */
  goalMode?: boolean;
  onGoalModeChange?: (value: boolean) => void;
  voiceInputLocale: string;
  onVoiceInputLocaleChange: (value: string) => void;
  /** How the microphone is used: not at all, held, or always listening. */
  voiceMode: VoiceMode;
  onVoiceModeChange: (value: VoiceMode) => void;
  /** Conversation mode: silence (ms) after speech that ends a sentence. */
  voiceEndpointSilenceMs: number;
  onVoiceEndpointSilenceChange: (value: number) => void;
  /** v0.1.66 (7): seconds a tool may run when it declares no limit of its own. */
  toolTimeoutS?: number;
  onToolTimeoutChange?: (value: number) => void;
  /** May Arslan log into another machine over SSH? Default OFF, separately. */
  sshEnabled: boolean;
  onSshChange: (value: boolean) => void;
  /** 0.1.55 §11: render only these blocks (each lives in a different section now). */
  only?: AdvancedBlock[];
}

export type AdvancedBlock = 'mode' | 'defaultRead' | 'workspace' | 'terminal' | 'folderRules' | 'network' | 'lan' | 'ssh'
  | 'timeout' | 'budget' | 'goalMode' | 'voice' | 'voiceLocale';

export default function AdvancedSection({
  orchestratorShellEnabled,
  onOrchestratorShellChange,
  defaultPermissionMode,
  onDefaultPermissionModeChange,
  defaultPermissionModeUnread = false,
  terminalSandboxEnabled = true,
  onTerminalSandboxChange,
  sandboxSystemCertificates = false,
  onSandboxSystemCertificatesChange,
  backgroundJobBudget = 'standard',
  onBackgroundJobBudgetChange,
  workspaceDir,
  onWorkspaceDirChange,
  workspaceOtherVolume = false,
  lanDiscoveryEnabled,
  onLanDiscoveryChange,
  defaultReadEnabled,
  onDefaultReadChange,
  folderRulesEnabled = true,
  onFolderRulesChange,
  goalMode = false,
  onGoalModeChange,
  voiceInputLocale,
  onVoiceInputLocaleChange,
  voiceMode,
  onVoiceModeChange,
  voiceEndpointSilenceMs,
  onVoiceEndpointSilenceChange,
  toolTimeoutS = 20,
  onToolTimeoutChange,
  sshEnabled,
  onSshChange,
  only,
}: AdvancedSectionProps) {
  const { t } = useTranslation();
  // Gone as soon as a mode is picked, before the server answers.
  const defaultUnread = defaultPermissionModeUnread && defaultPermissionMode === 'ask';

  const talks = voiceMode === 'conversation';
  const onOff = (name: string, full: ReactNode, id: string, testId: string, checked: boolean, onChange: ((v: boolean) => void) | undefined,
    byDefault: boolean, short?: string) => (
    <SettingRow name={t(name)} short={short && t(short)} full={full} changed={checked !== byDefault}>
      <Switch id={id} testId={testId} label={t(name)} checked={checked} onChange={onChange} />
    </SettingRow>
  );

  // The blocks, in the order of the page. Without `only`, all of them.
  const blocks: [AdvancedBlock, ReactNode][] = [
    // S5a: the mode a new conversation starts in, shown with commands off too (modes govern writes, MCP, apps and
    // schedules, not only commands). Each conversation switches its own from the composer.
    ['mode', <SettingRow name={t('settings.labelDefaultPermissionMode')} short={t('settingsPage.modes')}
      warning={defaultUnread && <p data-testid="settings-default-mode-unread" role="note">{t('settings.defaultPermissionModeUnread')}</p>}
      full={<><p>{t('settings.defaultPermissionModeDesc')}</p>
        {/* R63 (user 10-24): where to take a turn back, under a default that changes files unasked. */}
        {(defaultPermissionMode === 'ask_risky' || defaultPermissionMode === 'full_access') &&
          <p data-testid="shell-policy-undo-pointer">{t('settings.shellPolicyUndoPointer')}</p>}</>}>
      <Select onRow id="settings-default-permission-mode" value={defaultUnread ? '' : defaultPermissionMode}
        placeholder={t(defaultUnread ? 'modes.askForNow' : modeInfo(defaultPermissionMode).name)}
        onChange={(v) => onDefaultPermissionModeChange(v as ChoosableMode)}
        options={MODES.map((m) => ({ value: m.mode, label: t(m.name), note: t(`settingsPage.mode_${m.mode}`) }))}
        ariaLabel={t('settings.labelDefaultPermissionMode')} />
    </SettingRow>],
    // Default read (spec 2026-08-24): ON by default, because reading is the low-risk half and what makes a fresh install
    // useful. Off = the working folder only.
    ['defaultRead', onOff('settings.labelDefaultRead', t('settings.defaultReadDesc'), 'settings-default-read', 'default-read-toggle',
      defaultReadEnabled, onDefaultReadChange, true, 'settingsPage.read')],
    // Where Arslan saves its work. Empty = Arslan's own folder (~/Arslan).
    ['workspace', <SettingRow name={<label htmlFor="workspace-dir">{t('settings.labelWorkspaceDir')}</label>} full={t('settings.workspaceDirHint')}
      warning={workspaceOtherVolume && <p data-testid="settings-workspace-other-volume">{t('settings.workspaceOtherVolume')}</p>}>
      <input id="workspace-dir" type="text" data-testid="settings-workspace-dir" value={workspaceDir} title={workspaceDir || undefined}
        onChange={(e) => onWorkspaceDirChange(e.target.value)} placeholder={t('settings.workspaceDirPlaceholder')} className="set-value" />
    </SettingRow>],
    ['terminal', <>
      {onOff('settings.labelOrchestratorShell', t('settings.orchestratorShellDesc'), 'settings-shell-toggle', 'settings-shell-toggle',
        orchestratorShellEnabled, onOrchestratorShellChange, true, 'settingsPage.commands')}
      {orchestratorShellEnabled && <SettingRow name={t('settings.labelTerminalSandbox')} short={t('settingsPage.sandbox')} full={t('settings.terminalSandboxDesc')}
        warning={!terminalSandboxEnabled && <p data-testid="settings-terminal-sandbox-off-note" role="note" className="text-danger">{t('settings.terminalSandboxOffNote')}</p>}>
        <Switch id="settings-terminal-sandbox-toggle" testId="settings-terminal-sandbox-toggle" label={t('settings.labelTerminalSandbox')}
          checked={terminalSandboxEnabled} onChange={onTerminalSandboxChange} />
      </SettingRow>}
    </>],
    // K10-1 / L11-0 (the user's pick): ON by default, as Claude Code and Codex read these files.
    ['folderRules', onOff('workbench.rulesSetting', t('workbench.rulesSettingDesc'), 'settings-folder-rules', 'folder-rules-toggle',
      folderRulesEnabled, onFolderRulesChange, true)],
    // SBX settings: what a command in the sandbox may reach.
    ['network', orchestratorShellEnabled && <SandboxNetworkPanel systemCertificates={sandboxSystemCertificates}
      onSystemCertificatesChange={onSandboxSystemCertificatesChange} />],
    // Local network discovery (P3a). Read-only, and off until chosen.
    ['lan', onOff('settings.labelLanDiscovery', t('settings.lanDiscoveryDesc'), 'settings-lan-discovery', 'lan-discovery-toggle',
      lanDiscoveryEnabled, onLanDiscoveryChange, false, 'settingsPage.lan')],
    // Reaching another machine (P3b). A separate consent from discovery: seeing a machine and logging into it are
    // different decisions.
    ['ssh', <SettingRow name={t('settings.labelSsh')} short={t('settingsPage.ssh')} full={t('settings.sshDesc')} changed={sshEnabled}
      below={sshEnabled && <div className="flex flex-col gap-3"><SshIdentityPanel /><SshNodesPanel /></div>}>
      <Switch id="settings-ssh" testId="ssh-toggle" label={t('settings.labelSsh')} checked={sshEnabled} onChange={onSshChange} />
    </SettingRow>],
    // v0.1.66 (7): the time limit of a tool that declares none (a command keeps its own). Clamped 10-120 s.
    ['timeout', onToolTimeoutChange && <SettingRow name={t('settings.labelToolTimeout')} full={t('settings.toolTimeoutDesc')} changed={toolTimeoutS !== 20}>
      <input data-testid="tool-timeout" type="number" min={10} max={120} step={5} value={toolTimeoutS} aria-label={t('settings.labelToolTimeout')}
        onChange={(e) => {
          const n = Number.parseInt(e.target.value, 10);
          onToolTimeoutChange(Math.min(120, Math.max(10, Number.isNaN(n) ? 20 : n)));
        }} className="set-value" />
      <span aria-hidden className="text-muted-foreground">{t('settingsPage.seconds')}</span>
    </SettingRow>],
    // 0.1.43: where a background job stops gathering and writes up its result.
    ['budget', onBackgroundJobBudgetChange && <SettingRow name={t('jobs.budgetLabel')}
      full={<span data-testid="job-budget-desc">{t('jobs.budgetDesc', JOB_TIER_NUMBERS[backgroundJobBudget])}</span>}>
      <Segments id="settings-background-job-budget" label={t('jobs.budgetLabel')} value={backgroundJobBudget} onChange={onBackgroundJobBudgetChange}
        options={(['lean', 'standard', 'ample'] as const).map((value) => ({ value, label: t(`jobs.budgetTier.${value}`) }))} />
    </SettingRow>],
    ['goalMode', onOff('jobs.goal.setting', t('jobs.goal.settingDesc'), 'settings-goal-mode', 'goal-mode-toggle', goalMode, onGoalModeChange, false)],
    // How the microphone is used. Conversation is not offered until voice calls exist (the user, 2026-12-26): only someone
    // who has it chosen sees it, with the pause that ends a sentence, so they can leave it. DELETE-BY: the release that has
    // voice calls, with `talks`.
    ['voice', <>
      <SettingRow name={t('settings.labelVoiceMode')} full={talks ? t('settings.voiceModeDesc') : undefined}>
        <Segments testId="voice-mode" label={t('settings.labelVoiceMode')} value={voiceMode} onChange={onVoiceModeChange} options={[
          { value: 'off', label: t('settings.voiceModeOff') }, { value: 'push_to_talk', label: t('settings.voiceModePushToTalk') },
          ...(talks ? [{ value: 'conversation' as const, label: t('settings.voiceModeConversation') }] : [])]} />
      </SettingRow>
      {/* Clamped: below 300 ms every breath ends a sentence, above 3 s the app feels deaf (spec §3.1). */}
      {talks && <SettingRow name={t('settings.labelVoiceEndpointSilence')} full={t('settings.voiceEndpointSilenceDesc')}>
        <input data-testid="voice-endpoint-silence" type="number" min={300} max={3000} step={100} value={voiceEndpointSilenceMs}
          aria-label={t('settings.labelVoiceEndpointSilence')} onChange={(e) => {
            const n = Number.parseInt(e.target.value, 10);
            onVoiceEndpointSilenceChange(Math.min(3000, Math.max(300, Number.isNaN(n) ? 900 : n)));
          }} className="set-value" />
      </SettingRow>}
    </>],
    // The language you SPEAK, apart from the interface language on purpose: reading an English interface while speaking
    // Chinese is the ordinary case, not the edge one.
    ['voiceLocale', <SettingRow name={t('settings.labelVoiceInputLocale')} full={t('settings.voiceInputLocaleDesc')} changed={voiceInputLocale !== ''}>
      <select data-testid="voice-input-locale" aria-label={t('settings.labelVoiceInputLocale')} value={voiceInputLocale}
        onChange={(e) => onVoiceInputLocaleChange(e.target.value)} className="set-value">
        <option value="">{t('settingsPage.sameAsInterface')}</option>
        {LANGUAGE_OPTIONS.map((o) => <option key={o.code} value={VOICE_LOCALE_BY_CODE[o.code] ?? o.code}>{o.label}</option>)}
      </select>
    </SettingRow>],
  ];
  return <>{blocks.filter(([k]) => !only || only.includes(k)).map(([k, node]) => <SectionGuard key={k}>{node}</SectionGuard>)}</>;
}
