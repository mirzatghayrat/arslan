import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "../kit";
import Materials from "./Materials";
import MemoryList from "./MemoryList";

type MaterialsMode = "browse" | "feed" | "note";

/** 0.1.55 §13, v0.1.66: one page, one view (the list, with "To sort" as the one review inbox). Materials is a
 *  sub-page reached from the rail or "Add". The view choice older versions stored (`arslan.memory.view`) is no
 *  longer read. */
export default function MemorySection() {
  const { t } = useTranslation();
  const [materials, setMaterials] = useState<MaterialsMode | null>(null);
  const [addRequest, setAddRequest] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: MouseEvent) => { if (!menu.current?.contains(event.target as Node)) setMenuOpen(false); };
    const esc = (event: KeyboardEvent) => { if (event.key === "Escape") setMenuOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [menuOpen]);
  const add = (what: "memory" | "feed" | "note") => {
    setMenuOpen(false);
    if (what === "memory") { setMaterials(null); setAddRequest(n => n + 1); }
    else setMaterials(what);
  };
  const item = "block w-full rounded-md px-3 py-1.5 text-left text-[13px] hover:bg-fill";

  return <div className="flex h-full min-h-0 flex-col">
    <header className="flex shrink-0 flex-wrap items-center gap-3 border-b border-border px-5 py-3 sm:px-8">
      {materials ? <button data-testid="memory-back" className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground hover:text-foreground"
        onClick={() => setMaterials(null)}><ArrowLeft size={14} />{t("memoryPage.back")}</button>
        : <div className="min-w-0 flex-1">
          <h1 className="text-[20px] font-bold leading-tight">{t("memoryPage.title")}</h1>
          <p className="mt-0.5 max-w-2xl text-[12.5px] text-muted-foreground">{t("memoryPage.intro")}</p>
        </div>}
      {materials && <span className="flex-1" />}
      <div ref={menu} className="relative">
        <Button size="sm" aria-haspopup="menu" aria-expanded={menuOpen} data-testid="memory-add" onClick={() => setMenuOpen(v => !v)}>
          <Plus size={13} />{t("memoryPage.add")}</Button>
        {menuOpen && <div role="menu" className="absolute right-0 top-full z-30 mt-1 w-44 rounded-lg border border-border bg-background p-1 shadow-kit">
          <button role="menuitem" className={item} onClick={() => add("memory")}>{t("memoryPage.addMemory")}</button>
          <button role="menuitem" className={item} onClick={() => add("feed")}>{t("memoryPage.addMaterial")}</button>
          <button role="menuitem" className={item} onClick={() => add("note")}>{t("memoryPage.addNote")}</button>
        </div>}
      </div>
    </header>
    <div className="relative flex min-h-0 flex-1">
      {materials ? <Materials mode={materials} />
        : <MemoryList addRequest={addRequest} onAddHandled={() => setAddRequest(0)} onOpenMaterials={setMaterials} />}
    </div>
  </div>;
}
