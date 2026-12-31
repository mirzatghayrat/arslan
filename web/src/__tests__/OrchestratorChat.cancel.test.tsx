import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeAll, beforeEach } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import { useArslanStore, initialArslanState } from '../stores/arslanStore';
import { toUiMessages } from '../api/adapters';
import de from '../locales/de.json';
import en from '../locales/en.json';
import es from '../locales/es.json';
import fr from '../locales/fr.json';
import ja from '../locales/ja.json';
import zh from '../locales/zh.json';
import type { Message } from '../types';
import type { ArslanThreadItem } from '../api/client.types';

/**
 * S3-M1 Task 7 — stop button + cancelled marker.
 *
 * Invariants under test:
 *  - activeRunId != null → the composer shows a stop button; clicking it POSTs
 *    api.cancelRun(activeRunId) exactly once (pending-latch blocks double-POST);
 *  - activeRunId == null → NO stop button, even while thinking/turnActive
 *    (pre-routing work has no cancel target; host answers now carry a run_id);
 *  - an item with cancelled:true says it was stopped, in the muted colour, and
 *    one its time limit or Arslan quitting ended says it was interrupted: never that the
 *    connection was lost (`working.stalled`).
 */

// vi.hoisted per repo gotcha (vi.mock is hoisted above const declarations).
const { cancelRun } = vi.hoisted(() => ({ cancelRun: vi.fn(async () => ({ ok: true })) }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock('../api/client', () => ({
  api: { extractAttachmentUrl: vi.fn(), extractAttachmentFile: vi.fn(), cancelRun },
}));
beforeAll(() => { window.HTMLElement.prototype.scrollIntoView = vi.fn(); });

const history: Message[] = [
  { id: 'm1', sender: 'user', senderName: 'You', senderAvatar: '🦁', text: '查一下', timestamp: '10:00' },
];
const spawns = [{ id: '3', name: 'Deck Master', domain: 'decks', avatarEmoji: '🎴', status: 'idle' }] as never[];
const base = {
  chatHistory: history, setChatHistory: vi.fn(), spawns, currentStyle: 'quartz' as const,
  setCurrentStyle: vi.fn(), activeThread: null, onSendMessage: vi.fn(),
};

beforeEach(() => {
  cancelRun.mockClear();
  useArslanStore.setState(initialArslanState(), true);
});

describe('OrchestratorChat stop button (S3-M1)', () => {
  it('a host answer stream has the same stop control as a spawn run', () => {
    useArslanStore.setState({
      streaming: true, streamSource: 'arslan', activeRunId: 73,
      workStartedAt: Date.now(), lastFrameAt: Date.now(),
    } as never);
    render(<OrchestratorChat {...base} />);
    fireEvent.click(screen.getByTitle('chat.stopRun'));
    expect(cancelRun).toHaveBeenCalledWith(73);
  });
  it('streaming with activeRunId=42 → stop button rendered; click calls api.cancelRun(42) once', () => {
    useArslanStore.setState({
      streaming: true, activeRunId: 42, workStartedAt: Date.now(), lastFrameAt: Date.now(),
    } as never);
    render(<OrchestratorChat {...base} />);
    const stop = screen.getByTitle('chat.stopRun');
    fireEvent.click(stop);
    expect(cancelRun).toHaveBeenCalledWith(42);
    // Pending latch: the button disables after the click → no double-POST.
    expect((stop as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(stop);
    expect(cancelRun).toHaveBeenCalledTimes(1);
  });

  it('no stop button when activeRunId is null, even while thinking/turnActive', () => {
    useArslanStore.setState({
      thinking: true, workStartedAt: Date.now(), lastFrameAt: Date.now(),
    } as never);
    render(<OrchestratorChat {...base} />);
    expect(screen.queryByTitle('chat.stopRun')).toBeNull();
  });

  it('no stop button when idle', () => {
    render(<OrchestratorChat {...base} />);
    expect(screen.queryByTitle('chat.stopRun')).toBeNull();
  });
});

describe('OrchestratorChat cancelled marker (S3-M1)', () => {
  it('an item with cancelled:true says it was stopped, muted', () => {
    const items: ArslanThreadItem[] = [
      { id: 9, kind: 'message', role: 'spawn', content: '写到一半的部分产出', spawnId: 3, spawnName: 'Deck Master', cancelled: true },
    ];
    render(<OrchestratorChat {...base} chatHistory={toUiMessages(items)} />);
    const marker = screen.getByTestId('run-cancelled-marker');
    expect(marker.textContent).toBe('⏸ working.stopped');
    expect(marker.className).toContain('text-muted-foreground');
    expect(marker.className).not.toContain('danger');
    // Partial text stays visible above the marker.
    expect(screen.getByText(/写到一半的部分产出/)).toBeTruthy();
  });

  it.each([['quartz', 'limit'], ['brutalist', 'limit'], ['linear', 'limit'], ['linear', 'shutdown']] as const)('one nobody stopped is interrupted (%s, %s)', (currentStyle, by) => {
    const frames = [
      { type: 'stream_start', source: 'arslan', run_id: 7 },
      { type: 'stream_chunk', content: 'half an answer' },
      { type: 'run_cancelled', run_id: 7, by },
      { type: 'error', code: 'TASK_REVIEW_REQUIRED', message: 'task_budget_exhausted', recoverable: true },
    ];
    for (const frame of frames) useArslanStore.getState().handleFrame(frame as never);
    render(<OrchestratorChat {...base} currentStyle={currentStyle} chatHistory={toUiMessages(useArslanStore.getState().items)} />);
    expect(screen.getByTestId('run-cancelled-marker').textContent).toBe('⏸ working.interrupted');
  });

  it('a stopped reply still says stopped when a later turn fails', () => {
    const send = (...frames: object[]) => frames.forEach((frame) => useArslanStore.getState().handleFrame(frame as never));
    const error = (message: string) => ({ type: 'error', code: 'X', message, recoverable: true });
    send({ type: 'stream_start', source: 'arslan', run_id: 7 }, { type: 'stream_chunk', content: 'half' },
      { type: 'run_cancelled', run_id: 7 }, error('the model is away'));
    expect(useArslanStore.getState().items[0].cancelled).toBe(true);
    send({ type: 'message', message_id: 3, role: 'user', content: 'again' }, error('task_budget_exhausted'));
    expect(useArslanStore.getState().items.map((item) => item.cancelled)).toEqual([true, undefined]);
  });

  it('the words are there in all six languages, apart from those for a lost connection', () => {
    for (const { working } of [de, en, es, fr, ja, zh]) {
      const three = [working.stopped, working.interrupted, working.stalled];
      expect(three.every(Boolean)).toBe(true);
      expect(new Set(three).size).toBe(3);
    }
  });

  it('a normal item renders NO marker', () => {
    const items: ArslanThreadItem[] = [
      { id: 10, kind: 'message', role: 'spawn', content: '完整交付', spawnId: 3, spawnName: 'Deck Master' },
    ];
    render(<OrchestratorChat {...base} chatHistory={toUiMessages(items)} />);
    expect(screen.queryByTestId('run-cancelled-marker')).toBeNull();
  });
});
