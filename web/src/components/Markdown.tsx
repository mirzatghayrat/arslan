/**
 * Premium markdown renderer for Arslan chat messages.
 * Uses react-markdown + remark-gfm (GFM: tables, task-lists, strikethrough, autolinks).
 * No rehype-raw — arbitrary HTML from LLM output is NOT rendered.
 * Streaming-safe: partial/incomplete markdown degrades gracefully.
 */
import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import ReactMarkdown, { defaultUrlTransform, type UrlTransform } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import MarkdownLink from './MarkdownLink';
import { openExternal, shellAvailable } from '../lib/shell';
import PathChip, { isLocalPath } from './PathChip';
import Formula from './Formula';
import CodeBlock from './CodeBlock';
import { remarkTexDelimiters } from '../lib/texDelimiters';
import { tooCostlyToParse } from '../lib/markdownCost';
import { Image as ImageIcon } from 'lucide-react';
import { remarkNumberColumns } from './numberColumns';

// ─── GFM Alert parsing ────────────────────────────────────────────────────────
// remark-gfm 4.x does NOT parse GitHub-style alerts ([!NOTE] etc.) natively.
// We detect them inside blockquote children and transform them into a richer node.

type AlertType = 'NOTE' | 'TIP' | 'WARNING' | 'IMPORTANT' | 'CAUTION';

// Extract text from react children recursively (for alert type detection)
function extractText(children: React.ReactNode): string {
  if (typeof children === 'string') return children;
  if (Array.isArray(children)) return children.map(extractText).join('');
  if (React.isValidElement(children) && children.props) {
    return extractText((children.props as { children?: React.ReactNode }).children);
  }
  return '';
}

function detectAlertType(children: React.ReactNode): AlertType | null {
  const text = extractText(children).trimStart();
  const match = text.match(/^\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]/i);
  if (match) return match[1].toUpperCase() as AlertType;
  return null;
}

// Strip the [!TYPE] prefix from the first text node in children
function stripAlertPrefix(children: React.ReactNode): React.ReactNode {
  if (typeof children === 'string') {
    return children.replace(/^\s*\[!(NOTE|TIP|WARNING|IMPORTANT|CAUTION)\]\n?/i, '').trimStart();
  }
  if (Array.isArray(children) && children.length > 0) {
    const [first, ...rest] = children;
    if (typeof first === 'string' && !first.trim()) return stripAlertPrefix(rest);   // the line break before a quote's first paragraph
    const stripped = stripAlertPrefix(first);
    if (stripped === '' || stripped === null) return rest;
    return [stripped, ...rest];
  }
  if (React.isValidElement<{ children?: React.ReactNode }>(children)) {
    const props = children.props;
    const newChildren = stripAlertPrefix(props.children);
    return React.cloneElement(children, { children: newChildren });
  }
  return children;
}

/** Issue 1361: the narrowest a table cell gets; past that the table scrolls sideways in its box. */
const CELL_MIN = '7em';

const LINE = '1px solid var(--color-border)';

// ─── Markdown component overrides ─────────────────────────────────────────────

function UiText({ id }: { id: string }) {
  const { t } = useTranslation();
  return <>{t(id)}</>;
}

/** Size and room alone make a heading: no bar beside it, no line under it, no capitals. The styles here are inline so that an
 *  exported .html, which has none of our stylesheets, keeps them. */
function heading(Tag: 'h1' | 'h2' | 'h3' | 'h4', style: React.CSSProperties) {
  return ({ children }: { children?: React.ReactNode }) => (
    <Tag style={{ fontWeight: 600, color: 'var(--md-heading, var(--color-foreground))', ...style }}>{children}</Tag>
  );
}

