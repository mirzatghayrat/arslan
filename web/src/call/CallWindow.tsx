/**
 * A call as he sees it (docs/specs/2026-12-23-voice.md, section 6a): it fills the window, or stays in the conversation as
 * a strip where the message box is. Both show what the call is doing, that the microphone is open and for how long, and
 * how to end it.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { Lock, Mic, MicOff, Phone } from 'lucide-react';
import { api, ApiError } from '../api/client';
import { CardsInFront } from '../components/cards/placement';
import MessageBody from '../components/MessageBody';
import { SURFACE } from '../components/kit/layers';
import { usePrefersReducedMotion } from '../hooks/usePrefersReducedMotion';
import { fromSteps, stepWords } from '../lib/process';
import { useArslanStore } from '../stores/arslanStore';
import EarOffer from './EarOffer';
import { drawField, SHAPE, type Scene, type Shape } from './field';
import { modeOf, unspoken, type Call, type Mode } from './machine';
import { loud, useCall, waits } from './store';
import './call.css';

const SHAPE_OF: Record<Mode, Shape> = {
  connect: SHAPE.connect, say: SHAPE.say, hear: SHAPE.listen, wait: SHAPE.wait, work: SHAPE.work, think: SHAPE.work,
  deaf: SHAPE.mute, mute: SHAPE.mute, unclear: SHAPE.listen, listen: SHAPE.listen, quiet: SHAPE.listen,
};
/** A step stays this long. When they come faster the newest is shown next, never an old one as the current one. */
const STEP_MS = 2000;
/** Show elapsed thinking/working time once a turn has waited past 3 s. */
const ELAPSED_SHOW_S = 3;

function formatElapsed(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** What Arslan is doing right now, or empty when no tool step is running (thinking / waiting for speech). */
function useRunningStep(): string {
  const { t } = useTranslation();
  const steps = useArslanStore((s) => s.activitySteps);
  const step = [...steps].reverse().find((x) => x.kind !== 'note' && x.status === 'running');
  const entry = [...fromSteps(steps)].reverse().find((e) => e.kind === 'tool' && e.status === 'running');
  return step?.why || (entry ? stepWords(entry, t) : '');
}

function useMode(call: Call, stepping: boolean): Mode {
  const working = useArslanStore((s) => s.thinking || s.streaming);
  return modeOf(call, { working, waiting: useArslanStore(waits), stepping });
}

/** Throttled step label while working; resets once work ends so an earlier turn's step never flashes. */
function useStep(active: boolean, now: string): string {
  const { t } = useTranslation();
  const [shown, setShown] = useState({ words: now, at: 0 });
  useEffect(() => {
    if (!active) {
      if (shown.words) setShown({ words: '', at: 0 });
      return;
    }
    if (!now || now === shown.words) return;
    const wait = setTimeout(() => setShown({ words: now, at: Date.now() }), Math.max(0, shown.at + STEP_MS - Date.now()));
    return () => clearTimeout(wait);
  }, [active, now, shown]);
  return shown.words || now || t('call.work');
}

/** Elapsed time while thinking or working (stays continuous across think <-> work; updates under reduced motion too). */
function useElapsed(active: boolean, since: number | null): string {
  const [startedAt, setStartedAt] = useState<number | null>(() => (active ? since ?? Date.now() : null));
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) {
      setStartedAt(null);
      return;
    }
    setStartedAt((prev) => prev ?? (since ?? Date.now()));
    setNow(Date.now());
    const each = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(each);
  }, [active, since]);
  if (!active || startedAt === null) return '';
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  return seconds >= ELAPSED_SHOW_S ? formatElapsed(seconds) : '';
}

/** The reply that is being read out, or the last one, when a part of it is only on the screen. */
function useUnspoken(call: Call): string {
  const reply = useArslanStore((s) => s.streamingText || [...s.items].reverse().find((i) => i.role === 'arslan' && i.content)?.content || '');
  return call.onScreen && reply ? unspoken(reply, call.onScreen === 'held') : '';
}

