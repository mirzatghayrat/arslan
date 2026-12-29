/** A call in the whole window: through the real App, against a stand-in for the shell and for the server. */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import '../i18n';
import App from '../App';
import { ErrorBoundary } from '../components/ErrorBoundary';
import { fakeShell } from './fakeShell';
import { useCall } from '../call/store';
import { initialArslanState, useArslanStore } from '../stores/arslanStore';

let sent: string[] = [];
class FakeSocket {
  static OPEN = 1;
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(readonly url: string) { queueMicrotask(() => { this.onopen?.(); this.onmessage?.({ data: '{"type":"history","messages":[]}' }); }); }
  send(data: string) { sent.push(data); }
  close() {}
}
const realSocket = globalThis.WebSocket;
const invoke = vi.fn(async (_command: string, _args?: object) => undefined);
const shell = fakeShell(invoke);
const line = (o: object) => act(() => shell.emit('voice://conv', JSON.stringify({ call: useCall.getState().call?.id, ...o })));

function body(url: string): unknown {
  if (/\/settings(\?|$)/.test(url)) return { first_run_seen: true, language: 'en', voice_input_locale: 'en-US', voice_endpoint_silence_ms: 900, voice_mode: 'push_to_talk' };
  if (/provider-configs\/\d+\/models/.test(url)) return { models: [] };
  if (/conversations$|brain\/notes|brain\/proposals|collections|facts|runs|scheduled-tasks|spawns|provider-configs|settings\/(providers|search-providers)/.test(url)) return [];
  return {};
}

beforeEach(() => {
  sent = [];
  localStorage.clear();
  sessionStorage.clear();
  useArslanStore.setState(initialArslanState(), true);
  useCall.setState({ call: null, ended: null, place: 'window' });
  globalThis.WebSocket = FakeSocket as never;
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) =>
    new Response(JSON.stringify(body(String(input))), { status: 200, headers: { 'content-type': 'application/json' } }));
});
afterEach(() => {
  const call = useCall.getState().call?.id ?? 'over';
  act(() => useCall.getState().hangUp());
  line({ t: 'ended', call });                                            // the helper's last word; without it the next call waits 1.5 s
  cleanup();
  globalThis.WebSocket = realSocket;
  vi.restoreAllMocks();
});

it('what he says goes out, and outside the conversation the call has its strip, without a button that does nothing', async () => {
  render(<App />);
  fireEvent.click(await screen.findByTestId('push-to-talk'));
  await waitFor(() => expect(invoke).toHaveBeenCalledWith('voice_conversation_start', expect.anything()));
  line({ t: 'ready' });
  line({ t: 'final', text: 'why did the build fail' });
  await waitFor(() => expect(sent.filter((x) => x.includes('why did the build fail'))).toHaveLength(1));
  expect(sent.find((x) => x.includes('why did the build fail'))).toContain('spoken');

  act(() => useCall.getState().setPlace('chat'));
  expect(screen.getByTestId('call-place')).toBeInTheDocument();
  fireEvent.click(document.getElementById('nav-btn-settings-footer')!);
  await waitFor(() => expect(screen.getByTestId('call-strip')).toBeInTheDocument());
  expect(screen.queryByTestId('call-place')).toBeNull();
  fireEvent.click(screen.getByTestId('call-hang-up'));
  expect(useCall.getState().call).toBeNull();
});

it('the page breaks in the middle of a call: nothing shows the call any more, so the microphone goes off', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  render(<ErrorBoundary><App /></ErrorBoundary>);
  fireEvent.click(await screen.findByTestId('push-to-talk'));
  await waitFor(() => expect(invoke).toHaveBeenCalledWith('voice_conversation_start', expect.anything()));
  line({ t: 'ready' });
  expect(screen.getByTestId('call-window')).toBeInTheDocument();
  act(() => useArslanStore.setState({ items: null as never }));          // anything that throws while it is drawn
  await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  expect(useCall.getState().call).toBeNull();
  expect(invoke.mock.calls.map(([c]) => c).filter((c) => c.startsWith('voice_')).at(-1)).toBe('voice_conversation_stop');
});

/** A call with the settings page open: the conversation's own page, which has a clock for its cards, is not there. */
async function callElsewhere() {
  render(<App />);
  fireEvent.click(await screen.findByTestId('push-to-talk'));
  await waitFor(() => expect(invoke).toHaveBeenCalledWith('voice_conversation_start', expect.anything()));
  line({ t: 'ready' });
  fireEvent.click(document.getElementById('nav-btn-settings-footer')!);
  await waitFor(() => expect(screen.getByTestId('call-strip')).toBeInTheDocument());
}
const frame = (o: object) => act(() => useArslanStore.getState().handleFrame(o as never));
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const MINUTE = 60_000;
/** A long time in steps of twenty seconds, of which one is lived through: the page looks every second, and drawing it for each of
 *  some thousand of them took a busy machine a minute. The moments a test asks about are passed second by second. */
