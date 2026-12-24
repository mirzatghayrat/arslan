import type { ReactNode } from "react";

/** The rail's icons, in one hand: a 24-unit grid, one line weight. Two of them can say that something waits for the user
 *  (owner, 2026-12-23: no number and no dot on the corner; the icon itself shows it). */
export type RailIconName = "chat" | "projects" | "scheduled" | "progress" | "memory" | "capabilities" | "settings" | "offline";

const BUBBLE = "M12 4.500c4.700 0 8.500 3.100 8.500 7s-3.800 7-8.500 7c-1 0-2-.1-2.900-.4L4.800 19.500l1-3.400c-1.400-1.200-2.300-2.800-2.300-4.600 0-3.900 3.800-7 8.500-7z";

const LINES: Record<Exclude<RailIconName, "chat" | "projects">, ReactNode> = {
  scheduled: <><circle cx="12" cy="12" r="8" /><path d="M12 7.500V12l3 2" /></>,
  progress: <path d="M3.500 12.500h3.700L10 6l4 12 2.700-5.500h3.800" />,
  memory: <><path d="M6.500 4h11a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-11a1.500 1.500 0 0 1-1.500-1.500v-13A1.500 1.500 0 0 1 6.500 4z" /><path d="M5 17.500c0-.8.7-1.500 1.500-1.500h12" /></>,
  capabilities: <><rect x="4" y="4" width="6.500" height="6.500" rx="2" /><rect x="13.500" y="4" width="6.500" height="6.500" rx="2" />
    <rect x="4" y="13.500" width="6.500" height="6.500" rx="2" /><path d="M16.750 13.800v5.900M13.800 16.750h5.900" /></>,
  settings: <><path d="M4 8h9M17.500 8H20M4 16h2.500M11 16h9" /><circle cx="15.250" cy="8" r="2.250" /><circle cx="8.750" cy="16" r="2.250" /></>,
  offline: <><path d="M4 4l16 16M8.500 15.500a5 5 0 0 1 6.600-.4M5.500 12.300a9.500 9.500 0 0 1 4-2.300M14 9.800a9.500 9.500 0 0 1 4.500 2.500" /><path d="M12 19h.01" /></>,
};

/** `waiting`: three blue dots grow inside the bubble, or a blue sheet stands out of the folder. Still once they are there: a
 *  thing that waits does not move. The meaning is in the button's name as well (never by colour alone). */
export default function RailIcon({ name, waiting = false }: { name: RailIconName; waiting?: boolean }) {
  return <svg viewBox="0 0 24 24" aria-hidden data-rail-icon={name} data-waiting={waiting || undefined} className="rail-icon">
    {name === "chat" ? <><path d={BUBBLE} />
      <g className="rail-dots"><circle cx="7.200" cy="11.500" r="1.200" /><circle cx="10.900" cy="11.500" r="1.750" /><circle cx="15.900" cy="11.500" r="2.600" /></g></>
      : name === "projects" ? <><path d="M3.500 17V7.200a2 2 0 0 1 2-2h3.700l2 2.300h7.300a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" />
        <g className="rail-sheet"><path d="M6.400 11V5.200a1.600 1.600 0 0 1 1.600-1.600h8a1.600 1.600 0 0 1 1.600 1.600V11z" /></g>
        <path className="rail-front" d="M3.500 11h17" /></>
        : LINES[name]}
  </svg>;
}
