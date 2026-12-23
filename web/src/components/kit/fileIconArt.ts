/**
 * The frosted file and folder icons (design language v1): a coloured plate behind a pane of frosted glass with a folded
 * corner and a white sign for the kind of file. Each kind is drawn once per theme as an SVG picture and kept as a data
 * address, so a folder of hundreds of files shows one decoded picture many times instead of blurring glass for every row.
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

/** Light and deep end of each kind's colour. The colour names a kind of file, never a state. */
const COLOUR: Record<IconArt, [string, string]> = {
  web: ["#ff8a3c", "#e2560f"], table: ["#5fd06a", "#17914a"], doc: ["#6f9bff", "#2f57e0"], slides: ["#ff9d5c", "#d9481c"],
  pdf: ["#ff7a6b", "#d32a22"], note: ["#a9b2c6", "#5d6780"], text: ["#a9b2c6", "#5d6780"], image: ["#ffd957", "#e6a40c"],
  code: ["#5cc9d6", "#127f96"], audio: ["#ff76b8", "#cf2380"], video: ["#c583ff", "#7f35dc"], archive: ["#cfdc55", "#8c9c12"],
  other: ["#a4b0d2", "#6673a0"],
};

const bar = (x: number, y: number, w: number, h: number, r: number, opacity = 1) =>
  `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${r}" opacity="${opacity}"/>`;
const filled = (body: string) => `<g fill="currentColor">${body}</g>`;
const line = (d: string) => `<path d="${d}" fill="none" stroke="currentColor" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>`;
const word = (text: string) => `<text x="46" y="${text.length > 3 ? 59 : 60}" text-anchor="middle" font-size="${text.length > 3 ? 22 : 27}" `
  + `font-weight="700" fill="currentColor" font-family="-apple-system,'SF Pro Display',sans-serif" letter-spacing="-.3">${text}</text>`;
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
  pdf: word("PDF"),
};

const PANE = "M24 5H65L87 27V67a20 20 0 0 1-20 20H24A20 20 0 0 1 4 67V25A20 20 0 0 1 24 5Z";
const FOLDER_FRONT = "M15 29H45c5 0 7.500 1.800 10 5.200l4.500 6c2.300 3 4.700 4.300 9 4.300H105a8 8 0 0 1 8 8.600L109.800 87a9 9 0 0 1-9 8.300H19.200a9 9 0 0 1"
  + "-9-8.300L7 37.600A8 8 0 0 1 15 29Z";
/** What differs between a white and a near-black ground: the glass itself, its edge and the light in it. */
const GLASS = {
  light: { glass: "#d9dde6", edge: "rgba(40,50,75,.2)", fold: .22, shine: ["#fff", .5, "#fff", .08], shadow: .16,
    folder: ["#55565b", "#2d2e31"], front: ["#fff", .42, "#3c3d41", .38] },
  dark: { glass: "#2b2e36", edge: "none", fold: .5, shine: ["#464a54", .55, "#fff", .06], shadow: .3,
    folder: ["#6b6c72", "#3d3e43"], front: ["#fff", .34, "#505258", .34] },
} as const;

const stops = (...s: [string, number, number?][]) => s.map(([c, at, o = 1]) => `<stop offset="${at}" stop-color="${c}" stop-opacity="${o}"/>`).join("");
const slope = (id: string, to: string, body: string) => `<linearGradient id="${id}" x1="0" y1="0" ${to}>${body}</linearGradient>`;
const DIAGONAL = 'x2="1" y2="1"';
const DOWN = 'x2="0" y2="1"';
const soften = (id: string, by: number) => `<filter id="${id}" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="${by}"/></filter>`;
const sheet = (box: string, body: string) =>
  `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}">${body}</svg>`)}`;

function drawFile(art: IconArt, sign: string, theme: keyof typeof GLASS): string {
  const [pale, deep] = COLOUR[art];
  const g = GLASS[theme];
  return sheet("0 0 100 100", `<defs>${slope("plate", DIAGONAL, stops([pale, 0], [deep, 1]))}
