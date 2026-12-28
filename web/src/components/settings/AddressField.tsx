/**
 * The address of a saved model. A changed one is a trial: the old one stays in use, and no key goes to the new one, until
 * a press under the field confirms it. Leaving the field saves nothing.
 *
 * Presentational: the container (ProviderConfigList) decides what is checked, saved and kept.
 */
import React from 'react';
import { useTranslation } from 'react-i18next';
import type { ProviderStatus } from '../../lib/providerStatus';
import type { KeyFault } from './KeyField';

/** An address that was changed on the page. `saved`: it is the one in use now, and the line still says how it went. */
export type AddressTrial =
  | { state: 'changed' | 'checking' | 'saving'; value: string }
  /** `unusable`: the key could not be sent at all, so nothing was learned about the address. */
  | { state: 'failed'; value: string; fault: KeyFault; message: string | null; unusable?: boolean }
  | { state: 'saved'; value: string; how: 'works' | 'both' | 'unchecked' | 'anyway' };

const TITLE: Record<KeyFault, string> = {
  key: 'addressRefused', unreached: 'addressUnreached', other: 'notPassed', server: 'addressNoCheck', unsaved: 'addressNotSaved',
};
const SAVED = { works: 'addressWorks', both: 'bothWork', unchecked: 'addressUnchecked', anyway: 'addressSaved' };
/** What the line under a saved address says. The row can change after it (another key saved, a later check): then the line
 *  says no more than that the address is saved. */
const savedLine = (how: keyof typeof SAVED, row: ProviderStatus): string =>
  SAVED[row === (how === 'unchecked' ? 'untested' : 'ok') ? how : 'anyway'];

export default function AddressField({ id, value, trial, status, inUse, required, withKey, placeholder, label, className, inputRef,
  onChange, onCheck, onSave, onBack }: {
  /** Also the test id. */
  id: string;
  /** The address the server uses. */
  value: string;
  trial?: AddressTrial;
  /** What the row says about the saved model. */
  status: ProviderStatus;
  /** How the one in use is named; empty when there is none to go back to. */
  inUse: string;
  /** There is no preset address behind an empty field. */
  required: boolean;
  /** A new key waits to be checked with it. */
  withKey: boolean;
  placeholder: string;
  label: string;
  className: string;
  inputRef: (el: HTMLInputElement | null) => void;
  onChange: (value: string) => void;
  onCheck: () => void;
  onSave: () => void;
  onBack: () => void;
}) {
  const { t } = useTranslation();
  const line = `${id}-trial`;
  const failed = trial?.state === 'failed';
  const usable = !required || !!trial?.value.trim();
  // Arslan's own server did not answer: saving would not work either.
  const canSave = !failed || (trial.fault !== 'server' && trial.fault !== 'unsaved');
  return (
    <>
      <input id={id} type="text" ref={inputRef} data-testid={id} value={trial?.value ?? value} placeholder={placeholder}
        aria-label={label} aria-describedby={trial ? line : undefined} spellCheck={false}
        className={`${className}${trial?.state === 'checking' ? ' address-checking' : ''}`} onChange={(e) => onChange(e.target.value)} />
      {trial?.state === 'checking' || trial?.state === 'saving' || trial?.state === 'saved' ? (
        <div id={line} className="key-line" role="status" data-testid={line} data-state={trial.state}>
          <b>{t(`modelKeys.${trial.state === 'saved' ? savedLine(trial.how, status) : trial.state === 'saving' ? 'saving' : 'checkingAddress'}`)}</b>
        </div>
      ) : trial && (
        <div id={line} className="key-line" role={failed ? 'alert' : 'status'} data-testid={line} data-state={trial.state}
          data-fault={failed ? trial.fault : undefined}>
          <b className={failed && trial.fault === 'key' ? 'text-danger' : ''}>{t(`modelKeys.${!failed ? 'addressChanged' : trial.unusable ? 'refused' : TITLE[trial.fault]}`)}</b>
          {usable && <button type="button" data-testid={`${line}-check`} onClick={onCheck}>
            {t(failed ? 'modelKeys.checkAgain' : withKey ? 'modelKeys.checkBoth' : 'modelKeys.checkNow')}</button>}
          {usable && canSave && <button type="button" data-testid={`${line}-save`} onClick={onSave}>
            {t(failed ? 'modelKeys.saveAnyway' : 'modelKeys.saveUnchecked')}</button>}
          {inUse && <button type="button" data-testid={`${line}-back`} onClick={onBack}>{t('modelKeys.addressBack')}</button>}
          {inUse && <p>{t('modelKeys.stillUsing', { address: inUse.replace(/^https:\/\//, '') })}</p>}
          {failed && <p>{trial.fault === 'server' || trial.fault === 'unsaved' ? t('modelKeys.noAnswer')
            : trial.fault === 'unreached' ? t('modelKeys.addressHint') : trial.message}</p>}
        </div>
      )}
    </>
  );
}
