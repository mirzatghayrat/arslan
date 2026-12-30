import type { UnfinishedCommand } from "../api/client.types";
import { useArslanStore } from "../stores/arslanStore";

const NONE: UnfinishedCommand[] = [];

/** v0.1.69 (slow commands, rule 6): a turn's commands that still run or were stopped before they ended: as last sent
 *  while the window is open, else as its history row has them (`stored`). */
export function useUnfinishedCommands(runId: number | null, stored?: UnfinishedCommand[]): UnfinishedCommand[] {
  return useArslanStore((s) => (runId != null ? s.unfinishedCommands[runId] : undefined)) ?? stored ?? NONE;
}
