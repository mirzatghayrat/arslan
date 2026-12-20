/**
 * #1374: Three layout bugs:
 * 1. Long unbroken URLs in a user message bubble wrap inside the bubble (`overflow-wrap: anywhere` + `min-w-0`).
 * 2. Model picker placement never clips past the window header or bottom edge; opens below when there is more room
 *    below, and scrolls internally within the available space.
 * 3. Right workbench panel width is clamped so the conversation column keeps at least MIN_CONVERSATION_WIDTH (480px)
 *    and re-clamps on resize; the conversation column uses `@container` so composer chips wrap/shrink cleanly.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import OrchestratorChat from '../components/OrchestratorChat';
import ConversationModelChip, {
  PICKER_GAP,
  PICKER_MARGIN,
  PICKER_TOP_SAFE,
  computePickerPlacement,
} from '../components/models/ConversationModelChip';
import Workbench, {
  MIN_CONVERSATION_WIDTH,
  clampWorkbenchWidth,
  maxWorkbenchWidth,
} from '../components/workbench/Workbench';
import { MAX_WIDTH, MIN_WIDTH, useWorkbench } from '../stores/workbenchStore';
import type { Message } from '../types';
import type { ProviderConfig } from '../api/client.types';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k}:${JSON.stringify(o)}` : k),
    i18n: { resolvedLanguage: 'en', language: 'en' },
  }),
}));

vi.mock('../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/client')>();
  return {
    ...actual,
    api: {
      ...actual.api,
      extractAttachmentUrl: vi.fn(),
      extractAttachmentFile: vi.fn(),
      updateSettings: vi.fn().mockResolvedValue({}),
      listConversationChanges: vi.fn().mockResolvedValue({ turns: [] }),
    },
    fetchProviderModels: vi.fn().mockResolvedValue({ models: [] }),
    updateProviderConfig: vi.fn().mockResolvedValue({}),
  };
});

vi.mock('../api/conversationModel', () => ({
  conversationModelApi: {
    get: vi.fn().mockResolvedValue({ choice: null, effective: null, last_input: null, parts: null }),
    set: vi.fn().mockResolvedValue({ choice: { config_id: 1, model: 'claude-sonnet-4-6' }, effective: null }),
    clear: vi.fn().mockResolvedValue({}),
  },
}));

vi.mock('../api/files', () => ({
  filesApi: {
    home: vi.fn().mockResolvedValue({ path: null, project: null }),
    conversationFiles: vi.fn().mockResolvedValue({ files: [] }),
  },
}));

vi.mock('../api/tasks', () => ({
  backgroundJobsApi: {
    list: vi.fn().mockResolvedValue({ jobs: [] }),
  },
}));

beforeAll(() => {
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  cleanup();
  useWorkbench.setState({ open: false, tab: 'overview', reader: null, width: 360, expanded: false });
});

const LONG_URL =
  'https://example.com/very/long/path/with/many/segments/and?query=abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789';

const baseChatProps = {
  setChatHistory: vi.fn(),
  spawns: [] as never[],
  setCurrentStyle: vi.fn(),
  activeThread: null,
  onSendMessage: vi.fn(),
};

const userMsg = (text: string): Message => ({
  id: 'u1',
  sender: 'user',
  senderName: 'You',
  senderAvatar: '',
  text,
  timestamp: '12:00',
});

describe('#1374 bug 1: long URL wraps inside user message bubble', () => {
  it.each(['linear', 'quartz', 'brutalist'] as const)(
    'applies [overflow-wrap:anywhere] and min-w-0 flex parents in %s style',
    (style) => {
      render(
        <OrchestratorChat
          {...baseChatProps}
          currentStyle={style}
          chatHistory={[userMsg(LONG_URL)]}
        />,
      );
      const textEl = screen.getByText(LONG_URL);
      expect(textEl.className).toContain('[overflow-wrap:anywhere]');
      const bubbleParent = textEl.closest('.max-w-\\[68\\%\\]');
      expect(bubbleParent).not.toBeNull();
      expect(bubbleParent!.className).toContain('min-w-0');
    },
  );
});

describe('#1374 bug 2: model picker placement stays inside the viewport', () => {
  it('opens below when there is more room below than above (new conversation mid-window)', () => {
    const p = computePickerPlacement({ top: 340, bottom: 368, left: 260, right: 420 }, 1200, 900, false);
    expect(p.openBelow).toBe(true);
    const spaceBelow = 900 - 368 - PICKER_MARGIN - PICKER_GAP;
    expect(p.maxHeight).toBeLessThanOrEqual(spaceBelow);
    expect(368 + PICKER_GAP + p.maxHeight).toBeLessThanOrEqual(900 - PICKER_MARGIN);
  });

  it('caps maxHeight when opening upward so it never clips past the window header', () => {
    const p = computePickerPlacement({ top: 460, bottom: 488, left: 260, right: 420 }, 1200, 860, false);
    expect(p.openBelow).toBe(false);
    const spaceAbove = 460 - PICKER_TOP_SAFE - PICKER_GAP;
    expect(p.maxHeight).toBeLessThanOrEqual(spaceAbove);
    expect(460 - PICKER_GAP - p.maxHeight).toBeGreaterThanOrEqual(PICKER_TOP_SAFE);
  });

  it('opens above at the bottom composer and caps at 60vh when space permits', () => {
    const p = computePickerPlacement({ top: 820, bottom: 848, left: 260, right: 420 }, 1200, 900, false);
    expect(p.openBelow).toBe(false);
    expect(p.maxHeight).toBe(Math.floor(900 * 0.6));
  });

  it('shifts horizontally when near the right edge of a narrow window', () => {
    const p = computePickerPlacement({ top: 500, bottom: 528, left: 420, right: 560 }, 640, 800, false);
    expect(p.shiftX).toBeLessThan(0);
    expect(420 + p.shiftX).toBeGreaterThanOrEqual(PICKER_MARGIN);
  });

  it('applies computed placement and constrained scrolling in ConversationModelChip', () => {
    const configs: ProviderConfig[] = [
      {
        id: 1,
        provider: 'anthropic',
        model: 'claude-sonnet-4-6',
        label: 'Anthropic',
        base_url: '',
        api_key: '',
        is_primary: true,
      },
    ];
    const origInnerH = window.innerHeight;
    const origInnerW = window.innerWidth;
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 900 });
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 });
    try {
      render(
        <ConversationModelChip
          conversationId="c-1374"
          configs={configs}
          llmProviders={[{ key: 'anthropic', label: 'Anthropic' } as never]}
          onSetDefault={vi.fn()}
        />,
      );
      const chip = screen.getByTestId('model-chip');
      vi.spyOn(chip, 'getBoundingClientRect').mockReturnValue({
        top: 320,
        bottom: 348,
        left: 240,
        right: 400,
        width: 160,
        height: 28,
        x: 240,
        y: 320,
        toJSON: () => ({}),
      });
      fireEvent.click(chip);
      const dialog = screen.getByRole('dialog');
      expect(dialog.getAttribute('data-placement')).toBe('below');
      expect(dialog.className).toContain('top-full');
      expect(Number.parseInt(dialog.style.maxHeight, 10)).toBeGreaterThan(0);
      expect(Number.parseInt(dialog.style.maxHeight, 10)).toBeLessThanOrEqual(900 - 348 - PICKER_MARGIN - PICKER_GAP);
      const popover = screen.getByTestId('model-popover');
      expect(popover.className).toContain('min-h-0');
      // The full list, behind "All", scrolls inside the same capped dialog.
      fireEvent.click(screen.getByTestId('model-all'));
      const picker = screen.getByTestId('model-picker');
      expect(picker.className).toContain('min-h-0');
      expect(picker.className).not.toContain('max-h-[60vh]');
    } finally {
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: origInnerH });
      Object.defineProperty(window, 'innerWidth', { configurable: true, value: origInnerW });
    }
  });
});

describe('#1374 bug 3: workbench panel clamping and container-query composer', () => {
  beforeEach(() => {
    useWorkbench.setState({ open: true, tab: 'overview', reader: null, width: 640, expanded: false });
  });

  it('clamps panel width so window - sidebar - panel >= MIN_CONVERSATION_WIDTH while never dropping below MIN_WIDTH', () => {
    expect(MIN_CONVERSATION_WIDTH).toBe(480);
    expect(MIN_WIDTH).toBe(320);
    expect(maxWorkbenchWidth(0)).toBe(MAX_WIDTH);
    expect(maxWorkbenchWidth(1400)).toBe(MAX_WIDTH);
    expect(maxWorkbenchWidth(900)).toBe(420);
    expect(clampWorkbenchWidth(640, 900)).toBe(420);
    expect(900 - clampWorkbenchWidth(640, 900)).toBeGreaterThanOrEqual(MIN_CONVERSATION_WIDTH);
    // P2 review: never render the workbench narrower than MIN_WIDTH (320px), even in a 700px container.
    expect(maxWorkbenchWidth(700)).toBe(MIN_WIDTH);
    expect(clampWorkbenchWidth(640, 700)).toBeGreaterThanOrEqual(MIN_WIDTH);
    expect(clampWorkbenchWidth(380, 700)).toBe(MIN_WIDTH);
    expect(clampWorkbenchWidth(200, 700)).toBe(MIN_WIDTH);
  });

  it('clamps rendered Workbench width to its container and re-clamps on window resize without dropping below MIN_WIDTH', () => {
    let parentWidth = 900;
    const { container } = render(
      <div data-testid="split-host">
        <Workbench conversationId="c-1374" taskId={null} temporary={false} />
      </div>,
    );
    const host = container.querySelector('[data-testid="split-host"]') as HTMLElement;
    Object.defineProperty(host, 'clientWidth', { configurable: true, get: () => parentWidth });

    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    const aside = screen.getByTestId('workbench');
    expect(aside.style.width).toBe('420px');
    expect(aside.style.maxWidth).toBe('420px');

    parentWidth = 840;
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    expect(aside.style.width).toBe('360px');
    expect(aside.style.maxWidth).toBe('360px');

    parentWidth = 700;
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    expect(Number.parseInt(aside.style.width, 10)).toBeGreaterThanOrEqual(MIN_WIDTH);
    expect(aside.style.width).toBe('320px');
    expect(aside.style.maxWidth).toBe('320px');
  });

  it('marks the conversation column as a @container and wraps composer tool rows', () => {
    const { container } = render(
      <OrchestratorChat
        {...baseChatProps}
        currentStyle="linear"
        chatHistory={[userMsg('hello')]}
      />,
    );
    const root = container.firstElementChild as HTMLElement;
    expect(root.className).toContain('@container');
    expect(root.className).toContain('min-w-0');
    const tools = screen.getByTestId('composer-input-tools');
    // Upwards: a chip that takes a line of its own must not move the mode button and its open menu.
    expect(tools.className).toContain('flex-wrap-reverse');
  });
});
