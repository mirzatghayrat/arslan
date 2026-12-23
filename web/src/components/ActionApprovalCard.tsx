import { Fragment, useState } from "react";
import { AppWindow, CircleQuestionMark, Globe, LockKeyhole, Plug, Terminal, Trash2, TriangleAlert, Zap } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { TrashItem } from "../api/client.types";
import { AskCard, CodeBox, type AskQueuePosition } from "./kit";
import { useCardLook } from "./kit/cardLook";
import { appleScriptRisk } from "../lib/scriptRisk";
import { CONVERSATION_FIRST_KINDS, DeclineNote, RED_KINDS, ScopeChoice, lineIcon, offeredScopes, scopeToSend, scriptRiskLine, scriptSentences, visibleScopes } from "./kit/askParts";

const ICONS: Record<string, typeof Globe> = { browser_site: Globe, mac_shortcut: Zap, mac_script: Terminal,
  desktop_app: AppWindow, desktop_risky: TriangleAlert,
  // HR-2a: a file tool's write into a file another program runs or loads later (once only; the path is the detail).
  run_later: TriangleAlert,
  // SBX-5b: another app's private data (once only): a file tool's one call, or one command run again. The target is
  // the app's name, the detail its path (and the command), folded.
  app_data_file: LockKeyhole, app_data_command: LockKeyhole,
  // The delete tool: one card for its whole list (`items`), once only.
  trash: Trash2 };
/** Kinds whose words are the server's, with an icon of their own on the tile. */
const TILES: Record<string, typeof Globe | undefined> = { mcp_tool: Plug, network: Globe };
const APP_DATA_KINDS = new Set(["app_data_file", "app_data_command"]);
/** The Hands kinds whose card line says what is granted apart from for how long (`hands.grant.<kind>`,
 *  cut from `hands.scope.<kind>`). A Shortcut's line is only its scope, so it has none. */
const GRANTS = new Set(["browser_site", "mac_script", "desktop_app", "desktop_risky"]);

/**
 * 0.1.45 / 0.1.53: a job asks before it acts — browser, Shortcut, AppleScript (every time, shown in
 * full), Mac apps through Arslan Hands (a button that deletes / sends / pays / buys / transfers /
 * submits: every time, named by its real label). 0.1.55: in the AskCard; for AppleScript the
 * risk line is read from the script itself (decision 1), never from a summary.
 * 0.1.61: every card comes from the permission layer (permissions.decide), offers its choices and
 * takes a note on No; a kind this card has no words for reads the frame's own question. A website, a
 * Shortcut and an app are task-first: "for this task", then the conversation, then Always. Looking
 * at an app and acting in it is ONE `desktop_app` card (③Hands moved onto permissions.decide), so
 * there is no `desktop_look` card: a frame of that kind would read as one this card has no words for.
 */
/** Kinds whose frame title the server writes in the user's language (SMART-8: the command's plain purpose; ACM: an MCP
 *  tool's, which says whether its server says it may change or delete things). */
const LOCALIZED_TITLES = new Set(["network", "mcp_tool"]);
/** ACM (P2): the known kinds whose title the server writes in the user's language, naming the step, its target and what
 *  a yes allows (card-purposes.json `card`), by the permission kinds that write it. Such a card heads with the title;
 *  any other (an old frame with no title, a kind the server words otherwise) with the kind's own words. */
const SERVER_HEADINGS: Record<string, readonly string[]> = { desktop_app: ["app"], browser_site: ["site"],
  mac_script: ["app", "app_risky", "opaque", "money"], trash: ["trash"] };

/** The box around an exact text: a hairline in the conversation, a tint elsewhere. */
const useBox = () => (useCardLook().look === "step" ? "rounded-xl border border-border px-3.5 py-2.5" : "rounded-[10px] bg-surface-raised px-3 py-2.5");

/** Every item a yes moves, none folded and no scroll box: its size, its last change, its whole path. Each name in a path keeps its
 *  own writing direction, so none moves the names around it. */
function TrashList({ items }: { items: TrashItem[] }) {
  const { t } = useTranslation();
  const box = useBox();
  return (
    <ul data-testid="action-items" className={`m-0 grid grid-cols-[max-content_max-content_minmax(0,1fr)] gap-x-3.5 gap-y-1.5 ${box} text-[12px] @max-[26rem]:grid-cols-[max-content_minmax(0,1fr)]`}>
      {items.map((item, n) => (
        <li key={n} className="contents">
          <span className="text-right tabular-nums text-foreground @max-[26rem]:text-left">{item.size}</span>
          <span className="tabular-nums text-muted-foreground">{item.date}</span>
          <span className="min-w-0 @max-[26rem]:col-span-2 @max-[26rem]:mb-1.5">
            <span className="block whitespace-pre-wrap font-mono text-foreground [overflow-wrap:anywhere]">
              {item.path.split("/").map((name, i) => <Fragment key={i}>{i > 0 && "/"}<bdi>{name}</bdi></Fragment>)}</span>
            {item.changing && <span className="block text-muted-foreground">{t("hands.trash.changing")}</span>}
            {item.unread && <span className="block text-muted-foreground">{t("hands.trash.unread")}</span>}
          </span>
        </li>))}
    </ul>
  );
}

