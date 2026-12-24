const isWeb = (name: string) => /^https?:\/\//.test(name);

/** A page's name is its address; it reads better without the parts every address has. */
export const shownName = (name: string) => isWeb(name) ? name.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") : name;

/** What its icon goes by: a page's address may end in anything, and the server marks the name of what a model described
 *  or the Mac's text recognition read (server/services/ingest.py, ocr_fallback.py). */
export const iconName = (name: string) => isWeb(name) ? "page.html" : name.replace(/^\[OCR:(.+)\]$/, "$1").replace(/ \(image description\)$/, "");

/** The day it was added, with the year only when it is another one. */
export function dayOf(iso: string, language: string): string {
  const day = new Date(iso);
  return day.toLocaleDateString(language, { day: "numeric", month: "short",
    ...(day.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }) });
}

/** What he typed as an address, or null when it can't be one. */
export function webAddress(typed: string): string | null {
  const text = typed.trim();
  if (!text || /\s/.test(text)) return null;
  const address = /^https?:\/\//i.test(text) ? text.replace(/^https?/i, start => start.toLowerCase()) : `https://${text}`;
  try { return new URL(address).hostname.includes(".") ? address : null; } catch { return null; }
}
