/**
 * The file and folder icons (design language v1): a sheet with a folded corner, its sides broken and its corners whole,
 * in a light tint of the kind's colour, with the file's own ending on it. In a row, where that word can't be read, the
 * sheet has whole sides and a sign for the kind instead. Each is drawn once per ground as an SVG picture and kept as a
 * data address, so a folder of hundreds of files shows one decoded picture many times.
 */
import { extOf, kindOf, type FileKind } from "../../lib/fileKinds";

export type IconArt = "web" | "table" | "doc" | "slides" | "pdf" | "note" | "text" | "image" | "code" | "audio" | "video"
  | "archive" | "other";

const CODE = new Set(["py", "js", "mjs", "cjs", "jsx", "ts", "tsx", "sh", "bash", "zsh", "rb", "go", "rs", "java", "kt", "swift", "c", "h",
  "cpp", "cs", "php", "sql", "css", "scss", "json", "jsonl", "yaml", "yml", "toml", "xml"]);
const SLIDES = new Set(["pptx", "ppt", "key"]);
const TABLES = new Set(["xls", "numbers"]);
const ARCHIVES = new Set(["zip", "tar", "gz", "tgz", "rar", "7z", "dmg"]);
const BY_KIND: Record<FileKind, IconArt> = { markdown: "note", text: "text", html: "web", pdf: "pdf", image: "image", video: "video",
  audio: "audio", table: "table", xlsx: "table", doc: "doc", other: "other" };

/** Which picture a file gets, from its name alone. */
export function artOf(name: string): IconArt {
  const ext = extOf(name);
  if (CODE.has(ext)) return "code";
  if (SLIDES.has(ext)) return "slides";
  if (TABLES.has(ext)) return "table";
  if (ARCHIVES.has(ext)) return "archive";
  return BY_KIND[kindOf(name)];
}

/** Each kind's ink on the light and on the dark ground. The colour names a kind of file, never a state. */
const INK: Record<IconArt, [string, string]> = {
  web: ["#c4622b", "#eba36f"], table: ["#2c8752", "#7cc796"], doc: ["#4468bd", "#93aef0"], slides: ["#c4622b", "#eba36f"],
  pdf: ["#c4453d", "#ef8b82"], note: ["#667085", "#aab2c4"], text: ["#667085", "#aab2c4"], image: ["#a87a10", "#e3c15f"],
  code: ["#267d8d", "#79c3cf"], audio: ["#ad4179", "#e593be"], video: ["#7a50b8", "#bfa0ea"], archive: ["#727e22", "#c2ca74"],
  other: ["#667085", "#aab2c4"],
};

const bar = (x: number, y: number, w: number, h: number, r: number, opacity = 1) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" opacity="${opacity}"/>`;
const filled = (body: string) => `<g fill="currentColor">${body}</g>`;
const line = (d: string) => `<path d="${d}" fill="none" stroke="currentColor" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>`;
const LINES = filled(bar(22, 30, 30, 7, 3.5) + bar(22, 42, 48, 6, 3, .8) + bar(22, 53, 48, 6, 3, .8) + bar(22, 64, 32, 6, 3, .8));

const SIGN: Record<IconArt, string> = {
  web: line("M31 37 18 50l13 13M61 37l13 13-13 13M51 32 41 68"),
  code: line("M22 36l14 14-14 14M44 66h24"),
  note: line("M39 31l-5 38M58 31l-5 38M25 43h44M23 57h44"),
  table: filled(bar(22, 30, 48, 11, 3.5) + bar(22, 45, 14, 10, 3) + bar(40, 45, 30, 10, 3, .75) + bar(22, 59, 14, 10, 3) + bar(40, 59, 30, 10, 3, .75)),
  doc: LINES,
  text: LINES,
  other: LINES,
  slides: filled(bar(23, 51, 11, 18, 3.5) + bar(40, 40, 11, 29, 3.5) + bar(57, 29, 11, 40, 3.5)),
  image: filled('<circle cx="33" cy="34" r="6"/><path d="M19 66.500 32 49a4 4 0 0 1 6.300-.100L52 66.500a2 2 0 0 1-1.600 3.200H20.600a2 2 0 0 1-1.600-3.200z"/>'
    + '<path d="M45 50.500 53 39a4 4 0 0 1 6.500 0L75 66.300a2.200 2.200 0 0 1-1.800 3.400H59.500z"/>'),
  audio: filled([14, 28, 42, 24, 36, 16].map((h, i) => bar(20 + i * 9, 50 - h / 2, 5.5, h, 2.75)).join("")),
  video: filled('<path d="M34 34.500a4.500 4.500 0 0 1 6.800-3.900l23.500 15.500a4.600 4.600 0 0 1 0 7.800L40.800 69.400a4.500 4.500 0 0 1-6.800-3.900z"/>'),
  archive: filled([0, 1, 2, 3, 4].map((i) => bar(i % 2 ? 46 : 37, 5 + i * 8, 9, 6, 1.5)).join("")
    + '<path fill-rule="evenodd" d="M38 48h16l3 18a5 5 0 0 1-5 5.500H40a5 5 0 0 1-5-5.500zM43 60v5.500h6V60z"/>'),
  pdf: LINES,
};

