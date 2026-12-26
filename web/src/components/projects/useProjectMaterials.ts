import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../../api/client";
import { projectsApi, type Material } from "../../api/projects";
import { bucketForFile, feedFile, feedTextOrUrl, NothingIngestedError } from "../../lib/feed";
import { companionError } from "../companion/errors";

/** Why something is not in the project. `badUnsure`: nobody answered, so it may be there after all. */
type Problem = "badKind" | "badEmpty" | "badImage" | "badUnsure";
/** Something on its way in: a row of its own from the click on, until it is read or he dismisses what went wrong. */
export interface Feeding { key: number; name: string; problem?: Problem; detail?: string }
/** The last one taken out, and the conversations whose work stops with it. */
export interface TakenOut { material: Material; stopped: { conversation_id: string; title: string }[] }

const LEAVING_MS = 260;
const LINE_MS = 6000;

function problemOf(cause: unknown): Problem {
  if (cause instanceof NothingIngestedError) return bucketForFile(cause.fileName) === "image" ? "badImage" : "badEmpty";
  // The server refused it, and then it keeps nothing. With no answer, or with its own failure, nobody can say so.
  return cause instanceof ApiError && cause.status >= 400 && cause.status < 500 ? "badEmpty" : "badUnsure";
}

/** What a project may read, and what changes it. Lives with the page, so a file being read stays while he looks at another tab. */
export function useProjectMaterials(projectId: string) {
  const { t } = useTranslation();
  const [held, setHeld] = useState<Material[] | null>(null);
  const [feeding, setFeeding] = useState<Feeding[]>([]);
  const [leaving, setLeaving] = useState<ReadonlySet<number>>(new Set());
  const [out, setOut] = useState<TakenOut | null>(null);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const shown = useRef(projectId);
  const nextKey = useRef(0);
  const queue = useRef<Promise<void>>(Promise.resolve());

  const refresh = useCallback(async () => {
    try {
      const rows = await projectsApi.materials(projectId);
      if (shown.current === projectId) setHeld(rows);
    } catch (cause) { if (shown.current === projectId) setError(companionError(cause)); }
  }, [projectId]);
  useEffect(() => {
    shown.current = projectId;
    setHeld(null); setFeeding([]); setLeaving(new Set()); setOut(null); setPicking(false); setError(null);
    void refresh();
  }, [projectId, refresh]);

  // The line about stopped work stays until he has dealt with it; the ordinary one goes by itself.
  useEffect(() => {
    if (!out || out.stopped.length) return;
    const timer = window.setTimeout(() => setOut(null), LINE_MS);
    return () => window.clearTimeout(timer);
  }, [out]);

  /** One after the other: two at once would each make the collection of a type that has none yet. */
  function feed(name: string, run: () => Promise<unknown>) {
    const key = nextKey.current++;
    setFeeding(rows => [{ key, name }, ...rows]);
    queue.current = queue.current.then(async () => {
      let went: Pick<Feeding, "problem" | "detail"> | null = null;
      try { await run(); }
      catch (cause) { went = { problem: problemOf(cause), detail: cause instanceof Error ? cause.message : undefined }; }
      if (!went || went.problem === "badUnsure") await refresh();
      setFeeding(rows => went ? rows.map(row => row.key === key ? { ...row, ...went } : row) : rows.filter(row => row.key !== key));
    });
  }

  function addFiles(files: File[]) {
    setPicking(false); setError(null);
    for (const file of files) {
      if (bucketForFile(file.name)) feed(file.name, () => feedFile(file, t, projectId));
      else setFeeding(rows => [{ key: nextKey.current++, name: file.name, problem: "badKind" }, ...rows]);
    }
  }
  function addLink(address: string) {
    setPicking(false); setError(null);
    feed(address, () => feedTextOrUrl(address, t, projectId));
  }

  /** Puts these in, and answers with the ones that didn't go in. */
  async function putIn(ids: number[]): Promise<number[]> {
    const failed: number[] = [];
    for (const id of ids) {
      try { await projectsApi.putMaterial(projectId, id); } catch { failed.push(id); }
    }
    if (out && ids.includes(out.material.id) && !failed.includes(out.material.id)) setOut(null);
    await refresh();
    return failed;
  }

  /** Out of this project only. Nothing is asked first: the line that follows names what stops, and Undo puts it back. */
  async function takeOut(material: Material) {
    setLeaving(ids => new Set(ids).add(material.id)); setError(null);
    try {
      const [{ stopped }] = await Promise.all([projectsApi.takeMaterialOut(projectId, material.id),
        new Promise(done => window.setTimeout(done, LEAVING_MS))]);
      if (shown.current !== projectId) return;
      setHeld(rows => rows?.filter(row => row.id !== material.id) ?? null);
      setOut({ material, stopped });
    } catch (cause) { if (shown.current === projectId) setError(companionError(cause)); }
    finally { setLeaving(ids => { const rest = new Set(ids); rest.delete(material.id); return rest; }); }
  }
  async function undo() {
    if (!out) return;
    const was = out;
    setOut(null); setError(null);
    try { await projectsApi.putMaterial(projectId, was.material.id); await refresh(); }
    catch (cause) { setOut(was); setError(companionError(cause)); }
  }

  return { held, feeding, leaving, out, picking, error, setPicking, addFiles, addLink, putIn, takeOut, undo,
    dismiss: (key: number) => setFeeding(rows => rows.filter(row => row.key !== key)), closeLine: () => setOut(null) };
}
export type ProjectMaterials = ReturnType<typeof useProjectMaterials>;
