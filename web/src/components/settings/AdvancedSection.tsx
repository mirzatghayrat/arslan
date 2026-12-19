/**
 * AdvancedSection — the "Advanced" settings section.
 *
 * Self-contained card lifted verbatim out of SettingsScreen's `advanced` slot.
 * Per spec B1 this section groups: the diagnostic-telemetry toggle, the
 * terminal toggle + the commands the user said never to ask about again, the
 * mode for new conversations (S5a), workspace, voice input, LAN/SSH reach, background-job budget.
 *
 * Presentational: owns NO persistence. onChange callbacks are value-based so the
 * host keeps the exact save path it had before extraction (Task 6 owns save).
 */

import React from 'react';
import { useTranslation } from 'react-i18next';
import { LANGUAGE_OPTIONS } from '../../lib/languages';
import { VOICE_LOCALE_BY_CODE } from '../../lib/speech';
import { AlertTriangle, Sliders } from 'lucide-react';
import Select from '../Select';
import McpTokenControl from './McpTokenControl';
import SshIdentityPanel from './SshIdentityPanel';
import SshNodesPanel from './SshNodesPanel';
import SandboxNetworkPanel from './SandboxNetworkPanel';
import BrowserPanel from '../BrowserPanel';
import { DEFAULT_TASK_USD_CAP } from '../../api/adapters';
import type { VoiceMode } from '../../types';
import type { PermissionMode } from '../../api/permissionMode';
import { MODES } from '../modes/modes';

export type BackgroundJobBudget = 'lean' | 'standard' | 'ample';
// Mirrors arslan/execution_budget.TIERS (the soft limits; K4a: a chat turn's too). A backend test
// pins the same numbers, so the two cannot drift silently.
export const JOB_TIER_NUMBERS: Record<BackgroundJobBudget, { requests: number; tools: number; tokens: string; minutes: number }> = {
  lean: { requests: 60, tools: 40, tokens: '300k', minutes: 15 },
  standard: { requests: 120, tools: 80, tokens: '600k', minutes: 30 },
  ample: { requests: 240, tools: 160, tokens: '1.2M', minutes: 60 },
};

/** K4a: per-task dollar caps offered, US$ (the server takes up to 100). */
export const USD_CAPS = [0.5, 1, 2, 5, 10, 20];

export interface AdvancedSectionProps {
  /** Diagnostic-telemetry opt-in. */
  telemetry: boolean;
  onTelemetryChange: (value: boolean) => void;
  /** Whether Arslan may use the terminal (0.1.48: on by default). */
  orchestratorShellEnabled: boolean;
  onOrchestratorShellChange: (value: boolean) => void;
  /** S5a: the permission mode a new conversation starts in. */
  defaultPermissionMode: PermissionMode;
  onDefaultPermissionModeChange: (value: PermissionMode) => void;
  /** 0.1.51 P3: commands run in the workspace sandbox (on by default). Optional so older hosts still render. */
  terminalSandboxEnabled?: boolean;
  onTerminalSandboxChange?: (value: boolean) => void;
  /** SBX settings: sandboxed commands may use macOS's certificate checks (default off). */
  sandboxSystemCertificates?: boolean;
  onSandboxSystemCertificatesChange?: (value: boolean) => void;
  /** 0.1.43: where a background job wraps up. Optional so older hosts still render. */
  backgroundJobBudget?: BackgroundJobBudget;
  onBackgroundJobBudgetChange?: (value: BackgroundJobBudget) => void;
  /** K4a: the per-task dollar cap (US$). Optional so older hosts still render. */
  taskUsdCap?: number;
  onTaskUsdCapChange?: (value: number) => void;
  /** K4a: the dollar cap's off switch (default on). Off keeps the amount for when it is turned back on. */
  taskUsdCapEnabled?: boolean;
  onTaskUsdCapEnabledChange?: (value: boolean) => void;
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
  /** No card and title: the section around it provides them. */
  bare?: boolean;
}

export type AdvancedBlock = 'telemetry' | 'workspace' | 'defaultRead' | 'folderRules' | 'goalMode' | 'voice' | 'lan' | 'ssh' | 'terminal' | 'budget' | 'browser';