export default function ActionApprovalCard({ kind, target, detail, expiresAt, options, alwaysLabel, title, why, permKind,
  preselect, serverName, stillAsks, runsCode, items, background, subSession, busy, queue, onOpenContext, onConfirm, onCancel }: {
  kind: string; target: string; detail: string;
  /** SUB3: a sub-session asks (the frame's `sub_session`). */
  subSession?: boolean;
  expiresAt?: number | null;
  /** 0.1.61 §A4: a card from the permission layer — its choices, its literal "Always" scope, its
   *  one-line question (the server's words, used only for a kind this card has no words for), the
   *  model's own reason (`why`: for such a kind it is the question, ahead of the title; for a kind with
   *  words of its own it is shown as "Arslan says") and its permission kind (money, app_risky…). All
   *  absent on an old frame. */
  options?: string[]; alwaysLabel?: string; title?: string; why?: string; permKind?: string; background?: boolean;
  /** The choice the server starts this card on, and the MCP server its words name (frame `preselect`, `server_name`). */
  preselect?: "conversation"; serverName?: string;
  /** The tool that server's yes doesn't cover (`still_asks`), and whether the detail is code a yes runs (`runs_code`). */
  stillAsks?: string; runsCode?: boolean;
  /** The delete tool's list (`items`). */
  items?: TrashItem[];
  /** An answer is on its way: the card is inert (its buttons, its keys and its note). */
  busy?: boolean;
  queue?: AskQueuePosition; onOpenContext?: () => void;
  /** A yes answers with the scope chosen (none when the card shows none it may send). */
  onConfirm: (scope?: string) => void;
  /** A No may carry the user's note. */
  onCancel: (note?: string) => void;
}) {
  const { t } = useTranslation();
  const step = useCardLook().look === "step";
  const box = useBox();
  // Own keys only: a kind named "constructor" or "toString" is a kind this card has no words for.
  // (Object.hasOwn needs WebKit 15.4; the app still runs on macOS 11.)
  const known = Object.prototype.hasOwnProperty.call(ICONS, kind);
  const Icon = known ? ICONS[kind] : CircleQuestionMark;
  const tile = Object.prototype.hasOwnProperty.call(TILES, kind) ? TILES[kind] : Icon;
  const script = kind === "mac_script";
  // In the conversation the card names the script's lines that do something: those must have been on screen before a yes.
  const named = script && step ? appleScriptRisk(detail)?.found : undefined;
  const offered = offeredScopes(options, permKind);
  // Starts on the first choice the card shows: Always is never the default, whatever its place. An MCP tool's card
  // starts on "In this conversation" when it offers it (S1); a destructive one's where the server lists that first
  // (Full access) or says so (`preselect`).
  const [scope, setScope] = useState(() => scopeToSend(
    offered, permKind && CONVERSATION_FIRST_KINDS.has(permKind) ? "conversation" : preselect, alwaysLabel) ?? "");
  // A scope sentence ("for this task only") would contradict a choice shown below it.
  const choice = visibleScopes(offered, alwaysLabel).length > 1;
  // The kind's own line says what is granted and for how long. With a choice to pick, only the first is
  // left to say; a kind with nothing but a scope sentence says nothing.
  const grantLine = !known ? null : !choice ? t(`hands.scope.${kind}`) : GRANTS.has(kind) ? t(`hands.grant.${kind}`) : null;
  // The question for a kind this card has no words for (§A4): the model's own line when it gave one — it writes in
  // the person's language — else the frame's title, which is the server's English (plan R11: localised in PR 8);
  // a bare target is not words. A known kind keeps its own title, which names what is granted, and shows the model's
  // line as "Arslan says" (the way the command card shows a sandbox why) so it is not lost.
  const modelLine = (why ?? "").trim();
  const frameTitle = (title ?? "").trim();
  // SMART-8 (PR 689's review, item 3): the server writes a network card's title in the user's language, so it is not marked
  // as English.
  const englishTitle = Boolean(frameTitle) && !LOCALIZED_TITLES.has(kind);
  const fromFrame = !known && !modelLine && Boolean(frameTitle);
  // SBX-5b (SMART-8's shape): the purpose first (Arslan's line, else the card's own), then what it touches and the risk,
  // in the card's own words from the server's app name; the path (and command) folded, never cut.
  const appData = APP_DATA_KINDS.has(kind);
  const serverHeading = known && permKind && SERVER_HEADINGS[kind]?.includes(permKind) ? frameTitle : "";
  const heading = appData ? (modelLine || t(`hands.appData.purpose_${kind}`, { app: target }))
    : known ? (serverHeading || t(`hands.title.${kind}`, { target })) : (modelLine || frameTitle || target);
  // The model's line may frame the ask; it is never the only description of it (a prompt-injected model could word a
  // harmless-sounding one). So under it the card says what is being approved in the server's own words: the frame's
  // literal title, else the bare target. Not translated and not marked as the model's. Without a model line the title
  // (or the target) is the heading itself, and is not said twice.
  const subject = known || !modelLine ? "" : (frameTitle || target);
  // ACM (P2): a run-later card's detail is the path and the text written, lines kept as they will be in the file.
  const trash = kind === "trash";
  const detailLine = trash ? <TrashList items={items ?? []} /> : !detail ? null : runsCode
    // Every line, none folded, in the order it runs: right-to-left letters don't reorder the code around them.
    ? <pre data-testid="action-code" dir="ltr" style={{ unicodeBidi: "bidi-override" }}
        className={`m-0 whitespace-pre-wrap break-all ${box} font-mono text-[12px] text-foreground`}>{detail}</pre>
    : kind === "run_later"
    ? <pre data-testid="action-run-later-text" className={`m-0 whitespace-pre-wrap break-all font-mono text-[12px] ${step ? `${box} text-foreground` : "text-muted-foreground"}`}>{detail}</pre>
    : <p className="text-[13px] text-muted-foreground">{detail}</p>;
  // Allow is red for a step that pays or cannot be undone (plan R14: the kit's one RED_KINDS, shared with the command card).
  const serverCard = kind === "mcp_tool" && permKind === "destructive";
  const red = kind === "desktop_risky" || RED_KINDS.has(permKind ?? "");
  const name = <span data-testid="action-title" lang={fromFrame && englishTitle ? "en" : undefined} className="min-w-0 [overflow-wrap:anywhere]">{heading}</span>;
  // What a yes lets happen, or what the data is: under the title in the conversation, a line with a lock elsewhere.
  const lede = appData ? <span data-testid="action-app-data-touches">{t("hands.appData.touches", { app: target })}</span> : grantLine;
  return (
    <AskCard testId="action-card" icon={tile} lede={lede} attrs={{ "data-kind": kind, "data-risky": String(red) }}
      who={background ? t("jobs.askingBadge") : t("kit.whoArslan")}
      title={step ? name : <span className="inline-flex max-w-full items-start gap-2">{lineIcon(Icon)}{name}</span>}
      said={known && modelLine && !appData ? modelLine : null} saidTestId="action-said"
      risk={script ? (step ? scriptSentences : scriptRiskLine)(detail, t) : appData ? t("hands.appData.risk") : null}
      destructive={red} wholeFirst={runsCode || trash || !!named?.length}
      // The owner (2026-12-13): an action card that pays or cannot be undone is D7 in the window's conversation.
      irreversible={red || undefined}
      // The one red card whose yes may last: an MCP server's (the owner, 2026-12-19). Its rows say what that yes covers.
      irreversibleRows={serverCard}
      detail={appData
        ? <details data-testid="action-app-data-path" className="text-[13px] text-muted-foreground">
            <summary className="cursor-pointer">{t(kind === "app_data_command" ? "hands.appData.showCommand" : "hands.appData.showPath")}</summary>
            <pre className="mt-1.5 whitespace-pre-wrap break-all font-mono text-[12px]">{detail}</pre>
          </details>
        : script
        ? <div data-testid="action-script"><CodeBox code={detail} {...(step ? { tint: named }
            : { marks: ["delete", "send", "move", "do shell script", "quit"] })} /></div>
        : subject ? (
          <div className="flex flex-col gap-1.5">
            <p data-testid="action-subject" lang={englishTitle ? "en" : undefined}
              className={`m-0 break-words ${box} text-[15px] font-semibold leading-[1.4] text-foreground`}>{subject}</p>
            {detailLine}
          </div>)
        : detailLine}
      context={appData
        ? [...(step ? [] : [{ icon: lineIcon(LockKeyhole), text: lede }]), { text: t(`hands.appData.once_${kind}`) }]
        : grantLine && !step ? [{ icon: lineIcon(LockKeyhole), text: grantLine }] : []}
      options={<ScopeChoice options={offered} value={scope} onChange={setScope} alwaysLabel={alwaysLabel}
        conversationLabel={permKind === "mcp_tool" ? t("kit.scope.anyToolUse")
          : serverCard && !serverName ? t("kit.scope.anyServerDelete") : undefined}
        conversationServer={serverCard ? serverName : undefined} stillAsks={stillAsks} subSession={subSession}
        testId="action-scope" />}
      note={<DeclineNote testId="action-note" disabled={busy}
        onDeclineWithNote={(note) => (note ? onCancel(note) : onCancel())} />}
      expiresAt={expiresAt} queue={queue} busy={busy} onOpenContext={onOpenContext}
      allowDisabled={scopeToSend(offered, scope, alwaysLabel) === undefined || (trash && !items?.length)}
      allowLabel={appData ? t("hands.appData.allowOnce") : trash ? t("hands.trash.allow") : t("hands.allow")} declineLabel={t("hands.deny")}
      allowTestId="action-allow" declineTestId="action-deny"
      onAllow={() => onConfirm(scopeToSend(offered, scope, alwaysLabel))}
      onDecline={() => onCancel()} />
  );
}
