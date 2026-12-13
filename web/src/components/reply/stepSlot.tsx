import { createContext, useContext, type ReactNode } from "react";

/**
 * v0.1.66 reply area: where a confirmation card is drawn at its step (spec section D, lane U2). Every step row of the
 * running block and of the opened list calls the slot with its key; what the slot returns is drawn under that row,
 * on the line, and the row's dot becomes an amber ring. No provider (the default): nothing is drawn, as before.
 */
export interface StepSlotInfo {
  /** `call:<n>` (Arslan's call serial) or `i:<index among the turn's tool steps>`: lib/stepKinds `stepKeyOf`. */
  stepKey: string;
  tool?: string;
  status: "running" | "ok" | "error";
  where: "live" | "list";
}

export const StepSlotContext = createContext<((info: StepSlotInfo) => ReactNode) | null>(null);

export function useStepSlot(info: StepSlotInfo): ReactNode {
  const slot = useContext(StepSlotContext);
  return slot ? slot(info) ?? null : null;
}
