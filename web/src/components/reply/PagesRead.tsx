import { useEffect, useRef, useState, type MouseEvent } from "react";
import { useTranslation } from "react-i18next";
import { ArrowUpRight, ChevronDown } from "lucide-react";
import type { OpenedPage } from "../../api/client.types";
import { isolate } from "../../lib/outsideText";
import { openExternal, shellAvailable } from "../../lib/shell";
import AnchoredPortal from "../AnchoredPortal";
import { toast } from "../kit";
import StepBox from "./StepBox";

/** How long the pointer rests on a page before its whole title and address show. */
const REST_MS = 450;

const PILL = "inline-flex min-h-7 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2 text-[13px]";

/** An address in three parts, so that its host can be shown whole, and stand out in the full address. A host in another
 *  script comes in its ASCII form (`URL`), so that it can't pass for a similar one. */
function parts(url: string): { before: string; host: string; after: string } {
  const { host } = new URL(url);
  const at = url.toLowerCase().indexOf(host);
  return at < 0 ? { before: "", host, after: "" } : { before: url.slice(0, at), host, after: url.slice(at + host.length) };
}

const isWeb = (url: string) => {
  try { return /^https?:$/.test(new URL(url).protocol); } catch { return false; }
};

/** Only web addresses become links, whatever a record holds. */
export const webPages = (pages: OpenedPage[] | undefined) => (pages ?? []).filter((p) => isWeb(p.url));

/** "5 pages read" in the row under a reply, beside its steps: which web pages were opened for it. */
export function PagesPill({ count, open, onToggle, className = PILL }: { count: number; open: boolean; onToggle: () => void; className?: string }) {
  const { t } = useTranslation();
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} data-testid="reply-pages"
      className={`${className} hover:bg-foreground/5 hover:text-foreground ${open ? "bg-foreground/5 text-foreground" : "text-muted-foreground"}`}>
      <span className="tabular-nums">{t("pagesRead.read", { count })}</span>
      <ChevronDown className={`h-3 w-3 shrink-0 text-subtle-foreground transition-transform duration-150 motion-reduce:transition-none ${open ? "rotate-180" : ""}`} aria-hidden />
    </button>
  );
}

/**
 * The pages a reply was made from, in the order they were opened, in the box its steps are read in. The host is always whole:
 * it is what says whose page it is. The title is the page's own words: plain text, isolated, cut to one line; resting on a
 * page or reaching it with the keyboard shows it whole, with the address. A press opens the user's own browser.
 */
export function PagesList({ pages }: { pages: OpenedPage[] }) {
  const { t } = useTranslation();
  const [tip, setTip] = useState<number | null>(null);
  const row = useRef<HTMLElement | null>(null);
  const floating = useRef<HTMLDivElement>(null);
  const timer = useRef(0);
  const over = useRef<number | null>(null);
  const hide = () => { window.clearTimeout(timer.current); over.current = null; setTip(null); };
  const root = useRef<HTMLDivElement>(null);
  // Opened under the last reply it would lie below the edge of the conversation.
  useEffect(() => { root.current?.scrollIntoView?.({ block: "nearest" }); return () => window.clearTimeout(timer.current); }, []);
  const rest = (el: HTMLElement, i: number, wait: number) => {
    hide();
    over.current = i;
    timer.current = window.setTimeout(() => { row.current = el; setTip(i); }, wait);
  };
  const open = async (e: MouseEvent, url: string) => {
    hide();
    if (!shellAvailable()) return;
    // The app's window never goes to a page from outside: the shell opens the browser, https only.
    e.preventDefault();
    if (!await openExternal(url)) toast(t("externalLink.failed"));
  };
  const shown = tip == null ? null : pages[tip];
  const address = shown && parts(shown.url);
  return (
    <div ref={root} className="unfold-in mt-1.5 scroll-mb-4" data-testid="pages-read" onScrollCapture={hide}>
      <StepBox count={pages.length} label={t("pagesRead.list")}
        foot={<p className="px-3.5 pb-2.5 text-[12px] leading-[18px] text-subtle-foreground">{t("pagesRead.note")}</p>}>
        <div className="pages-read"><ul className="pages-list" aria-label={t("pagesRead.list")}>{pages.map((p, i) => {
          const { host, after } = parts(p.url);
          return <li key={p.url}><a href={p.url} target="_blank" rel="noopener noreferrer" className="page-row" data-testid="page-read"
            onClick={(e) => void open(e, p.url)} onMouseLeave={hide}
            // Only a pointer that moved: a list that opens or scrolls under a still one says nothing.
            onMouseMove={(e) => { if ((e.movementX || e.movementY) && over.current !== i) rest(e.currentTarget, i, REST_MS); }}
            onFocus={(e) => { if (e.currentTarget.matches(":focus-visible")) rest(e.currentTarget, i, 0); }} onBlur={hide}>
            <span className="page-host" data-testid="page-host">{host}</span>
            <span className="page-title">
              <span className="truncate" data-testid="page-title">{p.title ? isolate(p.title) : after}</span>
              {p.partial && <span className="shrink-0 text-[12px] text-subtle-foreground" data-testid="page-partial">{t("pagesRead.partial")}</span>}
            </span>
            <ArrowUpRight className="page-go" aria-hidden />
          </a></li>;
        })}</ul></div>
      </StepBox>
      {shown && address && <AnchoredPortal key={tip} open anchorRef={row} floatingRef={floating} align="left" passive>
        <div role="tooltip" data-testid="page-tip"
          className="max-w-[min(440px,calc(100vw-32px))] rounded-[10px] border border-border bg-background px-3 py-2 text-[12px] leading-[18px] shadow-lg [overflow-wrap:anywhere]">
          {shown.title && <div>{isolate(shown.title)}</div>}
          <div className="text-muted-foreground">{address.before}<span className="text-foreground">{address.host}</span>{address.after}</div>
        </div>
      </AnchoredPortal>}
    </div>
  );
}
