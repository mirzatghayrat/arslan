/**
 * The one place a UI language code becomes a BCP-47 tag a speech engine wants.
 *
 * Exported as a table rather than hidden in a switch because the settings
 * picker needs the same mapping: two copies would drift, and a drifted voice
 * locale is exactly the bug that made an English voice read Chinese.
 */
export const VOICE_LOCALE_BY_CODE: Record<string, string> = {
  zh: "zh-CN",
  "zh-cn": "zh-CN",
  ja: "ja-JP",
  de: "de-DE",
  fr: "fr-FR",
  es: "es-ES",
  en: "en-US",
};

/** Map the app's language setting to a BCP-47 tag. Unknown codes read as en-US. */
export function voiceLangFor(appLanguage: string | undefined): string {
  return VOICE_LOCALE_BY_CODE[(appLanguage || "").toLowerCase()] ?? "en-US";
}

/** The language of a call: the one he set if a call can be in it, else the app's. The server judges a stored one the same way. */
export function callLocale(stored: string | undefined, appLanguage: string | undefined): string {
  const own = (stored || "").trim();
  return Object.values(VOICE_LOCALE_BY_CODE).includes(own) ? own : voiceLangFor(appLanguage);
}

/**
 * The language he most likely speaks: the one they said they
 * SPEAK, else the interface language.
 */
export function preferredVoiceLocale(
  voiceInputLocale: string | undefined,
  appLanguage: string | undefined,
): string {
  return (voiceInputLocale || "").trim() || voiceLangFor(appLanguage);
}
