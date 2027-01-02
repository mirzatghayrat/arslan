/**
 * The call over other apps (docs/specs/2026-12-23-voice.md, 6a): its state, that the microphone is open and for how long,
 * mute and hang up. The island hears the same lines as the app's window and reads them the same way (call/machine); what
 * he says is sent by the window, never from here.
 */
import { useEffect, useRef, useState } from 'react';
import { modeOf, onLine, begun, type Call, type Mode } from '../call/machine';
import { parseLine, type Line } from '../lib/voiceLine';
import { t, type Lang, type MessageKey } from '../locales/island';
import type { ScreenGeometry, Shape } from './islandMachine';
import { callCommand, listenShell, openConversation } from './islandShell';

const LINES = 'voice://conv';

/** The call after this line, and the number of the last one that ended. A call begins with its `ready`, or with any sound when this
 *  page came later. What still comes from a call before is not its line. */
export function afterLine(call: Call | null, over: number, line: Line, now: number): { call: Call | null; over: number } {
  const of = line.call ?? 0;
  if (of === over || (call && of < call.id)) return { call, over };
  if (line.t === 'ended') return { call: null, over: of };
  const here = call?.id === of ? call : null;
  if (!here && line.t !== 'ready' && line.t !== 'level') return { call, over };
  const at = here ?? { ...begun('', now, of), on: true };
  if (line.t === 'level') return { call: at, over };
  // The window ends the call after a goodbye, and it alone closes the microphone: until that is done it is shown here.
  const step = onLine({ ...at, bye: null }, line, now);
  return 'end' in step ? { call: null, over: of } : { call: step.call, over };
}

export function useCallHere(): Call | null {
  const [now, set] = useState<{ call: Call | null; over: number }>({ call: null, over: 0 });
  useEffect(() => listenShell<string>(LINES, (payload) => {
    const line = parseLine(payload);
    if (line) set((s) => { const next = afterLine(s.call, s.over, line, Date.now()); return next.call === s.call && next.over === s.over ? s : next; });
  }), []);
  return now.call;
}

/** The strip while no card is open: as wide as its words need beside a notch, and one row more when something is only in the window. */
export function callShape(g: ScreenGeometry, more: unknown): Shape {
  return { w: g.notch ? g.notchWidth + 300 : 400, h: (g.notch ? Math.max(44, g.barHeight + 8) : 44) + (more ? 44 : 0), r: 22 };
}

const WORD: Record<Mode, MessageKey> = { connect: 'callConnect', say: 'callSay', hear: 'callListen', wait: 'needsYou', work: 'callWork',
  think: 'callThink', deaf: 'callDeaf', mute: 'callMute', unclear: 'callUnclear', listen: 'callListen', quiet: 'callQuiet' };

export function CallWord({ call, lang, working, waiting, stepping = false }: {
  call: Call; lang: Lang; working: boolean; waiting: boolean; stepping?: boolean;
}) {
  return <span className="call-word" data-testid="island-call-word">{t(lang, WORD[modeOf(call, { working, waiting, stepping })])}</span>;
}

export function CallControls({ call, lang }: { call: Call; lang: Lang }) {
  const bars = useRef<HTMLSpanElement>(null);
  const [, tick] = useState(0);
  const shut = call.muted || call.deaf;
  useEffect(() => { const each = setInterval(() => tick((n) => n + 1), 500); return () => clearInterval(each); }, []);
  useEffect(() => listenShell<string>(LINES, (payload) => {
    const line = parseLine(payload);
    if (line?.t !== 'level') return;
    const his = Math.min(1, (line.peak ?? 0) * 3);
    [...(bars.current?.children ?? [])].forEach((bar, i) => { (bar as HTMLElement).style.height = `${3 + his * [7, 11, 13, 9, 6][i]!}px`; });
  }), []);
  const seconds = Math.max(0, Math.floor((Date.now() - call.since) / 1000));
  const mute = t(lang, call.muted ? 'callUnmute' : 'callMuteIt');
  return (
    <span className="call-controls">
      <button type="button" className="call-mic" data-testid="island-call-mute" aria-pressed={call.muted} aria-label={mute} title={mute}
        onClick={() => callCommand(call.muted ? 'voice_unmute' : 'voice_mute')}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <path d="M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3zM5 11a7 7 0 0 0 14 0M12 18v4" />{shut && <path d="M3 3l18 18" />}</svg>
        {!shut && <span ref={bars} className="call-bars" aria-hidden="true"><i /><i /><i /><i /><i /></span>}
        <span className="call-time">{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</span>
      </button>
      <button type="button" className="call-end" data-testid="island-call-end" aria-label={t(lang, 'callHangUp')} title={t(lang, 'callHangUp')}
        onClick={() => callCommand('voice_conversation_stop')}>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
          <path transform="rotate(135 12 12)" d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 2.81.7A2 2 0 0 1 22 16.92z" /></svg>
      </button>
    </span>
  );
}

/** What was not read out is a secret, code or a table: it is shown in the app's own window only. */
export function CallMore({ lang }: { lang: Lang }) {
  return (
    <div className="call-more" data-testid="island-call-more"><span>{t(lang, 'callUnspoken')}</span>
      <button type="button" className="btn" onClick={() => openConversation(null)}>{t(lang, 'callSee')}</button></div>
  );
}
