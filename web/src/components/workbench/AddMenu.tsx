import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Folder, MessageCircle, Plus } from "lucide-react";
import { useDismissable } from "../../hooks/useDismissable";
import { useWorkbench } from "../../stores/workbenchStore";

/** "+": what can be opened beside the conversation. A side chat is not offered where none can be made (`onSide` missing). `folder` is what the working folder is called.
 *  No browser (the owner, 2026-12-27): the one of still pictures has no way in, until a real one takes its place. */
export default function AddMenu({ folder, onSide, starting }: { folder: string; onSide?: () => void; starting: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const { anchorRef, floatingRef } = useDismissable<HTMLButtonElement, HTMLDivElement>(open, () => setOpen(false));
  const show = useWorkbench((s) => s.show);
  const items = [
    ...(onSide ? [{ id: "side", Icon: MessageCircle, name: t("sideChat.new"), run: onSide, off: starting }] : []),
    { id: "files", Icon: Folder, name: folder, run: () => show("files") },
  ];
  return <span className="relative">
    <button ref={anchorRef} type="button" aria-label={t("workbench.add")} title={t("workbench.add")} aria-haspopup="menu" aria-expanded={open}
      data-testid="workbench-add" onClick={() => setOpen((v) => !v)} className="rounded-md p-1.5 text-muted-foreground hover:bg-foreground/5"><Plus size={16} /></button>
    {open && <div ref={floatingRef} role="menu" className="absolute right-0 top-full z-40 mt-1 min-w-44 rounded-xl border border-border bg-background p-1 shadow-lg">
      {items.map(({ id, Icon, name, run, off }) => <button key={id} type="button" role="menuitem" disabled={off} data-testid={`workbench-add-${id}`}
        onClick={() => { setOpen(false); run(); }}
        className="flex w-full items-center gap-2.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-foreground/5 disabled:opacity-50">
        <Icon size={15} strokeWidth={1.6} className="text-muted-foreground" aria-hidden />{name}</button>)}
    </div>}
  </span>;
}