${slope("shine", DIAGONAL, stops([g.shine[0], 0, g.shine[1]], [g.shine[2], .55, g.shine[3]], ["#fff", 1, 0]))}
${slope("edge", DIAGONAL, stops(["#fff", 0, .95], ["#fff", .5, .35], ["#fff", 1, .85]))}
<linearGradient id="fold" x1="0" y1="1" x2="1" y2="0">${stops(["#fff", 0, .95], [pale, 1, .75])}</linearGradient>
${soften("far", 9)}${soften("near", 3.2)}<clipPath id="pane"><path d="${PANE}"/></clipPath></defs>
<g filter="url(#near)" opacity="${g.shadow}"><rect x="10" y="15" width="84" height="80" rx="22"/></g>
<rect x="17" y="13" width="79" height="79" rx="22" fill="url(#plate)"/>
<g clip-path="url(#pane)"><path d="${PANE}" fill="${g.glass}"/><rect x="21" y="19" width="80" height="80" rx="20" fill="url(#plate)" filter="url(#far)"/>
<path d="${PANE}" fill="url(#shine)"/><path d="${PANE}" fill="none" stroke="#fff" stroke-opacity=".6" stroke-width="6" filter="url(#near)"/>
<path d="M62 5v17a10 10 0 0 0 10 10h16" fill="none" stroke="${deep}" stroke-opacity="${g.fold}" stroke-width="6" filter="url(#near)"/></g>
<path d="${PANE}" fill="none" stroke="${g.edge}" stroke-width="2.200"/><path d="${PANE}" fill="none" stroke="url(#edge)" stroke-width="1.300"/>
<path d="M65 5V19a8 8 0 0 0 8 8H87Z" fill="url(#fold)" stroke="#fff" stroke-opacity=".8" stroke-width=".8" stroke-linejoin="round"/>
<g color="#fff" opacity=".95">${sign}</g>`);
}

function drawFolder(theme: keyof typeof GLASS): string {
  const g = GLASS[theme];
  const papers = ([[56, 20, 8], [40, 16, 2], [20, 13, -8]] as const).map(([x, y, turn]) =>
    `<g transform="rotate(${turn} ${x + 24} ${y + 30})"><rect x="${x}" y="${y}" width="48" height="60" rx="6" fill="url(#paper)" stroke="#000" `
    + `stroke-opacity=".12" stroke-width=".6"/><rect x="${x + 5}" y="${y + 5}" width="38" height="50" rx="4" fill="#a9b2c6" opacity=".28"/></g>`).join("");
  return sheet("0 0 120 104", `<defs>${slope("body", DOWN, stops([g.folder[0], 0], [g.folder[1], 1]))}${slope("paper", DOWN, stops(["#fff", 0], ["#ececee", 1]))}
${slope("front", DOWN, stops([g.front[0], 0, g.front[1]], [g.front[2], 1, g.front[3]]))}
${slope("edge", DOWN, stops(["#fff", 0, .8], ["#fff", .4, .22], ["#fff", 1, .1]))}
${soften("near", 3)}<clipPath id="pane"><path d="${FOLDER_FRONT}"/></clipPath><g id="papers">${papers}</g></defs>
<rect x="13" y="8" width="94" height="80" rx="10" fill="url(#body)"/><use href="#papers"/>
<g clip-path="url(#pane)"><path d="${FOLDER_FRONT}" fill="url(#body)"/><g filter="url(#near)"><use href="#papers"/></g><path d="${FOLDER_FRONT}" fill="url(#front)"/></g>
<path d="${FOLDER_FRONT}" fill="none" stroke="url(#edge)" stroke-width="1.200"/>`);
}

export interface IconPictures { light: string; dark: string }
const kept = new Map<string, IconPictures>();
function once(key: string, draw: (theme: keyof typeof GLASS) => string): IconPictures {
  let pictures = kept.get(key);
  if (!pictures) { pictures = { light: draw("light"), dark: draw("dark") }; kept.set(key, pictures); }
  return pictures;
}

/** An unknown kind shows its own ending when that is short and plain; the name is the user's, so nothing else goes in. */
const plainEnding = (name: string) => /^[a-z0-9]{1,4}$/.test(extOf(name)) ? extOf(name).toUpperCase() : "";

export function filePictures(name: string): IconPictures {
  const art = artOf(name);
  const ending = art === "other" ? plainEnding(name) : "";
  return once(`${art} ${ending}`, (theme) => drawFile(art, ending ? word(ending) : SIGN[art], theme));
}
export const folderPictures = (): IconPictures => once("folder", drawFolder);
