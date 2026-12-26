import React from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Bot } from 'lucide-react';
import ProactiveDiagnosisCap from './ProactiveDiagnosisCap';

/**
 * Automation — everything that runs on its own and calls the model provider.
 *
 * The reason this section exists is not tidiness. A control that spends and is
 * shown nowhere is one the user cannot see or stop: background curation once
 * shipped that way, API-only. (Curation itself went in C8-3, v0.1.63.)
 *
 * Putting them together is what makes the honest copy possible: the lede states
 * once, for all of them, that these cost money and are off by default. Split
 * across sections, someone turns on the second one having never read the
 * first one's warning.
 */
export default function AutomationSection({
  heartbeatEnabled,
  onHeartbeatEnabledChange,
  heartbeatChecklist,
  onHeartbeatChecklistChange,
}: {
  heartbeatEnabled: boolean;
  onHeartbeatEnabledChange?: (v: boolean) => void;
  heartbeatChecklist: string;
  onHeartbeatChecklistChange?: (v: string) => void;
}) {
  const { t } = useTranslation();

  return (
    <div className="bg-surface border border-border rounded-2xl p-6" data-testid="settings-automation">
      <div className="flex items-center gap-2 mb-1">
        <Bot className="w-3.5 h-3.5 text-subtle-foreground" aria-hidden />
        <h3 className="text-xs font-semibold font-mono uppercase tracking-widest text-foreground leading-none">
          {t('settings.navAutomation')}
        </h3>
      </div>
      <p className="text-[11px] text-muted-foreground font-sans max-w-2xl mb-5">
        {t('settings.automationLede')}
      </p>

      <div className="space-y-5">
        {/* ── heartbeat: a checklist Arslan re-reads on a cadence (P2 §1.3) ─ */}
        <div className="space-y-2" data-testid="settings-heartbeat">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h4 className="text-[13px] font-medium text-foreground">
                {t('settings.labelHeartbeat')}
              </h4>
              <p className="text-[12px] leading-snug text-muted-foreground mt-0.5 max-w-xl">
                {t('settings.heartbeatDesc')}
              </p>
              <p className="mt-1 flex items-start gap-1.5 text-[11px] text-warning font-sans max-w-xl"
                 data-testid="heartbeat-spend-note">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-[1px]" aria-hidden />
                <span>{t('settings.heartbeatSpendNote')}</span>
              </p>
            </div>
            <input
              id="settings-heartbeat-toggle"
              data-testid="heartbeat-toggle"
              type="checkbox"
              checked={heartbeatEnabled}
              onChange={(e) => onHeartbeatEnabledChange?.(e.target.checked)}
              className="kit-switch mt-0.5"
            />
          </div>
          {heartbeatEnabled && (
            <textarea
              id="settings-heartbeat-checklist"
              data-testid="heartbeat-checklist"
              rows={5}
              value={heartbeatChecklist}
              onChange={(e) => onHeartbeatChecklistChange?.(e.target.value)}
              placeholder={t('settings.heartbeatPlaceholder')}
              className="w-full bg-background border border-border rounded-lg px-3 py-2 text-[11px] text-foreground font-sans focus:border-primary focus:outline-none"
            />
          )}
        </div>

        <div className="h-[1px] bg-border/40" />

        {/* ── proactivity's cause guesses (0.1.47): capped per day, off by default ─ */}
        <ProactiveDiagnosisCap />
      </div>
    </div>
  );
}
