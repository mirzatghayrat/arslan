/**
 * The two models of a call that live on this Mac (docs/specs/2026-12-23-voice.md, 3 and 6b): Transcribe 2, the second ear, and
 * Kokoro, the voice. Each is a download that begins on his click only. The call offers the ear once, in place; Settings always
 * has both.
 */
import { useEffect } from 'react';
import { create, type StoreApi, type UseBoundStore } from 'zustand';
import { api } from '../api/client';
import type { CallModel, EarModel } from '../api/client.types';

interface ModelState<M extends CallModel> {
  model: M | null;
  look: () => Promise<unknown>;
  download: () => Promise<unknown>;
  remove: () => Promise<unknown>;
}
export type ModelStore = UseBoundStore<StoreApi<ModelState<CallModel>>>;

interface EarState extends ModelState<EarModel> {
  /** The call that offers it, until he closes that line; and the call in which he took the offer. */
  offeredIn: number | null;
  takenIn: number | null;
  offer: (call: number) => void;
  close: () => void;
  download: (call?: number) => Promise<unknown>;
}

type Calls<M> = Record<'look' | 'download' | 'remove', () => Promise<M>>;

function asks<M extends CallModel>(calls: () => Calls<M>, get: () => { model: M | null }, set: (s: { model: M | null }) => void) {
  let asked = 0, presses = 0;
  /** The newest question has the word: a look that was asked before his click does not undo what he sees. */
  const ask = async (question: () => Promise<M>) => {
    const mine = ++asked;
    const model = await question();
    if (mine === asked) set({ model });
  };
  const again = () => { const { model } = get(); set({ model: model && { ...model } }); };                    // a new one, so it is asked again
  /** While the server has not answered his press, a look would find it as it was before. */
  const look = async () => { if (presses) again(); else await ask(calls().look).catch(again); };
  const press = (question: () => Promise<M>) => { presses++; return ask(question).finally(() => { presses--; }).catch(look); };
  return {
    look,
    download: () => {
      const { model } = get();
      set({ model: model && { ...model, state: 'downloading', why: null } });
      return press(calls().download);
    },
    remove: () => press(calls().remove),
  };
}

export const useEarModel = create<EarState>((set, get) => {
  const { look, download, remove } = asks<EarModel>(
    () => ({ look: api.getEarModel, download: api.downloadEarModel, remove: api.removeEarModel }), get, set);
  return {
    model: null, offeredIn: null, takenIn: null, look, remove,
    offer: (call) => {
      set({ offeredIn: call, model: get().model && { ...get().model!, offered: true } });
      void api.earModelOffered().catch(() => { /* not kept: then the next call offers it again */ });
    },
    close: () => set({ offeredIn: null }),
    download: (call) => {
      set({ offeredIn: null, takenIn: call ?? get().takenIn });
      return download();
    },
  };
});

export const useVoiceModel = create<ModelState<CallModel>>((set, get) => ({
  model: null,
  ...asks<CallModel>(() => ({ look: api.getVoiceModel, download: api.downloadVoiceModel, remove: api.removeVoiceModel }), get, set),
}));

/** How far it is, as long as something shows it. */
export function useWatched<M extends CallModel>(store: UseBoundStore<StoreApi<ModelState<M>>>, wanted = true): M | null {
  const { model, look } = store();
  useEffect(() => { if (wanted) void look(); }, [wanted, look]);
  useEffect(() => {
    if (!wanted || model?.state !== 'downloading') return;
    const next = setTimeout(() => void look(), 1000);
    return () => clearTimeout(next);
  }, [wanted, model, look]);
  return model;
}

/** Bytes as he reads them on a download: 2.35. */
export const gigabytes = (bytes: number, language: string) =>
  new Intl.NumberFormat(language, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(bytes / 1e9);
export const percent = (model: CallModel) => Math.floor((model.done / model.total) * 100);
