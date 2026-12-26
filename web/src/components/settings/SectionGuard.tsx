import { Component, type ErrorInfo, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { SettingRow } from './Row';

/** In the broken part's place. `needed` opens the fold it is in: a part that is missing must not look like one that is fine. */
function Broken({ onRetry }: { onRetry: () => void }) {
  const { t } = useTranslation();
  return <div role="alert"><SettingRow needed testId="settings-part-broken" name={<span className="text-danger">{t('settingsPage.sectionBroken')}</span>}>
    <button type="button" className="set-value" onClick={onRetry}>{t('settingsPage.tryAgain')}</button></SettingRow></div>;
}

/**
 * Every setting is on the page at once, so a part that cannot be drawn must not take the others with it: it says so in
 * its own place and can be tried again.
 */
export default class SectionGuard extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };

  static getDerivedStateFromError() { return { broken: true }; }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('[Settings] a part could not be drawn', error, info);
  }

  render() {
    return this.state.broken ? <Broken onRetry={() => this.setState({ broken: false })} /> : this.props.children;
  }
}
