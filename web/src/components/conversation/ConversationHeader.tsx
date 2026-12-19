// ConversationHeader — the conversation's line in the top bar: the green status dot and its title, which renames
// the conversation on click. The title never wraps (one line, ellipsis, at least ~4em).
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import RenameInput from "../RenameInput";

export default function ConversationHeader({ title, onRename }: {
  title: string;
  /** Absent for a conversation that cannot be renamed (a temporary one). */
  onRename?: (title: string) => void;
}) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const titleRef = useRef<HTMLButtonElement>(null);
  return <div data-testid="conversation-header" className="min-w-0 flex-1">
    <div className="flex h-9 min-w-0 items-center gap-1.5">
      {/* The dot IS the "active session workspace" label — it was
          three words of chrome saying what a green dot already says. */}
      <span data-testid="conversation-status-dot" className="w-2 h-2 rounded-full bg-success shrink-0"></span>
      {editing && onRename
        ? <RenameInput value={title} testId="header-rename-input" onRename={onRename}
            className="max-w-[420px] text-[13px] font-semibold"
            onClose={(byKey) => { setEditing(false); if (byKey) setTimeout(() => titleRef.current?.focus()); }} />
        : onRename
          ? <button ref={titleRef} type="button" data-testid="header-title" title={t("sidebar.renameHint", { title })}
              onClick={() => setEditing(true)}
              className="min-w-[4em] shrink truncate rounded-md px-1.5 py-0.5 text-left text-[13px] font-semibold text-foreground hover:bg-foreground/5">
              {title}</button>
          : <span data-testid="header-title" title={title} className="min-w-[4em] shrink truncate px-1.5 text-[13px] font-semibold text-foreground">{title}</span>}
    </div>
  </div>;
}
