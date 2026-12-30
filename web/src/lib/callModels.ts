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

/** The English voices of Kokoro, the first one unless he picks another. The server has the same names (services/voice/kokoro.py). */
export const ENGLISH_VOICES = [
  { id: 'am_fenrir', accent: 'american' },
  { id: 'am_michael', accent: 'american' },
  { id: 'bm_daniel', accent: 'british' },
  { id: 'bm_george', accent: 'british' },
] as const;

/** Who speaks in a call in `locale` when neither Google nor a speech server of his own does: the English voice he picked, else the
 *  first of them; null is the Mac's own voice, in every other language and without the download. */
export function speaksOnThisMac(locale: string, picked: string, model: CallModel | null): { id: string; his: boolean } | null {
  if (!locale.startsWith('en') || model?.state !== 'ready') return null;
  const his = ENGLISH_VOICES.some((v) => v.id === picked);
  return { id: his ? picked : ENGLISH_VOICES[0].id, his };
}

/** Plays a sentence of `voice`; the answer stops it. `says`: it began, it couldn't be played, or (null) it is over. */
export function playSample(voice: string, says: (how: 'playing' | 'failed' | null) => void): () => void {
  const context = new AudioContext();         // within his click, or it stays silent
  let over = false;
  const end = (how: 'failed' | null) => {
    if (over) return;
    over = true;
    void context.close().catch(() => { /* closed already */ });
    says(how);
  };
  void (async () => {
    const { pcm } = await api.sampleVoice(voice);
    if (over) return;
    const samples = new Int16Array(Uint8Array.from(atob(pcm), (c) => c.charCodeAt(0)).buffer);
    const buffer = context.createBuffer(1, samples.length, 24000);
    buffer.getChannelData(0).set(Float32Array.from(samples, (v) => v / 32768));
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    source.onended = () => end(null);
    source.start();
    says('playing');
  })().catch(() => end('failed'));
  return () => end(null);
}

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
