/**
 * The second ear of a call, Transcribe 2, as far as the window has to do with it (docs/specs/2026-12-23-voice.md, 6b): a
 * download that begins on his click only. The call offers it once, in place; Settings always has it.
 */
import { useEffect } from 'react';
import { create } from 'zustand';
import { api } from '../api/client';
import type { EarModel } from '../api/client.types';

interface EarState {
  ear: EarModel | null;
  /** The call that offers it, until he closes that line; and the call in which he took the offer. */
  offeredIn: number | null;
  takenIn: number | null;
  look: () => Promise<unknown>;
  offer: (call: number) => void;
  close: () => void;
  download: (call?: number) => Promise<unknown>;
  remove: () => Promise<unknown>;
}

export const useEarModel = create<EarState>((set, get) => {
  let asked = 0;
  /** The newest question has the word: a look that was asked before his click does not undo what he sees. */
  const ask = async (question: () => Promise<EarModel>) => {
    const mine = ++asked;
    const ear = await question();
    if (mine === asked) set({ ear });
  };
  return {
    ear: null, offeredIn: null, takenIn: null,
    look: () => ask(api.getEarModel).catch(() => set({ ear: get().ear && { ...get().ear! } })),      // a new one, so it is asked again
    offer: (call) => {
      set({ offeredIn: call, ear: get().ear && { ...get().ear!, offered: true } });
      void api.earModelOffered().catch(() => { /* not kept: then the next call offers it again */ });
    },
    close: () => set({ offeredIn: null }),
    download: (call) => {
      const ear = get().ear;
      set({ offeredIn: null, takenIn: call ?? get().takenIn, ear: ear && { ...ear, state: 'downloading', why: null } });
      return ask(api.downloadEarModel).catch(() => get().look());
    },
    remove: () => ask(api.removeEarModel).catch(() => get().look()),
  };
});

/** How far it is, as long as something shows it. */
export function useEar(wanted = true): EarModel | null {
  const { ear, look } = useEarModel();
  useEffect(() => { if (wanted) void look(); }, [wanted, look]);
  useEffect(() => {
    if (!wanted || ear?.state !== 'downloading') return;
    const next = setTimeout(() => void look(), 1000);
    return () => clearTimeout(next);
  }, [wanted, ear, look]);
  return ear;
}

/** Bytes as he reads them on a download: 2.35. */
export const gigabytes = (bytes: number, language: string) =>
  new Intl.NumberFormat(language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(bytes / 1e9);
export const percent = (ear: EarModel) => Math.floor((ear.done / ear.total) * 100);
