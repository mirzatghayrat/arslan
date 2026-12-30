import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ArrowUp, CornerUpLeft, Lock, X } from "lucide-react";
import type { SideChat } from "../../api/sideChats";
import { useSideChat, type SideLine } from "../../hooks/useSideChat";
import { noteInput, takeCameIn } from "../../lib/cameIn";
import { composerDrafts, getAttachmentDraft } from "../../lib/composerDrafts";
import { quoteIntoMain, withQuote } from "../../lib/quote";
import { useWorkbench, type SideTab } from "../../stores/workbenchStore";
import { AttachChips, AttachControl, attachedEarlier, attachmentDelivery, attachmentImageBudgetExceeded, attachmentImages, SentAttachments, useComposerAttach } from "../ComposerAttach";
import { ComposerInput } from "../ComposerInput";
import CopyButton from "../CopyButton";
import DotMark from "../kit/DotMark";
import MessageBody from "../MessageBody";
import PastedPictures, { pastedPictures } from "../PastedPictures";
import { PagesList, PagesButton, webPages } from "../reply/PagesRead";
import CutShort from "../reply/CutShort";
import TurnFailed from "../reply/TurnFailed";
import { toast } from "../kit";
import SideCards from "./SideCards";
import { expires } from "../../lib/cardExpiry";

const act = "inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[12px] text-muted-foreground hover:bg-foreground/5 hover:text-foreground";
const REPLY = "text-[14px] leading-[1.7] [&>*:first-child]:mt-0 [&>*:last-child]:mb-0";

/** The quote above an input (SIDE-0's mock): a thin grey rule on the left, three lines at most, a remove button. */
export function QuoteChip({ text, onRemove }: { text: string; onRemove?: () => void }) {
  const { t } = useTranslation();
  return (
    <div data-testid="side-quote" className="flex items-start gap-2 border-l-2 border-border-strong py-0.5 pl-2.5 pr-1 text-[12px] leading-normal text-muted-foreground">
      <span className="line-clamp-3 min-w-0 flex-1 whitespace-pre-line">{text}</span>
      {onRemove && <button type="button" aria-label={t("sideChat.removeQuote")} title={t("sideChat.removeQuote")} onClick={onRemove}
        className="shrink-0 text-subtle-foreground hover:text-foreground"><X size={13} /></button>}
    </div>
  );
}

/** One of the user's messages: what was attached, then the words. */
function UserLine({ line }: { line: SideLine }) {
  const { text, pictures } = pastedPictures(line.text, line.pasted);
  return <div className="ml-auto flex max-w-[88%] flex-col items-end" data-testid="side-user-line">
    <SentAttachments attachments={line.attachments ?? attachedEarlier(line.attached, line.pasted)} />
    <PastedPictures pictures={pictures} />
    {text && <div className="whitespace-pre-line rounded-[18px] bg-fill px-3.5 py-2 text-[14px] leading-[1.6] [overflow-wrap:anywhere]">{text}</div>}
    {line.failed && <TurnFailed failure={line.failed} />}
  </div>;
}

/** One of Arslan's replies, with the web pages opened for it, copy, and the way back to the main conversation. */
function ReplyLine({ line, onBringBack }: { line: SideLine; onBringBack: () => void }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const pages = webPages(line.pages);
  return <div className="group/side min-w-0" data-testid="side-reply">
    <MessageBody text={line.text} className={REPLY} />
    {line.cancelled && <CutShort how={line.cancelled} textCut={line.textCut} />}
    <div className="-ml-1.5 mt-1.5 flex flex-wrap items-center gap-1">
      {pages.length > 0 && <PagesButton count={pages.length} open={open} onToggle={() => setOpen(!open)} className={act} />}
      <CopyButton text={line.text} className={act} />
      <button type="button" className={act} data-testid="side-bring-back" onClick={onBringBack}>
        <CornerUpLeft size={12} aria-hidden />{t("sideChat.bringBack")}</button>
    </div>
    {open && pages.length > 0 && <PagesList pages={pages} />}
  </div>;
}

/**
 * SIDE-2 (v0.1.64): one side chat in the workbench. It reads its conversation up to the branch, read-only (SIDE-1);
 * the quote picked in the main conversation waits in its input until the user sends. "Bring back to main" on a reply
 * is the only way anything reaches the main conversation, and only into its input (card, rule 1). It takes pictures and
 * files as the main composer does (v0.1.69). What is not sent yet, words and files, stays while another tab is shown.
 */
