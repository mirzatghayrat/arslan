/**
 * GitHooksCard — #1266 row 12: at a turn's end, the git hooks and repositories new in the work folder since Arslan
 * last looked (server/services/git_turn_check.py). Nothing was moved or changed; the card names each path, shows the
 * start of a hook as plain text (the server writes control and direction characters out as codes, and says when it is
 * only the start), counts what didn't fit, and says what each answer does before it is clicked. The click answers THIS
 * card over REST: "Keep it" or "I'll delete it" (which deletes nothing). With nothing to name, the card only says the
 * walk stopped short, and "OK" answers it. 🔒 Backend sandbox_card frames only.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError, request } from '../api/client';
import type { SandboxCardItem } from '../api/client.types';
import { useArslanStore } from '../stores/arslanStore';
import { Button } from './kit';

export default function GitHooksCard({ card }: { card: SandboxCardItem }) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (card.state === 'dismissed') return null;

  const answer = async (keep: boolean) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await request(`/sandbox/git-cards/${encodeURIComponent(card.cardId)}`, { method: 'POST',
        body: JSON.stringify({ keep }) });
      useArslanStore.getState().setSandboxCardState(card.cardId, keep ? 'kept' : 'deleting');
    } catch (e) {
      setError(e instanceof ApiError && e.status === 404 ? t('gitHooksCard.gone') : String((e as Error)?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  const open = card.state === 'open';
  const entries = card.entries ?? [];
  if (!entries.length) {
    return (
      <div data-testid="sandbox-card" data-kind={card.kind} data-state={card.state}
        className="flex max-w-[620px] flex-col gap-2 rounded-[10px] border border-border border-l-[3px] border-l-ask bg-surface px-3.5 py-3">
        <div className="text-[13px] font-semibold text-foreground" data-testid="sandbox-card-title">
          {t('gitHooksCard.partialTitle', { folder: card.folder ?? '' })}
        </div>
        <p className="text-[12.5px] text-muted-foreground">{t('gitHooksCard.partial', { why: card.partial ?? '' })}</p>
        {error && <p role="alert" className="text-[12px] text-danger" data-testid="sandbox-card-error">{error}</p>}
        {open ? (
          <div>
            <Button size="sm" tone="secondary" data-testid="git-hooks-ok" disabled={busy} onClick={() => void answer(true)}>
              {t('gitHooksCard.partialOk')}
            </Button>
          </div>
        ) : (
          <p className="text-[12.5px] text-foreground" data-testid="git-hooks-answered">{t('gitHooksCard.partialSeen')}</p>
        )}
      </div>
    );
  }
  return (
    <div data-testid="sandbox-card" data-kind={card.kind} data-state={card.state}
      className="flex max-w-[620px] flex-col gap-2 rounded-[10px] border border-border border-l-[3px] border-l-ask bg-surface px-3.5 py-3">
      <div className="text-[13px] font-semibold text-foreground" data-testid="sandbox-card-title">
        {t('gitHooksCard.title', { folder: card.folder ?? '' })}
      </div>
      <p className="text-[12.5px] text-muted-foreground">{t('gitHooksCard.body')}</p>
      <ul className="flex flex-col gap-1.5" data-testid="git-hooks-entries">
        {entries.map((entry, i) => (
          <li key={`${entry.path}-${i}`} className="flex flex-col gap-0.5" data-testid="git-hooks-entry">
            <div className="text-[12.5px] text-foreground">
              <span className="font-medium">{t(`gitHooksCard.kind_${entry.kind}`, { defaultValue: entry.kind })}</span>
              {': '}
              <code className="break-all font-mono text-[12px]">{entry.path}</code>
              {entry.target ? <span className="break-all font-mono text-[12px] text-muted-foreground"> → {entry.target}</span> : null}
            </div>
            {entry.lines && entry.lines.length > 0 && (
              <pre className="max-h-28 overflow-auto whitespace-pre-wrap break-all rounded-md bg-muted px-2 py-1 font-mono text-[11.5px] text-muted-foreground"
                data-testid="git-hooks-lines">{entry.lines.join('\n')}</pre>
            )}
            {entry.cut && <span className="text-[11.5px] text-muted-foreground" data-testid="git-hooks-cut">{t('gitHooksCard.cut')}</span>}
          </li>
        ))}
      </ul>
      {card.more ? <p className="text-[12px] text-muted-foreground" data-testid="git-hooks-more">{t('gitHooksCard.more', { count: card.more })}</p> : null}
      {card.partial && <p className="text-[12px] text-muted-foreground">{t('gitHooksCard.partial', { why: card.partial })}</p>}
      {error && <p role="alert" className="text-[12px] text-danger" data-testid="sandbox-card-error">{error}</p>}
      {open ? (
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-baseline gap-2">
            <Button size="sm" tone="primary" data-testid="git-hooks-keep" disabled={busy} onClick={() => void answer(true)}>
              {t('gitHooksCard.keep')}
            </Button>
            <span className="text-[12px] text-muted-foreground">{t('gitHooksCard.keepHint')}</span>
          </div>
          <div className="flex flex-wrap items-baseline gap-2">
            <Button size="sm" tone="secondary" data-testid="git-hooks-delete" disabled={busy} onClick={() => void answer(false)}>
              {t('gitHooksCard.delete')}
            </Button>
            <span className="text-[12px] text-muted-foreground">{t('gitHooksCard.deleteHint')}</span>
          </div>
        </div>
      ) : (
        <p className="text-[12.5px] text-foreground" data-testid="git-hooks-answered">
          {t(card.state === 'kept' ? 'gitHooksCard.kept' : 'gitHooksCard.deleting')}
        </p>
      )}
    </div>
  );
}
