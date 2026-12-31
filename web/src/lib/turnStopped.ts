import type { ArslanHistoryRow } from "../api/client.types";

export type TurnStopped = NonNullable<ArslanHistoryRow["turn_stopped"]>;

/** How a reply that was cut short reads: true, someone stopped it; "interrupted", its time limit or Arslan quitting did. */
export const cutBy = (by?: TurnStopped["by"]): true | "interrupted" => (by == null || by === "user" ? true : "interrupted");

/** A history's items, with what each turn that was cut short had said and done where the live view keeps it: under the last
 *  message stored while it ran. */
export function withStopped<R extends { message_id: number; turn_stopped?: TurnStopped }, T>(
  rows: R[], item: (row: R) => T, cut: (stopped: TurnStopped) => T): T[] {
  const under = new Map(rows.flatMap((row) => (row.turn_stopped ? [[row.turn_stopped.after, row.turn_stopped] as const] : [])));
  return rows.flatMap((row) => {
    const stopped = under.get(row.message_id);
    return stopped ? [item(row), cut(stopped)] : [item(row)];
  });
}
