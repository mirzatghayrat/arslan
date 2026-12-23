/** The moments of one task worth knowing, in order (spec 2.2). A text that isn't given says why; it is never left blank. */
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { ProgressHidden, ProgressMoment, ProgressRunDetail } from "../../api/progress.types";
import { uiDate, uiLocale } from "../../lib/localeFormatting";
import { familyOf, mcpName } from "../../lib/process";
import { fmtUsd } from "../../lib/usageFormat";
import { reasonWords, span, type Words } from "./parts";

/** A card's kind (server/services/permissions.py KINDS) in words; one this page doesn't know asks "for your permission". */
const ASKS: Record<string, string> = {
  command: "command", opaque: "command", outside: "outside", folder: "folder", workspace_write: "write", send: "send", destructive: "destructive",
  system: "system", screen: "screen", app: "app", app_risky: "app", app_data: "app_data", money: "money", shortcut: "shortcut", site: "site", network: "network",
  mcp_tool: "mcp_tool", capability: "capability", schedule: "schedule", remote: "remote", git_config: "git", git_refused: "git", run_later: "run_later",
};
const FAILS: Record<string, string> = { read: "read", search: "search", web: "web", write: "write", command: "command", code: "command", hands: "hands", mcp: "mcp" };
const SCOPES = ["once", "task", "conversation", "always"];

type Look = "plain" | "ring" | "bad";
interface Said { title: string; look?: Look; body?: ReactNode[] }

export default function Moments({ run, w }: { run: ProgressRunDetail; w: Words }) {
  const { i18n } = useTranslation();
  const locale = uiLocale(i18n.language);
  const clock = (at: string) => uiDate(at).toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  const active = run.state === "running" || run.state === "waiting";
  const rows: { at: string; said: Said }[] = run.moments.map((moment) => ({ at: clock(moment.at), said: words(moment, w, locale) }));
  if (active) rows.push({ at: "", said: { title: `${w("now")}${w("comma")}${w(`state_${run.state}`)}`, look: "ring" } });
  return (
    <>
      <ol data-testid="progress-moments" className="grid grid-cols-[max-content_9px_minmax(0,1fr)] gap-x-3">
        {rows.map(({ at, said }, i) => (
          <li key={i} className="contents">
            <span className="pb-4 text-right text-[12px] text-muted-foreground">{at}</span>
            <span aria-hidden="true" className="relative">
              {i < rows.length - 1 && <span className="absolute -bottom-1.5 left-1 top-1.5 w-px bg-border" />}
              <span data-look={said.look ?? "plain"} className="absolute left-0 top-1.5 h-[9px] w-[9px] rounded-full" style={dot(said.look)} />
            </span>
            <div className="min-w-0 pb-4">
              <p className="break-words">{said.title}</p>
              {said.body?.filter(Boolean).map((line, n) => <div key={n} className="mt-0.5 break-words text-[12.5px] text-muted-foreground">{line}</div>)}
            </div>
          </li>
        ))}
      </ol>
      {run.moments_total > run.moments.length && <p className="text-[12.5px] text-muted-foreground">{w("momentsCut", { n: run.moments.length, total: run.moments_total })}</p>}
    </>
  );
}

const dot = (look: Look = "plain") => look === "bad" ? { background: "var(--color-danger)" }
  : look === "ring" ? { background: "var(--color-background)", boxShadow: "inset 0 0 0 2px var(--color-foreground)" }
  : { background: "color-mix(in srgb, var(--color-muted-foreground) 58%, var(--color-background))" };

const Exact = ({ children }: { children: string }) => <code className="line-clamp-4 whitespace-pre-wrap break-all font-mono text-[12px]">{children}</code>;
const hiddenWords = (hidden: ProgressHidden, w: Words) => w(`hidden_${hidden ?? "not_available"}`);

function words(moment: ProgressMoment, w: Words, locale: string): Said {
  switch (moment.kind) {
    case "start": return { title: w("m_start") };
    case "end": return { title: w(moment.state === "ended" ? "m_ended" : `state_${moment.state}`), look: moment.state === "failed" ? "bad" : "plain" };
    case "card": {
      const answer = moment.answer === "deny" ? w("no") : moment.answer === "expired" ? w("noAnswer")
        : w(moment.scope && SCOPES.includes(moment.scope) ? `yes_${moment.scope}` : "yes");
      return { title: w(`ask_${ASKS[moment.card_kind] ?? "other"}`), look: "ring", body: [
        moment.about !== null ? <Exact>{moment.about}</Exact> : moment.hidden && hiddenWords(moment.hidden, w), answer,
        moment.wait_ms !== null && moment.wait_ms >= 1000 && w("waited", { time: span(moment.wait_ms, locale) })] };
    }
    case "failure": {
      const family = FAILS[familyOf(moment.tool)] ?? "other";
      const name = moment.tool.startsWith("mcp_") ? mcpName(moment.tool) : moment.tool.replace(/_/g, " ");
      return { title: w(`fail_${family}`, { name }) + (moment.count > 1 ? w("comma") + w("inARow", { count: moment.count }) : ""), look: "bad", body: [
        moment.why !== "error" && w(`how_${moment.why}`),
        moment.text !== null ? <Exact>{moment.text}</Exact> : moment.hidden === "not_available" ? w("noErrorText") : hiddenWords(moment.hidden, w),
        moment.next && w(moment.next.ok ? "nextOk" : "nextFailed")] };
    }
    case "sub_session": case "summary": {
      const why = moment.state === "stopped" || moment.state === "failed" ? reasonWords(moment, w) : null;
      const facts = [w(`state_${moment.state}`), why, moment.kind === "sub_session" && moment.steps !== null && w("subSteps", { count: moment.steps }),
        moment.kind === "sub_session" && !!moment.failed_steps && w("stepsFailed", { count: moment.failed_steps }),
        moment.duration_ms !== null && span(moment.duration_ms, locale), moment.usd !== null ? fmtUsd(moment.usd) : moment.cost === "unknown" && w("costUnknown")];
      return { title: w(moment.kind === "summary" ? "m_summary" : "m_sub"), look: moment.state === "failed" ? "bad" : "plain",
        body: [moment.kind === "sub_session" && (moment.title ?? w("titleHidden")), facts.filter(Boolean).join(w("comma"))] };
    }
    case "memory": return { title: w("m_memory"), body: [
      moment.note ?? (moment.hidden === "secret" ? w("hidden_secret") : moment.hidden && w(`mem_${moment.hidden}`)), moment.local_only && w("mem_local")] };
  }
}
