/**
 * A fenced code block in a reply. It sits on the page's own ground inside one hairline: no grey fill, no bar across the top,
 * so the only colour is the code's. Copy is one icon.
 * - A shell fence has no label: its copy button stands beside the first line.
 * - Code of more than four lines has line numbers. They are a column of their own, outside the <pre>, so neither the copy
 *   button nor a selection takes them.
 * The box is styled inline because an exported reply (`buildStandaloneHtml`) carries its markup without the stylesheet.
 * That file has no script either, so it hides the copy button (`data-copy-code`).
 */
import { createContext, useCallback, useContext, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy } from 'lucide-react';
import HighlightedCode from './HighlightedCode';

// SMART (the user, 2026-11-02): a fence of prose wraps, so a "message to send" block reads without scrolling
// sideways; a fence of code keeps its horizontal scroll, as Claude and ChatGPT do. No language at all counts as prose.
const PROSE_FENCES = new Set(['', 'text', 'txt', 'plaintext', 'markdown', 'md']);
const SHELL_FENCES = new Set(['sh', 'bash', 'zsh', 'fish', 'shell', 'console']);
/** Whether the block is in the part of a reply still being written (MessageBody). Its shape must not change under the reader: the
 *  place for the numbers is kept from the first line, and nothing is named until there is code, since the language's name may be
 *  half written until then. */
export const GrowingBlock = createContext(false);

/** The fewest lines that get numbers. A diff has its own marks at the start of each line. */
const NUMBERED_FROM = 5;

const MONO = 'ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace';
/** The code and its numbers share these, so the two columns keep the same lines. */
const TEXT = { fontFamily: MONO, fontSize: '13px', lineHeight: '21px' } as const;

function CopyCode({ code }: { code: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(() => {
    navigator.clipboard.writeText(code).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }, [code]);

  const label = t(copied ? 'ui.copied' : 'ui.copyCode');
  return (
    <button type="button" data-copy-code onClick={handleCopy} title={label} aria-label={label}
      className="grid size-[30px] place-items-center rounded-lg text-muted-foreground hover:bg-fill hover:text-foreground"
      style={{ flexShrink: 0, border: 0, cursor: 'pointer' }}>
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  );
}

export default function CodeBlock({ code, lang, className }: { code: string; lang: string; className?: string }) {
  const { t } = useTranslation();
  const name = lang.toLowerCase();
  const prose = PROSE_FENCES.has(name);
  const shell = SHELL_FENCES.has(name);
  const lines = code.replace(/\n$/, '').split('\n').length;
  const growing = useContext(GrowingBlock);
  const nameless = growing && !code;
  const numbers = !prose && !shell && name !== 'diff';
  const numbered = numbers && lines >= NUMBERED_FROM;
  const column = numbered || (numbers && growing);

  const body = (
    <pre className="md-code" style={{
      ...TEXT,
      margin: 0,
      flex: 1,
      minWidth: 0,
      padding: shell || nameless ? '11px 0 11px 14px' : `0 14px 13px ${column ? 0 : 14}px`,
      background: 'none',
      overflowX: 'auto',
      color: 'var(--color-foreground)',
      ...(prose ? { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } : { whiteSpace: 'pre' }),
      WebkitOverflowScrolling: 'touch',
    }}>
      <HighlightedCode code={code} lang={lang} className={className} />
    </pre>
  );

  return (
    <div data-testid="code-block" style={{
      margin: '1em 0',
      borderRadius: '12px',
      border: '1px solid var(--color-border)',
      overflow: 'hidden',
      ...(shell ? { display: 'flex', alignItems: 'flex-start' } : {}),
    }}>
      {nameless ? body : shell ? <>{body}<div style={{ padding: '6px 6px 0 4px' }}><CopyCode code={code} /></div></> : (
        <>
          <div data-testid="code-header" style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '8px',
            padding: '4px 6px 2px 14px',
          }}>
            <span data-testid="code-lang" title={lang || undefined} style={{
              fontSize: '12px',
              color: 'var(--color-muted-foreground)',
              minWidth: 0,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}>
              {lang || t('ui.code')}
            </span>
            <CopyCode code={code} />
          </div>
          <div style={{ display: 'flex' }}>
            {column ? (
              <div data-testid="code-numbers" aria-hidden="true" style={{
                ...TEXT,
                flexShrink: 0,
                boxSizing: 'border-box',
                minWidth: 'calc(2ch + 28px)',
                padding: '0 14px 13px',
                textAlign: 'right',
                whiteSpace: 'pre',
                color: 'var(--color-subtle-foreground)',
                userSelect: 'none',
                WebkitUserSelect: 'none',
              }}>
                {numbered ? Array.from({ length: lines }, (_, i) => i + 1).join('\n') : null}
              </div>
            ) : null}
            {body}
          </div>
        </>
      )}
    </div>
  );
}
