import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import { useArslanStore, initialArslanState } from '../stores/arslanStore';
import type { Message } from '../types';

/**
 * Seen in the packaged v0.1.68-beta.1: a card came up below the visible part of a longer conversation, and nothing scrolled to it;
 * and it was as narrow as the line above it. The rules are in `hooks/useFollowEnd`. jsdom lays nothing out: what a browser does by itself
 * (it moves the view up when the end gets shorter, and tells it late) is played here in the order WebKit was seen to do it.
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
const live = () => document.querySelector('[data-live]')!;
let grew: (part?: Element) => void = () => {};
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
      grew = (part = live()) => this.tell([{ target: part } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver);
    }
    unobserve(el: Element) { watched.delete(el); }
    disconnect() { this.own.forEach((el) => watched.delete(el)); }
  } as unknown as typeof ResizeObserver;
});
afterEach(() => { globalThis.ResizeObserver = real; });

/** The conversation, 2000 px long in a view of 500, at `at`, with a turn that runs. */
async function shown(at: number) {
  const { container, unmount } = render(<OrchestratorChat {...base} />);
  const list = container.querySelector<HTMLElement>('.chat-column.overflow-y-auto')!;
  Object.defineProperty(list, 'clientHeight', { value: VIEW });
  tall(list, 2000);
  await act(async () => { useArslanStore.setState({ thinking: true, workStartedAt: Date.now(), lastFrameAt: Date.now() }); });
  grew();
  scrollTo(list, 1500);                             // where a browser stops
  if (at !== 1500) { scrollTo(list, 1300); scrollTo(list, at); }        // up, and down again to near the end
  return { list, unmount };
}

const tall = (list: HTMLElement, height: number) => Object.defineProperty(list, 'scrollHeight', { value: height, configurable: true });

function scrollTo(list: HTMLElement, at: number) {
  list.scrollTop = at;
  act(() => { list.dispatchEvent(new Event('scroll', { bubbles: true })); });
}

/** A card that waits, `height` px tall, its top `top` px below the view's. */
function card(id: string, height: number, top: number, at: Element = live()) {
  const el = document.createElement('div');
  el.setAttribute('data-waiting-card', id);
  Object.defineProperty(el, 'offsetHeight', { value: height, configurable: true });
  el.getBoundingClientRect = () => ({ top }) as DOMRect;
  at.append(el);
  return el;
}

