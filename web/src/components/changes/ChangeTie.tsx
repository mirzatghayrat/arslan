import { useTranslation } from "react-i18next";

/**
 * v0.1.66 (the user's rule of 2026-12-02, #1094 design v5.1): how a changed path is tied to its turn (server:
 * checkpoints.CERTAIN / INCLUDED). Three groups, kept apart in words:
 * - certain, "certainly written by this turn": `wrote`, `named`, `sent`;
 * - included, "included because it changed where this turn's commands worked": each says where it changed, never that
 *   Arslan changed it;
 * - unrelated, "changed while this turn ran, not tied to it": left unless the user ticks it in the undo box.
 * "Undo this turn" puts back the first two. A run recorded before v0.1.66 has no `by` and lists everything that changed
 * in its folder (`legacy`).
 */
export type ChangeBy = "wrote" | "named" | "sent" | "in_command_folder" | "in_named_folder" | "named_maybe"
  | "extracted" | "made_during" | "move" | "repository" | "in_repository_folder" | "other_run" | "unknown"
  | "unsorted";
export type ChangeGroup = "certain" | "included" | "unrelated";
const CERTAIN: ReadonlySet<string> = new Set(["wrote", "named", "sent"]);
const INCLUDED: ReadonlySet<string> = new Set(["in_command_folder", "in_named_folder", "named_maybe", "extracted",
  "made_during", "move", "repository", "in_repository_folder"]);

/** The path's group: the server's when given, else from `by`. A path with no `by` (a legacy run) counts as certain,
 *  as it did before v0.1.66. */
export function groupOf(p: { by?: ChangeBy; group?: ChangeGroup }): ChangeGroup {
  if (p.group) return p.group;
  if (!p.by || CERTAIN.has(p.by)) return "certain";
  return INCLUDED.has(p.by) ? "included" : "unrelated";
}

/** Undone by default ("Undo this turn"). */
export function isTurns(p: { by?: ChangeBy; group?: ChangeGroup }): boolean {
  return groupOf(p) !== "unrelated";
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
  const [title, note] = group === "certain" ? ["certainH", null] : group === "included" ? ["includedH", "includedNote"]
    : ["notTiedH", "notTiedNote"];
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
