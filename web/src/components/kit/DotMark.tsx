import { useEffect, useRef } from "react";
import { usePrefersReducedMotion } from "../../hooks/usePrefersReducedMotion";
import { between, dotsOf, STILL, type Dot, type MarkName } from "./dotShapes";

/** Drawn at most this often: the marks turn slowly, and twice as many pictures would look the same and cost twice as much. */
const FRAME_MS = 1000 / 30;
/** How long one mark takes to become the next, in seconds. */
const CHANGE_S = 0.5;
/** The moment shown when nothing may move: every mark is easy to tell from the others at this one. */
const STILL_AT = 2.4;

interface Live { canvas: HTMLCanvasElement; mark: MarkName; still: boolean; seen: boolean; changedAt: number; from: Dot[] | null; shown: Dot[] | null }

/** All marks on screen share one clock, so ten of them cost one timer. It stops when none has to move. */
const marks = new Set<Live>();
let frame = 0;
let lastAt = 0;

function paint(m: Live, seconds: number): void {
  const width = m.canvas.clientWidth;
  if (!width) return;
  const pixels = Math.round(width * (window.devicePixelRatio || 1));
  if (m.canvas.width !== pixels) { m.canvas.width = pixels; m.canvas.height = pixels; }
  const c = m.canvas.getContext("2d");
  if (!c) return;
  const target = dotsOf(m.mark, m.still ? STILL_AT : seconds);
  const dots = m.from && !m.still ? between(m.from, target, (seconds - m.changedAt) / CHANGE_S) : target;
  m.shown = dots;
  const half = pixels / 2;
  c.clearRect(0, 0, pixels, pixels);
  c.fillStyle = getComputedStyle(m.canvas).color;
  for (const [x, y, r, a] of dots) {
    if (a < 0.02 || r < 0.005) continue;
    c.globalAlpha = a;
    c.beginPath();
    c.arc(half + x * half * 0.96, half + y * half * 0.96, r * half, 0, Math.PI * 2);
    c.fill();
  }
}

const moves = (m: Live, seconds: number) => m.seen && !m.still && (!STILL.has(m.mark) || seconds - m.changedAt < CHANGE_S + 0.1);

function tick(now: number): void {
  frame = 0;
  if (now - lastAt >= FRAME_MS - 2) {
    lastAt = now;
    for (const m of marks) if (moves(m, now / 1000)) paint(m, now / 1000);
  }
  wake();
}

function wake(): void {
  if (frame) return;
  const seconds = performance.now() / 1000;
  if ([...marks].some((m) => moves(m, seconds))) frame = requestAnimationFrame(tick);
}

/** A mark that does not move is drawn again when the colours change under it. */
function repaint(): void {
  for (const m of marks) paint(m, performance.now() / 1000);
}
let theme: MutationObserver | null = null;

/**
 * DotMark: what Arslan is doing, as 49 dots (design language v1). It takes the colour of the text around it, turns into
 * the next mark when `mark` changes, and rests while it is off screen. With reduced motion it is one still picture.
 * It is decoration beside words that say the same: hidden from a screen reader, so never use it alone.
 */
export default function DotMark({ mark, size = 22, className = "", testId }: {
  mark: MarkName; size?: number; className?: string; testId?: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  const live = useRef<Live | null>(null);
  const still = usePrefersReducedMotion();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const m: Live = { canvas, mark, still, seen: true, changedAt: 0, from: null, shown: null };
    live.current = m;
    marks.add(m);
    if (!theme) {
      theme = new MutationObserver(repaint);
      theme.observe(document.documentElement, { attributes: true });
    }
    const sight = typeof IntersectionObserver === "undefined" ? null : new IntersectionObserver((seen) => {
      m.seen = seen[seen.length - 1]!.isIntersecting;
      if (!m.seen) return;
      paint(m, performance.now() / 1000);         // one that doesn't move, first shown while hidden, has no picture yet
      wake();
    });
    sight?.observe(canvas);
    paint(m, performance.now() / 1000);
    wake();
    return () => {
      sight?.disconnect();
      marks.delete(m);
      live.current = null;
      if (!marks.size) { theme?.disconnect(); theme = null; }
    };
    // The mark and the motion setting are handed over below, so a change of either keeps the dots where they are.
  }, []);

  useEffect(() => {
    const m = live.current;
    if (!m) return;
    if (m.mark !== mark) { m.from = m.shown; m.changedAt = performance.now() / 1000; m.mark = mark; }
    m.still = still;
    paint(m, performance.now() / 1000);
    wake();
  }, [mark, still, size]);

  return <canvas ref={ref} aria-hidden data-testid={testId} data-mark={mark} data-still={still || STILL.has(mark) || undefined}
    className={`block shrink-0 ${className}`} style={{ width: size, height: size }} />;
}