function Field({ small, mode, scene }: { small: boolean; mode: Mode; scene?: () => Pick<Scene, 'card'> }) {
  const into = useRef<HTMLDivElement>(null);
  const still = usePrefersReducedMotion();
  const now = useRef({ mode, scene });
  now.current = { mode, scene };
  useEffect(() => {
    const from = document.querySelector('[data-call-button]')?.getBoundingClientRect() ?? null;
    return drawField(into.current!, { small, still }, () => {
      const card = now.current.scene?.().card ?? null, m = now.current.mode;
      return { shape: card ? SHAPE.card : SHAPE_OF[m], his: m === 'hear' || m === 'listen' || m === 'unclear' ? loud.his : 0, its: m === 'say' ? loud.its : 0,
        waiting: m === 'wait', from, card };
    });
  }, [small, still]);
  return <div ref={into} aria-hidden className="call-field" />;
}

/** The open microphone: how loud he is, and for how long the call has lasted. */
function Microphone({ call, words }: { call: Call; words?: boolean }) {
  const { t } = useTranslation();
  const mute = useCall((s) => s.mute);
  const bars = useRef<HTMLSpanElement>(null);
  const [, tick] = useState(0);
  const shut = call.muted || call.deaf;
  useEffect(() => { const each = setInterval(() => tick((n) => n + 1), 500); return () => clearInterval(each); }, []);
  useEffect(() => {
    let frame = requestAnimationFrame(function draw(ms) {
      [...(bars.current?.children ?? [])].forEach((bar, i) => {
        (bar as HTMLElement).style.height = `${3 + loud.his * 13 * (0.45 + 0.55 * Math.abs(Math.sin(ms / 1000 * (7 + i * 2.3) + i)))}px`;
      });
      frame = requestAnimationFrame(draw);
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  const seconds = Math.max(0, Math.floor((Date.now() - call.since) / 1000));
  return (
    <button type="button" className="call-mic" data-testid="call-mute" aria-pressed={call.muted} disabled={!call.on}
      aria-label={t(call.muted ? 'call.unmute' : 'call.muteIt')} title={t(call.muted ? 'call.unmute' : 'call.muteIt')} onClick={() => mute(!call.muted)}>
      {shut ? <MicOff size={15} aria-hidden /> : <Mic size={15} aria-hidden />}
      {!shut && <span ref={bars} className="call-bars" aria-hidden><i /><i /><i /><i /><i /></span>}
      {call.on && <span className="tabular-nums" data-testid="call-time">{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}</span>}
      {words && call.on && <span className="call-dim">{t(call.deaf ? 'call.micGone' : call.muted ? 'call.mute' : 'call.micOpen')}</span>}
    </button>
  );
}

/** `place`: where the call is shown now; without it there is nowhere else to show it, since only the conversation's page has the window. */
function Buttons({ place }: { place?: 'window' | 'chat' }) {
  const { t } = useTranslation();
  const { setPlace, hangUp } = useCall.getState();
  const to = place === 'window' ? 'chat' : 'window';
  return <>
    {place && <button type="button" className="call-button" data-testid="call-place" onClick={() => setPlace(to)}>
      {t(to === 'chat' ? 'call.toChat' : 'call.toWindow')}</button>}
    <button type="button" className="call-button call-button--main" data-testid="call-hang-up" onClick={() => hangUp()}>
      <Phone className="call-down" size={15} aria-hidden />{t('call.hangUp')}</button>
  </>;
}

function useNote(call: Call, mode: Mode): string {
  const { t } = useTranslation();
  if (mode === 'connect') return t('call.noteConnect');
  if (call.deaf) return t('call.noteDeaf');
  if (mode === 'unclear') return t('call.noteUnclear');
  if (call.wrong) return t({ over: 'call.noteOver', failed: 'call.noteWrong' }[call.wrong]);
  if (call.note === 'voice') return t('call.noteVoice');
  if (call.note === 'google' || call.note === 'limit' || call.note === 'server')
    return t({ google: 'call.noteGoogle', limit: 'call.noteLimit', server: 'call.noteServer' }[call.note]);
  if (mode === 'say') return t('call.noteStop');
  return call.note === 'unspoken' ? t('call.noteUnspoken') : '';
}

/** Takes back the sentence beside it, which he did not say, and stops the work it is part of. */
function WrongWords({ n }: { n: number }) {
  const { t } = useTranslation();
  const run = useArslanStore((s) => s.activeRunId), his = useCall((s) => s.run);
  const [stopped, setStopped] = useState<number | null>(null);
  if (run == null || run !== his) return null;
  const gone = () => useArslanStore.setState({ queued: false });    // what waited of it will never be said to begin
  return <button type="button" className="call-link" data-testid="call-wrong" disabled={stopped === n}
    onClick={() => { setStopped(n); api.cancelRun(run, n).then((done) => {
      gone();
      if (done.dropped) useCall.getState().wrong('dropped', n);
      else useCall.getState().clearAwaiting();
    }).catch((e) => {
      setStopped((now) => (now === n ? null : now));
      const status = e instanceof ApiError ? e.status : 0, over = status === 409;
      if (over || status >= 500) gone();                             // 500: it broke after the server took the words back
      useCall.getState().wrong(over ? 'over' : 'failed', n);
    }); }}>{t('call.wrong')}</button>;
}

function Caption({ call, mode, runningStep, elapsed }: { call: Call; mode: Mode; runningStep: string; elapsed: string }) {
  const { t } = useTranslation();
  const busy = mode === 'work' || mode === 'think';
  const step = useStep(mode === 'work', runningStep);
  const note = useNote(call, mode);
  const said = call.said.text, his = call.his.at(-1);
  let big: ReactNode = <span className="call-dim">{t(`call.${mode}`)}</span>;
  if (mode === 'hear') big = call.partial;
  else if (mode === 'work') big = <span key={step} className="call-step">{step}</span>;
  else if (mode === 'think') big = <span className="call-step">{t('call.think')}</span>;
  else if ((mode === 'say' || mode === 'listen' || mode === 'wait') && said.length) {
    big = said.map((sentence, i) => <span key={`${call.said.n}:${sentence}:${i}`} className="call-sentence">{sentence}</span>);
  }
  return (
    <div className="call-caption" data-mode={mode} aria-live="polite">
      <p className="call-his">{mode !== 'hear' && his?.text}{busy && his && <WrongWords n={his.n} />}</p>
      <p className="call-big" data-testid="call-words">{big}</p>
      <p className="call-note" data-testid="call-note">
        {note}
        {note && elapsed ? ' · ' : ''}
        {elapsed && <span className="tabular-nums" data-testid="call-elapsed">{t('call.elapsed', { time: elapsed })}</span>}
      </p>
    </div>
  );
}

function OnScreen({ text }: { text: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  return (
    <section className="call-card" data-testid="call-unspoken">
      <header>
        <i><Lock size={16} aria-hidden /></i>
        <div><h4>{t('call.unspoken')}</h4><p className="call-dim">{t('call.unspokenDesc')}</p></div>
        {/* A code block has a copy button of its own. */}
        {!/^```/m.test(text) && <button type="button" className="call-link" onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true))}>
          {t(copied ? 'call.copied' : 'call.copy')}</button>}
      </header>
      <div className="call-text"><MessageBody text={text} /></div>
    </section>
  );
}

/** The call over the whole window. */
export function CallWindow() {
  const call = useCall((s) => s.call);
  const place = useCall((s) => s.place);
  return call && place === 'window' ? createPortal(<Full call={call} />, document.body) : null;
}

function Full({ call }: { call: Call }) {
  const { t } = useTranslation();
  const runningStep = useRunningStep();
  const mode = useMode(call, Boolean(runningStep));
  const elapsed = useElapsed(mode === 'work' || mode === 'think', call.awaiting);
  const waiting = useArslanStore(waits);
  const text = useUnspoken(call);
  const root = useRef<HTMLDivElement>(null);
  const show = useRef<HTMLDivElement>(null);
  const { hangUp, stopSpeaking } = useCall.getState();
  useEffect(() => { root.current?.focus(); }, []);
  const onClick = () => {
    if (mode === 'say') stopSpeaking();
    // The same place again right after the click that called: he did not mean to. Not the second half of a double click.
    else if (mode === 'connect' && Date.now() - call.since > 400) hangUp();
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.isComposing || e.repeat || e.defaultPrevented) return;
      if (waiting || document.querySelector(SURFACE)) return;          // it is the card's or the dialog's key
      if (mode === 'say') stopSpeaking(); else if (mode === 'connect') hangUp();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, waiting, stopSpeaking, hangUp]);
  const card = () => {
    const el = show.current;
    return { card: el && (waiting || text) && el.offsetHeight > 20 ? el.getBoundingClientRect() : null };
  };
  return (
    <div ref={root} tabIndex={-1} role="region" aria-label={t('call.title')} data-testid="call-window" data-mode={mode}
      className="call-window dark" data-palette="current">
      <div data-tauri-drag-region="deep" className="call-drag" />
      <Field small={false} mode={mode} scene={card} />
      <div className="call-middle" onClick={onClick} data-testid="call-field">
        <div ref={show} className="call-show" onClick={(e) => e.stopPropagation()}>
          <CardsInFront className="call-cards" />
          {!waiting && text && <OnScreen text={text} />}
        </div>
        <Caption call={call} mode={mode} runningStep={runningStep} elapsed={elapsed} />
      </div>
      <EarOffer call={call} />
      <footer className="call-foot"><Microphone call={call} words /><span className="flex-1" /><Buttons place="window" /></footer>
    </div>
  );
}

/** The call in the conversation, in place of the message box. States only, and one height all the time. */
export function CallStrip({ floating }: { floating?: boolean }) {
  const call = useCall((s) => s.call);
  return call ? <Strip call={call} floating={floating} /> : null;
}

function Strip({ call, floating }: { call: Call; floating?: boolean }) {
  const { t } = useTranslation();
  const runningStep = useRunningStep();
  const mode = useMode(call, Boolean(runningStep));
  const step = useStep(mode === 'work', runningStep);
  const elapsed = useElapsed(mode === 'work' || mode === 'think', call.awaiting);
  const note = useNote(call, mode);
  return (
    <>
    {!floating && <EarOffer call={call} />}
    <div data-testid="call-strip" data-mode={mode} role="region" aria-label={t('call.title')} data-palette="current"
      className={`call-strip dark${floating ? ' call-strip--floating' : ''}`}>
      <button type="button" className="call-lens" data-testid="call-lens" tabIndex={mode === 'say' ? 0 : -1} aria-label={t('call.noteStop')}
        onClick={() => { if (mode === 'say') useCall.getState().stopSpeaking(); }}><Field small mode={mode} /></button>
      <div className="call-row">
        <div className="call-state" aria-live="polite">
          <b>{mode === 'work' ? step : t(`call.${mode}`)}</b>
          {(note || elapsed) && (
            <span className="call-dim">
              {note}
              {note && elapsed ? ' · ' : ''}
              {elapsed && <span className="tabular-nums" data-testid="call-strip-elapsed">{t('call.elapsed', { time: elapsed })}</span>}
            </span>
          )}
        </div>
        <Microphone call={call} /><Buttons place={floating ? undefined : 'chat'} />
      </div>
    </div>
    </>
  );
}