const components: import('react-markdown').Components = {
  // Headings
  h1: heading('h1', { fontSize: '1.33em', lineHeight: 1.4, margin: '1.6em 0 0.45em' }),
  h2: heading('h2', { fontSize: '1.2em', lineHeight: 1.45, margin: '1.75em 0 0.45em' }),
  h3: heading('h3', { fontSize: '1.07em', lineHeight: 1.5, margin: '1.5em 0 0.35em' }),
  h4: heading('h4', { fontSize: '1em', lineHeight: 1.5, margin: '1.4em 0 0.25em' }),

  // Paragraph
  p: ({ children }) => (
    <p style={{
      margin: '0.93em 0',
      color: 'inherit',
    }}>
      {children}
    </p>
  ),

  // Inline formatting
  strong: ({ children }) => (
    <strong style={{
      fontWeight: 600,
      color: 'var(--md-strong, var(--color-foreground))',
    }}>
      {children}
    </strong>
  ),
  em: ({ children }) => (
    <em style={{
      fontStyle: 'italic',
      color: 'var(--md-em, var(--color-muted-foreground))',
    }}>
      {children}
    </em>
  ),
  del: ({ children }) => (
    <del style={{
      textDecoration: 'line-through',
      color: 'var(--color-subtle-foreground)',
      opacity: 0.85,
    }}>
      {children}
    </del>
  ),

  // Inline code
  // (Block code never reaches this override: `pre` below renders it through CodeBlock.)
  code: ({ children, className }) => {
    if (className?.includes('math-inline')) return <Formula tex={extractText(children)} />;
    // 0.1.58 §2: a local path in backticks opens in the reader (or reveals in Finder).
    const plain = (
      <code style={{
        fontFamily: '"JetBrains Mono", "Fira Mono", monospace',
        fontSize: '0.875em',
        background: 'var(--color-fill)',
        borderRadius: '5px',
        padding: '1px 5px',
      }}>
        {children}
      </code>
    );
    // 0.1.58 §2: a local path in backticks opens in the reader (or reveals in Finder).
    return typeof children === 'string' && isLocalPath(children) ? <PathChip path={children} fallback={plain} /> : plain;
  },

  // Code blocks
  pre: ({ children }) => {
    // Extract lang, the code element's class and the raw code from children
    let lang = '';
    let codeClass: string | undefined;
    let rawCode = '';
    if (React.isValidElement(children)) {
      const codeEl = children as React.ReactElement<{ className?: string; children?: React.ReactNode }>;
      codeClass = codeEl.props?.className;
      const match = (codeClass || '').match(/language-(\S+)/);
      if (match) lang = match[1];
      rawCode = extractText(codeEl.props?.children);
    }
    if (codeClass?.split(' ').includes('math-display')) return <Formula tex={rawCode} display />;

    return <CodeBlock code={rawCode} lang={lang} className={codeClass} />;
  },

  // Links
  a: ({ href, children }) => href && isLocalPath(href)
    ? <PathChip path={href} fallback={<MarkdownLink href={href}>{children}</MarkdownLink>}>{children}</PathChip>
    : <MarkdownLink href={href}>{children}</MarkdownLink>,

  // Unordered lists
  ul: ({ children, className }) => <ul className={`md-ul ${className ?? ''}`.trim()}>{children}</ul>,

  // Ordered lists
  ol: ({ children, start }) => <ol className="md-ol" start={start}>{children}</ol>,

  // List items: the stylesheet draws the markers. In a task item, GFM puts a lone space after the checkbox, and a done item's
  // strike-through would cross it. The checkbox has its own margin.
  li: ({ children, className }) => (
    <li className={className}>
      {className === 'task-list-item' ? React.Children.toArray(children).filter((child) => child !== ' ') : children}
    </li>
  ),

  // Task-list checkboxes
  input: ({ type, checked }) => (type === 'checkbox'
    ? <input type="checkbox" className="md-check" checked={checked} disabled />
    : <input type={type} />),

  // Blockquotes: a GFM alert is its word beside its text between two lines; the word says which kind, no colour does.
  blockquote: ({ children }) => {
    const alertType = detectAlertType(children);
    if (alertType) {
      return (
        <div data-alert={alertType.toLowerCase()} style={{ display: 'flex', gap: '14px', margin: '1.2em 0', padding: '0.7em 0',
          borderTop: LINE, borderBottom: LINE }}>
          <strong style={{ flexShrink: 0, minWidth: '3.5em', fontWeight: 600 }}><UiText id={`ui.alert_${alertType.toLowerCase()}`} /></strong>
          <div className="md-flush" style={{ minWidth: 0, flex: 1 }}>{stripAlertPrefix(children)}</div>
        </div>
      );
    }
    return (
      <blockquote className="md-flush" style={{ margin: '0.93em 0', padding: '0 0 0 14px', borderLeft: '2px solid var(--color-border-strong)',
        color: 'var(--color-muted-foreground)' }}>{children}</blockquote>
    );
  },

  // Tables with horizontal scroll. Issue 1361: in the 720px column a cell keeps a readable width (CELL_MIN) and a table with
  // more columns than fit scrolls sideways inside the column, as claude.ai does, instead of squeezing its columns.
  // Lines between the rows only, and the first column starts where the text does.
  table: ({ children }) => (
    <div style={{ overflowX: 'auto', margin: '1em 0 1.5em' }}>
      <table className="md-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: '0.93em', lineHeight: 1.55, fontVariantNumeric: 'tabular-nums' }}>
        {children}
      </table>
    </div>
  ),
  tr: ({ children }) => <tr style={{ borderBottom: LINE }}>{children}</tr>,
  th: ({ children, style }) => (
    <th style={{ minWidth: CELL_MIN, textAlign: style?.textAlign ?? 'left', verticalAlign: 'bottom', fontWeight: 500, fontSize: '0.93em',
      color: 'var(--color-muted-foreground)' }}>{children}</th>
  ),
  td: ({ children, style }) => (
    <td style={{ minWidth: CELL_MIN, textAlign: style?.textAlign, verticalAlign: 'top' }}>{children}</td>
  ),

  // Horizontal rule
  hr: () => (
    <hr style={{
      border: 'none',
      borderTop: LINE,
      margin: '1.9em 0',
    }} />
  ),

  // Images: only data:image/ loads; anything else is a chip (IMG1)
  img: ({ src, alt }) => <MarkdownImage src={typeof src === 'string' ? src : undefined} alt={alt} />,
};

