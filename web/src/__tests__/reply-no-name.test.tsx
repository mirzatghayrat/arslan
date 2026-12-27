/** A reply has no line with a name above it (v0.1.69): it is the text on the left. The name stays for a screen reader. */
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import { initialArslanState, useArslanStore } from '../stores/arslanStore';
import type { Message } from '../types';

beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });
beforeEach(() => { useArslanStore.setState(initialArslanState(), true); });
afterEach(cleanup);

const msg = (id: string, sender: string, text: string, senderName = 'Arslan'): Message => ({ id, sender, senderName, senderAvatar: '', text, timestamp: '' }) as Message;
const chat = (history: Message[]) => render(<OrchestratorChat setChatHistory={vi.fn()} spawns={[]} currentStyle="linear" setCurrentStyle={vi.fn()}
  activeThread={null} onSendMessage={vi.fn()} chatHistory={history} />);

it('a reply shows no picture, name or dot; a screen reader still hears who speaks', () => {
  chat([msg('u1', 'user', 'question', 'You'), msg('r1', 'arslan', 'An answer.')]);
  const reply = document.querySelector('[data-reply-id="r1"]') as HTMLElement;
  expect(reply.querySelector('img')).toBeNull();
  expect(reply.textContent).not.toContain('\u2022');
  expect(reply.firstElementChild).toHaveTextContent('Arslan');
  expect(reply.firstElementChild).toHaveClass('sr-only', 'select-none');
});

it('the work of a turn and its error begin where the reply will: no picture before them', () => {
  chat([msg('u1', 'user', 'question', 'You')]);
  act(() => { useArslanStore.getState().handleFrame({ type: 'stream_start', source: 'arslan' } as never); });
  const live = document.querySelector('[data-live]') as HTMLElement;
  expect(live).not.toBeNull();
  expect(live.querySelector('img')).toBeNull();
  act(() => { useArslanStore.getState().handleFrame({ type: 'error', message: 'llm_timeout' } as never); });
  expect(screen.getByTestId('chat-error').querySelector('img')).toBeNull();
});

it('an old message of an expert still says whose it is', () => {
  chat([msg('s1', 'spawn', 'Found it.', 'Researcher')]);
  expect(screen.getByText('Researcher')).not.toHaveClass('sr-only');
});
