import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FileDown, RefreshCcw, Check, X, Shield, FileCode2 } from 'lucide-react';
import { scanSkills, importSkill, type SkillScanResult } from '../api/discovery';
import { Escaped } from '../lib/outsideText';

/**
 * SkillImportPanel (P3) — faithful SKILL.md importer. Scan a repo for standard
 * Agent-Skills SKILL.md files and import them VERBATIM (no LLM rewrite), incl. bundled
 * scripts/*.py for the sandbox. The license gate is enforced server-side; this panel
 * only mirrors the verdict (importable / reason).
 */
/** `onImported`: the Capabilities list reloads, so the new skill shows (v0.1.64 CAP3a). */
export default function SkillImportPanel({ onImported }: { onImported?: () => void } = {}) {
  const { t } = useTranslation();
  const [ref, setRef] = useState('');
  const [subpath, setSubpath] = useState('');
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<SkillScanResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyPath, setBusyPath] = useState<string | null>(null);
  const [imported, setImported] = useState<Record<string, boolean>>({});
  const [importErr, setImportErr] = useState<Record<string, string>>({});

  const scan = async () => {
    if (!ref.trim()) return;
    setScanning(true);
    setError(null);
    setResult(null);
    setImported({});
    setImportErr({});
    try {
      setResult(await scanSkills(ref.trim(), subpath.trim()));
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setScanning(false);
    }
  };

  const doImport = async (path: string) => {
    setBusyPath(path);
    setImportErr((prev) => ({ ...prev, [path]: '' }));
    try {
      // CAP4a-1: the commit the listing read, so what was listed is what is imported (not HEAD by then).
      await importSkill(result?.commit ? `${result.repo.full_name}@${result.commit}` : ref.trim(), path);
      setImported((prev) => ({ ...prev, [path]: true }));
      onImported?.();
    } catch (e) {
      setImportErr((prev) => ({ ...prev, [path]: String(e instanceof Error ? e.message : e) }));
    } finally {
      setBusyPath(null);
    }
  };

  return (
    <div className="space-y-2">
      <p className="text-[10.5px] font-mono text-subtle-foreground select-none">{t('capabilities.import.subtitle')}</p>
      <div className="flex gap-2">
        <input
          type="text"
          value={ref}
          onChange={(e) => setRef(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !scanning) scan(); }}
          placeholder={t('capabilities.import.repo_placeholder')}
          className="flex-1 bg-background border border-border/60 focus:border-primary focus:outline-none rounded-lg px-3 py-1.5 text-[11px] text-foreground font-mono placeholder-subtle-foreground"
        />
        <input
          type="text"
          value={subpath}
          onChange={(e) => setSubpath(e.target.value)}
          placeholder={t('capabilities.import.subpath_placeholder')}
          className="w-40 bg-background border border-border/60 focus:border-primary focus:outline-none rounded-lg px-3 py-1.5 text-[11px] text-foreground font-mono placeholder-subtle-foreground"
        />
        <button
          type="button"
          onClick={scan}
          disabled={scanning || !ref.trim()}
          className="px-4 py-1.5 bg-surface/90 hover:bg-border border border-border-strong text-foreground text-[10.5px] font-bold font-mono uppercase rounded-lg flex items-center gap-1 transition-all disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {scanning ? <RefreshCcw className="w-3 h-3 animate-spin" /> : <FileCode2 className="w-3 h-3" />}
          <span>{t('capabilities.import.scan')}</span>
        </button>
      </div>

      {error && (
        <div className="flex items-start gap-2 bg-danger/15 border border-danger/40 rounded-lg px-3 py-2 text-[11px] text-danger font-sans">
          <X className="w-3.5 h-3.5 shrink-0 mt-0.5" /> <span>{error}</span>
        </div>
      )}

      {result && (
        <div className="space-y-1.5">
          <div className="flex items-center gap-2 text-[10.5px] font-mono">
            <span className="text-foreground font-bold">{result.repo.full_name}</span>
            <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded ${
              result.license_ok ? 'bg-success/15 text-success' : 'bg-danger/15 text-danger'}`}>
              <Shield className="w-2.5 h-2.5" />
              {result.repo.license ?? t('capabilities.import.no_license')}
            </span>
            {!result.license_ok && (
              <span className="text-danger">{result.license_note}</span>
            )}
          </div>
          {result.skills.length === 0 && (
            <p className="text-[11px] text-subtle-foreground font-sans">{t('capabilities.import.none_found')}</p>
          )}
          {result.skills.map((s) => (
            <div key={s.path}
              className="bg-background border border-border/60 rounded-lg px-3 py-2 flex items-center gap-2 flex-wrap">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-[11.5px] font-bold text-foreground"><Escaped text={s.name ?? s.path} /></span>
                  {typeof s.body_bytes === 'number' && (
                    <span className="text-[9px] font-mono text-subtle-foreground">{Math.round(s.body_bytes / 100) / 10}KB</span>
                  )}
                  {s.scripts.length > 0 && (
                    <span className="text-[9px] font-mono bg-primary/10 text-primary-text px-1.5 py-0.5 rounded">
                      {t('capabilities.import.scripts_n', { n: s.scripts.length })}
                    </span>
                  )}
                  {(s.hidden?.count ?? 0) > 0 && (
                    <span data-testid="import-hidden" className="text-[9px] font-semibold bg-ask-soft text-ask px-1.5 py-0.5 rounded-full">
                      {t('capabilities.import.hidden', { count: s.hidden!.count })}
                    </span>
                  )}
                </div>
                {s.description && (
                  <p className="text-[10.5px] text-subtle-foreground font-sans mt-0.5 line-clamp-1"><Escaped text={s.description} /></p>
                )}
                {/* UNI1b (the user's option B): which runs, as the markers show them. The count blocks nothing; what the import's
                    scan would block is listed as not importable, with its reason (#586 review F3). */}
                {(s.hidden?.count ?? 0) > 0 && (
                  <p data-testid="import-hidden-runs" className="text-[10px] text-ask font-sans mt-0.5">
                    {t('capabilities.import.hiddenRuns', { runs: [s.hidden!.runs.join(', '), s.hidden!.more
                      ? t('capabilities.import.hiddenMore', { count: s.hidden!.more }) : ''].filter(Boolean).join(' ') })}
                  </p>
                )}
                {(importErr[s.path] || (!s.importable && s.reason)) && (
                  <p className="text-[10px] text-danger font-sans mt-0.5">{importErr[s.path] || s.reason}</p>
                )}
              </div>
              {imported[s.path] ? (
                <span className="inline-flex items-center gap-1 text-[10.5px] text-success font-mono shrink-0">
                  <Check className="w-3.5 h-3.5" /> {t('capabilities.import.imported')}
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => doImport(s.path)}
                  disabled={!s.importable || busyPath === s.path}
                  className="px-3 py-1 bg-primary/10 hover:bg-primary/20 border border-primary/30 text-primary-text text-[10px] font-mono uppercase rounded-lg transition-all disabled:opacity-40 disabled:cursor-not-allowed shrink-0 flex items-center gap-1"
                >
                  {busyPath === s.path ? <RefreshCcw className="w-3 h-3 animate-spin" /> : <FileDown className="w-3 h-3" />}
                  <span>{t('capabilities.import.import')}</span>
                </button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