// ─── Images (IMG1, 0.1.64) ────────────────────────────────────────────────────
// A reply is the model's text, and outside content can steer the model, so an image from the web
// would send its URL (and whatever the reply put in it) to that server the moment it renders,
// with no click. Only an image that needs no request loads: data:image/. A web image is a chip
// that opens in the browser on click, through the same native gate as links; anything else
// (a relative path would hit Arslan's own server; no Markdown source can carry a live blob:)
// is a chip that does nothing.
const INLINE_IMAGE = /^data:image\//i;
const WEB_IMAGE = /^(https?:)?\/\//i;

/** react-markdown drops data: everywhere; keep data:image/ for an <img>'s src only. */
const urlTransform: UrlTransform = (url, key, node) =>
  key === 'src' && node.tagName === 'img' && INLINE_IMAGE.test(url) ? url : defaultUrlTransform(url);

function hostOf(url: string): string {
  try { return new URL(url, 'https://invalid.invalid').hostname; } catch { return url; }
}

const CHIP = 'inline-flex max-w-full items-center gap-1 rounded-md border border-border bg-fill px-1.5 py-0.5 align-middle text-[0.85em]';

function MarkdownImage({ src, alt }: { src?: string; alt?: string }) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  if (src && INLINE_IMAGE.test(src)) {
    return <img src={src} alt={alt} loading="lazy"
      style={{ maxWidth: '100%', borderRadius: '8px', display: 'block', margin: '0.8em 0' }} />;
  }
  const web = !!src && WEB_IMAGE.test(src);
  const label = <>
    <ImageIcon size={13} className="shrink-0" aria-hidden />
    {alt && <span className="truncate text-foreground">{alt}</span>}
    <span className="truncate text-subtle-foreground">
      {web ? t('workbench.imageFrom', { host: hostOf(src!) }) : t('workbench.imageNotShown')}</span>
  </>;
  if (!web) return <span data-testid="md-image-chip" title={src || undefined} className={CHIP}>{label}</span>;
  // A button, not a link: inside a Markdown link (`[![x](img)](url)`) one click must open only
  // the image's URL, so the click stops here and never reaches the enclosing <a>.
  return <><button type="button" data-testid="md-image-chip" title={src} className={`${CHIP} cursor-pointer hover:border-primary`}
    onClick={async (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (!shellAvailable()) { window.open(src, '_blank', 'noopener,noreferrer'); return; }
      // The native command enforces HTTPS and the maintenance gates, as for links.
      setFailed(!await openExternal(src!));
    }}>{label}</button>{failed && <span role="alert" className="ml-2 text-danger">{t('externalLink.failed')}</span>}</>;
}

// ─── Public API ───────────────────────────────────────────────────────────────

interface MarkdownProps {
  children: string;
  /** Extra class on the wrapper div */
  className?: string;
}

// Memoized: the chat re-renders its whole history on every keystroke and stream token, and a finished reply must not
// be tokenized again each time.
// A single $ is never math (Streamdown's default too): "it costs $5 and $10" would come out garbled, and a formula left in
// single dollars shows its source, which is ugly but true.
const REMARK_PLUGINS: React.ComponentProps<typeof ReactMarkdown>['remarkPlugins'] = [remarkGfm, remarkNumberColumns, [remarkMath, { singleDollarTextMath: false }], remarkTexDelimiters];

export default React.memo(function Markdown({ children, className = '' }: MarkdownProps) {
  if (tooCostlyToParse(children)) return <div className={className} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{children}</div>;
  return (
    <div
      className={className}
      style={{
        // Cascade color tokens so palette/mode theming works via CSS vars
        '--md-heading': 'inherit',
        '--md-strong': 'inherit',
        '--md-em': 'inherit',
      } as React.CSSProperties}
    >
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        components={components}
        urlTransform={urlTransform}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
});