const leap = async (ms: number) => {
  for (let left = ms; left > 0; left -= 20_000) {
    vi.setSystemTime(Date.now() + Math.min(left, 20_000) - 1000);
    await pass(1000);
  }
};
const waiting = () => {
  const s = useArslanStore.getState();
  return [...s.pendingActions, ...s.pendingCommands, ...s.pendingSchedules, ...s.pendingWorkspaceWrites, ...s.pendingCapabilities,
    ...s.pendingEnrollNodes].map((c) => c.callId);
};

// While the Mac sleeps the server's wait stands still and the page's clock doesn't: an answer still counts after 30 minutes of it.
it.each([
  ['an action', { type: 'propose_action', kind: 'app', target: 'x', detail: '', title: 'Use x?' }],
  ['a command', { type: 'propose_run_command', pretty: 'ls', reason: '' }],
  ['a schedule', { type: 'propose_schedule', name: 'n', when: 'every: 60' }],
  ['a write', { type: 'propose_workspace_write', workspace: '/w', action: 'write_file', path: 'a' }],
  ['a capability', { type: 'propose_capability', kind: 'mcp', name: 'm', summary: 's', source_url: 'https://github.com/a/b', repo: 'a/b', version: '1',
    license: { spdx: 'MIT', read_from: 'github:LICENSE' }, stars: 1, pushed_days: 1, runtime: 'uv', runtime_download: null, remote_host: null,
    network: false, folders: [], keys: [], why: 'w', retry: 'r' }],
])('%s waits, and holds the call open, until the server says that it ran out', async (_, card) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await callElsewhere();
    frame({ ...card, call_id: 'k', expires_at: Date.now() / 1000 + 1800 });
    frame({ ...card, call_id: 'm', expires_at: Date.now() / 1000 + 1800 });
    await leap(29 * MINUTE);
    await pass(MINUTE + 10_000);                                         // over the end the card names
    expect(waiting()).toEqual(['k', 'm']);
    await leap(15 * MINUTE);
    expect([waiting(), useCall.getState().call === null]).toEqual([['k', 'm'], false]);
    frame({ type: 'card_resolved', call_id: 'k', outcome: 'expired' });
    await leap(6 * MINUTE);
    expect([waiting(), useCall.getState().call === null]).toEqual([['m'], false]);
    frame({ type: 'card_resolved', call_id: 'm', outcome: 'expired' });
    await leap(6 * MINUTE);
    expect([waiting(), useCall.getState().ended?.why]).toEqual([[], 'idle']);
  } finally {
    vi.useRealTimers();
  }
}, 60_000);

it('a machine to enrol, which the server never closes, goes by the clock here, two seconds after its time, each on its own', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await callElsewhere();
    vi.setTimerTickMode('manual');                                       // on a busy machine the clock would else run past the steps below
    const enrol = { type: 'propose_enroll_node', name: 'mini', host: '10.0.0.2', user: 'me', fingerprints: ['SHA256:abc'] };
    frame({ ...enrol, call_id: 'k' });
    await leap(10 * MINUTE);
    frame({ ...enrol, call_id: 'm' });
    const over = useArslanStore.getState().pendingEnrollNodes[0].receivedAt! + 30 * MINUTE;
    await leap(over - 5_000 - Date.now());
    await pass(over + 1_500 - Date.now());                               // it looks every second: at least once since its time was up
    expect(waiting()).toEqual(['k', 'm']);
    await pass(over + 4_000 - Date.now());
    expect([waiting(), useCall.getState().call === null]).toEqual([['m'], false]);
    await leap(10 * MINUTE);
    expect(waiting()).toEqual([]);
    await leap(6 * MINUTE);
    expect(useCall.getState().ended?.why).toBe('idle');
  } finally {
    vi.useRealTimers();
  }
}, 60_000);

it('"Misheard, stop" goes by the number the sentence went out with, from the message to the click', async () => {
  const said = () => sent.map((x) => JSON.parse(x)).find((x) => x.type === 'user_message' && x.came_in === 'spoken');
  let clicked: unknown;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.includes('/cancel')) clicked = JSON.parse(String(init?.body));
    // The server says so of a run (tests/server/voice/test_misheard_stop.py).
    return new Response(JSON.stringify(/\/runs\/9000$/.test(url) ? { run: { id: 9000, sentence: said().sentence }, steps: [] } : url.includes('/cancel') ? { ok: true } : body(url)),
      { status: 200, headers: { 'content-type': 'application/json' } });
  });
  render(<App />);
  fireEvent.click(await screen.findByTestId('push-to-talk'));
  await waitFor(() => expect(invoke).toHaveBeenCalledWith('voice_conversation_start', expect.anything()));
  line({ t: 'ready' });
  line({ t: 'final', text: ' delete the old folder ' });
  await waitFor(() => expect(said()).toMatchObject({ content: 'delete the old folder', sentence: expect.any(Number) }));
  expect(screen.queryByTestId('call-wrong')).toBeNull();
  act(() => useArslanStore.getState().handleFrame({ type: 'stream_start', source: 'arslan', run_id: 9000 } as never));
  fireEvent.click(await screen.findByTestId('call-wrong'));
  await waitFor(() => expect(clicked).toEqual({ said: said().sentence }));
});
