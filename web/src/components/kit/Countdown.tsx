import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

/** How long the Mac waits on a card (server approvals.TIMEOUT_S, 0.1.61 §A4): 30 minutes. */
export const CARD_MS = 1_800_000;

/** A card in the conversation says how long is left only for this long before it runs out. */
const LAST_MS = 300_000;

const clock = (left: number) => {
  const s = Math.ceil(left / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

/** The time left on a card in the conversation, as words, for its last five minutes; nothing before that. */
export function TimeLeft({ expiresAt }: { expiresAt: number }) {
  const { t } = useTranslation();
  const [now, setNow] = useState(() => Date.now());
  const near = expiresAt - now <= LAST_MS;
  useEffect(() => {
    // Far from the end one timer waits for the last five minutes; from then on it counts.
    const id = near ? window.setInterval(() => setNow(Date.now()), 1000)
      : window.setTimeout(() => setNow(Date.now()), expiresAt - LAST_MS - Date.now());
    return () => { window.clearInterval(id); window.clearTimeout(id); };
  }, [near, expiresAt]);
  if (!near) return null;
  return (
    <span data-testid="ask-time-left" role="timer" className="shrink-0 whitespace-nowrap text-[12px] leading-[21px] tabular-nums text-muted-foreground">
      {t("cards.timeLeft", { time: clock(Math.max(0, expiresAt - now)) })}
    </span>
  );
}

/** The asking card's countdown ring (0.1.55): amber, mono digits, m:ss. */
export function Countdown({ expiresAt, totalMs, size = 40 }: { expiresAt: number; totalMs: number; size?: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  const left = Math.max(0, expiresAt - now);
  const r = size / 2 - 3;
  const c = 2 * Math.PI * r;
  const frac = totalMs > 0 ? Math.min(1, left / totalMs) : 0;
  const label = clock(left);
  return (
    <span data-testid="ask-countdown" className="relative inline-flex shrink-0 items-center justify-center"
      style={{ width: size, height: size }} role="timer" aria-label={label}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true" className="absolute inset-0">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--fill-strong)" strokeWidth={3} />
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--ask)" strokeWidth={3} strokeLinecap="round"
          strokeDasharray={`${(c * frac).toFixed(1)} ${c.toFixed(1)}`} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      </svg>
      <span className="relative font-mono text-[11px] font-semibold tracking-tight text-ask">{label}</span>
    </span>
  );
}
