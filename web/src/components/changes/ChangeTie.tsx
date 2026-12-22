import { useTranslation } from "react-i18next";

/**
 * A turn's changes in the groups "Undo this turn" has (server: checkpoints._groups):
 * - certain, "this turn's changes": what it undoes unless the user unticks it;
 * - changed, "changed while this turn ran": what it undoes only if the user ticks it, worded as when it changed, never
 *   who changed it;
 * - new: the new files that aren't as Arslan's file tools left them. An undo leaves them and has no tick for them.
 * A run recorded before v0.1.66 has no `by` and no groups (`legacy`).
 */
export type ChangeBy = "wrote" | "named" | "changed";
export type ChangeGroup = "certain" | "changed" | "new";
const CERTAIN: ReadonlySet<string> = new Set(["wrote", "named"]);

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
  const [title, note] = { certain: ["certainH", null], changed: ["changedH", "changedNote"], new: ["newH", "newNote"] }[group];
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
