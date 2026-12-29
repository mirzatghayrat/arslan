import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { invoke } from '@tauri-apps/api/core';
import { shellAvailable } from '../lib/shell';
import DesktopCat from '../components/settings/DesktopCat';
import { desktopCatMessages } from '../locales/desktopCat';

vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn() }));
vi.mock('../lib/shell', () => ({ shellAvailable: vi.fn(() => true) }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const shell = (answer: unknown) => vi.mocked(invoke).mockImplementation(async (cmd) => (cmd === 'get_desktop_cat' ? answer : undefined));
const toggle = () => screen.findByRole('checkbox', { name: 'desktopCat.name' });

describe('the desktop cat in Settings', () => {
  beforeEach(() => { vi.clearAllMocks(); vi.mocked(shellAvailable).mockReturnValue(true); });

  it('has no row in a browser, nor in a build without him', async () => {
    vi.mocked(shellAvailable).mockReturnValue(false);
    const { container, unmount } = render(<DesktopCat />);
    expect(invoke).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
    unmount();
    vi.mocked(shellAvailable).mockReturnValue(true);
    shell(null);
    const none = render(<DesktopCat />);
    await waitFor(() => expect(invoke).toHaveBeenCalledWith('get_desktop_cat'));
    expect(none.container).toBeEmptyDOMElement();
  });

  it('turns him on, and only then offers the coats', async () => {
    shell({ on: false, coat: 'icon' });
    render(<DesktopCat />);
    const box = await toggle();
    expect(box).not.toBeChecked();
    expect(screen.queryByRole('radiogroup')).toBeNull();
    fireEvent.click(box);
    expect(invoke).toHaveBeenLastCalledWith('set_desktop_cat', { choice: { on: true, coat: 'icon' } });
    fireEvent.click(screen.getByRole('radio', { name: 'desktopCat.coat_gold' }));
    expect(invoke).toHaveBeenLastCalledWith('set_desktop_cat', { choice: { on: true, coat: 'gold' } });
    expect(screen.getByRole('radio', { name: 'desktopCat.coat_gold' })).toHaveAttribute('aria-checked', 'true');
  });

  it('goes back and says so when the shell could not keep the choice', async () => {
    shell({ on: true, coat: 'ink' });
    render(<DesktopCat />);
    const box = await toggle();
    vi.mocked(invoke).mockRejectedValueOnce(new Error('disk'));
    fireEvent.click(box);
    expect(await screen.findByRole('alert')).toHaveTextContent('desktopCat.failed');
    expect(box).toBeChecked();
  });

  it('has every text in all six languages', () => {
    for (const words of Object.values(desktopCatMessages)) for (const text of Object.values(words)) expect(text).toBeTruthy();
  });
});
