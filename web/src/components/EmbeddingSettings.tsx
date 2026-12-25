import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw, Download } from 'lucide-react';
import { api } from '../api/client';
import type { EmbeddingStatus } from '../api/client.types';
import { SettingsGroup } from './settings/SettingsGroup';

const LOCAL_MODEL_LABEL: Record<string, string> = {
  absent: 'settings.embeddingStatusNotDownloaded',
  downloading: 'settings.embeddingStatusDownloading',
  ready: 'settings.embeddingStatusReady',
};

/**
 * Settings · semantic search of materials: the local (offline) model, the only one that indexes them (#1378), its
 * download, and embedded/pending chunk counts with a reindex trigger once it is there. Nothing at all in a build that
 * can't run the model (the Mac app is one). Polls status every 4s while mounted so progress updates live.
 */
export default function EmbeddingSettings() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<EmbeddingStatus | null>(null);
  const [reindexBusy, setReindexBusy] = useState(false);
  const [downloadBusy, setDownloadBusy] = useState(false);

  const reload = useCallback(async () => {
    setStatus(await api.embeddingStatus().catch(() => null));
  }, []);

  useEffect(() => {
    reload();
    const timer = setInterval(reload, 4000);
    return () => clearInterval(timer);
  }, [reload]);

  const handleReindex = async () => {
    setReindexBusy(true);
    try {
      await api.reindexEmbeddings();
      await reload();
    } finally {
      setReindexBusy(false);
    }
  };

  const handleDownload = async () => {
    setDownloadBusy(true);
    try {
      await api.downloadEmbeddingModel();
      await reload();
    } finally {
      setDownloadBusy(false);
    }
  };

  const localStatusLabel = (s: EmbeddingStatus['local_model']) => {
    if (s.status === 'error') {
      return t('settings.embeddingError', { error: s.error ?? '' });
    }
    const key = LOCAL_MODEL_LABEL[s.status];
    return key ? t(key) : s.status;
  };

  if (!status || status.local_model.status === 'unavailable') return null;
  return (
    <SettingsGroup testId="settings-embedding"><div className="space-y-4">
      <div className="flex items-center gap-2 pb-1">
        <h4 className="text-xs font-bold text-foreground font-sans">
          {t('settings.sectionEmbedding')}
        </h4>
      </div>

      {!status.model && <p className="text-[11px] text-muted-foreground font-sans leading-relaxed">
        {t('settings.embeddingDisabled')}
      </p>}

      {/* Backfill counts + reindex trigger */}
      {status.model && <div className="flex items-center justify-between gap-3">
        <span className="text-[11px] font-mono text-muted-foreground">
          {t('settings.embeddingCounts', {
            embedded: status.embedded,
            pending: status.pending,
          })}
        </span>
        <button
          type="button"
          disabled={status.reindex.running || reindexBusy}
          onClick={handleReindex}
          className="px-3 py-1.5 text-[10.5px] font-mono font-medium rounded-lg bg-surface-raised text-foreground border border-border hover:border-primary/40 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-1.5"
        >
          <RefreshCw className={`w-3 h-3 ${status.reindex.running ? 'animate-spin' : ''}`} />
          {status.reindex.running
            ? t('settings.embeddingRebuilding', {
                done: status.reindex.done,
                total: status.reindex.total,
              })
            : t('settings.embeddingReindex')}
        </button>
      </div>}
      {status.reindex.error && (
        <p className="text-[10px] text-danger font-mono">{status.reindex.error}</p>
      )}

      {/* Local model download */}
      <div className="flex items-center justify-between gap-3">
        <span className="text-[11px] font-mono text-muted-foreground">
          {t('settings.embeddingLocalLabel')}
          {' '}{localStatusLabel(status.local_model)}
        </span>
        {status.local_model.status !== 'ready' && status.local_model.status !== 'downloading' && (
          <button
            type="button"
            disabled={downloadBusy}
            onClick={handleDownload}
            className="px-3 py-1.5 text-[10.5px] font-mono font-medium rounded-lg bg-surface-raised text-foreground border border-border hover:border-primary/40 disabled:opacity-50 transition-colors flex items-center gap-1.5"
          >
            <Download className="w-3 h-3" />
            {t('settings.embeddingDownload')}
          </button>
        )}
      </div>
    </div></SettingsGroup>
  );
}