// Moved out of here, deliberately, and the moves are the point of the redesign:
//   mcpServerEnabled  → AccessTokenSettings (beside the token that guards it)

export default function AdvancedSection({
  telemetry,
  onTelemetryChange,
  orchestratorShellEnabled,
  onOrchestratorShellChange,
  defaultPermissionMode,
  onDefaultPermissionModeChange,
  terminalSandboxEnabled = true,
  onTerminalSandboxChange,
  sandboxSystemCertificates = false,
  onSandboxSystemCertificatesChange,
  backgroundJobBudget = 'standard',
  onBackgroundJobBudgetChange,
  taskUsdCap = DEFAULT_TASK_USD_CAP,
  onTaskUsdCapChange,
  taskUsdCapEnabled = true,
  onTaskUsdCapEnabledChange,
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
  bare = false,
}: AdvancedSectionProps) {
  const { t } = useTranslation();

  // 0.1.55 §11: the blocks of this card, so Settings can place each in its new home
  // (voice → General, telemetry → Memory & privacy, budget → Background, the rest →
  // What Arslan may do). Without `only`, all of them, in the old order.
  const blocks: [AdvancedBlock, React.ReactNode][] = [
    ['telemetry', (<>
        {/* Toggle telemetry */}
        <div className="flex items-center justify-between">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelTelemetry')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.telemetryDesc')}
            </p>
          </div>
          <input
            id="settings-telemetry-toggle"
            type="checkbox"
            checked={telemetry}
            onChange={(e) => onTelemetryChange(e.target.checked)}
            className="kit-switch"
          />
        </div>
    </>)],
    ['workspace', (<>
        {/* Where Arslan saves its work. Empty = Arslan's own folder (~/Arslan). */}
        <div className="space-y-1.5">
          <label htmlFor="workspace-dir" className="text-[11px] font-mono text-muted-foreground">
            {t('settings.labelWorkspaceDir')}
          </label>
          <input
            id="workspace-dir"
            type="text"
            data-testid="settings-workspace-dir"
            value={workspaceDir}
            onChange={(e) => onWorkspaceDirChange(e.target.value)}
            placeholder={t('settings.workspaceDirPlaceholder')}
            className="w-full bg-surface border border-border-strong focus:border-primary focus:outline-none rounded-lg px-3 py-2 text-[12px] text-foreground font-mono"
          />
          <p className="text-[10.5px] text-subtle-foreground font-sans">
            {t('settings.workspaceDirHint')}
          </p>
          {workspaceOtherVolume && <p className="text-[10.5px] text-warning font-sans" data-testid="settings-workspace-other-volume">
            {t('settings.workspaceOtherVolume')}
          </p>}
        </div>
    </>)],
    ['defaultRead', (<>
        {/* Default read (spec 2026-08-24). ON by default — the one switch here
            that ships enabled, because reading is the low-risk half and it is
            what makes a fresh install useful. Turning it off reverts to
            "workspace only". */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">
              {t('settings.labelDefaultRead')}
            </h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.defaultReadDesc')}
            </p>
          </div>
          <input
            id="settings-default-read"
            data-testid="default-read-toggle"
            type="checkbox"
            checked={defaultReadEnabled}
            onChange={(e) => onDefaultReadChange(e.target.checked)}
            className="kit-switch mt-0.5"
          />
        </div>
    </>)],
    ['folderRules', (<>
        {/* K10-1 / L11-0 (the user's pick): ON by default, as Claude Code and Codex read these files. Off for a
            folder the user doesn't trust, such as a cloned repo. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('workbench.rulesSetting')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('workbench.rulesSettingDesc')}</p>
          </div>
          <input
            id="settings-folder-rules"
            data-testid="folder-rules-toggle"
            type="checkbox"
            checked={folderRulesEnabled}
            onChange={(e) => onFolderRulesChange?.(e.target.checked)}
            className="kit-switch mt-0.5"
          />
        </div>
    </>)],
    ['goalMode', (<>
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('jobs.goal.setting')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('jobs.goal.settingDesc')}</p>
          </div>
          <input id="settings-goal-mode" data-testid="goal-mode-toggle" type="checkbox" checked={goalMode}
            onChange={(e) => onGoalModeChange?.(e.target.checked)} className="kit-switch mt-0.5" />
        </div>
    </>)],
    ['voice', (<>
        {/* The language you SPEAK. Separate from the interface language on
            purpose: reading replies aloud followed the interface language and
            handed an English voice Chinese sentences, and reading an English
            UI while speaking Chinese is the ordinary case, not the edge one. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">
              {t('settings.labelVoiceInputLocale')}
            </h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.voiceInputLocaleDesc')}
            </p>
          </div>
          <select
            data-testid="voice-input-locale"
            value={voiceInputLocale}
            onChange={(e) => onVoiceInputLocaleChange(e.target.value)}
            className="text-[11px] font-mono bg-background border border-border rounded-lg px-2 py-1.5 shrink-0"
          >
            <option value="">{t('settings.labelLanguage')}</option>
            {LANGUAGE_OPTIONS.map((o) => (
              <option key={o.code} value={VOICE_LOCALE_BY_CODE[o.code] ?? o.code}>
                {o.label}
              </option>
            ))}
          </select>
        </div>

        {/* How the microphone is used. Conversation mode is opt-in: an app that
            listens all the time is a choice the user makes, never a default. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelVoiceMode')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.voiceModeDesc')}</p>
          </div>
          <select
            data-testid="voice-mode"
            value={voiceMode}
            onChange={(e) => onVoiceModeChange(e.target.value as VoiceMode)}
            className="text-[11px] font-mono bg-background border border-border rounded-lg px-2 py-1.5 shrink-0"
          >
            <option value="off">{t('settings.voiceModeOff')}</option>
            <option value="push_to_talk">{t('settings.voiceModePushToTalk')}</option>
            <option value="conversation">{t('settings.voiceModeConversation')}</option>
          </select>
        </div>

        {/* The one tunable of the endpointer (spec §3.1). Clamped: below 300 ms
            every breath ends a sentence, above 3 s the app feels deaf. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelVoiceEndpointSilence')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.voiceEndpointSilenceDesc')}</p>
          </div>
          <input
            data-testid="voice-endpoint-silence"
            type="number"
            min={300}
            max={3000}
            step={100}
            value={voiceEndpointSilenceMs}
            onChange={(e) => {
              const n = Number.parseInt(e.target.value, 10);
              onVoiceEndpointSilenceChange(Math.min(3000, Math.max(300, Number.isNaN(n) ? 900 : n)));
            }}
            className="w-24 text-[11px] font-mono bg-background border border-border rounded-lg px-2 py-1.5 shrink-0"
          />
        </div>
    </>)],
    ['lan', (<>
        {/* Local network discovery (P3a). Read-only, and off until chosen. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">
              {t('settings.labelLanDiscovery')}
            </h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.lanDiscoveryDesc')}
            </p>
          </div>
          <input
            id="settings-lan-discovery"
            data-testid="lan-discovery-toggle"
            type="checkbox"
            checked={lanDiscoveryEnabled}
            onChange={(e) => onLanDiscoveryChange(e.target.checked)}
            className="kit-switch mt-0.5"
          />
        </div>
    </>)],
    ['ssh', (<>
        {/* Reaching another machine (P3b). A separate consent from discovery:
            seeing a machine and logging into it are different decisions. */}
        <div className="flex items-start justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">
              {t('settings.labelSsh')}
            </h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.sshDesc')}
            </p>
          </div>
          <input
            id="settings-ssh"
            data-testid="ssh-toggle"
            type="checkbox"
            checked={sshEnabled}
            onChange={(e) => onSshChange(e.target.checked)}
            className="kit-switch mt-0.5"
          />
        </div>
        {sshEnabled ? <SshIdentityPanel /> : null}
        {sshEnabled ? <SshNodesPanel /> : null}
    </>)],
    ['terminal', (<>
        {/* Terminal (0.1.48): on by default; the policy decides what asks first. */}
        <div className="flex items-center justify-between">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelOrchestratorShell')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.orchestratorShellDesc')}
            </p>
          </div>
          <input
            id="settings-shell-toggle"
            type="checkbox"
            checked={orchestratorShellEnabled}
            onChange={(e) => onOrchestratorShellChange(e.target.checked)}
            className="kit-switch"
          />
        </div>

        {/* S5a: the mode a new conversation starts in, shown with the terminal off too (modes govern writes, MCP,
            apps and schedules, not only commands). Each conversation switches its own from the composer. */}
        <div className="flex items-center justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelDefaultPermissionMode')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
              {t('settings.defaultPermissionModeDesc')}
            </p>
            {/* R63 (user 10-24): where to take a turn back, under a default that changes files unasked. */}
            {(defaultPermissionMode === 'ask_risky' || defaultPermissionMode === 'full_access') && (
              <p data-testid="shell-policy-undo-pointer" className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
                {t('settings.shellPolicyUndoPointer')}
              </p>
            )}
          </div>
          <Select
            id="settings-default-permission-mode"
            value={defaultPermissionMode}
            onChange={(v) => onDefaultPermissionModeChange(v as PermissionMode)}
            options={MODES.map((m) => ({ value: m.mode, label: t(m.name) }))}
            className="w-56"
            triggerClassName="min-h-[44px]"
            ariaLabel={t('settings.labelDefaultPermissionMode')}
          />
        </div>
        {orchestratorShellEnabled && (
          <div className="flex items-start justify-between gap-4 pl-4 border-l-2 border-primary/20">
            <div>
              <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelTerminalSandbox')}</h4>
              <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
                {t('settings.terminalSandboxDesc')}
              </p>
              {!terminalSandboxEnabled && (
                <p data-testid="settings-terminal-sandbox-off-note" role="note"
                  className="text-[12px] leading-snug text-warning mt-1 max-w-xl">
                  {t('settings.terminalSandboxOffNote')}
                </p>
              )}
            </div>
            <input
              id="settings-terminal-sandbox-toggle"
              data-testid="settings-terminal-sandbox-toggle"
              type="checkbox"
              checked={terminalSandboxEnabled}
              onChange={(e) => onTerminalSandboxChange?.(e.target.checked)}
              className="kit-switch mt-0.5"
            />
          </div>
        )}
        {/* SBX settings (the mock the user OK'd): under the sandbox, the certificate switch and the trusted local devices. */}
        {orchestratorShellEnabled && (
          <SandboxNetworkPanel systemCertificates={sandboxSystemCertificates}
            onSystemCertificatesChange={onSandboxSystemCertificatesChange} />
        )}
        {/* S6: the remembered command rules and the conversations let out of the sandbox are listed with every other
            remembered answer, the last group of this page (RememberedAnswers). */}
        {/* v0.1.66 (7): the time limit of a tool that declares none (a command keeps its own). Clamped 10-120 s. */}
        {onToolTimeoutChange && (
          <div className="flex items-start justify-between gap-4">
            <div>
              <h4 className="text-[13px] font-medium text-foreground">{t('settings.labelToolTimeout')}</h4>
              <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">{t('settings.toolTimeoutDesc')}</p>
            </div>
            <input
              data-testid="tool-timeout"
              type="number"
              min={10}
              max={120}
              step={5}
              value={toolTimeoutS}
              onChange={(e) => {
                const n = Number.parseInt(e.target.value, 10);
                onToolTimeoutChange(Math.min(120, Math.max(10, Number.isNaN(n) ? 20 : n)));
              }}
              className="w-24 text-[11px] font-mono bg-background border border-border rounded-lg px-2 py-1.5 shrink-0"
            />
          </div>
        )}
    </>)],
    ['budget', (<>
        {/* 0.1.43: where a background job stops gathering and writes up its result. */}
        {onBackgroundJobBudgetChange && <>
        <div className="flex items-center justify-between gap-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('jobs.budgetLabel')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl" data-testid="job-budget-desc">
              {t('jobs.budgetDesc', JOB_TIER_NUMBERS[backgroundJobBudget])}
            </p>
          </div>
          <Select
            id="settings-background-job-budget"
            value={backgroundJobBudget}
            onChange={(v) => onBackgroundJobBudgetChange(v as BackgroundJobBudget)}
            options={(['lean', 'standard', 'ample'] as const).map(value => ({ value, label: t(`jobs.budgetTier.${value}`) }))}
            className="w-40"
            ariaLabel={t('jobs.budgetLabel')}
          />
        </div>
        </>}
        {/* K4a: the per-task dollar cap, on by default. A stored value outside the list is shown as itself. */}
        {onTaskUsdCapChange && (
        <div className="flex items-center justify-between gap-4 mt-4">
          <div>
            <h4 className="text-[13px] font-medium text-foreground">{t('jobs.usdCapLabel')}</h4>
            <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl" data-testid="task-usd-cap-desc">
              {t('jobs.usdCapDesc')}
            </p>
            {!taskUsdCapEnabled && (
              <p className="text-[12px] leading-snug text-muted-foreground mt-1 max-w-xl" data-testid="task-usd-cap-off-note">
                {t('jobs.usdCapOffNote')}
              </p>
            )}
          </div>
          <div className="flex items-center gap-3 shrink-0">
            {/* K4a (v0.1.64): off = no dollar cap; the amount stays stored, disabled, for when it is back on. */}
            {onTaskUsdCapEnabledChange && (
              <input
                id="settings-task-usd-cap-enabled"
                data-testid="settings-task-usd-cap-enabled"
                type="checkbox"
                aria-label={t('jobs.usdCapEnabledLabel')}
                checked={taskUsdCapEnabled}
                onChange={(e) => onTaskUsdCapEnabledChange(e.target.checked)}
                className="kit-switch"
              />
            )}
            <select data-testid="settings-task-usd-cap" aria-label={t('jobs.usdCapLabel')} value={taskUsdCap}
              disabled={!taskUsdCapEnabled}
              onChange={(e) => onTaskUsdCapChange(Number(e.target.value))}
              className="rounded-lg border border-border bg-background px-2 py-1 text-xs text-foreground w-40 disabled:opacity-50 disabled:cursor-not-allowed">
              {(USD_CAPS.includes(taskUsdCap) ? USD_CAPS : [...USD_CAPS, taskUsdCap].sort((a, b) => a - b))
                .map((value) => <option key={value} value={value}>{`$${value.toFixed(2)}`}</option>)}
            </select>
          </div>
        </div>)}
    </>)],
    ['browser', (<>
        {/* 0.1.42: moved here from the work panel's footer — this is the one
            place that sets up the browser runtime and runs a static preview. */}
        <BrowserSetupRow />
    </>)],
  ];
  const shown = blocks.filter(([k]) => !only || only.includes(k))
    .map(([k, node]) => <React.Fragment key={k}>{node}</React.Fragment>);
  if (bare) return <div className="space-y-4" data-testid="settings-advanced-blocks">{shown}</div>;
  return (
    <div className="bg-surface/60 border border-border rounded-2xl p-6 space-y-6">
      <div className="flex items-center gap-2 pb-4 border-b border-border/50 select-none">
        <Sliders className="w-4.5 h-4.5 text-primary-text" />
        <h3 className="text-xs font-semibold font-mono uppercase tracking-widest text-foreground leading-none">{t('settings.navAdvanced')}</h3>
      </div>
      <div className="space-y-4">{shown}</div>
    </div>
  );
}

function BrowserSetupRow() {
  const { t } = useTranslation();
  const [open, setOpen] = React.useState(false);
  return (
    <div className="flex items-center justify-between">
      <h4 className="text-[13px] font-medium text-foreground">{t('dock.staticPreview')}</h4>
      <button type="button" data-testid="settings-browser-setup" onClick={() => setOpen(true)}
        className="rounded-lg border border-border px-3 py-1.5 text-xs hover:bg-foreground/5">{t('ui.open')}</button>
      <BrowserPanel open={open} onClose={() => setOpen(false)} />
    </div>
  );
}
