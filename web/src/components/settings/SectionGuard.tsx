import { Component, type ErrorInfo, type ReactNode } from 'react';

interface SectionGuardProps {
  /** What stands in the section's place, under its heading. */
  failed: string;
  children: ReactNode;
}

/**
 * All six sections are on the page at once, so one that cannot be drawn must not take the other five with it: it says
 * so in its own place, and opening Settings again tries it again.
 */
export default class SectionGuard extends Component<SectionGuardProps, { broken: boolean }> {
  state = { broken: false };

  static getDerivedStateFromError() { return { broken: true }; }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('[Settings] a section could not be drawn', error, info);
  }

  render() {
    return this.state.broken
      ? <p role="alert" data-testid="settings-section-broken" className="py-2 text-[13px] text-danger">{this.props.failed}</p>
      : this.props.children;
  }
}
