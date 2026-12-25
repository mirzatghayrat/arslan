import { create } from "zustand";

/**
 * Progress's place: the task that is open and where the page and its boxes were scrolled. The page unmounts when you leave it (App
 * mounts only the active section), so this lives outside it: coming back lands where you were. Memory only: an app restart starts fresh.
 */
interface ActivityState {
  /** The task shown instead of the list (components/ActivityView.tsx). */
  pickedRunId: number | null;
  scroll: Record<string, number>;
  setPickedRun: (id: number | null) => void;
  saveScroll: (key: string, top: number) => void;
}

export const useActivityStore = create<ActivityState>((set) => ({
  pickedRunId: null,
  scroll: {},
  setPickedRun: (pickedRunId) => set({ pickedRunId }),
  saveScroll: (key, top) => set((s) => (s.scroll[key] === top ? s : { scroll: { ...s.scroll, [key]: top } })),
}));