export default function SideChatTab({ chat, covered = false }: { chat: SideChat; /** A file's tab is shown over it. */ covered?: boolean }) {
  const { t } = useTranslation();
  const id = chat.conversation_id as SideTab;
  const quote = useWorkbench((s) => s.sideQuotes[id] ?? null);
  const setSideQuote = useWorkbench((s) => s.setSideQuote);
  const { lines, streaming, busy, send, heard, cards, endKnown, answer, ended, expire, dismissEnded } = useSideChat(id);
  // Whether the person is in this side chat, by the last thing focused or pressed: its card answers to the keyboard only then.
  const root = useRef<HTMLDivElement>(null);
  const [here, setHere] = useState(false);
  useEffect(() => {
    const at = (e: Event) => setHere(e.target instanceof Node && !!root.current?.contains(e.target));
    document.addEventListener("focusin", at);
    document.addEventListener("pointerdown", at, true);
    return () => { document.removeEventListener("focusin", at); document.removeEventListener("pointerdown", at, true); };
  }, []);
  const waiting = cards.length > 0;
  const setSideWaiting = useWorkbench((s) => s.setSideWaiting);
  const until = waiting ? Math.min(...cards.map((c) => expires(c) ?? Infinity)) : null;
  // Not before the server has answered: until then what the panel last heard of it stands.
  useEffect(() => { if (heard) setSideWaiting(id, until, endKnown.current); }, [id, heard, until, setSideWaiting, endKnown]);
  const [value, setText] = useState(() => composerDrafts.get(id) ?? "");
  const setValue = (text: string) => { setText(text); if (text) composerDrafts.set(id, text); else composerDrafts.delete(id); };
  const attach = useComposerAttach(() => {}, false, { allowUrlExtraction: false, draft: getAttachmentDraft(id) });
  const [told, setTold] = useState(false);
  const limits = useId();
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { input.current?.focus(); }, [id]);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [lines.length, streaming, cards.length, ended]);

  const submit = () => {
    const content = withQuote(quote, value);
    if (!content || busy || attach.busy) return;
    if (attachmentImageBudgetExceeded(attach.attachments)) { attach.setError(t("inputs.imageBudget")); return; }
    const { display, sources } = attachmentDelivery(attach.attachments, t);
    // The quote is a text the app put there.
    send(content, takeCameIn(id, quote ? content : value), { display, images: attachmentImages(attach.attachments),
      context: sources.map((s) => s.text).join("\n\n---\n\n") });
    attach.clear({ revokeUrls: false });                          // the sent message still shows them
    setValue("");
    setSideQuote(id, null);
  };
  const bringBack = (text: string) => {
    quoteIntoMain(text, { sideId: id, marked: chat.outside_at_start });
    toast(t("sideChat.broughtBack"));
  };

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="side-chat-tab" ref={root}>
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 pb-5 pt-1">
        {lines.length === 0 && streaming == null
          && <p className="m-auto max-w-[260px] text-center text-[13px] leading-relaxed text-muted-foreground">{t("sideChat.empty")}</p>}
        {lines.map((line) => line.role === "user"
          ? <UserLine key={line.id} line={line} />
          : <ReplyLine key={line.id} line={line} onBringBack={() => bringBack(line.text)} />)}
        {streaming != null && (streaming || !waiting) && <div data-testid="side-streaming">
          {streaming ? <MessageBody text={streaming} streaming className={REPLY} />
            : <span className="flex items-center gap-2 text-[13px] text-muted-foreground"><DotMark mark="think" size={20} className="text-foreground" />{t("sideChat.thinking")}</span>}</div>}
        <SideCards cards={cards} ended={ended} keys={here} covered={covered} answer={answer} expire={expire} dismissEnded={dismissEnded}
          onNote={() => input.current?.focus()} />
        <div ref={end} />
      </div>
      <div className="px-3 pb-3 pt-1">
        {/* What "Read-only" by the input stands for, in full, and that it started marked (the owner, 2026-12-27: one press away). */}
        <div id={limits} hidden={!told} data-testid="side-limits" className="unfold-in space-y-1.5 px-1 pb-2.5 text-[12px] leading-relaxed text-muted-foreground">
          <p>{t("sideChat.scope")}</p>
          {chat.outside_at_start && <p data-testid="side-outside">{t("sideChat.outside")}</p>}
        </div>
        <div className={`composer-box flex flex-col gap-1.5 ${attach.dragActive ? "composer-box--drop" : ""}`} {...attach.dndHandlers}>
          {quote && <QuoteChip text={quote} onRemove={() => setSideQuote(id, null)} />}
          <AttachChips attachments={attach.attachments} onRemove={attach.removeAt} />
          <ComposerInput ref={input} value={value} aria-label={t("sideChat.placeholder")} placeholder={t("sideChat.placeholder")}
            data-testid="side-input" onPaste={attach.onPaste} onChange={(e) => { noteInput(id, value, e); setValue(e.target.value); }} onSend={(e) => { e.preventDefault(); submit(); }}
            className="block w-full resize-none bg-transparent px-1 py-1 text-[14px] leading-relaxed text-foreground placeholder-subtle-foreground focus:outline-none" />
          <div className="composer-row">
            <span className="flex min-w-0 items-center gap-1">
              <AttachControl busy={attach.busy} onPickFiles={attach.addFiles} />
              <button type="button" aria-expanded={told} aria-controls={limits} data-testid="side-read-only" onClick={() => setTold((v) => !v)}
                className="flex h-7 min-w-0 items-center gap-1.5 rounded-lg px-2 text-[12px] text-muted-foreground transition-colors hover:bg-foreground/5 hover:text-foreground aria-expanded:bg-foreground/5 aria-expanded:text-foreground">
                <Lock size={13} className="shrink-0" aria-hidden /><span className="truncate">{t("panelHome.readOnly")}</span></button>
            </span>
            <button type="button" aria-label={t("sideChat.send")} title={t("sideChat.send")} data-testid="side-send" onClick={submit}
              disabled={busy || attach.busy || (!value.trim() && !quote)}
              className="grid h-7 w-7 place-items-center rounded-full bg-foreground text-background hover:opacity-85 disabled:bg-fill disabled:text-muted-foreground disabled:hover:opacity-100">
              <ArrowUp size={14} /></button>
          </div>
          {attach.dragActive && <div className="composer-drop-hint">{t("attach.drop_hint")}</div>}
        </div>
        {attach.error && <div className="attach-error mt-1.5" role="alert">{attach.error}</div>}
      </div>
    </div>
  );
}
