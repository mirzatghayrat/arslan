/**
 * Hold to talk.
 *
 * Held rather than toggled, on purpose: while the button is down the app is
 * listening and while it is up it is not, and that is legible without a state
 * indicator to misread. It also sidesteps echo entirely — nothing is being
 * spoken while you hold it — which is the hard part of always-on voice and is
 * deliberately not in this first step.
 *
 * The recognizer needs to be TOLD which language to expect; it does not detect
 * one. So the locale is its own setting rather than the interface language —
 * the reading-aloud feature took the interface language and gave an English
 * voice Chinese sentences, and someone reading an English UI while speaking
 * Chinese is the normal case here, not the edge case.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Mic, Loader2 } from 'lucide-react';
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
  disabled?: boolean;
}

export default function PushToTalk({
  locale,
  onPartial,
  onFinal,
  onError,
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

  // Releasing outside the button still counts as letting go, otherwise the
  // microphone stays open when the pointer drifts off while speaking. So does a
  // window that is hidden or loads its page again.
  useEffect(() => {
    if (!held) return;
    const hidden = () => { if (document.visibilityState === 'hidden') release(); };
    window.addEventListener('mouseup', release);
    window.addEventListener('blur', release);
    window.addEventListener('pagehide', release);
    document.addEventListener('visibilitychange', hidden);
    return () => {
      window.removeEventListener('mouseup', release);
      window.removeEventListener('blur', release);
      window.removeEventListener('pagehide', release);
      document.removeEventListener('visibilitychange', hidden);
    };
  }, [held, release]);

  if (!inApp) return null;                           // a plain browser has no helper to listen with
  return (
    <button
      type="button"
      data-testid="push-to-talk"
      data-held={held ? 'true' : 'false'}
      aria-label={t('voice.holdToTalk')}
      title={`${t('voice.holdToTalk')} · ${locale}`}
      disabled={disabled}
      onMouseDown={press}
      onMouseUp={release}
      className={[
        'flex items-center gap-1 px-2.5 py-1 rounded-full border text-[10px] font-mono transition-colors select-none',
        held
          ? 'border-primary bg-primary/10 text-primary-text'
          : 'border-border text-muted-foreground hover:border-primary/40',
        disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer',
      ].join(' ')}
    >
      {arming ? <Loader2 className="w-3 h-3 animate-spin" /> : <Mic className="w-3 h-3" />}
      {held && <span>{t('voice.listening')}</span>}
    </button>
  );
}
