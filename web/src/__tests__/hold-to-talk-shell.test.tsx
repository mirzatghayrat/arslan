/**
 * Hold to talk against what the shell really gives a page: `__TAURI_INTERNALS__`, and nothing called `__TAURI__`.
 * The tests used to put the second one there themselves, so nobody saw that the button reached no shell at all.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import PushToTalk from '../components/PushToTalk';

vi.mock('react-i18next', async (real) => ({ ...(await real<object>()), useTranslation: () => ({ t: (k: string) => k }) }));

const w = window as unknown as Record<string, unknown>;
let handler: ((e: { payload: string }) => void) | null;
let sent: string[];
let answers: Record<string, () => Promise<unknown>>;

const line = (o: object) => act(async () => { handler?.({ payload: JSON.stringify(o) }); });
const settle = () => act(async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); });
const button = () => screen.getByTestId('push-to-talk');
const spins = () => button().querySelector('.animate-spin') !== null;
const calls = { onPartial: vi.fn(), onFinal: vi.fn(), onError: vi.fn() };
const shown = async () => { const it = render(<PushToTalk locale="zh-CN" {...calls} />); await settle(); return it; };

beforeEach(() => {
  handler = null; sent = []; answers = {};
  Object.values(calls).forEach((f) => f.mockReset());
  delete w.__TAURI__;
  w.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: () => { handler = null; } };
  w.__TAURI_INTERNALS__ = {
    transformCallback: (f: typeof handler) => { handler = f; return 1; },
    invoke: (command: string, args: { event?: string; locale?: string }) => {
      sent.push([command, args?.event ?? args?.locale].filter(Boolean).join(' '));
      return answers[command]?.() ?? Promise.resolve(1);
    },
  };
});
afterEach(async () => { cleanup(); await settle(); delete w.__TAURI_INTERNALS__; delete w.__TAURI_EVENT_PLUGIN_INTERNALS__; });

const voice = () => sent.filter((s) => s.startsWith('voice_'));

describe('hold to talk reaches the shell', () => {
  test('held, heard and let go', async () => {
    await shown();
    expect(sent).toEqual(['plugin:event|listen voice://line']);
    fireEvent.mouseDown(button()); await settle();
    expect(voice()).toEqual(['voice_start zh-CN']);
    expect(spins()).toBe(true);
    await line({ t: 'ready' });
    expect(spins()).toBe(false);
    await line({ t: 'partial', text: 'one' });
    fireEvent.mouseUp(button()); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    await line({ t: 'final', text: 'one two' });
    expect(calls.onPartial).toHaveBeenCalledWith('one');
    expect(calls.onFinal.mock.calls).toEqual([['one two']]);
    expect(button().dataset.held).toBe('false');
  });

  test('no shell, no button', async () => {
    delete w.__TAURI_INTERNALS__;
    await shown();
    expect(screen.queryByTestId('push-to-talk')).toBeNull();
  });

  test('let go before the helper is ready: nothing goes on turning, and the stop comes after the start', async () => {
    let started = () => {};
    answers.voice_start = () => new Promise((r) => { started = () => r(1); });
    await shown();
    fireEvent.mouseDown(button()); await settle();
    fireEvent.mouseUp(button()); await settle();
    expect(spins()).toBe(false);
    expect(voice()).toEqual(['voice_start zh-CN']);
    await act(async () => started()); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    await line({ t: 'final', text: '' });                  // the helper left while macOS was still asking
    expect(calls.onFinal).not.toHaveBeenCalled();          // his draft stays as it is
  });

  test.each([
    ['the window loses the focus', () => { fireEvent(window, new Event('blur')); }],
    ['the page is hidden', () => { fireEvent(document, new Event('visibilitychange')); }],
    ['the page is loaded again', () => { fireEvent(window, new Event('pagehide')); }],
  ])('%s while it is held: the microphone closes', async (_, away) => {
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    await shown();
    fireEvent.mouseDown(button()); await settle();
    await line({ t: 'ready' });
    away(); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(button().dataset.held).toBe('false');
    vi.restoreAllMocks();
  });

  test('the button goes while it is held: the microphone closes', async () => {
    const { unmount } = await shown();
    fireEvent.mouseDown(button()); await settle();
    unmount(); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(handler).toBeNull();
  });

  test('a new drawing of the chat between two lines loses none', async () => {
    const { rerender } = await shown();
    fireEvent.mouseDown(button()); await settle();
    const onFinal = vi.fn();
    rerender(<PushToTalk locale="zh-CN" onPartial={() => {}} onFinal={onFinal} onError={() => {}} />);
    await line({ t: 'final', text: 'all of it' });
    expect(onFinal.mock.calls).toEqual([['all of it']]);
    expect(sent.filter((s) => s.includes('listen'))).toHaveLength(1);
  });

  test('an error line ends the hold in the shell too, whichever hold it is from', async () => {
    await shown();
    fireEvent.mouseDown(button()); await settle();
    await line({ t: 'error', code: 'recognition-failed', msg: 'no speech' }); await settle();
    expect(calls.onError.mock.calls).toEqual([['no speech']]);
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(spins()).toBe(false);
  });

  test.each(['voice_start', 'plugin:event|listen'])('%s refused: he is told, and nothing goes on turning', async (what) => {
    answers[what] = () => Promise.reject('refused');
    await shown();
    fireEvent.mouseDown(button()); await settle();
    expect(calls.onError.mock.calls).toEqual([['refused']]);
    expect(spins()).toBe(false);
    expect(button().dataset.held).toBe('false');
    expect(voice()).toEqual(what === 'voice_start' ? ['voice_start zh-CN'] : []);
  });
});
