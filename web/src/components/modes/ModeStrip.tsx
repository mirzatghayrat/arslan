import { useTranslation } from "react-i18next";
import { modeInfo, REASON } from "./modes";
import { useSettingsStore } from "../../stores/settingsStore";
import type { PermissionModeControl } from "./usePermissionMode";

/**
 * S5a: above the thread composer. In Plan, the Start button and what it starts in (the mode before plan, else the
 * default); while the server asks every step though nobody chose that, why; when undo can't save the folder, that its changes can't be
 * undone (#1266 row 3); in Full access with the sandbox switched off, or not starting on this Mac, what commands can do
 * then. Otherwise nothing. The last two stack in that order, neither hiding the other. Start sits here, not in a plan block in
 * the conversation as the demo had it: S5a has no plan message to hang it on.
 */
export default function ModeStrip({ pm }: { pm: PermissionModeControl }) {
  const { t } = useTranslation();
  const { state, defaultMode } = pm;
  // Only a setting the window has read as off: unknown (no settings yet, or the field missing) says nothing. Nor with
  // the terminal itself switched off: no command runs then.
  const terminalOn = useSettingsStore((s) => s.settings?.orchestrator_shell_enabled !== "false");
  const sandboxOff = useSettingsStore((s) => s.settings?.terminal_sandbox_enabled === false);
  if (!state) return null;
  // A side chat's Plan is its parent's: Start is pressed there, never here (SIDE-1).
  if (state.chosen === "plan" && !pm.inherited) {
    return (
      <div className="max-w-4xl mx-auto mb-2 flex items-center gap-3 text-[12px] text-muted-foreground">
        <button type="button" onClick={() => void pm.start()} data-testid="mode-start"
          className="min-h-[44px] rounded-lg bg-primary px-4 font-medium text-primary-foreground hover:bg-primary-hover">
          {t("modes.start")}</button>
        <span data-testid="mode-starts-in">{t("modes.startsIn", { mode: t(modeInfo(state.previous ?? defaultMode).name) })}</span>
      </div>
    );
  }
  const why = state.fallback || state.ask_reason;
  if (!why) {
    // #1266 row 3: undo can't save this folder. Steps still run as the mode says; this one notice says so.
    const undoOff = !!state.undo_off && state.chosen !== "plan" && state.chosen !== "ask";
    // The mode in force (not only the one chosen) is Full access, and there is no sandbox: the switch is off, or it
    // can't start here.
    const noSandbox = terminalOn && (sandboxOff || !!state.no_sandbox) && state.chosen === "full_access" && state.mode === "full_access";
    if (!undoOff && !noSandbox) return null;
    return (
      <>
        {undoOff && (
          <div role="status" data-testid="mode-undo-off"
            className="max-w-4xl mx-auto mb-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-[13px] text-foreground">
            {t("modes.undoOffBanner")}
          </div>
        )}
        {noSandbox && (
          <div role="status" data-testid="mode-sandbox-off"
            className="max-w-4xl mx-auto mb-2 rounded-lg border border-danger/40 bg-danger/10 px-3 py-2 text-[13px] text-foreground">
            {t(sandboxOff ? "modes.sandboxOffBanner" : "modes.noSandboxBanner")}
          </div>
        )}
      </>
    );
  }
  const text = state.fallback ? t("modes.fallbackBanner", { reason: t(REASON[state.fallback]) })
    : t("modes.unreadBanner", { reason: t(REASON[why]) });
  return (
    <div role="status" data-testid="mode-fallback"
      className="max-w-4xl mx-auto mb-2 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-[13px] text-foreground">
      {text}
    </div>
  );
}
