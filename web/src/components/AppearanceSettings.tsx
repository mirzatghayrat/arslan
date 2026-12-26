import { useTranslation } from "react-i18next";
import { useThemeStore } from "../stores/themeStore";

export function AppearanceSettings() {
  const { t } = useTranslation();
  const { mode, setMode } = useThemeStore();
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs font-bold text-foreground">{t("settings.mode")}</span>
        {/* Three choices, not a toggle. "System" is not a third colour — it is
            a standing instruction to follow the OS, which the store keeps
            honouring via a prefers-color-scheme listener. A two-state toggle
            had no way to express "whatever my Mac is doing". */}
        <div role="radiogroup" aria-label={t("settings.mode")} className="flex flex-wrap gap-1">
          {(["light", "dark", "system"] as const).map((m) => (
            <button
              key={m}
              role="radio"
              aria-checked={mode === m}
              onClick={() => setMode(m)}
              className={`rounded-lg border px-2.5 py-1.5 text-[11px] transition-all ${
                mode === m
                  ? "border-primary/40 bg-primary/10 text-primary-text font-bold"
                  : "border-border text-muted-foreground hover:text-foreground hover:bg-surface-raised"
              }`}
            >
              {t(m === "light" ? "settings.modeLight"
                 : m === "dark" ? "settings.modeDark" : "settings.modeSystem")}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
