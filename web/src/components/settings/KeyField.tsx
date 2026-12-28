/**
 * One API key in Settings › Models: a saved key is shown inside its field (dots and its last four characters), so the
 * field never looks empty when it isn't. "Replace" turns it into an input; what is pasted there is checked at once, and
 * the dots carry the check. The page only ever has the masked form of a saved key.
 *
 * Presentational: the container (ProviderConfigList) decides what is checked, saved and kept.
 */
import React, { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { maskSecretForDisplay } from '../../lib/maskSecretForDisplay';

/** Why a check did not pass. Only `key` says the key itself is wrong. */
export type KeyFault = 'key' | 'unreached' | 'other' | 'server' | 'unsaved';

/** A key that was typed and is not saved yet. `key` is the real one: it is never rendered. `waiting`: sent nowhere until a
 *  press, because the address was changed. */
export type KeyTrial =
  | { state: 'waiting'; key: string }
  | { state: 'checking'; key: string }
  | { state: 'ok'; key: string; latency?: number; at: string }
  | { state: 'failed'; key: string; fault: KeyFault; message: string | null };

/** The server's code for a failed check. One this version does not know says nothing about the key. */
export function faultOf(code: string | null | undefined): KeyFault {
  if (code === 'auth' || code === 'key_unusable') return 'key';
  if (code === 'transport') return 'unreached';
  return 'other';
}

/** A key as it is sent: without the line breaks a copy often brings. A blank inside stays: a server on this Mac may take
 *  "lm studio" for one. */
export const cleanKey = (typed: string): string => typed.replace(/\s*[\r\n]\s*/g, '').trim();

/** A key as a provider's own list shows it ("sk-...WXYZ", dots or stars in it): no key. No service gives one out with such
 *  a run in it, and it covers both forms the server refuses (`_looks_masked`). */
export const looksShortened = (typed: string): boolean => /\.{3}|[…•●]|\*{3}/.test(typed);

/** An error sentence can repeat the key that was sent, whole or up to a character no request can carry. */
export function withoutKey(message: string | null | undefined, key: string): string | null {
  if (!message) return null;
  if (key.length < 4) return message;                   // a placeholder for a local server, not a secret
  const parts = key.split(/[^\x21-\x7e]+/).filter((part) => part.length >= 12);
  return [key, ...parts].filter(Boolean).reduce((text, part) => text.split(part).join('…'), message);
}

/** The last characters of a masked key; nothing for one too short to show any of. */
export const keyTail = (key: string): string => maskSecretForDisplay(key).replace(/^[•\s]+/, '');

export function KeyDots({ count }: { count: number }) {
  return (
    <span className="key-dots" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => <i key={i} style={{ '--i': i } as React.CSSProperties} />)}
    </span>
  );
}

export interface KeyFieldProps {
  id: string;
  testId: string;
  /** The masked key to show, or null to show the input. */
  shown: string | null;
  /** How the shown key looks: at rest, being checked, just found to work, or refused. */
  look: 'rest' | 'checking' | 'works' | 'refused';
  typed: string;
  placeholder: string;
  disabled?: boolean;
  /** Put the cursor in the input when it appears: the owner just pressed Replace. */
  focusInput?: boolean;
  onType: (value: string) => void;
  /** Paste into an empty field, Enter, or leaving the field with something in it; never for a shortened key. */
  onCommit: (value: string) => void;
  /** Present when there is a key to go back to. */
  onCancel?: () => void;
  onReplace: () => void;
  replaceLabel: string;
}

export default function KeyField(p: KeyFieldProps) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const showsInput = p.shown === null;
  const shortened = looksShortened(p.typed);
  /** The input goes away once a key is in or given up; a blur that comes with that must not do either a second time. */
  const settled = useRef(false);
  useEffect(() => {
    settled.current = false;
    if (showsInput && p.focusInput) input.current?.focus();
  }, [showsInput, p.focusInput]);
  const commit = (value: string) => { if (!settled.current) { settled.current = true; p.onCommit(value); } };
  const cancel = () => { if (!settled.current && p.onCancel) { settled.current = true; p.onCancel(); } };

  if (p.shown !== null) {
    const tail = keyTail(p.shown);
    return (
      <div className="key-field" data-look={p.look}>
        <div className="key-shown" data-testid={`${p.testId}-masked`}>
          <span className="sr-only">{tail ? t('modelKeys.savedAs', { tail }) : t('modelKeys.savedShort')}</span>
          <KeyDots count={26} />
          <span aria-hidden="true" className="key-tail">{tail}</span>
        </div>
        {p.look !== 'checking' && (
          <button type="button" className="key-button" data-testid={`${p.testId}-replace`} onClick={p.onReplace}>{p.replaceLabel}</button>
        )}
      </div>
    );
  }
  return (
    <div className="key-field">
      <input
        ref={input}
        id={p.id}
        data-testid={p.testId}
        type="password"
        autoComplete="new-password"
        spellCheck={false}
        disabled={p.disabled}
        value={p.typed}
        aria-invalid={shortened || undefined}
        placeholder={p.placeholder}
        onChange={(e) => p.onType(e.target.value)}
        onPaste={(e) => {
          const text = cleanKey(e.clipboardData.getData('text'));
          if (!text || (p.typed && !shortened)) return; // into something half typed: an ordinary paste
          e.preventDefault();
          if (looksShortened(text)) p.onType(text); else commit(text);   // a shortened one stays in the open field
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === 'Enter' && p.typed.trim()) { e.preventDefault(); if (!shortened) commit(p.typed); }
          if (e.key === 'Escape' && p.onCancel) { e.preventDefault(); e.stopPropagation(); cancel(); }
        }}
        onBlur={(e) => {
          // Only the window was left, to copy the key somewhere: some browsers say so here too. The field stays as it is.
          if (!document.hasFocus() && document.activeElement === e.currentTarget) return;
          if (shortened) return;                        // the field stays open, for the whole key
          if (p.typed.trim()) commit(p.typed); else cancel();
        }}
      />
      {p.onCancel && (
        // Keeps the focus in the field: leaving it would check what was typed.
        <button type="button" className="key-button" data-testid={`${p.testId}-cancel`} onMouseDown={(e) => e.preventDefault()}
          onClick={cancel}>{t('modelKeys.cancel')}</button>
      )}
    </div>
  );
}

