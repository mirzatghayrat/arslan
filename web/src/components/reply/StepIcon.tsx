import type { IconKind } from "../../lib/stepKinds";

/**
 * v0.1.66 reply area: the pill's icons, one per kind of thing a turn used (board New-5 variant 4). Folder, file and
 * command are the mock's own; the others are drawn in the same style (14-unit box, 1.4 stroke, round caps), in
 * `currentColor`, so the caller tints them with the product's tokens.
 */
const PATHS: Record<IconKind, string[]> = {
  folder: ["M1.8 4.2c0-.6.4-1 1-1h2.4l1.2 1.3h4.8c.6 0 1 .4 1 1v5c0 .6-.4 1-1 1H2.8c-.6 0-1-.4-1-1z"],
  file: ["M3.5 1.8h4.6l2.4 2.5v7.9h-7z", "M5.4 6.6h3.2M5.4 8.8h3.2"],
  edit: ["M3.5 12.2h-1v-1l6.6-6.6 1 1z", "M9.9 3.8l1-1 1 1-1 1", "M7 12.2h4.5"],
  command: ["M2.5 4.5l3 2.5-3 2.5M7.5 10h4"],
  code: ["M5 3.5L2 7l3 3.5", "M9 3.5L12 7l-3 3.5"],
  web: ["M7 1.8a5.2 5.2 0 1 0 0 10.4A5.2 5.2 0 1 0 7 1.8z", "M1.8 7h10.4", "M7 1.8c1.5 1.5 2.2 3.2 2.2 5.2S8.5 10.7 7 12.2C5.5 10.7 4.8 9 4.8 7S5.5 3.3 7 1.8z"],
  hands: ["M3.2 2.2l7.6 3.3-3.3 1.1-1.1 3.3z", "M7.5 6.6l3.3 3.3"],
  memory: ["M4 1.8h6v10.4L7 10l-3 2.2z"],
  plan: ["M2.3 3.6l.9.9 1.6-1.7M2.3 7.6l.9.9 1.6-1.7", "M6.6 4h5M6.6 8h5M6.6 11.2h5", "M2.6 11.2h1.6"],
  capability: ["M2.2 4.6h3V3.4a1.2 1.2 0 0 1 2.4 0v1.2h3v3H9.4a1.2 1.2 0 0 0 0 2.4h1.2v2.2H2.2z"],
  mcp: ["M5 1.8v2.6M9 1.8v2.6", "M3.4 4.4h7.2v2.4a3.6 3.6 0 0 1-7.2 0z", "M7 10.4v1.8"],
  other: ["M7 2.2a4.8 4.8 0 1 0 0 9.6A4.8 4.8 0 1 0 7 2.2z", "M4.8 7h.01M7 7h.01M9.2 7h.01"],
};

export default function StepIcon({ kind, size = 13, className = "" }: { kind: IconKind; size?: number; className?: string }) {
  return (
    <svg aria-hidden width={size} height={size} viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth={1.4}
      strokeLinecap="round" strokeLinejoin="round" className={className} data-icon={kind}>
      {PATHS[kind].map((d) => <path key={d} d={d} />)}
    </svg>
  );
}
