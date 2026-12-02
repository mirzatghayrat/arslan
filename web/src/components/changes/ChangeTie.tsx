import { useTranslation } from "react-i18next";

/**
 * v0.1.66 (the user's decision of 2026-12-02): how a changed path is tied to its turn (server: checkpoints.TURN_LABELS).
 * `wrote` (a file tool wrote it), `named` (a command of the turn that may write named it, while it ran) and `made_here`
 * (made where a command of the turn ran, while it ran) are the turn's: "Undo this turn" puts them back. `other_run` and
 * `unknown` changed while it ran but aren't tied to it: left unless the user picks them. A run recorded before v0.1.66
 * has no `by` and lists everything that changed in its folder (`legacy`).
 */
export type ChangeBy = "wrote" | "named" | "made_here" | "other_run" | "unknown";
const TURN: ReadonlySet<string> = new Set(["wrote", "named", "made_here"]);

/** The turn's own: a path with no `by` (a legacy run) counts, as it did before v0.1.66. */
export function isTurns(p: { by?: ChangeBy }): boolean {
  return !p.by || TURN.has(p.by);
}

/** The evidence beside every path, with how sure it is (the audit's mock of the Changes pane): "written by a file tool ·
 *  certain", "written by this turn's command · likely", "this turn didn't write it". None for a legacy run. */
export function TieChip({ by }: { by?: ChangeBy }) {
  const { t } = useTranslation();
  if (!by) return null;
  return <span className="min-w-0 shrink truncate text-[10.5px] text-subtle-foreground" data-testid="change-by"
    data-by={by}>{t(`workbench.by_${by}`)}</span>;
}

/** Above the first path not tied to the turn. */
export function NotTiedHeading() {
  const { t } = useTranslation();
  return <li className="pt-1.5" data-testid="changes-not-tied">
    <div className="text-[11.5px] font-medium text-muted-foreground">{t("workbench.notTiedH")}</div>
    <div className="text-[11px] text-subtle-foreground">{t("workbench.notTiedNote")}</div>
  </li>;
}

/** A run recorded before v0.1.66: its list is everything that changed in the folder while it ran. */
export function LegacyNote() {
  const { t } = useTranslation();
  return <p className="mt-1 text-[11px] text-subtle-foreground" data-testid="changes-legacy">{t("workbench.legacyNote")}</p>;
}
