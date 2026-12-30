import { useTranslation } from "react-i18next";
import type { TurnFailure } from "../../types";
import { chatTaskErrorKey } from "../companion/errors";
import { Notice } from "../kit";

/** Under a message whose turn ended without its answer: the live view's title and reason (the server reads the
 *  reason off the turn's run). A task code, a restart's too, reads in words, as the live error does. */
export default function TurnFailed({ failure }: { failure: TurnFailure }) {
  const { t } = useTranslation();
  const taskKey = chatTaskErrorKey(failure.reason);
  return (
    <Notice testId="turn-failed" tone={taskKey ? "warn" : "error"} role="status" className="max-w-2xl"
      title={t(failure.outcome === "interrupted" ? "ui.turnInterrupted" : taskKey ? "ui.needsYourCheck" : "ui.turnFailed")}>
      {taskKey ? t(taskKey) : failure.reason && <span className="break-words font-mono text-[12px]">{failure.reason}</span>}
    </Notice>
  );
}