/** Under an open field with a shortened key in it. Nothing is sent or saved. */
export function ShortenedLine({ testId }: { testId: string }) {
  const { t } = useTranslation();
  return <div className="key-line" role="alert" data-testid={testId}>
    <b>{t('modelKeys.shortened')}</b><span>{t('modelKeys.shortenedNext')}</span></div>;
}

/** What the check of a key that is not saved yet found, and what can be done about it. */
export function TrialLine({ trial, isNew, withAddress, provider, testId, onRetry, onKeep, onSave }: {
  trial: KeyTrial; isNew: boolean; provider: string; testId: string;
  /** A changed address is on trial as well: its line has the press for both. */
  withAddress?: boolean;
  onRetry: () => void; onKeep?: () => void; onSave?: () => void;
}) {
  const { t } = useTranslation();
  if (withAddress && (trial.state === 'waiting' || trial.state === 'checking')) {
    return <div className="key-line" role="status" data-testid={testId} data-state={trial.state}>
      <b>{t(trial.state === 'waiting' ? 'modelKeys.keyWaits' : 'modelKeys.checkingWith')}</b>
      {trial.state === 'waiting' && <span>{t('modelKeys.withAddress')}</span>}</div>;
  }
  if (trial.state === 'checking') {
    return <div className="key-line" role="status" data-testid={testId} data-state="checking">
      <b>{isNew ? t('modelKeys.checkingNew', { provider }) : t('modelKeys.checkingThis')}</b></div>;
  }
  if (trial.state === 'ok') {
    return <div className="key-line" role="status" data-testid={testId} data-state="ok"><b>{t('modelKeys.thisWorks')}</b></div>;
  }
  if (trial.state === 'waiting') {                      // the address was changed back: the key is on its own again
    return (
      <div className="key-line" role="status" data-testid={testId} data-state="waiting">
        <b>{t('modelKeys.keyWaits')}</b>
        {onKeep && <button type="button" data-testid={`${testId}-keep`} onClick={onKeep}>{t('modelKeys.keepOld')}</button>}
        <button type="button" data-testid={`${testId}-retry`} onClick={onRetry}>{t('modelKeys.checkNow')}</button>
        {onSave && <button type="button" data-testid={`${testId}-save`} onClick={onSave}>{t('modelKeys.saveUnchecked')}</button>}
      </div>
    );
  }
  const { fault } = trial;
  const title = fault === 'key' ? 'refused' : fault === 'other' ? 'notPassed' : fault === 'unsaved' ? 'notSaved' : 'unreached';
  // Arslan's own server did not answer: nothing could be saved either, and nothing was learned about the key.
  const canSave = onSave && fault !== 'server' && fault !== 'unsaved';
  return (
    <div className="key-line" role="alert" data-testid={testId} data-state="failed" data-fault={fault}>
      <b className={fault === 'key' ? 'text-danger' : ''}>{t(`modelKeys.${title}`)}</b>
      {onKeep && <button type="button" data-testid={`${testId}-keep`} onClick={onKeep}>{t('modelKeys.keepOld')}</button>}
      <button type="button" data-testid={`${testId}-retry`} onClick={onRetry}>{t('modelKeys.checkAgain')}</button>
      {canSave && <button type="button" data-testid={`${testId}-save`} onClick={onSave}>
        {t(fault === 'unreached' ? 'modelKeys.saveUnchecked' : 'modelKeys.saveAnyway')}</button>}
      <p>{fault === 'server' || fault === 'unsaved' ? t('modelKeys.noAnswer') : trial.message}</p>
    </div>
  );
}
