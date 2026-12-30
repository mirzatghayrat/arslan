import { useTranslation } from "react-i18next";
import { useThemeStore } from "../stores/themeStore";
import { Segments, SettingRow } from "./settings/Row";

/** Light, dark, or as the Mac is: "system" is a standing instruction, which the store keeps by following prefers-color-scheme. */
export function AppearanceSettings() {
  const { t } = useTranslation();
  const { mode, setMode } = useThemeStore();
  return (
    <SettingRow name={t("settings.mode")}>
      <Segments label={t("settings.mode")} value={mode} onChange={setMode} options={[
        { value: "light", label: t("settings.modeLight") }, { value: "dark", label: t("settings.modeDark") },
        { value: "system", label: t("settings.modeSystem") }]} />
    </SettingRow>
  );
}
