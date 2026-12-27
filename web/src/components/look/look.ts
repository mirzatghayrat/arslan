import { create } from "zustand";
import type { StoredArtifact } from "../../api/client.types";
import { baseName, kindOf } from "../../lib/fileKinds";
import { useWorkbench, type ReaderSource } from "../../stores/workbenchStore";

/** What is shown large: a file Arslan delivered, one on disk, or a picture pasted into a chat. */
export type LookSource = Extract<ReaderSource, { kind: "artifact" } | { kind: "path" } | { kind: "pasted" }>;

export const lookName = (s: LookSource) => (s.kind === "artifact" ? baseName(s.file.title) : baseName(s.kind === "path" ? s.path : s.name));
export const isVideo = (s: LookSource) => s.kind !== "pasted" && kindOf(lookName(s)) === "video";
export function isLook(s: ReaderSource): s is LookSource {
  if (s.kind === "pasted") return true;
  return (s.kind === "artifact" || s.kind === "path") && ["image", "video"].includes(kindOf(lookName(s)));
}

interface Look {
  /** The pictures and videos it stands among, and the one shown; empty: none is. */
  list: LookSource[];
  at: number;
  /** Where it was pressed: it grows out of there, goes back there, and the keyboard goes on from there. */
  from: HTMLElement | null;
}
export const useLook = create<Look>(() => ({ list: [], at: 0, from: null }));
export const closeLook = () => useLook.setState({ list: [], at: 0, from: null });

/** A delivered file and the ones it stands among, as `openFile` takes them. */
export function within(file: StoredArtifact, among: StoredArtifact[]): [ReaderSource, ReaderSource[]] {
  const list = among.map((f) => ({ kind: "artifact" as const, file: f })), own = list.find((s) => s.file === file);
  return own ? [own, list] : [{ kind: "artifact", file }, []];
}

/**
 * Opens a file the way it is best seen (the owner, 2026-12-27): a picture or a video large over the window, with the
 * others it stands `among` to go through; anything else in the panel's reader. `from` is what was pressed.
 */
export function openFile(source: ReaderSource, among: ReaderSource[] = [], from: HTMLElement | null = null) {
  if (!isLook(source)) { useWorkbench.getState().openReader(source); return; }
  const list = among.filter(isLook), at = list.indexOf(source);
  useLook.setState(at < 0 ? { list: [source], at: 0, from } : { list, at, from });
}