const SHEET = "M22 4H61L87 30V87a9 9 0 0 1-9 9H22a9 9 0 0 1-9-9V13a9 9 0 0 1 9-9Z";
const FOLD = "M61 4V24a6 6 0 0 0 6 6H87";
/** The sheet's outline with its corners whole and only its sides broken, so the shape holds when it is small. */
const SHEET_BROKEN = "M13 23V13a9 9 0 0 1 9-9H30M37 4H47M54 4H61L87 30V38M87 45V56M87 63V74M87 81V87a9 9 0 0 1-9 9H70"
  + "M63 96H53.500M46.500 96H37M30 96H22a9 9 0 0 1-9-9V81M13 74V64M13 57V47M13 40V30";
const FOLDER = "M8 24a8 8 0 0 1 8-8H36c3 0 5 1 7 3.500l4 5c1.500 2 3.500 3 6 3H84a8 8 0 0 1 8 8V76a8 8 0 0 1-8 8H16a8 8 0 0 1-8-8Z";
const FOLDER_BROKEN = "M8 38V24a8 8 0 0 1 8-8H36c3 0 5 1 7 3.500l4 5c1.500 2 3.500 3 6 3H60M67 27.500H76M83 27.500H84a8 8 0 0 1 8 8V42"
  + "M92 49V61M92 68V76a8 8 0 0 1-8 8H76M69 84H54M46 84H31M24 84H16a8 8 0 0 1-8-8V68M8 61V45";

type Ground = "light" | "dark";
/** How strong the ink is in the sheet and in its lines, on each ground. */
const TINT = { light: { sheet: .07, line: .42 }, dark: { sheet: .13, line: .45 } } as const;

/** The lines are drawn whole and faded as one, so they don't darken where two of them meet. */
function draw(art: IconArt, ground: Ground, shape: string, lines: string, width: number, sign: string): string {
  const ink = INK[art][ground === "dark" ? 1 : 0];
  const tint = TINT[ground];
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g color="${ink}">`
    + `<path d="${shape}" fill="currentColor" opacity="${tint.sheet}"/>`
    + `<path d="${lines}" fill="none" stroke="currentColor" stroke-width="${width}" stroke-linejoin="round" opacity="${tint.line}"/>`
    + `${sign}</g></svg>`)}`;
}

const WORD_SIZE = [0, 29, 29, 26, 19.5];
const word = (text: string) => `<text x="50" y="71" text-anchor="middle" font-size="${WORD_SIZE[text.length]}" font-weight="700" `
  + `fill="currentColor" font-family="-apple-system,'SF Pro Text',sans-serif" letter-spacing=".2">${text}</text>`;
/** The signs are drawn round (46, 50); this sets them in the sheet's lower part, under the fold. */
const placed = (sign: string) => `<g transform="translate(50 62) scale(.92) translate(-46 -50)">${sign}</g>`;

export interface IconPictures { light: string; dark: string }
const kept = new Map<string, IconPictures>();
function once(key: string, make: (ground: Ground) => string): IconPictures {
  let pictures = kept.get(key);
  if (!pictures) { pictures = { light: make("light"), dark: make("dark") }; kept.set(key, pictures); }
  return pictures;
}

/** The file's ending when it is short and plain; the name is the user's, so nothing else of it goes in. */
const plainEnding = (name: string) => /^[a-z0-9]{1,4}$/.test(extOf(name)) ? extOf(name).toUpperCase() : "";
/** From this width on (px) the ending can be read, and the broken sides too. */
export const WORD_FROM = 36;

export function filePictures(name: string, width: number): IconPictures {
  const art = artOf(name);
  const large = width >= WORD_FROM;
  const ending = large ? plainEnding(name) : "";
  return once(`${art} ${large} ${ending}`, (ground) => large
    ? draw(art, ground, SHEET, SHEET_BROKEN + FOLD, 3.4, ending ? word(ending) : placed(SIGN[art]))
    : draw(art, ground, SHEET, SHEET + FOLD, 6, placed(SIGN[art])));
}

export function folderPictures(width: number): IconPictures {
  const large = width >= WORD_FROM;
  return once(`folder ${large}`, (ground) => draw("other", ground, FOLDER, large ? FOLDER_BROKEN : FOLDER, large ? 3.4 : 6, ""));
}
