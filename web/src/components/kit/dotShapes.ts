/**
 * The dot marks (design language v1): one set of 49 dots shows what Arslan is doing. Every mark is a place, a size and a
 * strength for the same dots, so one mark can turn into the next when the work changes (DotMark does that).
 * Pure functions of time: no DOM here. Coordinates run from -1 to 1 across the mark; the radius is in the same unit.
 */

/** x, y, radius, strength (0..1). */
export type Dot = [x: number, y: number, r: number, a: number];

export type MarkName = "think" | "look" | "web" | "run" | "write" | "hand" | "memory" | "plan" | "wait";

export const DOT_COUNT = 49;
const TURN = Math.PI * 2;
const GOLDEN = 2.39996;
const NONE: Dot = [0, 0, 0, 0];
const { sin, cos, exp, abs, floor, max, min, sqrt } = Math;
const part = (x: number) => x - floor(x);
const clamp = (x: number) => max(0, min(1, x));

/** The point a share `u` (0..1) of the way along a line of straight pieces. */
function along(points: [number, number][], u: number): [number, number] {
  const lengths = points.slice(1).map((p, i) => Math.hypot(p[0] - points[i]![0], p[1] - points[i]![1]));
  let left = u * lengths.reduce((a, b) => a + b, 0);
  for (let i = 0; i < lengths.length; i += 1) {
    const length = lengths[i]!;
    if (left <= length || i === lengths.length - 1) {
      const k = min(1, left / length);
      const [a, b] = [points[i]!, points[i + 1]!];
      return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
    }
    left -= length;
  }
  return points[0]!;
}

/** Which row a dot is in, and its place there, when the rows hold these many dots. */
function rowOf(i: number, rows: number[]): { row: number; at: number } {
  let row = 0;
  let at = i;
  while (row < rows.length - 1 && at >= rows[row]!) { at -= rows[row]!; row += 1; }
  return { row, at };
}

const LOOK_ROWS = [7, 6, 7, 5, 7, 6, 4];
const WRITE_ROWS = [11, 9, 11, 10, 8];
const PLAN_ROWS = [11, 8, 10, 6];
const POINTER_ROWS = [1, 2, 3, 4, 5, 6, 7, 3, 2, 2];
const POINTER_STOPS: [number, number][] = [[-0.6, -0.66], [0.1, -0.32], [-0.34, -0.14], [-0.6, -0.66]];
const PROMPT: [number, number][] = [[-0.78, -0.52], [-0.2, 0], [-0.78, 0.52]];
/** Dots that swell towards one big one: something has come to rest and waits for an answer. */
const WAIT: Dot[] = [[-0.62, -0.02, 0.04, 0.5], [-0.6, -0.3, 0.055, 0.6], [-0.42, -0.54, 0.07, 0.7], [-0.14, -0.66, 0.09, 0.8],
  [0.18, -0.6, 0.11, 0.9], [0.44, -0.36, 0.135, 1], [0.3, 0.32, 0.4, 1]];

