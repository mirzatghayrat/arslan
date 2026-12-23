/**
 * An undo that took the conversation back and left some files as they were, in the real App (fake socket, stubbed fetch):
 * the conversation changes at once, so what arrives while the list is open is kept, and the list outlives the reply.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../components/reply/ReplyFooter', async (orig) => {
  const { default: UndoTurnSheet } = await import('../components/reply/UndoTurnSheet');
  const info = { exists: true, changed: 2, created: 0, conversation: true, reason: null, last_message_id: 4, messages_after: 2 };
  return { ...(await orig<object>()), default: ({ process }: { process: { runId: number | null } }) =>
    (process.runId === 7 ? <UndoTurnSheet runId={7} info={info} onClose={() => {}} /> : null) };
});

import '../i18n';
import App from '../App';
import { openSection } from '../lib/sections';
import { initialArslanState, useArslanStore } from '../stores/arslanStore';
import { useUndoResult } from '../components/reply/UndoResult';

class FakeSocket {
  static OPEN = 1;
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(readonly url: string) { sockets.push(this); queueMicrotask(() => this.onopen?.()); }
  send() {}
  close() {}
}
let sockets: FakeSocket[];
const realSocket = globalThis.WebSocket;
const at = new Date(Date.now() - 60_000).toISOString().replace('Z', '');
const ROWS = ['one', 'two'].map((id) => ({ conversation_id: id, title: id, message_count: 2, last_at: at, state: 'idle' }));
const KEPT = [{ message_id: 1, role: 'user', content: 'Old question' }, { message_id: 2, role: 'arslan', content: 'Old answer.' }];

function reply(url: string): unknown {
  if (/runs\/7\/checkpoint\/restore/.test(url)) return { conversation: { conversation_id: 'one', messages: 2, later_turns: 0, facts: 0,
    history: KEPT }, files: { runs: [{ run_id: 7, restored: ['a.md'], user_changed: ['b.md'] }] } };
  if (/\/api\/v1\/conversations$/.test(url)) return ROWS;
  if (/provider-configs\/\d+\/models/.test(url)) return { models: [] };
  if (/brain\/notes|brain\/proposals|collections|facts|runs|scheduled-tasks|spawns|provider-configs|settings\/(providers|search-providers)/.test(url)) return [];
  return /\/settings(\?|$)/.test(url) ? { first_run_seen: true, language: 'en' } : {};
}
const frame = (f: object) => act(() => { sockets.filter((s) => s.url.includes('/ws/arslan/')).at(-1)!.onmessage!({ data: JSON.stringify(f) }); });
const texts = () => useArslanStore.getState().items.map((i) => i.content);
const settled = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
const close = () => act(async () => { fireEvent.click(screen.getByTestId('undo-close')); });

beforeEach(async () => {
  sockets = [];
  localStorage.clear();
  sessionStorage.clear();
  useArslanStore.setState(initialArslanState(), true);
  useUndoResult.setState({ shown: null, tries: {} });
  globalThis.WebSocket = FakeSocket as never;
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) =>
    new Response(JSON.stringify(reply(String(input))), { status: 200, headers: { 'content-type': 'application/json' } }));
  render(<App />);
  await waitFor(() => expect(document.getElementById('active-thread-btn-one')).not.toBeNull());
  fireEvent.click(document.getElementById('active-thread-btn-one')!);
  await waitFor(() => expect(sockets.at(-1)!.url).toContain('/ws/arslan/one'));
  await settled();
  frame({ type: 'history', messages: [...KEPT, { message_id: 3, role: 'user', content: 'Undone question' },
    { message_id: 4, role: 'arslan', content: 'Undone answer.', run_id: 7, process: { steps: 1, failed: 0 } }] });
  fireEvent.click(await screen.findByTestId('undo-both'));
  await screen.findByTestId('undo-stayed');
});
afterEach(() => { cleanup(); globalThis.WebSocket = realSocket; vi.restoreAllMocks(); });

describe('the list of what stayed', () => {
  it('opens when the conversation is already taken back and the sheet is gone', () => {
    expect(texts()).toEqual(['Old question', 'Old answer.']);
    expect(screen.queryByTestId('undo-turn')).toBeNull();
    expect(screen.getByTestId('undo-kept-changed')).toHaveTextContent('b.md');
  });

  it('a message and a running reply that arrive while it is open are kept', async () => {
    frame({ type: 'message', message_id: 9, role: 'arslan', content: 'A reminder.' });
    frame({ type: 'stream_start', run_id: 50 });
    frame({ type: 'stream_chunk', content: 'Live text.' });
    await close();
    expect(screen.queryByTestId('undo-stayed')).toBeNull();
    expect(texts()).toEqual(['Old question', 'Old answer.', 'A reminder.']);
    expect(useArslanStore.getState()).toMatchObject({ streaming: true, activeRunId: 50, streamingText: 'Live text.' });
  });

  it('stays when the section changes, and the conversation is as it was undone', async () => {
    act(() => openSection('settings'));
    await settled();
    expect(screen.getByTestId('undo-kept-changed')).toHaveTextContent('b.md');
    await close();
    expect(screen.queryByTestId('undo-stayed')).toBeNull();
    expect(texts()).toEqual(['Old question', 'Old answer.']);
  });

  it('stays when another conversation is opened, whose messages are left alone', async () => {
    fireEvent.click(document.getElementById('active-thread-btn-two')!);
    await waitFor(() => expect(sockets.at(-1)!.url).toContain('/ws/arslan/two'));
    frame({ type: 'history', messages: [{ message_id: 20, role: 'user', content: 'Another conversation' }] });
    expect(screen.getByTestId('undo-kept-changed')).toHaveTextContent('b.md');
    await close();
    expect(texts()).toEqual(['Another conversation']);
  });
});
