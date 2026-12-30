/**
 * Hold to talk against what the shell really gives a page: `__TAURI_INTERNALS__`, and nothing called `__TAURI__`.
 * The tests used to put the second one there themselves, so nobody saw that the button reached no shell at all.
 */
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import PushToTalk, { HOLD_MS } from '../components/PushToTalk';

vi.mock('react-i18next', async (real) => ({ ...(await real<object>()), useTranslation: () => ({ t: (k: string) => k }) }));

const w = window as unknown as Record<string, unknown>;
let handler: ((e: { payload: string }) => void) | null;
let sent: string[];
let answers: Record<string, () => Promise<unknown>>;

const line = (o: object) => act(async () => { handler?.({ payload: JSON.stringify(o) }); });
const settle = () => act(async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setTimeout(r, 0)); });
const hold = async () => { fireEvent.mouseDown(button()); await act(async () => { await new Promise((r) => setTimeout(r, HOLD_MS + 20)); }); await settle(); };
const button = () => screen.getByTestId('push-to-talk');
const spins = () => button().querySelector('.animate-spin') !== null;
const wait = (ms: number) => act(async () => { await new Promise((r) => setTimeout(r, ms)); });
const calls = { onPartial: vi.fn(), onFinal: vi.fn(), onError: vi.fn(), onCall: vi.fn() };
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
afterEach(async () => { cleanup(); await settle(); delete w.__TAURI_INTERNALS__; delete w.__TAURI_EVENT_PLUGIN_INTERNALS__; vi.restoreAllMocks(); });

const voice = () => sent.filter((s) => s.startsWith('voice_'));

describe('hold to talk reaches the shell', () => {
  test('held, heard and let go', async () => {
    await shown();
    expect(sent).toEqual(['plugin:event|listen voice://line']);
    await hold();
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
    await hold();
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
    await hold();
    await line({ t: 'ready' });
    away(); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(button().dataset.held).toBe('false');
    vi.restoreAllMocks();
  });

  test('the button goes while it is held: the microphone closes', async () => {
    const { unmount } = await shown();
    await hold();
    unmount(); await settle();
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(handler).toBeNull();
  });

  test('a new drawing of the chat between two lines loses none', async () => {
    const { rerender } = await shown();
    await hold();
    const onFinal = vi.fn();
    rerender(<PushToTalk locale="zh-CN" onPartial={() => {}} onFinal={onFinal} onError={() => {}} />);
    await line({ t: 'final', text: 'all of it' });
    expect(onFinal.mock.calls).toEqual([['all of it']]);
    expect(sent.filter((s) => s.includes('listen'))).toHaveLength(1);
  });

  test('an error line ends the hold in the shell too, whichever hold it is from', async () => {
    await shown();
    await hold();
    await line({ t: 'error', code: 'recognition-failed', msg: 'no speech' }); await settle();
    expect(calls.onError.mock.calls).toEqual([['no speech']]);
    expect(voice()).toEqual(['voice_start zh-CN', 'voice_stop']);
    expect(spins()).toBe(false);
  });

  test.each(['voice_start', 'plugin:event|listen'])('%s refused: he is told, and nothing goes on turning', async (what) => {
    answers[what] = () => Promise.reject('refused');
    await shown();
    await hold();
    expect(calls.onError.mock.calls).toEqual([['refused']]);
    expect(spins()).toBe(false);
    expect(button().dataset.held).toBe('false');
    expect(voice()).toEqual(what === 'voice_start' ? ['voice_start zh-CN'] : []);
  });
});

describe('the microphone opens only when he asks for it', () => {
  test('another window comes in front inside the first 280 ms and he goes on holding: his release is no click', async () => {
    await shown();
    fireEvent.mouseDown(button()); await wait(80);
    fireEvent(window, new Event('blur')); await wait(1200);
    fireEvent.mouseUp(button()); fireEvent.click(button(), { detail: 1 }); await settle();
    expect(voice()).toEqual([]);
    expect(calls.onCall).not.toHaveBeenCalled();
  });

  test('the page is hidden inside the first 280 ms: no click either', async () => {
    await shown();
    fireEvent.mouseDown(button()); await wait(80);
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    fireEvent(document, new Event('visibilitychange')); await wait(1200);
    fireEvent.mouseUp(button()); fireEvent.click(button(), { detail: 1 }); await settle();
    expect(calls.onCall).not.toHaveBeenCalled();
  });

  test('after a hold released beside the button the next key press on it still calls', async () => {
    await shown();
    fireEvent.mouseDown(button()); await wait(HOLD_MS + 40); await settle();
    fireEvent.mouseUp(document.body); await settle();
    fireEvent.click(button(), { detail: 0 });                      // Enter or Space on the focused button
    expect(calls.onCall).toHaveBeenCalledTimes(1);
  });

  test('ctrl+click asks for the menu, which takes the release: no microphone opens', async () => {
    await shown();
    fireEvent.mouseDown(button(), { ctrlKey: true }); fireEvent.contextMenu(button(), { ctrlKey: true });
    await wait(HOLD_MS + 200); await settle();
    expect(voice()).toEqual([]);
  });

  test('and the next click calls, as any does', async () => {
    await shown();
    fireEvent.mouseDown(button(), { ctrlKey: true }); fireEvent.contextMenu(button(), { ctrlKey: true });
    await wait(HOLD_MS + 200); await settle();
    const open = voice().length === 1;
    fireEvent.mouseDown(button()); fireEvent.mouseUp(button()); fireEvent.click(button(), { detail: 1 }); await settle();
    expect([open, calls.onCall.mock.calls.length]).toEqual([false, 1]);   // with no microphone open the click calls, as any
  });

  test('a press whose release got lost, and one more: the microphone closes in the end', async () => {
    await shown();
    fireEvent.mouseDown(button()); await wait(100);
    fireEvent.mouseDown(button()); await wait(100); fireEvent.mouseUp(button()); fireEvent.click(button(), { detail: 1 });
    await wait(HOLD_MS + 60); await settle();
    expect(voice().filter((x) => x.startsWith('voice_start')).length).toBe(voice().filter((x) => x === 'voice_stop').length);
  });
});
