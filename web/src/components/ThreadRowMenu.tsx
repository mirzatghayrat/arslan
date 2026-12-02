// ThreadRowMenu — the per-conversation "⋯" overflow menu shown on each
// sidebar thread row. Portalled and dismissable via the shared primitives, with
// two actions (plus moving it into or out of a project):
//   · Archive  — hide it into the collapsible "Archived" section (client-side)
//   · Delete   — opens an inline confirmation first, then removes it
// In the archived variant, "Archive" is swapped for "Unarchive".
//
// Purely presentational: all side effects are delegated to the callbacks the
// sidebar/App wire up. Styling uses semantic tokens only (no raw colors).
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useDismissable } from "../hooks/useDismissable";
import { useMenuKeyboard } from "../hooks/useMenuKeyboard";
import AnchoredPortal from "./AnchoredPortal";
import { MoreHorizontal, Archive, ArchiveRestore, Trash2, FolderInput, FolderMinus, ChevronLeft, Folder, Pin, PinOff, Pencil } from "lucide-react";
import { confirmSheet } from "./kit";

interface ThreadRowMenuProps {
  threadId: string;
  /** When true, the menu offers "Unarchive" instead of "Archive". */
  archived?: boolean;
  /** Unset: no Archive (SUB5d: a sub-session goes with its tree). */
  onArchive?: (id: string) => void;
  onUnarchive?: (id: string) => void;
  onDelete: (id: string) => void;
  /** false: Delete calls onDelete at once, and the caller asks (SUB5d: a commander's own dialog). */
  confirmDelete?: boolean;
  /** 0.1.58 §4: move this conversation into a project, or out of one (null). */
  projects?: { id: string; name: string }[];
  projectId?: string | null;
  onMove?: (id: string, projectId: string | null) => void;
  /** SB1-2: pin it to the top of the sidebar, or unpin it (offered only where the sidebar passes it). */
  pinned?: boolean;
  onPin?: (id: string, pinned: boolean) => void;
  /** Rename it in place (the sidebar shows the editor in the row). */
  onRename?: (id: string) => void;
  /** Controlled by the sidebar so a right-click on the row opens this same menu; uncontrolled otherwise. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}

export default function ThreadRowMenu({
  threadId,
  archived = false,
  onArchive,
  onUnarchive,
  onDelete,
  confirmDelete = true,
  projects,
  projectId = null,
  onMove,
  pinned = false,
  onPin,
  onRename,
  open: openProp,
  onOpenChange,
}: ThreadRowMenuProps) {
  const { t } = useTranslation();
  const [ownOpen, setOwnOpen] = useState(false);
  const open = openProp ?? ownOpen;
  const setOpen = (next: boolean) => { if (onOpenChange) onOpenChange(next); else setOwnOpen(next); };
  const [picking, setPicking] = useState(false);

  const close = () => {
    setOpen(false);
    setPicking(false);
  };

  // Two fixes, one cause each:
  //  · the menu was `absolute` inside the thread list's `overflow-y-auto`, so
  //    the BOTTOM row's menu was clipped — AnchoredPortal takes it out of that
  //    ancestor and flips it up near the viewport edge;
  //  · dismissal was a `fixed inset-0` backdrop, i.e. implemented as LAYOUT.
  //    Measured before replacing it: clicking the backdrop closed the menu,
  //    clicking anywhere else did not, and Escape did nothing at all.
  const { anchorRef, floatingRef } = useDismissable<HTMLSpanElement, HTMLDivElement>(open, close);
  // Keyboard: focus into the menu on open (and into the project list when it replaces it), arrows between
  // items, focus back on ⋯ when it closes.
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const onMenuKeyDown = useMenuKeyboard(open, triggerRef, menuRef, picking);

  const itemClass =
    "w-full flex items-center gap-2 px-2.5 py-1.5 rounded-md text-[11px] font-sans text-left text-muted-foreground hover:text-foreground hover:bg-foreground/[0.04] transition-all";

  return (
    <span ref={anchorRef} className="relative inline-flex">
      <button
        ref={triggerRef}
        type="button"
        aria-label={t("sidebar.thread_menu")}
        title={t("sidebar.thread_menu")}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(!open);
        }}
        className="opacity-0 group-hover:opacity-100 focus:opacity-100 aria-expanded:opacity-100 w-5 h-5 flex items-center justify-center rounded text-subtle-foreground hover:text-primary-text hover:bg-primary/10 transition-all shrink-0"
        aria-expanded={open}
        aria-haspopup="menu"
      >
        <MoreHorizontal className="w-3.5 h-3.5" />
      </button>

      <AnchoredPortal anchorRef={anchorRef} floatingRef={floatingRef} open={open}>
        <div
          ref={menuRef}
          role="menu"
          onClick={(e) => e.stopPropagation()}
          onKeyDown={onMenuKeyDown}
          className="w-52 bg-surface-raised border border-border-strong rounded-lg shadow-lg p-1"
        >
          {picking && onMove ? (
            <div data-testid="thread-move-list">
              <button type="button" role="menuitem" className={itemClass} onClick={() => setPicking(false)}>
                <ChevronLeft className="w-3.5 h-3.5 shrink-0" /><span>{t("sidebar.moveBack")}</span>
              </button>
              {(projects ?? []).filter((p) => p.id !== projectId).map((p) => (
                <button key={p.id} type="button" role="menuitem" className={itemClass} data-testid={`thread-move-to-${p.id}`}
                  onClick={() => { onMove(threadId, p.id); close(); }}>
                  <Folder className="w-3.5 h-3.5 text-subtle-foreground shrink-0" /><span className="truncate">{p.name}</span>
                </button>
              ))}
              {projectId && (
                <button type="button" role="menuitem" className={itemClass} data-testid="thread-move-out"
                  onClick={() => { onMove(threadId, null); close(); }}>
                  <FolderMinus className="w-3.5 h-3.5 text-subtle-foreground shrink-0" /><span>{t("sidebar.moveOut")}</span>
                </button>
              )}
            </div>
          ) : (
              <>
                {onRename && (
                  <button type="button" role="menuitem" className={itemClass} data-testid="thread-rename"
                    onClick={() => { close(); onRename(threadId); }}>
                    <Pencil className="w-3.5 h-3.5 text-subtle-foreground shrink-0" /><span>{t("sidebar.rename")}</span>
                  </button>
                )}
                {onPin && (
                  <button type="button" role="menuitem" className={itemClass} data-testid="thread-pin"
                    onClick={() => { onPin(threadId, !pinned); close(); }}>
                    {pinned ? <PinOff className="w-3.5 h-3.5 text-subtle-foreground shrink-0" /> : <Pin className="w-3.5 h-3.5 text-subtle-foreground shrink-0" />}
                    <span>{t(pinned ? "sidebar.unpin" : "sidebar.pin")}</span>
                  </button>
                )}
                {onMove && ((projects?.length ?? 0) > 0 || projectId) && (
                  <button type="button" role="menuitem" className={itemClass} data-testid="thread-move"
                    onClick={() => setPicking(true)}>
                    <FolderInput className="w-3.5 h-3.5 text-subtle-foreground shrink-0" />
                    <span>{t("sidebar.moveToProject")}</span>
                  </button>
                )}
                {archived ? (
                  <button
                    type="button"
                    role="menuitem"
                    className={itemClass}
                    onClick={() => {
                      onUnarchive?.(threadId);
                      close();
                    }}
                  >
                    <ArchiveRestore className="w-3.5 h-3.5 text-subtle-foreground shrink-0" />
                    <span>{t("sidebar.unarchive")}</span>
                  </button>
                ) : onArchive ? (
                  <button
                    type="button"
                    role="menuitem"
                    className={itemClass}
                    onClick={() => {
                      onArchive(threadId);
                      close();
                    }}
                  >
                    <Archive className="w-3.5 h-3.5 text-subtle-foreground shrink-0" />
                    <span>{t("sidebar.archive")}</span>
                  </button>
                ) : null}

                <button
                  type="button"
                  role="menuitem"
                  className="w-full flex items-center gap-2 px-2.5 py-1.5 rounded-md text-[11px] font-sans text-left text-danger hover:bg-danger/10 transition-all"
                  onClick={() => {
                    // 0.1.55: the one confirm sheet (it was an inline box inside this menu).
                    close();
                    if (!confirmDelete) { onDelete(threadId); return; }
                    void confirmSheet({ title: t("confirm.conversationTitle"), body: t("confirm.conversationBody"),
                      action: t("confirm.delete") }).then((ok) => { if (ok) onDelete(threadId); });
                  }}
                >
                  <Trash2 className="w-3.5 h-3.5 shrink-0" />
                  <span>{t("sidebar.delete")}</span>
                </button>
              </>
          )}
        </div>
      </AnchoredPortal>
    </span>
  );
}
