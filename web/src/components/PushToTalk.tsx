/**
 * The sound button: a click calls Arslan, holding it down dictates into the message box.
 *
 * Dictation is held rather than toggled, on purpose: while the button is down
 * the app is listening and while it is up it is not. A call is the other thing
 * a microphone is for here, and it has a window of its own that says so.
 *
 * The recognizer needs to be TOLD which language to expect; it does not detect
 * one. So the locale is its own setting rather than the interface language:
 * someone reading an English UI while speaking Chinese is the normal case here,
 * not the edge case.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AudioLines, Loader2 } from 'lucide-react';
import { parseLine, errorMessage } from '../lib/voiceLine';
import { shellAvailable, startListening, stopListening, subscribeListening } from '../lib/shell';
export { parseLine, errorMessage };   // push-to-talk.test.ts imports them from here

export interface PushToTalkProps {
  /** BCP-47 tag the recognizer should expect, e.g. "zh-CN". */
  locale: string;
  /** Live best-guess while held — shown, never sent. */
  onPartial: (text: string) => void;
  /** What it settled on once the button is released. */
  onFinal: (text: string) => void;
  /** A refusal or a missing device, in words the user can act on. */
  onError: (message: string) => void;
  /** A click. Without it there is no call from here, and `noCall` says why. */
  onCall?: () => void;
  noCall?: string;
  disabled?: boolean;
}

/** Held longer than this it is dictation; shorter is a click. */
export const HOLD_MS = 280;

export default function PushToTalk({
  locale,
  onPartial,
  onFinal,
  onError,
  onCall,
  noCall,
  disabled,
}: PushToTalkProps) {
  const { t } = useTranslation();
  const [held, setHeld] = useState(false);
  const [arming, setArming] = useState(false);
  const holdingRef = useRef(false);
  // The chat is drawn again with every word it shows. The subscription stays, and reads the newest of these.
  const latest = useRef({ onPartial, onFinal, onError, t });
  latest.current = { onPartial, onFinal, onError, t };
  const lines = useRef<Promise<() => void> | null>(null);
  /** Starts and stops reach the shell one after the other: a stop that overtook its start would leave the microphone open. */
  const turn = useRef<Promise<void>>(Promise.resolve());
  const down = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** This press became dictation, or he was called away before it did: the click it ends with is none. */
  const dictated = useRef(false);

  const letGo = useCallback(() => {
    holdingRef.current = false;
    setHeld(false);
    setArming(false);
  }, []);

  const release = useCallback(() => {
    if (!holdingRef.current) return;
    letGo();
    turn.current = turn.current.then(stopListening).catch(() => { /* the helper exits on its own when our stdin closes */ });
  }, [letGo]);

  const press = useCallback(() => {
    if (disabled || holdingRef.current) return;
    holdingRef.current = true;
    setHeld(true);
    setArming(true);
    turn.current = turn.current.then(async () => {
      try {
        await lines.current;
        if (holdingRef.current) await startListening(locale);
      } catch (e) {
        letGo();
        latest.current.onError(String(e));
      }
    });
  }, [disabled, locale, letGo]);

  const inApp = shellAvailable();
  useEffect(() => {
    if (!inApp) return;
    const mine = subscribeListening((raw) => {
      const line = parseLine(raw);
      const now = latest.current;
      if (!line) return;
      if (line.t === 'ready') setArming(false);
      else if (line.t === 'partial') now.onPartial(line.text);
      else if (line.t === 'final') {
        setArming(false);
        if (line.text) now.onFinal(line.text);       // empty: he let go before a word, and his draft stays
      } else if (line.t === 'error') {
        release();                                   // the line may be from the helper of the hold before this one
        now.onError(errorMessage(line.code, line.msg, now.t));
      }
    });
    lines.current = mine;
    mine.catch(() => { /* `press` says so */ });
    return () => {
      release();
      mine.then((un) => un(), () => {});
    };
  }, [inApp, release]);

  const up = useCallback((e?: Event) => {
    if (down.current) { clearTimeout(down.current); if (e && e.type !== 'mouseup') dictated.current = true; }
    down.current = null;
    release();
  }, [release]);

  // Releasing outside the button still counts as letting go, otherwise the
  // microphone stays open when the pointer drifts off while speaking. So does a
  // window that is hidden or loads its page again.
  useEffect(() => {
    const hidden = (e: Event) => { if (document.visibilityState === 'hidden') up(e); };
    window.addEventListener('mouseup', up);
    window.addEventListener('blur', up);
    window.addEventListener('pagehide', up);
    document.addEventListener('visibilitychange', hidden);
    return () => {
      window.removeEventListener('mouseup', up);
      window.removeEventListener('blur', up);
      window.removeEventListener('pagehide', up);
      document.removeEventListener('visibilitychange', hidden);
      up();
    };
  }, [up]);

  if (!inApp) return null;                           // a plain browser has no helper to listen with
  const words = noCall ?? t('call.button');
  return (
    <button
      type="button"
      data-testid="push-to-talk"
      data-call-button=""
      data-held={held ? 'true' : 'false'}
      aria-label={words}
      title={words}
      disabled={disabled}
      onMouseDown={(e) => {
        if (e.button !== 0 || e.ctrlKey) return;     // ctrl+click asks for the menu, which takes the release
        if (down.current) clearTimeout(down.current);
        dictated.current = false;
        down.current = setTimeout(() => { dictated.current = true; press(); }, HOLD_MS);
      }}
      onClick={(e) => {
        const ends = dictated.current && e.detail > 0;     // 0: a key on the button, which ends no press of the mouse
        dictated.current = false;
        if (!ends) onCall?.();
      }}
      className={[
        'flex items-center gap-1 px-2.5 py-1 rounded-full border text-[10px] font-mono transition-colors select-none',
        held
          ? 'border-primary bg-primary/10 text-primary-text'
          : 'border-border text-muted-foreground hover:border-primary/40',
        disabled || noCall ? 'opacity-50' : 'cursor-pointer',
      ].join(' ')}
    >
      {arming ? <Loader2 className="w-3 h-3 animate-spin" /> : <AudioLines className="w-3 h-3" />}
      {held && <span>{t('voice.listening')}</span>}
    </button>
  );
}
