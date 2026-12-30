import { useEffect, useRef, useState } from "react";
import { FileText, Plus, Upload } from "lucide-react";
import { useTranslation } from "react-i18next";
import { api, type BrainLeaf } from "../../api/client";
import { useBrainTree } from "../../hooks/useBrainTree";
import { feedFile, feedTextOrUrl } from "../../lib/feed";
import { INPUT_ACCEPT } from "../../lib/inputFormats";
import BrainEntryDetail from "../brain/BrainEntryDetail";
import NoteEditor from "../brain/NoteEditor";
import { fileName } from "../projects/materialWords";
import { buttonClass, inputClass, primaryClass } from "./CompanionDialog";

/** Materials and notes (0.1.55 §13: a sub-page of Memory, reached from the rail or "Add").
 * `mode` puts the cursor where the user meant to start. Generating notes from a topic
 * moved here from the graph's side column. */
export default function Materials({ mode = "browse" }: { mode?: "browse" | "feed" | "note" }) {
  const { t } = useTranslation();
  const { branches, loading, error, refresh } = useBrainTree();
  const [picked, setPicked] = useState<BrainLeaf | null>(null);
  const [query, setQuery] = useState("");
  const [text, setText] = useState("");
  const [noteTitle, setNoteTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const feedBox = useRef<HTMLTextAreaElement>(null);
  const noteBox = useRef<HTMLInputElement>(null);
  const [topic, setTopic] = useState("");
  /** One box (v0.1.66, kept from the graph at the user's choice): typing filters the list by name; Enter searches
   *  the text of every material and note, and the panel says which of the two is on screen. */
  const [found, setFound] = useState<Awaited<ReturnType<typeof api.searchMaterials>> | null>(null);
  const [searching, setSearching] = useState(false);
  async function searchContent() {
    const q = query.trim();
    if (!q) { setFound(null); return; }
    setSearching(true); setFailure(null);
    try { setFound(await api.searchMaterials(q)); }
    catch (cause) { setFound(null); setFailure(cause instanceof Error ? cause.message : t("companion.failure")); }   // never an empty result
    finally { setSearching(false); }
  }
  const openHit = (hit: { kind: string; ref: string; title: string }) => {
    const leaf = leaves.find(item => item.ref === hit.ref);
    if (leaf) setPicked(leaf);
    else if (hit.kind === "note") pickNote(Number(hit.ref.split(":")[1]), hit.title);
    else setPicked({ kind: "material", ref: hit.ref, label: hit.title, provenance: null, confidence: null, usage_count: 0,
      last_used_at: null, last_used_ref: null, value: 1 });
  };
  useEffect(() => {
    if (mode === "feed") feedBox.current?.focus();
    if (mode === "note") noteBox.current?.focus();
  }, [mode]);
  const leaves = branches.flatMap(branch => branch.children).filter(leaf => leaf.kind === "material" || leaf.kind === "note");
  async function act(operation: () => Promise<void>) {
    setBusy(true); setFailure(null);
    try { await operation(); await refresh(); }
    catch (cause) { setFailure(cause instanceof Error ? cause.message : t("companion.failure")); }
    finally { setBusy(false); }
  }
  const pickNote = (id: number, title: string) => setPicked({ kind: "note", ref: `note:${id}`, label: title,
    provenance: null, confidence: null, usage_count: 0, last_used_at: null, last_used_ref: null, value: 1 });
  return <section className="relative h-full overflow-hidden" aria-label={t("companion.materials")}>
    <div className="h-full overflow-y-auto px-5 py-6 sm:px-8"><div className="mx-auto max-w-5xl space-y-5">
      <h1 className="text-xl font-semibold">{t("companion.materials")}</h1>
      <div className="grid gap-4 lg:grid-cols-2">
        <form className="space-y-2 rounded-xl border border-border p-4" onSubmit={event => { event.preventDefault(); void act(async () => { await feedTextOrUrl(text, t); setText(""); }); }}>
          <textarea ref={feedBox} data-testid="materials-feed" className={inputClass} rows={3} value={text} aria-label={t("brain.feed_ph")} placeholder={t("brain.feed_ph")} onChange={event => setText(event.target.value)} />
          <div className="flex flex-wrap gap-2"><button className={primaryClass} disabled={busy || !text.trim()}><Plus size={14} />{t("brain.feed_btn")}</button>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => fileInput.current?.click()}><Upload size={14} />{t("brain.upload_title")}</button></div>
          <p className="text-xs text-muted-foreground" data-testid="materials-pictures">{t("feed.image_goes_to_model")}</p>
          <input ref={fileInput} type="file" multiple accept={INPUT_ACCEPT} className="hidden" onChange={event => {
            const files = Array.from(event.target.files ?? []); event.target.value = "";
            void act(async () => { for (const file of files) await feedFile(file, t); });
          }} />
        </form>
        <form className="space-y-2 rounded-xl border border-border p-4" onSubmit={event => { event.preventDefault(); void act(async () => {
          const note = await api.createNote({ title: noteTitle.trim() }); setNoteTitle(""); pickNote(note.id, note.title);
        }); }}><input ref={noteBox} data-testid="materials-note" className={inputClass} value={noteTitle} maxLength={200} aria-label={t("brain.new_note_ph")} placeholder={t("brain.new_note_ph")}
          onChange={event => setNoteTitle(event.target.value)} /><button className={buttonClass} disabled={busy || !noteTitle.trim()}><Plus size={14} />{t("brain.kind_note")}</button></form>
        <form className="space-y-2 rounded-xl border border-border p-4 lg:col-span-2" onSubmit={event => { event.preventDefault(); void act(async () => {
          await api.generateNotes(topic.trim()); setTopic("");
        }); }}><input className={inputClass} value={topic} aria-label={t("brain.ai_note_ph")} placeholder={t("brain.ai_note_ph")}
          onChange={event => setTopic(event.target.value)} /><button className={buttonClass} disabled={busy || !topic.trim()}>{t("brain.generate")}</button></form>
      </div>
      {(failure || error) && <p role="alert" className="text-sm text-destructive">{failure || t("brain.read_failed")}</p>}
      <input type="search" data-testid="materials-search" className={inputClass} value={query} aria-label={t("brain.search_ph")} placeholder={t("brain.search_ph")}
        onChange={event => { setQuery(event.target.value); setFound(null); }} onKeyDown={event => { if (event.key === "Enter") void searchContent(); }} />
      {query.trim() && <p className="text-xs text-muted-foreground">{t(found ? "brain.materials_search_hint_content" : "brain.materials_search_hint_local")}</p>}
      {loading && <p role="status">{t("companion.loading")}</p>}
      {searching && <p role="status">{t("companion.loading")}</p>}
      {!loading && !leaves.length && !found && <p data-testid="materials-empty" className="p-8 text-center text-sm text-muted-foreground">{t("brain.materials_empty")}</p>}
      {found && !searching ? <section data-testid="materials-found" className="space-y-2">
        <p className="flex gap-2 text-xs text-muted-foreground">
          {/* How it was found, in words: never a percentage (a word match is not understanding). */}
          <span>{found.results.length ? t("brain.materials_search_hits", { count: found.results.length }) : t("brain.materials_search_none")}</span>
          {found.results.length > 0 && <span>· {t("brain.materials_search_word")}</span>}
        </p>
        <ul className="space-y-2">{found.results.map(hit => <li key={hit.ref}>
          <button data-testid="materials-hit" className="w-full rounded-xl border border-border p-4 text-left hover:bg-foreground/5" onClick={() => openHit(hit)}>
            <span className="flex items-center gap-3"><FileText size={18} className="shrink-0 text-primary-text" /><span className="min-w-0 flex-1 break-words text-sm" title={hit.title}>{fileName(hit.title)}</span><span className="text-xs text-muted-foreground">{t(`brain.kind_${hit.kind}`)}</span></span>
            {hit.snippet && <span className="mt-1 line-clamp-2 block text-xs text-muted-foreground">{hit.snippet}</span>}
          </button></li>)}</ul>
        {found.truncated && <p className="text-xs text-muted-foreground">{t("brain.materials_search_truncated")}</p>}
      </section>
      : <ul className="space-y-2">{leaves.filter(leaf => leaf.label.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())).map(leaf => <li key={leaf.ref}>
        <button className="flex w-full items-center gap-3 rounded-xl border border-border p-4 text-left hover:bg-foreground/5" onClick={() => setPicked(leaf)}>
          <FileText size={18} className="shrink-0 text-primary-text" /><span className="min-w-0 flex-1 break-words text-sm" title={leaf.label}>{fileName(leaf.label)}</span><span className="text-xs text-muted-foreground">{t(`brain.kind_${leaf.kind}`)}</span></button>
      </li>)}</ul>}
    </div></div>
    {picked?.kind === "note" ? <NoteEditor noteId={Number(picked.ref.split(":")[1])} onClose={() => setPicked(null)} onChanged={() => void refresh()} allLabels={leaves.map(leaf => leaf.label)} onOpenNote={pickNote} />
      : picked ? <BrainEntryDetail leaf={picked} onClose={() => setPicked(null)} /> : null}
  </section>;
}