const SHAPES: Record<MarkName, (i: number, t: number) => Dot> = {
  /** A globe of dots that turns: thinking, or busy with something that has no mark of its own. */
  think(i, t) {
    const y = 1 - (2 * (i + 0.5)) / DOT_COUNT;
    const ring = sqrt(1 - y * y);
    const angle = i * GOLDEN + t * 0.9;
    const [x, z] = [cos(angle) * ring, sin(angle) * ring];
    const tilt = 0.45 + 0.12 * sin(t * 0.7);
    const depth = (y * sin(tilt) + z * cos(tilt) + 1) / 2;
    const size = 0.84 + 0.07 * sin(t * 1.7);
    return [x * size, (y * cos(tilt) - z * sin(tilt)) * size, 0.045 + 0.07 * depth, 0.18 + 0.82 * depth];
  },
  /** Lines of text with a band of attention going down and up: reading. */
  look(i, t) {
    const [column, row] = [i % 7, floor(i / 7)];
    if (column >= LOOK_ROWS[row]!) return NONE;
    const y = -0.75 + row * 0.25;
    const band = exp(-(((y - (-0.95 + 1.9 * (0.5 - 0.5 * cos(t * 1.9)))) / 0.2) ** 2));
    return [-0.72 + column * 0.24, y, 0.06 + 0.055 * band, 0.2 + 0.8 * band];
  },
  /** A globe with something circling it: on the web. */
  web(i, t) {
    if (i < 40) {
      const longitude = (floor(i / 5) * TURN) / 8 + t * 0.9;
      const latitude = ((i % 5) - 2) * 0.56;
      const depth = (cos(latitude) * sin(longitude) + 1) / 2;
      return [cos(latitude) * cos(longitude) * 0.72, sin(latitude) * 0.8, 0.05 + 0.055 * depth, 0.18 + 0.7 * depth];
    }
    const tail = i - 40;
    const angle = t * 3 - tail * 0.16;
    const [x, z] = [cos(angle), sin(angle)];
    return [x * 0.96, z * 0.3 - x * 0.28, (z < 0 ? 0.05 : 0.095) * (1 - tail * 0.07), (z < -0.2 ? 0.25 : 1) * (1 - tail * 0.1)];
  },
  /** A prompt and the line that fills after it: a command or code. */
  run(i, t) {
    if (i < 27) {
      const [x, y] = along(PROMPT, i / 26);
      const glow = exp(-(((part(i / 26 - t * 0.75 + 0.5) - 0.5) * 5) ** 2));
      return [x, y, 0.07 + 0.04 * glow, 0.35 + 0.65 * glow];
    }
    const at = (i - 27) / 21;
    const filled = part(t * 0.62) * 1.35;
    const on = at < filled;
    return [0.06 + at * 0.8, 0.52, on ? 0.085 : 0.04, filled > 1.22 ? 0.3 : on ? 1 : 0.14];
  },
  /** Lines that are written one after the other: making or changing a file. The unwritten part never goes blank. */
  write(i, t) {
    const { row, at } = rowOf(i, WRITE_ROWS);
    const head = (t * 17) % 80;
    const on = i < head;
    const near = exp(-max(0, head - i) / 2.2);
    const kept = clamp(1 - (head - 70) / 10);
    return [-0.86 + at * 0.172, -0.64 + row * 0.32, on ? 0.054 + 0.067 * near + 0.012 * kept : 0.054,
      on ? 0.34 + (0.26 + 0.4 * near) * kept : 0.34];
  },
  /** A pointer that goes somewhere and presses: working on the screen. */
  hand(i, t) {
    const u = part(t / 2.6) * 3;
    const leg = min(2, floor(u));
    const v = u - leg;
    const e = min(1, v / 0.6);
    const ease = e * e * (3 - 2 * e);
    const [from, to] = [POINTER_STOPS[leg]!, POINTER_STOPS[leg + 1]!];
    const [x, y] = [from[0] + (to[0] - from[0]) * ease, from[1] + (to[1] - from[1]) * ease];
    const press = v > 0.62 ? (v - 0.62) / 0.38 : 0;
    const squeeze = 1 - 0.16 * sin(min(1, press * 2) * Math.PI);
    if (i < 35) {
      const { row, at } = rowOf(i, POINTER_ROWS);
      return [x + (at + (row > 7 ? row - 6.2 : 0)) * 0.105 * squeeze, y + row * 0.115 * squeeze, 0.062, 1];
    }
    const angle = ((i - 35) / 14) * TURN;
    const ring = 0.12 + press * 0.32;
    return [x + cos(angle) * ring, y + sin(angle) * ring, 0.05, press ? (1 - press) * 0.9 : 0];
  },
  /** Four layers, one drawn out at a time: memory. */
  memory(i, t) {
    const layer = min(3, floor(i / 12));
    const angle = ((i % 12) / 12) * TURN + (i === 48 ? 0.26 : 0);
    const u = part(t * 0.42) * 4;
    const out = floor(u) === layer ? sin((u - layer) * Math.PI) : 0;
    const front = (sin(angle) + 1) / 2;
    return [cos(angle) * 0.62 + out * 0.3, -0.54 + layer * 0.36 + sin(angle) * 0.17 - out * 0.05, 0.05 + 0.03 * front + 0.03 * out,
      0.25 + 0.2 * front + 0.55 * out];
  },
  /** A list whose lines slide into place one by one: a plan. */
  plan(i, t) {
    if (i === 48) return NONE;
    const [row, at] = [floor(i / 12), i % 12];
    if (at > PLAN_ROWS[row]!) return NONE;
    const u = part(t * 0.25) * 6.4;
    const e = 1 - (1 - clamp((u - row * 0.85) * 1.7)) ** 3;
    const kept = u > 5.6 ? 1 - (u - 5.6) / 0.8 : 1;
    const y = -0.63 + row * 0.42;
    if (at === 0) return [-0.76, y, 0.05 + 0.075 * e, (0.2 + 0.8 * e) * max(0.25, kept)];
    return [-0.4 + (at - 1) * 0.118 + (1 - e) * 0.3, y, 0.036 + 0.02 * e, (0.2 + 0.52 * e) * max(0.2, kept)];
  },
  wait: (i) => WAIT[i % WAIT.length]!,
};

/** Marks that never move: what waits for the user is still. */
export const STILL: ReadonlySet<MarkName> = new Set(["wait"]);

/** The 49 dots of a mark at a time in seconds. */
export function dotsOf(mark: MarkName, t: number): Dot[] {
  return Array.from({ length: DOT_COUNT }, (_, i) => SHAPES[mark](i, t));
}

/** From one set to another, `p` from 0 to 1: the dots go round a little, the first ones ahead of the last. */
export function between(from: Dot[], to: Dot[], p: number): Dot[] {
  if (p >= 1) return to;
  return to.map((d, i) => {
    const f = from[i] ?? d;
    const k = clamp((p - (i / DOT_COUNT) * 0.25) / 0.75);
    const e = k * k * (3 - 2 * k);
    const swing = sin(e * Math.PI) * 0.22;
    const [dx, dy] = [d[0] - f[0], d[1] - f[1]];
    return [f[0] + dx * e - dy * swing, f[1] + dy * e + dx * swing, abs(f[2] + (d[2] - f[2]) * e), clamp(f[3] + (d[3] - f[3]) * e)];
  });
}
