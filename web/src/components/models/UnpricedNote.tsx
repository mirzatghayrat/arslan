import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { request } from "../../api/client";

/** One server answer per provider and model (GET /settings/model-unpriced); the web keeps no model list. */
const answers = new Map<string, Promise<boolean>>();
export function _resetUnpricedAnswers() { answers.clear(); }
function unpriced(provider: string, model: string): Promise<boolean> {
  const key = `${provider}\n${model}`;
  let p = answers.get(key);
  if (!p) {
    p = Promise.resolve().then(() => request<{ unpriced: boolean }>(
      `/settings/model-unpriced?provider=${encodeURIComponent(provider)}&model=${encodeURIComponent(model)}`))
      .then((r) => r.unpriced === true).catch(() => { answers.delete(key); return false; });
    answers.set(key, p);
  }
  return p;
}

/** A quiet line by a chosen model that has no known price: money doesn't limit its tasks, usage, requests and time still do. */
export default function UnpricedNote({ provider, model, className = "" }: { provider: string; model: string; className?: string }) {
  const { t } = useTranslation();
  const [yes, setYes] = useState(false);
  useEffect(() => {
    let alive = true;
    setYes(false);
    if (provider && model.trim()) void unpriced(provider, model.trim()).then((v) => { if (alive) setYes(v); });
    return () => { alive = false; };
  }, [provider, model]);
  return yes ? <p className={`text-[10.5px] text-subtle-foreground ${className}`} data-testid="model-unpriced">{t("models.unpriced")}</p> : null;
}
