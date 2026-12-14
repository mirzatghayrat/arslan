/**
 * #1361 (owner request, 2026-12-14): the chat's one column. Messages and the composer share one 720px column; the reply
 * text is not indented; a wide table scrolls inside the column; a learned practice is one short line in its reply's
 * footer, with the full reason on hover, on keyboard focus and for a screen reader. The failure count's colour is in
 * reply-area-0166.test.tsx, the mode menu's info margin in mode-picker-info.test.tsx.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import type { Message } from '../types';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: 'en', language: 'en' } }),
}));
vi.mock('../api/client', () => ({ api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn() } }));
beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });
afterEach(() => { cleanup(); });

const base = { setChatHistory: vi.fn(), spawns: [] as never[], currentStyle: 'linear' as const,
  setCurrentStyle: vi.fn(), activeThread: null, onSendMessage: vi.fn() };
const msg = (m: Partial<Message> & Pick<Message, 'id' | 'sender'>): Message =>
  ({ senderName: m.sender, senderAvatar: '', text: '', timestamp: '', ...m }) as Message;
const user = (id: string, text = 'question') => msg({ id, sender: 'user', text });
const reply = (id: string, text = 'An answer.') => msg({ id, sender: 'arslan', text,
  process: { runId: 7, entries: [], summary: { steps: 0, failed: 0, ms: null } } });
const learned = (id: string, status = 'proposed', notInEffect: string | null = 'outside_content') =>
  msg({ id, sender: 'arslan', text: 'Reminders → use Swift', learned: { id: 5, status, notInEffect } });
const chat = (history: Message[], extra: Record<string, unknown> = {}) =>
  render(<OrchestratorChat {...base} chatHistory={history} {...extra} />);
const replyBlock = (id: string) => document.querySelector(`[data-reply-id="${id}"]`) as HTMLElement;
const FULL = 'chat.learnedNotInEffect:{"reason":"companion.why_outside_content"}';
/** What the line shows, without the hidden description its button points to. */
const shown = (el: HTMLElement) => {
  const copy = el.cloneNode(true) as HTMLElement;
  copy.querySelectorAll('[hidden]').forEach((h) => h.remove());
  return copy.textContent;
};

describe('one column for the messages and the composer', () => {
  it('the message list and the composer carry the same column; the composer has no width of its own', () => {
    chat([user('u1'), reply('r1')], { header: <div data-testid="sub-session-bar" /> });
    const list = replyBlock('r1').parentElement!;
    expect(list).toHaveClass('chat-column');
    const composer = document.getElementById('chat-message-input')!.closest('footer')!;
    expect(composer).toHaveClass('chat-column');
    expect(composer.querySelector('form')!.className).not.toMatch(/max-w/);
    // A sub-session's bar (whose it is, the way back) heads the same column, above its replies.
    expect(screen.getByTestId('sub-session-bar').parentElement).toBe(list);
  });

  it('the column is at most 720px wide and centred, at least 24px from the sides', () => {
    const css = readFileSync(resolve(__dirname, '../index.css'), 'utf8');
    expect(css).toMatch(/\.chat-column \{ padding-inline: max\(1\.5rem, calc\(\(100% - 720px\) \/ 2\)\); \}/);
  });

  it('the reply text, its files and its footer start at the column edge: nothing is indented', () => {
    chat([user('u1'), reply('r1', 'Some **text**.')]);
    const block = replyBlock('r1');
    const indented = [...block.querySelectorAll('*')].filter((el) => /(^|\s)(pl|ml)-5(\s|$)/.test(el.getAttribute('class') ?? ''));
    expect(indented).toEqual([]);
    expect(within(block).getByTestId('reply-footer')).toBeInTheDocument();
  });

  it('a wide table keeps readable columns and scrolls sideways in its own box', () => {
    const cols = Array.from({ length: 9 }, (_, i) => `c${i}`);
    chat([user('u1'), reply('r1', `| ${cols.join(' | ')} |\n|${cols.map(() => '---').join('|')}|\n| ${cols.join(' | ')} |\n`)]);
    const table = replyBlock('r1').querySelector('table')!;
    expect((table.parentElement as HTMLElement).style.overflowX).toBe('auto');
    for (const cell of table.querySelectorAll('th, td')) expect((cell as HTMLElement).style.minWidth).toBe('7em');
  });
});

describe('the learned line in its reply\'s footer', () => {
  it('sits in the footer of the reply its turn ended with, as one short line that keeps "off until you review"', () => {
    chat([user('u1'), reply('r1'), learned('l1')]);
    const footer = within(replyBlock('r1')).getByTestId('reply-footer');
    const line = within(footer).getByTestId('learned-line');
    expect(screen.getAllByTestId('learned-line')).toEqual([line]);          // not also a row of its own
    expect(shown(line)).toBe('chat.learnedOffchat.learnedSeeInMemory');   // the reason is in the tip, not the line
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('the full reason shows on hover and on keyboard focus, and is the button\'s description for a screen reader', () => {
    chat([user('u1'), reply('r1'), learned('l1')]);
    const line = screen.getByTestId('learned-line');
    const button = within(line).getByRole('button', { name: 'chat.learnedSeeInMemory' });
    expect(button).toHaveAccessibleDescription(FULL);
    fireEvent.mouseEnter(line);
    expect(screen.getByRole('tooltip')).toHaveTextContent(FULL);
    fireEvent.mouseLeave(line);
    expect(screen.queryByRole('tooltip')).toBeNull();
    act(() => { button.focus(); });
    expect(screen.getByRole('tooltip')).toHaveTextContent(FULL);
    fireEvent.keyDown(button, { key: 'Escape' });
    expect(screen.queryByRole('tooltip')).toBeNull();
    act(() => { button.blur(); });
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('a practice in effect keeps its text and Undo, in the footer too', () => {
    chat([user('u1'), reply('r1'), learned('l1', 'active', null)]);
    const line = within(within(replyBlock('r1')).getByTestId('reply-footer')).getByTestId('learned-line');
    expect(line).toHaveTextContent('chat.learned:{"text":"Reminders → use Swift"}');
    expect(within(line).getByRole('button', { name: 'chat.learnedUndo' })).toBeInTheDocument();
  });

  it('never moves into an earlier turn\'s reply, and with no reply to join it stays in its own place', () => {
    chat([user('u1'), reply('r1'), user('u2'), learned('l1')]);
    const footer = within(replyBlock('r1')).getByTestId('reply-footer');
    expect(within(footer).queryByTestId('learned-line')).toBeNull();
    expect(screen.getByTestId('learned-line')).toHaveTextContent('chat.learnedOff');
  });
});
