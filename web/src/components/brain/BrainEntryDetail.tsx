import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { X } from "lucide-react";
import { ApiError, api, type BrainEntry, type BrainLeaf } from "../../api/client";
import { useDismissable } from "../../hooks/useDismissable";

/** Slide-in detail for a material in Materials: real excerpt + provenance + usage.
 * v0.1.66 (memory merge): the graph is gone, and with it the memory-only parts of this panel (undo supersede,
 * superseded / stale / valid-from / sensitive lines, the fact category label, the provenance record). Memory entries are shown and edited in the list (MemoryList). Notes
 * open in NoteEditor. */

export default function BrainEntryDetail(
  { leaf, onClose }: { leaf: BrainLeaf; onClose: () => void },
) {
  // Read-only rail: nothing to lose, so Escape closes it. Outside-click stays off: clicking another material in
  // the list behind it picks that one instead.
  useDismissable<HTMLDivElement, HTMLDivElement>(true, onClose, { outsideClick: false });
  const { t } = useTranslation();
  const [entry, setEntry] = useState<BrainEntry | null>(null);
  // 🔴 "not loaded yet" and "failed to load" used to be the SAME state (null), so a 404
  // rendered "loading…" forever with no error. A material deleted after the list loaded is a reachable 404.
  const [loadErr, setLoadErr] = useState<string | null>(null);

  const load = () => {
    // The cleanup invalidates this fetch, so a late response for the previous leaf cannot overwrite the current one.
    const token = { ok: true };
    setEntry(null);
    setLoadErr(null);
    api.getBrainEntry(leaf.kind, leaf.ref)
      .then((e) => { if (token.ok) setEntry(e); })
      .catch((e) => {
        if (!token.ok) return;
        setEntry(null);
        setLoadErr(
          e instanceof ApiError && e.status === 404
            ? t("brain.entry_gone")
            : t("brain.read_failed"),
        );
      });
    return () => { token.ok = false; };
  };
  useEffect(load, [leaf]);   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div data-testid="brain-entry-detail"
      className="absolute top-0 right-0 h-full w-[360px] bg-surface-raised border-l border-border p-4 overflow-auto z-20">
      <div className="flex items-center justify-between mb-3">
        <span className="text-[13px] font-medium text-foreground truncate">
          {leaf.label}
        </span>
        <button onClick={onClose} aria-label={t("brain.close_detail")} className="text-subtle-foreground hover:text-foreground">
          <X className="w-4 h-4" />
        </button>
      </div>
      {loadErr ? (
        <div className="text-[11px] text-warning" role="alert" data-testid="entry-load-error">
          {loadErr}
        </div>
      ) : entry == null ? (
        <div className="text-[11px] text-subtle-foreground">{t('ui.loading')}</div>
      ) : (
        <>
          <div className="text-[10.5px] text-subtle-foreground font-mono mb-2">
            {entry.provenance ?? ""}
            {t("brain.used_n_dot", { n: entry.usage_count })}
            {entry.last_used_ref ? t("brain.last_used_for", { ref: entry.last_used_ref }) : ""}
          </div>

          <div className="text-[12px] text-foreground whitespace-pre-wrap leading-relaxed">{entry.excerpt}</div>
        </>
      )}
    </div>
  );
}
