import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, request, type EraseOutputs } from "../api/client";
import { confirmSheet, toast } from "./kit";

/** What the server tells before an erase (GET /runs/{id}/redact): the work the run started, and what an erase leaves. */
interface Before { started: { ended: number; going: number; older_unknown: boolean }; ssh_history: boolean }
/** How an erase stands. `unknown`: the request broke, so nobody can say; the other three are the server's `outputs`. */
type Outcome = EraseOutputs | "unknown";
type Step = "asking" | "erasing" | Outcome;

/** The question waits this long for the numbers, then asks without them: they help to decide, they never block an erase. */
const LOOK_UP_MS = 5000;

async function lookUp(runId: number): Promise<Before | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const slow = new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), LOOK_UP_MS); });
    const found = await Promise.race([request<Before>(`/runs/${runId}/redact`), slow]);
    const whole = Number.isInteger(found?.started?.ended) && Number.isInteger(found?.started?.going);
    return whole ? found : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function send(runId: number): Promise<Outcome> {
  try {
    const { outputs } = await api.redactRun(runId);
    // Checked, whatever the type says: an answer without it must not read as erased.
    return outputs === "erased" || outputs === "later" || outputs === "failed" ? outputs : "unknown";
  } catch {
    return "unknown";
  }
}

/** The question's lines: only those that apply, and no number the server did not give. */
function Question({ before }: { before: Before | null }) {
  const { t } = useTranslation();
  if (!before) return <>{t("confirm.runBody")}</>;
  const { ended, going, older_unknown } = before.started;
  return (
    <div className="space-y-1.5" data-testid="erase-question">
      <p>{t("eraseRun.own")}</p>
      {ended > 0 && <p>{t("eraseRun.ended", { count: ended })}</p>}
      {going > 0 && <p>{t("eraseRun.going", { count: going })}</p>}
      {older_unknown && <p>{t("eraseRun.olderUnknown")}</p>}
      {before.ssh_history && <p>{t("eraseRun.sshHistory")}</p>}
    </div>
  );
}

/**
 * Erasing a run's details, for both places that offer it: it asks with what the server knows, says it is working, and
 * says how it ended. `onAnswered` reads the run again. The answer of an erase whose run is no longer on screen comes as a
 * toast, so "later" and "failed" are never lost.
 */
export function useEraseRun(runId: number, onAnswered: () => void) {
  const { t } = useTranslation();
  const [steps, setSteps] = useState<Record<number, Step | undefined>>({});
  const shown = useRef<number | null>(runId);
  useEffect(() => { shown.current = runId; return () => { shown.current = null; }; }, [runId]);
  const step = steps[runId];
  const busy = step === "asking" || step === "erasing";

  async function erase() {
    const mark = (next: Step | undefined) => setSteps((all) => ({ ...all, [runId]: next }));
    // Held from the click, so a second click while the question is open does not ask again.
    mark("asking");
    const before = await lookUp(runId);
    if (shown.current !== runId) { mark(undefined); return; }           // another run is on screen: don't ask about this one
    const yes = await confirmSheet({ title: t("confirm.runTitle"), body: <Question before={before} />, action: t("eraseRun.action") });
    if (!yes) { mark(undefined); return; }
    mark("erasing");
    const outcome = await send(runId);
    mark(outcome);
    if (shown.current === runId) onAnswered(); else toast(t(`eraseRun.${outcome}`), { ms: 8000 });
  }

  const outcome = busy ? undefined : step as Outcome | undefined;
  const erasing = step === "erasing";
  return { erase, busy, outcome, erasing, label: erasing ? t("eraseRun.erasing") : t("replay.clear_btn") };
}

/** How the erase stands, in words. Always there, so a screen reader hears it change. */
export function EraseStatus({ outcome, erasing }: Pick<ReturnType<typeof useEraseRun>, "outcome" | "erasing">) {
  const { t } = useTranslation();
  return (
    <p role="status" data-testid="erase-status" className={outcome ? "w-full text-[12px] leading-[18px] text-muted-foreground" : "sr-only"}>
      {outcome ? t(`eraseRun.${outcome}`) : erasing ? t("eraseRun.erasing") : ""}
    </p>
  );
}
