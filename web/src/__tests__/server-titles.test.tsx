/**
 * v0.1.69: the server keeps a conversation's name, and the window shows that one, the same as the iPhone. The real App on a
 * fake socket and a small server of its own: names given elsewhere, a rename that fails, and the names it kept itself before.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../i18n';
import App from '../App';
import { awaitName, refreshConversations } from '../hooks/useConversationIndex';
import { HANDED_OVER_KEY, HELD_KEY, heldTitles } from '../lib/handOverTitles';
import { applyServerTitles, consumeFreshSessionFlag, mergeServerConversations, persistThreads, type ServerConversation } from '../lib/sessionPersistence';
import { initialArslanState, useArslanStore } from '../stores/arslanStore';

const row = (id: string, title: string, title_by: ServerConversation['title_by'] = null): ServerConversation =>
  ({ conversation_id: id, title, title_by, message_count: 2, last_at: '2031-01-02T00:00:00Z' });

describe('the threads and the server\'s names', () => {
  const live = { id: 'a', title: 'Old name', userTitled: true, history: [{ id: 1, content: 'hi' }] };

  it('takes the server\'s name over the local one, and keeps the messages on screen', () => {
    for (const next of [applyServerTitles([live], [row('a', 'New name')]), mergeServerConversations([live], [row('a', 'New name')])]) {
      expect(next[0].title).toBe('New name');
      expect(next[0].history).toBe(live.history);
    }
  });

  it('is the same array of the same threads when no name changed, or the server has none', () => {
    const threads = [live, { id: 'new', title: 'New Session', defaultTitle: true, history: [] }];
    expect(applyServerTitles(threads, [row('a', 'Old name'), row('elsewhere', 'x')])).toBe(threads);
    expect(applyServerTitles(threads, [row('a', ''), row('new', '')])).toBe(threads);
    expect(mergeServerConversations(threads, [row('a', 'Old name')])).toContain(live);
  });

  it('is the server\'s list when the window has nothing stored', () => {
    expect(mergeServerConversations([], [row('a', 'Lakes', 'user')])).toMatchObject([{ id: 'a', title: 'Lakes' }]);
  });

  it('hands over what the user typed whatever it reads like, and no placeholder', () => {
    expect(heldTitles([{ id: 'a', title: 'New Session', userTitled: true }, { id: 'b', title: 'New Session', defaultTitle: true },
      { id: 'c', title: 'New Session' }, { id: 'd', title: 'Orchestration thread 2' }, { id: 'e', title: 'Lake Trip' }, { id: 'f', title: ' ' }]))
      .toEqual([{ conversation_id: 'a', title: 'New Session', by: 'user' }, { conversation_id: 'e', title: 'Lake Trip', by: 'arslan' }]);
  });
});

class FakeSocket {
  static OPEN = 1;
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor(readonly url: string) { sockets.push(this); queueMicrotask(() => { this.onopen?.(); this.onmessage?.({ data: '{"type":"history","messages":[]}' }); }); }
  send() {}
  close() {}
}
let sockets: FakeSocket[];
let server: ServerConversation[];
let asked: { method: string; url: string; body: unknown }[];
let answers: { rename: () => Promise<number>; handOver: () => number | Promise<number> };
const realSocket = globalThis.WebSocket;

const LISTS = /brain\/notes|brain\/proposals|collections|facts|runs|scheduled-tasks|spawns|settings\/(providers|search-providers)|provider-configs/;
async function reply(url: string, init?: RequestInit): Promise<[number, unknown]> {
  const method = init?.method ?? 'GET';
  const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined;
  if (/\/conversations\/[^/]+\/title$/.test(url)) {
    asked.push({ method, url, body });
    const status = await answers.rename();
    const id = decodeURIComponent(url.split('/').at(-2)!);
    if (status === 200) server = server.map((r) => (r.conversation_id === id ? { ...r, title: body.title, title_by: 'user' } : r));
    return [status, status === 200 ? { conversation_id: id, title: body.title } : { detail: 'no' }];
  }
  if (url.endsWith('/conversations/titles')) { asked.push({ method, url, body }); return [await answers.handOver(), {}]; }
  if (url.endsWith('/api/v1/conversations')) return [200, server];
  if (LISTS.test(url) || /conversations/.test(url)) return [200, []];
  return [200, /\/settings(\?|$)/.test(url) ? { first_run_seen: true, language: 'en' } : {}];
}

const frame = (f: object) => act(() => { sockets.filter((s) => s.url.includes('/ws/arslan/')).at(-1)!.onmessage!({ data: JSON.stringify(f) }); });
const settled = () => act(async () => { await new Promise((r) => setTimeout(r, 20)); });
const refreshed = async () => { await act(async () => { await refreshConversations(); }); };
const header = () => screen.getByTestId('header-title').textContent;
const inSidebar = (id: string) => within(document.getElementById(`active-thread-btn-${id}`)!);

async function open(threads: Parameters<typeof persistThreads>[0], active = 'a') {
  persistThreads(threads, active);
  consumeFreshSessionFlag();                    // a reload of the window, not a new start of the app
  render(<App />);
  await waitFor(() => expect(sockets.some((s) => s.url.includes('/ws/arslan/'))).toBe(true));
  await settled();
}
function rename(to: string) {
  fireEvent.click(screen.getByTestId('header-title'));
  const box = screen.getByRole('textbox', { name: 'Conversation name' });
  fireEvent.change(box, { target: { value: to } });
  fireEvent.keyDown(box, { key: 'Enter' });
}

beforeEach(() => {
  sockets = [];
  asked = [];
  server = [row('a', 'Lake Trip Plan', 'arslan'), row('b', 'Weekly report', 'user')];
  answers = { rename: async () => 200, handOver: () => 200 };
  localStorage.clear();
  sessionStorage.clear();
  useArslanStore.setState(initialArslanState(), true);
  globalThis.WebSocket = FakeSocket as never;
  vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const [status, body] = await reply(String(input), init);
    return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
  });
});
afterEach(() => { cleanup(); globalThis.WebSocket = realSocket; vi.restoreAllMocks(); });

const KEPT = [{ id: 'a', title: 'Lake Trip Plan', history: [] }, { id: 'b', title: 'Weekly report', history: [] }];

describe('the window', () => {
  beforeEach(() => localStorage.setItem(HANDED_OVER_KEY, '1'));

  it('shows a name given elsewhere with the next list, and the open conversation keeps its messages', async () => {
    await open(KEPT);
    act(() => useArslanStore.getState().addUserMessage('the first question'));
    frame({ type: 'stream_start', run_id: 1 });
    frame({ type: 'stream_chunk', content: 'The first reply.' });
    frame({ type: 'stream_end', message_id: 1, run_id: 1 });
    await screen.findByText('The first reply.');
    server = [row('a', 'Named on another window', 'user'), server[1]];
    await refreshed();
    expect(header()).toBe('Named on another window');
    expect(inSidebar('a').getByText('Named on another window')).toBeInTheDocument();
    expect(screen.getByText('The first reply.')).toBeInTheDocument();
    expect(screen.getByText('the first question')).toBeInTheDocument();
  });

  it('sends a rename to the server and shows it at once, also when a list asked for before it arrives meanwhile', async () => {
    await open(KEPT);
    let answer = (_: number) => {};
    answers.rename = () => new Promise((done) => { answer = done; });
    rename('My lakes');
    expect(header()).toBe('My lakes');
    await refreshed();
    expect(header()).toBe('My lakes');
    await act(async () => { answer(200); });
    await settled();
    expect(asked).toEqual([{ method: 'PUT', url: expect.stringContaining('/conversations/a/title'), body: { title: 'My lakes' } }]);
    await refreshed();
    expect(header()).toBe('My lakes');
  });

  it('keeps a rename when a list asked for before it arrives after everything', async () => {
    await open(KEPT);
    const real = vi.mocked(fetch).getMockImplementation()!;
    let late = () => {};
    vi.mocked(fetch).mockImplementationOnce(async () => {
      const old = JSON.stringify(server);
      await new Promise<void>((done) => { late = done; });
      return new Response(old, { status: 200, headers: { 'content-type': 'application/json' } });
    });
    const before = refreshConversations();
    vi.mocked(fetch).mockImplementation(real);
    rename('My lakes');
    await settled();
    await act(async () => { late(); await before; });
    expect(header()).toBe('My lakes');
    expect(inSidebar('a').getByText('My lakes')).toBeInTheDocument();
  });

  it('sends nothing when a name arrives while the field is open and he leaves it as it was', async () => {
    server = [row('a', 'plan a trip to the lakes')];
    await open([{ id: 'a', title: 'plan a trip to the lakes', history: [] }]);
    fireEvent.click(screen.getByTestId('header-title'));
    server = [row('a', 'Lake Trip Plan', 'arslan')];
    await refreshed();
    fireEvent.blur(screen.getByRole('textbox', { name: 'Conversation name' }));
    await settled();
    expect(asked).toEqual([]);
    expect(header()).toBe('Lake Trip Plan');
  });

  it('takes a rename back and says so when the server did not keep it', async () => {
    await open(KEPT);
    answers.rename = async () => 500;
    rename('My lakes');
    expect(await screen.findByText("Couldn't rename it. Try again.")).toBeInTheDocument();
    expect(header()).toBe('Lake Trip Plan');
    expect(inSidebar('a').getByText('Lake Trip Plan')).toBeInTheDocument();
  });

  it('goes back to the name the server has when two renames in a row fail', async () => {
    await open(KEPT);
    const failed: ((status: number) => void)[] = [];
    answers.rename = () => new Promise((done) => { failed.push(done); });
    rename('One');
    rename('Two');
    await act(async () => { failed.forEach((done) => done(500)); });
    await settled();
    expect(header()).toBe('Lake Trip Plan');
  });

  it('has the name Arslan gives soon after the first reply, not only with the next poll', async () => {
    server = [];
    await open([{ id: 'a', title: 'New Session', defaultTitle: true, history: [] }]);
    act(() => useArslanStore.getState().addUserMessage('plan a trip to the lakes'));
    server = [row('a', 'plan a trip to the lakes')];
    frame({ type: 'stream_start', run_id: 1 });
    frame({ type: 'stream_chunk', content: 'Sure.' });
    frame({ type: 'stream_end', message_id: 1, run_id: 1 });
    server = [row('a', 'Lake Trip Plan', 'arslan')];
    await waitFor(() => expect(header()).toBe('Lake Trip Plan'), { timeout: 3000 });
  });

  it('stops asking once the name is there', async () => {
    const lists = () => vi.mocked(fetch).mock.calls.filter(([url]) => String(url).endsWith('/api/v1/conversations')).length;
    await awaitName('a', [1, 1, 1]);
    expect(lists()).toBe(1);
    server = [row('a', 'plan a trip to the lakes')];
    await awaitName('a', [1, 1, 1]);
    expect(lists()).toBe(4);
  });
});

describe('the names the window kept itself until now', () => {
  const OLD = [{ id: 'a', title: 'My lakes', userTitled: true, history: [] }, { id: 'b', title: 'Weekly Numbers', history: [] }];
  const HELD = [{ conversation_id: 'a', title: 'My lakes', by: 'user' }, { conversation_id: 'b', title: 'Weekly Numbers', by: 'arslan' }];
  beforeEach(() => { server = [row('a', 'plan a trip to the lakes'), row('b', 'how did the week go')]; });

  it('go to the server before its list is taken in, once', async () => {
    answers.handOver = () => { server = [row('a', 'My lakes', 'user'), row('b', 'Weekly Numbers', 'arslan')]; return 200; };
    await open(OLD);
    expect(asked).toEqual([{ method: 'POST', url: expect.stringContaining('/conversations/titles'), body: { titles: HELD } }]);
    expect(header()).toBe('My lakes');
    cleanup();
    await open(OLD);
    expect(asked).toHaveLength(1);
  });

  it('stay on screen while they are on their way', async () => {
    let answer = (_: number) => {};
    answers.handOver = () => new Promise((done) => { answer = done; });
    await open(OLD);
    await refreshed();
    expect(header()).toBe('My lakes');
    server = [row('a', 'My lakes', 'user'), row('b', 'Weekly Numbers', 'arslan'), row('c', 'From the iPhone', 'arslan')];
    await act(async () => { answer(200); });
    expect(await screen.findByText('From the iPhone')).toBeInTheDocument();
  });

  it('stay on screen when that fails, and are tried again at the next start', async () => {
    answers.handOver = () => 500;
    await open(OLD);
    await refreshed();
    expect(header()).toBe('My lakes');
    expect(inSidebar('b').getByText('Weekly Numbers')).toBeInTheDocument();
    expect(localStorage.getItem(HANDED_OVER_KEY)).toBeNull();
    // Arslan names both meanwhile: what the user typed still stands, his own earlier name gives way.
    server = [row('a', 'Lake Trip Plan', 'arslan'), row('b', 'Week In Numbers', 'arslan')];
    await refreshed();
    expect(header()).toBe('My lakes');
    expect(inSidebar('b').getByText('Week In Numbers')).toBeInTheDocument();
    // Named elsewhere since: that name is shown, and the next start still hands over what was held at first.
    server = [row('a', 'Lakes 2031', 'user'), server[1]];
    await refreshed();
    expect(header()).toBe('Lakes 2031');
    cleanup();
    answers.handOver = () => 200;
    await open([{ id: 'a', title: 'Lakes 2031', history: [] }, OLD[1]]);
    expect(asked.map((a) => a.body)).toEqual([{ titles: HELD }, { titles: HELD }]);
    expect(localStorage.getItem(HANDED_OVER_KEY)).toBe('1');
    expect(localStorage.getItem(HELD_KEY)).toBeNull();
  });
});