describe('the conversation follows what is new at its end', () => {
  it('watches every part of the conversation, also one that comes later, and lets go of one that left', async () => {
    const { container, unmount } = render(<OrchestratorChat {...base} />);
    const list = container.querySelector<HTMLElement>('.chat-column.overflow-y-auto')!;
    expect([...list.children].every((el) => watched.has(el))).toBe(true);
    await act(async () => { useArslanStore.setState({ thinking: true, workStartedAt: Date.now(), lastFrameAt: Date.now() }); });
    const part = live();
    expect(part.contains(screen.getByTestId('live-activity'))).toBe(true);
    expect(watched.has(part)).toBe(true);
    await act(async () => { useArslanStore.setState({ thinking: false }); });
    expect(watched.has(part)).toBe(false);
    unmount();
    expect(watched.size).toBe(0);
  });

  it('goes to the end when the running turn grew, unless the user has scrolled up', async () => {
    const { list } = await shown(1450);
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

  it('keeps following when a card grew before the event of its own last scroll came', async () => {
    const { list } = await shown(1500);
    tall(list, 2300);
    scrollTo(list, 1500);                             // our scroll to the old end, told only now: 300 px from the new one
    grew();
    expect(list.scrollTop).toBe(2300);
  });

  it('keeps following when the browser moved the view up because the end got shorter, and a card grew before it said so', async () => {
    const { list } = await shown(1500);
    tall(list, 2341);                                 // 12 px shorter, so the view went to 1488; then the card, 353 px
    scrollTo(list, 1488);
    grew();
    expect(list.scrollTop).toBe(2341);
  });

  it.each([
    ['a wheel', (list: HTMLElement) => fireEvent.wheel(list, { deltaY: -120 })],
    ['a key', () => fireEvent.keyDown(document.body, { key: 'PageUp' })],
  ])('lets go while the reply streams too, when the user turns up with %s', async (_, up) => {
    const { list } = await shown(1500);
    up(list);
    tall(list, 2040);                                 // the reply grew in the same moment
    scrollTo(list, 1300);
    grew();
    expect(list.scrollTop).toBe(1300);
  });

  it('lets go when the user goes up a little, however fast the reply grows', async () => {
    const { list } = await shown(1500);
    fireEvent.wheel(list, { deltaY: -10 });
    scrollTo(list, 1490);
    fireEvent.wheel(list, { deltaY: -10 });
    scrollTo(list, 1480);
    grew();
    expect(list.scrollTop).toBe(1480);
    scrollTo(list, 1495);                             // down again near the end
    grew();
    expect(list.scrollTop).toBe(2000);
  });

  it('keeps following when the browser moves the view a little by itself, as it does when the box below grows', async () => {
    const { list } = await shown(1500);
    scrollTo(list, 1480);
    grew();
    expect(list.scrollTop).toBe(2000);
  });

  it('takes a wheel that hardly moves for no wish to go up, nor one that comes long after another', async () => {
    vi.useFakeTimers({ toFake: ['performance'] });
    try {
      const { list } = await shown(1500);
      fireEvent.wheel(list, { deltaY: -15 });
      vi.advanceTimersByTime(1000);
      fireEvent.wheel(list, { deltaY: -15 });
      scrollTo(list, 1470);
      grew();
      expect(list.scrollTop).toBe(2000);
      scrollTo(list, 1500);
      vi.advanceTimersByTime(1000);
      fireEvent.wheel(list, { deltaY: -15 });
      fireEvent.wheel(list, { deltaY: 5 });
      fireEvent.wheel(list, { deltaY: -10 });
      scrollTo(list, 1480);
      grew();
      expect(list.scrollTop).toBe(2000);
    } finally { vi.useRealTimers(); }
  });

  it('follows again when the user went up a little to read a card, and it is answered', async () => {
    const { list } = await shown(1500);
    const el = card('c1', 300, 400);
    grew();
    scrollTo(list, 1500);
    fireEvent.wheel(list, { deltaY: -30 });
    scrollTo(list, 1470);
    grew();
    expect(list.scrollTop).toBe(1470);
    el.remove();
    grew();
    expect(list.scrollTop).toBe(2000);
  });

  it('shows a new card to somebody who went up a little, not to somebody the reply has left behind', async () => {
    const { list } = await shown(1500);
    fireEvent.wheel(list, { deltaY: -30 });
    card('c1', 300, 400);
    tall(list, 2341);                                 // the card grew before the move was told
    scrollTo(list, 1478);
    grew();
    expect(list.scrollTop).toBe(2341);
    scrollTo(list, 1841);
    fireEvent.wheel(list, { deltaY: -30 });
    scrollTo(list, 1831);
    tall(list, 2600);
    grew();
    card('c2', 300, 400);
    grew();
    expect(list.scrollTop).toBe(1831);
  });

  it('lets go of somebody who reads down through what they opened and stops far from the end', async () => {
    const { list } = await shown(1500);
    tall(list, 3500);
    grew(list.firstElementChild!);
    scrollTo(list, 1500);
    scrollTo(list, 1800);
    grew();
    expect(list.scrollTop).toBe(1800);
  });

  it('takes no key in a text box and no turn downwards for a move up', async () => {
    const { list } = await shown(1500);
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'ArrowUp' });
    fireEvent.wheel(list, { deltaY: 120 });
    tall(list, 2341);
    scrollTo(list, 1488);
    grew();
    expect(list.scrollTop).toBe(2341);
  });

  it('stays where it is when the user opens something in a message or in the running turn', async () => {
    const { list } = await shown(1500);
    tall(list, 3000);
    grew(list.firstElementChild!);
    expect(list.scrollTop).toBe(1500);
    fireEvent.click(live());
    grew();
    expect(list.scrollTop).toBe(1500);
    card('c1', VIEW, 0);                              // a card comes into view all the same
    grew();
    expect(list.scrollTop).toBe(3000);
  });

  it('shows a card that is taller than the view from its top, and leaves the rest to the user', async () => {
    const { list } = await shown(1450);
    card('c1', VIEW + 1, 400);
    grew();
    expect(list.scrollTop).toBe(1850);
    tall(list, 2400);                                 // 50 px from the end by itself is no wish to go there
    scrollTo(list, 1850);
    grew();
    expect(list.scrollTop).toBe(1850);
    card('c2', 200, 900);                             // another one takes nobody away from the first
    tall(list, 2600);
    grew();
    expect(list.scrollTop).toBe(1850);
    card('c3', 300, -300);                            // nor one above it, though the browser moves the view by its height
    tall(list, 2900);
    scrollTo(list, 2150);
    grew();
    expect(list.scrollTop).toBe(2150);
    scrollTo(list, 2300);                             // the user reads on to its buttons: never back to its top
    grew();
    expect(list.scrollTop).toBe(2900);
  });

  it('follows again once that card is answered, though the user never scrolled', async () => {
    const { list } = await shown(1450);
    const el = card('c1', VIEW + 1, 400);
    tall(list, 3000);
    grew();
    expect(list.scrollTop).toBe(1850);
    scrollTo(list, 1850);                             // our own scroll, told
    el.remove();
    grew();
    expect(list.scrollTop).toBe(3000);
  });

  it('shows only the top of a new card: not of one that became taller, nor of one drawn at another place', async () => {
    const { list } = await shown(1450);
    const el = card('c1', VIEW, 400);
    grew();
    expect(list.scrollTop).toBe(2000);
    Object.defineProperty(el, 'offsetHeight', { value: VIEW + 100 });
    grew();
    expect(list.scrollTop).toBe(2000);
    el.remove();
    card('c1', VIEW + 100, 400);
    grew();
    expect(list.scrollTop).toBe(2000);
    card('c2', VIEW + 100, -300);
    grew();
    expect(list.scrollTop).toBe(1700);
  });

  it('gives the live steps all the width there is, so a card in them is not as narrow as the line above it', async () => {
    await shown(1500);
    expect(screen.getByTestId('live-activity').parentElement!.className.split(' ')).toEqual(expect.arrayContaining(['min-w-0', 'flex-1']));
  });
});
