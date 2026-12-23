import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import { useArslanStore, initialArslanState } from '../stores/arslanStore';
import type { Message } from '../types';

/**
 * Seen in the packaged v0.1.68-beta.1: a card came up below the visible part of a longer conversation, and nothing scrolled to it;
 * and it was as narrow as the line above it. The conversation follows what grows anywhere in it, not only its first message.
 */
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock('../api/client', () => ({ api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn() } }));

const VIEW = 500;
const say = (id: string, sender: 'user' | 'arslan'): Message =>
  ({ id, sender, senderName: sender, senderAvatar: '', text: `text ${id}`, timestamp: '10:00' });
const base = {
  chatHistory: [say('m1', 'user'), say('m2', 'arslan')], setChatHistory: vi.fn(), spawns: [], currentStyle: 'quartz' as const,
  setCurrentStyle: vi.fn(), activeThread: null, onSendMessage: vi.fn(),
};

const watched = new Set<Element>();
let grew: () => void = () => {};
const real = globalThis.ResizeObserver;

beforeEach(() => {
  useArslanStore.setState(initialArslanState(), true);
  watched.clear();
  globalThis.ResizeObserver = class {
    own = new Set<Element>();
    constructor(private readonly tell: ResizeObserverCallback) {}
    observe(el: Element) {
      if (!el.parentElement?.matches('.chat-column.overflow-y-auto')) return;     // other observers of the page
      watched.add(el); this.own.add(el);
      grew = () => this.tell([], this as unknown as ResizeObserver);
    }
    unobserve(el: Element) { watched.delete(el); }
    disconnect() { this.own.forEach((el) => watched.delete(el)); }
  } as unknown as typeof ResizeObserver;
});
afterEach(() => { globalThis.ResizeObserver = real; });

/** The conversation, 2000 px long in a view of 500, scrolled to `at`. */
function shown(at: number) {
  const { container, unmount } = render(<OrchestratorChat {...base} />);
  const list = container.querySelector<HTMLElement>('.chat-column.overflow-y-auto')!;
  Object.defineProperty(list, 'clientHeight', { value: VIEW });
  Object.defineProperty(list, 'scrollHeight', { value: 2000, configurable: true });
  scrollTo(list, 1500);
  scrollTo(list, at);
  return { list, unmount };
}

function scrollTo(list: HTMLElement, at: number) {
  list.scrollTop = at;
  act(() => { list.dispatchEvent(new Event('scroll', { bubbles: true })); });
}

const think = () => act(async () => {
  useArslanStore.setState({ thinking: true, workStartedAt: Date.now(), lastFrameAt: Date.now() });
});

/** A card that waits, `height` px tall, its top `top` px below the view's. */
function card(list: HTMLElement, height: number, top: number) {
  const el = document.createElement('div');
  el.setAttribute('data-waiting-card', 'c1');
  Object.defineProperty(el, 'offsetHeight', { value: height });
  el.getBoundingClientRect = () => ({ top }) as DOMRect;
  list.lastElementChild!.append(el);
}

describe('the conversation follows what is new at its end', () => {
  it('watches every part of the conversation, also one that comes later, and lets go of one that left', async () => {
    const { list, unmount } = shown(1500);
    expect([...list.children].every((el) => watched.has(el))).toBe(true);
    const before = list.children.length;
    await think();
    expect(list.children.length).toBe(before + 1);
    const live = list.lastElementChild!;
    expect(live.contains(screen.getByTestId('live-activity'))).toBe(true);
    expect(watched.has(live)).toBe(true);
    await act(async () => { useArslanStore.setState({ thinking: false }); });
    expect(watched.has(live)).toBe(false);
    unmount();
    expect(watched.size).toBe(0);
  });

  it('scrolls to the end when something grew, unless the user has scrolled up', () => {
    const { list } = shown(1450);
    grew();
    expect(list.scrollTop).toBe(2000);
    scrollTo(list, 300);
    grew();
    expect(list.scrollTop).toBe(300);
    scrollTo(list, 700);                              // down again, still far from the end
    grew();
    expect(list.scrollTop).toBe(700);
    scrollTo(list, 1450);
    grew();
    expect(list.scrollTop).toBe(2000);
  });

  it('keeps following when a card grew before the event of its own last scroll came', () => {
    const { list } = shown(1500);
    Object.defineProperty(list, 'scrollHeight', { value: 2300 });
    scrollTo(list, 1500);                             // our scroll to the old end, told only now: 300 px from the new one
    grew();
    expect(list.scrollTop).toBe(2300);
  });

  it('shows a card that is taller than the view from its top, once, and any other card with its buttons', () => {
    const { list } = shown(1450);
    card(list, VIEW + 1, 400);
    grew();
    expect(list.scrollTop).toBe(1850);
    grew();
    expect(list.scrollTop).toBe(1850);
    list.scrollTop = 1450;
    act(() => { list.dispatchEvent(new Event('scroll', { bubbles: true })); });
    grew();                                           // the user reads on to its buttons: never back to its top
    expect(list.scrollTop).toBe(2000);
    list.querySelector('[data-waiting-card]')!.remove();
    card(list, VIEW, 400);
    grew();
    expect(list.scrollTop).toBe(2000);
  });

  it('gives the live steps all the width there is, so a card in them is not as narrow as the line above it', async () => {
    shown(1500);
    await think();
    expect(screen.getByTestId('live-activity').parentElement!.className.split(' ')).toEqual(expect.arrayContaining(['min-w-0', 'flex-1']));
  });
});
