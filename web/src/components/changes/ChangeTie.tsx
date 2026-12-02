import { useTranslation } from "react-i18next";

/**
 * v0.1.66 (the user's decision of 2026-12-02): "Undo this turn" puts back everything that changed while the turn ran;
 * the list says how sure it is that the turn wrote each path (server: checkpoints.CERTAIN), in two groups:
 * - certain, "certainly written by this turn": `wrote` (a file tool), `named` (an output a command of the turn named,
 *   during its run), `sent` (attach_file sent a file the turn made);
 * - changed, "changed while this turn ran": everything else, worded as where it changed, never that Arslan changed it.
 * A run recorded before v0.1.66 has no `by` and no groups (`legacy`).
 */
export type ChangeBy = "wrote" | "named" | "sent" | "changed";
export type ChangeGroup = "certain" | "changed";
const CERTAIN: ReadonlySet<string> = new Set(["wrote", "named", "sent"]);

/** The path's group: the server's when given, else from `by`. A path with no `by` (a legacy run) counts as certain. */
export function groupOf(p: { by?: ChangeBy; group?: ChangeGroup }): ChangeGroup {
  if (p.group) return p.group;
  return !p.by || CERTAIN.has(p.by) ? "certain" : "changed";
}

/** The reason beside every path, in a few words. None for a legacy run. */
export function TieChip({ by }: { by?: ChangeBy }) {
  const { t } = useTranslation();
  if (!by) return null;
  return <span className="min-w-0 shrink truncate text-[10.5px] text-subtle-foreground" data-testid="change-by"
    data-by={by}>{t(`workbench.by_${by}`)}</span>;
}

/** Above the first path of each group (none for a legacy run). */
export function GroupHeading({ group }: { group: ChangeGroup }) {
  const { t } = useTranslation();
  const [title, note] = group === "certain" ? ["certainH", null] : ["changedH", "changedNote"];
  return <li className="pt-1.5" data-testid={`changes-group-${group}`}>
    <div className="text-[11.5px] font-medium text-muted-foreground">{t(`workbench.${title}`)}</div>
    {note && <div className="text-[11px] text-subtle-foreground">{t(`workbench.${note}`)}</div>}
  </li>;
}

/** Whether the path at `i` starts a group: the first path, or a group unlike the one before. */
export function startsGroup(paths: { by?: ChangeBy; group?: ChangeGroup }[], i: number): boolean {
  return !!paths[i].by && (i === 0 || groupOf(paths[i - 1]) !== groupOf(paths[i]));
}

/** A run recorded before v0.1.66: its list is everything that changed in the folder while it ran. */
export function LegacyNote() {
  const { t } = useTranslation();
  return <p className="mt-1 text-[11px] text-subtle-foreground" data-testid="changes-legacy">{t("workbench.legacyNote")}</p>;
}
