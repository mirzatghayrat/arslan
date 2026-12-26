/** Searching the web, and the GitHub token. Presentational: the host saves; the two secrets are saved when their field is left. */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Eye, EyeOff } from 'lucide-react';
import { testSearchInstance, type SearchProbeResult } from '../../api/client';
import Select from '../Select';
import { SettingRow } from './Row';
import CryptoHealthNotice from './CryptoHealthNotice';
import type { CryptoHealth } from '../../lib/cryptoHealth';

export interface SearchToolsSectionProps {
  /** Why stored secrets cannot be read, or null when unknown/healthy. */
  cryptoHealth?: CryptoHealth | null;
  /** Current search provider key (e.g. "tavily"). */
  searchProvider: string;
  /** Available search provider keys for the Select options. */
  searchProviders: string[];
  onSearchProviderChange: (value: string) => void;
  /** Search API key (masked). */
  searchKey: string;
  onSearchKeyChange: (value: string) => void;
  /**
   * Blur-save for the search key (key-type field persists on blur only, never
   * per-keystroke — the user's constraint). Optional so presentational tests can
   * omit it; the host wires it to flushField.
   */
  onSearchKeyBlur?: (value: string) => void;
  /** GitHub token (masked, optional). */
  githubToken: string;
  onGithubTokenChange: (value: string) => void;
  /** Blur-save for the GitHub token (key-type field — blur only). */
  onGithubTokenBlur?: (value: string) => void;
  /** Address of a self-hosted SearXNG instance. Plain text, not a secret. */
  searchBaseUrl?: string;
  onSearchBaseUrlChange?: (value: string) => void;
  onSearchBaseUrlBlur?: (value: string) => void;
  only?: 'search' | 'github';
}

/** Services whose own spelling is more than a capital first letter. */
const SPELLED: Record<string, string> = { duckduckgo: 'DuckDuckGo', searxng: 'SearXNG' };

export default function SearchToolsSection({
  searchProvider,
  searchProviders,
  onSearchProviderChange,
  searchKey,
  onSearchKeyChange,
  onSearchKeyBlur,
  githubToken,
  onGithubTokenChange,
  onGithubTokenBlur,
  searchBaseUrl = '',
  onSearchBaseUrlChange,
  onSearchBaseUrlBlur,
  cryptoHealth = null,
  only,
}: SearchToolsSectionProps) {
  const { t } = useTranslation();
  const [showSearchKey, setShowSearchKey] = useState(false);
  const [showGithubToken, setShowGithubToken] = useState(false);
  const [probing, setProbing] = useState(false);
  const [probe, setProbe] = useState<SearchProbeResult | null>(null);

  // The address field belongs to exactly one provider. Showing it for the others
  // would put a live-looking control on screen that nothing reads.
  const needsBaseUrl = searchProvider === 'searxng';

  const runProbe = async () => {
    if (!searchBaseUrl.trim()) {
      setProbe({ verdict: 'unreachable' });
      return;
    }
    setProbing(true);
    try {
      setProbe(await testSearchInstance({ base_url: searchBaseUrl.trim() }));
    } catch {
      // A rejected request must still say something. Leaving the box empty is the
      // silent-failure shape this whole feature exists to remove.
      setProbe({ verdict: 'unreachable' });
    } finally {
      setProbing(false);
    }
  };

  const verdictText = (r: SearchProbeResult): string => {
    switch (r.verdict) {
      case 'ok':
        return `${t('settings.searxngVerdictOk')} (${r.result_count ?? 0})`;
      case 'json_disabled':
        return t('settings.searxngVerdictJsonDisabled');
      case 'not_searxng':
        return t('settings.searxngVerdictNotSearxng');
      default:
        return t('settings.searxngVerdictUnreachable');
    }
  };

  const secret = (id: string, name: string, value: string, shown: boolean, onShown: (v: boolean) => void, placeholder: string,
    onChange: (v: string) => void, onBlur?: (v: string) => void) => (
    <div className="relative min-w-0 flex-1">
      <input id={id} type={shown ? 'text' : 'password'} value={value} aria-label={t(name)} placeholder={t(placeholder)}
        autoComplete="off" spellCheck={false} onChange={(e) => onChange(e.target.value)} onBlur={(e) => onBlur?.(e.target.value)}
        className="set-value set-wide !pr-9" />
      <button id={id.replace('settings-', 'toggle-show-')} type="button" onClick={() => onShown(!shown)} aria-pressed={shown}
        aria-label={t(shown ? 'settings.accessToken.hide' : 'settings.accessToken.reveal')}
        className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
        {shown ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}</button>
    </div>
  );

  return <>
    {only !== 'github' && <>
      <CryptoHealthNotice health={cryptoHealth} />
      <SettingRow name={<label htmlFor="settings-search-provider">{t('settings.labelSearchProvider')}</label>} short={t('settingsPage.search')}
        full={<><div data-testid="search-native-note"><p>{t('ui.searchRuleNote')}</p><p>{t('ui.searchCostNote')}</p></div>
          <p>{t('settings.search_api_key_hint')}</p></>}
        below={<div className="flex flex-col gap-2">
          {/* The address belongs to exactly one provider: for the others it would be a live-looking control nothing reads. */}
          {needsBaseUrl && <>
            <div className="flex gap-2">
              <input id="settings-search-base-url" data-testid="searxng-base-url" type="text" value={searchBaseUrl}
                aria-label={t('settings.labelSearchBaseUrl')} placeholder="http://192.168.1.10:8080" className="set-value set-wide"
                onChange={(e) => onSearchBaseUrlChange?.(e.target.value)} onBlur={(e) => onSearchBaseUrlBlur?.(e.target.value)} />
              <button type="button" data-testid="searxng-test-button" onClick={runProbe} disabled={probing} className="set-value shrink-0">
                {t('settings.searxngTestButton')}</button>
            </div>
            {probe && <p data-testid="searxng-test-result" role="status" data-verdict={probe.verdict}
              className={`text-[12px] ${probe.verdict === 'ok' ? 'text-muted-foreground' : 'text-danger'}`}>{verdictText(probe)}</p>}
          </>}
          {secret('settings-search-key', 'settings.labelSearchKey', searchKey, showSearchKey, setShowSearchKey, 'settings.placeholderSearchKey',
            onSearchKeyChange, onSearchKeyBlur)}
        </div>}>
        <Select onRow id="settings-search-provider" value={searchProvider} onChange={onSearchProviderChange} ariaLabel={t('settings.labelSearchProvider')}
          options={searchProviders.length > 0 ? searchProviders.map((k) => ({ value: k, label: SPELLED[k] ?? k.charAt(0).toUpperCase() + k.slice(1) }))
            : [{ value: searchProvider, label: searchProvider || t('companion.loading') }]} />
      </SettingRow>
    </>}
    {only !== 'search' && <SettingRow name={<label htmlFor="settings-github-token">{t('settings.labelGithubToken')}</label>} full={t('ui.githubHint')}
      changed={Boolean(githubToken)}
      below={secret('settings-github-token', 'settings.labelGithubToken', githubToken, showGithubToken, setShowGithubToken, 'ui.githubToken',
        onGithubTokenChange, onGithubTokenBlur)} />}
  </>;
}
