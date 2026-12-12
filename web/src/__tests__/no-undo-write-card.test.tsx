/** #1266 (the audit's P2 on #1285): where undo is off, an overwrite asks the write card this time only, and the window,
 *  the island and the strip say why, in every language: undo can't put the file back. */
import { describe, it, expect, beforeEach } from 'vitest';
import { act } from '@testing-library/react';
import { useArslanStore, initialArslanState } from '../stores/arslanStore';
import { askKind } from '../island/islandAsk';
import { askText } from '../locales/island';
import en from '../locales/en.json';
import zh from '../locales/zh.json';
import ja from '../locales/ja.json';
import es from '../locales/es.json';
import de from '../locales/de.json';
import fr from '../locales/fr.json';

const LOCALES = { en, zh, ja, es, de, fr } as const;

beforeEach(() => useArslanStore.setState(initialArslanState(), true));
const frame = (f: Record<string, unknown>) => act(() => { useArslanStore.getState().handleFrame(f as never); });

describe('a write undo can’t put back', () => {
  it('the window keeps the frame’s mark, and only on that card', () => {
    frame({ type: 'propose_workspace_write', call_id: 'a', workspace: '/w', action: 'write_file', path: 'x', no_undo: true });
    frame({ type: 'propose_workspace_write', call_id: 'b', workspace: '/w', action: 'write_file', path: 'y' });
    const [a, b] = useArslanStore.getState().pendingWorkspaceWrites;
    expect(a.noUndo).toBe(true);
    expect(b.noUndo).toBeUndefined();
  });

  it('the island names it, in every language, apart from an ordinary write', () => {
    const card = (f: Record<string, unknown>) => ({ frame: { type: 'propose_workspace_write', path: 'x', ...f } }) as never;
    expect(askKind(card({ no_undo: true }))).toBe('workspace_write_no_undo');
    expect(askKind(card({}))).toBe('workspace_write');
    for (const lang of ['en', 'zh', 'ja', 'es', 'de', 'fr'] as const) {
      const said = askText(lang, 'workspace_write_no_undo');
      expect(said).not.toBe(askText(lang, 'workspace_write'));
      expect(said).not.toBe(askText(lang, 'other'));
    }
  });

  it('the card’s words and the strip’s are in all six locales, and the strip says overwrites ask', () => {
    for (const [lang, m] of Object.entries(LOCALES)) {
      const w = (m as typeof en).wswrite;
      expect(w.noUndoLabel && w.noUndoBody && w.action.replace, lang).toBeTruthy();
      expect(w.noUndoLabel, lang).not.toBe(w.label);
    }
    // only the file tools ask, and not in Arslan's own folder (#1292 review): the strip says no more than that
    const ASKS = { en: 'file tools ask before writing over a file outside its own folder', zh: '文件工具覆盖文件前会先问你',
                   ja: 'ファイルツールがファイルを上書きする前に確認します', es: 'herramientas de archivos de Arslan te preguntan',
                   de: 'Arslans Dateiwerkzeuge', fr: 'outils de fichiers d’Arslan vous demandent'  } as const;
    for (const [lang, m] of Object.entries(LOCALES)) {
      expect((m as typeof en).modes.undoOffBanner, lang).toContain(ASKS[lang as keyof typeof ASKS]);
    }
  });
});
