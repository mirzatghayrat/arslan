import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Globe2, Server, ShieldAlert, Terminal } from "lucide-react";
import { AskCard, CodeBox } from "./kit";
import { useCardLook } from "./kit/cardLook";
import { DeclineNote, Fingerprints, RED_KINDS, ScopeChoice, lineIcon, offeredScopes, scopeToSend } from "./kit/askParts";
import { TOUCHES_MAX, commandRisk, deletePurpose, purposeText, type CommandSummary } from "../lib/commandRisk";
import { Escaped } from "../lib/outsideText";

interface Props {
  callId: string;
  /** Full command as one string, e.g. "git status". */
  pretty: string;
  /** Why it asks, as the server's English line (the terminal rule that matched). SMART-8: the 「风险」 row now says it in
   *  the user's language from `rule`, so the card no longer prints this; the phone still reads it. */
  reason?: string;
  /** Non-empty when the command runs on ANOTHER machine (P3b), as "user@ip". */
  remoteHost?: string;
  /** That machine's host key fingerprints, for the user to compare. */
  fingerprints?: string[];
  /** 0.1.42: a background job is asking. */
  background?: boolean;
  /** 0.1.51 P3: "outside" — leave the sandbox. */
  sandbox?: "outside";
  /** Arslan's one-line reason for the step (the model's words, cleaned by the server). SMART-8: when present it is
   *  the card's purpose, marked as Arslan's; else the purpose is read from the command. */
  why?: string;
  /** The terminal rule the server matched (`rule`), whether the card also asks for the network (`network`), and
   *  whether it would run with no sandbox around it (`unsandboxed`): the 「风险」 row, never the model's words. */
  rule?: string;
  /** Every terminal rule the server matched (#688 review 1, 3): on every command card, the outside and remote
   *  ones too. An older frame has only `rule`. */
  rules?: string[];
  /** What the command is for and what it touches, read by the server from `pretty` (the frame's `summary`,
   *  card_purpose.summarize; on every command frame). */
  summary: CommandSummary;
  /** Why the server could not read it (fetched-code, script-reach, quoting, complex, option-command), when one of its rules is
   *  `unreadable` (#688 review 5). */
  unreadable?: string;
  /** SMART-8: how Allow deletes (trash, protected, permanent, sandboxed), and the targets as written ([] when the
   *  delete can't be read, and the card reads them itself). On the Mac's frame only. */
  deleteMode?: string;
  deleteTargets?: string[];
  /** What a yes opens besides, one line each in the server's words: the folders this command asks to write too, and sites. */
  writeAlso?: string[];
  network?: boolean;
  unsandboxed?: boolean;
  expiresAt?: number | null;
  /** 0.1.61 §A4: the choices a card from the permission layer offers. Every command card carries them
   *  (S4a); a frame without them answers with its first, narrowest choice. */
  options?: string[];
  /** The literal scope "Always" stores (the frame's `always_label`). */
  alwaysLabel?: string;
  /** The frame's permission kind (`perm_kind`). A red kind (money, app_risky, destructive) draws Run red,
   *  as the action card does; a once-only kind offers only the frame's first choice. Absent on an old frame. */
  permKind?: string;
  /** SUB3: a sub-session asks (the frame's `sub_session`). */
  subSession?: boolean;
  /** An answer is on its way: the card is inert (its buttons, its keys and its note). */
  busy?: boolean;
  queue?: import("./kit").AskQueuePosition;
  onOpenContext?: () => void;
  /** A yes, with the choice ticked (none on a frame without choices). */
  onConfirm: (callId: string, scope?: string) => void;
  /** A v2 card's No may carry the user's note. */
  onCancel: (callId: string, note?: string) => void;
}

/**
 * Per-command confirmation (a `propose_run_command` frame), in the 0.1.55 AskCard.
 * The FULL command is shown; only the user's click (or ⌘⏎) runs it.
 *
 * Remote: the machine leads, its fingerprint is shown to compare, and it is answered this time only.
 * Sandbox: the question is about leaving the sandbox, and "In this conversation" lets every command
 * of the conversation out, background tasks' too (S4a). 0.1.61: the card shows the frame's choices
 * and takes a note on No. (S4a deleted the old "remember" tick: every command card carries choices.)
 */
export default function RunCommandCard({ callId, pretty, remoteHost, fingerprints, background,
                                         sandbox, why, rule, rules, summary, unreadable, deleteMode, deleteTargets, network, unsandboxed, writeAlso, expiresAt, options, alwaysLabel,
                                         permKind, subSession, busy, queue, onOpenContext, onConfirm, onCancel }: Props) {
  const { t } = useTranslation();
  // 0.1.66-final D3: in the window's conversation the command sits in its own one-line box (whole when it must be, D7).
  const step = useCardLook().look === "step";
  // 0.1.61 §A4: a card with options offers them (a job's too: the same choices as the window).
  const offered = offeredScopes(options, permKind);
  const v2 = Boolean(offered?.length);
  // Starts on the narrowest choice the card shows: Always is never the default, whatever its place.
  const [scope, setScope] = useState(() => scopeToSend(offered, undefined, alwaysLabel) ?? "");
  const isRemote = Boolean(remoteHost);
  // SMART-8 (the card mock the user OK'd): the purpose first, Arslan's own reason when it gave one, else the server's
  // reading of the command; then what it touches and the risk, read by code; the command itself folded, whole when opened.
  const matched = rules?.length ? rules : rule ? [rule] : [];
  // v0.1.66 (the effect line, plan :419; S1: the leave-sandbox click is the boundary): the card to leave the sandbox
  // leads with what the command does, read by code, and the model's reason follows in the kit's own row for the
  // model's words, never as the title. Every other card keeps SMART-8's order (the 2026-11-07 calibration).
  const outside = sandbox === "outside";
  // v0.1.66 (the user's decision of 2026-12-02): a command already let out of the sandbox (the setting off: the frame's
  // `unsandboxed`) reads the same way, its reason under "Arslan says".
  // So does one that asks to write other folders too (the frame's `write_also`).
  const leadsWithReading = outside || Boolean(unsandboxed) || Boolean(writeAlso?.length);
  // #1080 review: the server always sends a summary, and for a line it can't read that is `run <first word>`. On the
  // card to leave the sandbox such a line says it wasn't read whole. The user's decision (2026-12-02): that card
  // always shows the whole command, never folded, since the click on it is the boundary.
  const notRead = leadsWithReading && matched.includes("unreadable");
  // The user's decision (2026-12-02): a card for a command that runs outside the sandbox (leaving it, or let out
  // already) always shows the whole command; another card keeps SMART-8's fold.
  const unfolded = summary.unsure || leadsWithReading;
  const said = (why ?? "").trim();
  const shownPurpose = notRead && summary.purpose.key === "run" ? { ...summary.purpose, key: "notAllRead" } : summary.purpose;
  const reading = purposeText(t, deletePurpose(shownPurpose, deleteMode)) + (summary.more ? t("runcmd.purpose.more", { count: summary.more }) : "");
  const purpose = leadsWithReading ? reading : said || reading;
  const leadsWithWhy = Boolean(said) && !leadsWithReading;
  // The owner (2026-12-14): no grey "Run x" line under the title on any card; the command itself says what runs. So when
  // Arslan's words are the title, the command is shown whole, never folded (PR 688 review 2: its words are never the only
  // description).
  const whole = unfolded || leadsWithWhy;
  const touched = [...new Set([...(remoteHost ? [remoteHost] : []), ...(deleteTargets?.length ? deleteTargets : summary.touches)])];
  const risk = commandRisk({ rules: matched, unreadable, network, sandbox, remoteHost, unsandboxed, unsure: summary.unsure,
                             deleteMode, writeAlso: Boolean(writeAlso?.length) });
  // D7: a step that cannot be taken back names its button for its action (the owner, 2026-12-14) and lists the action's
  // own targets whole; the machine it runs on is said apart. "Run" only when no action applies.
  const irreversible = step && (risk.level === "irreversible" || permKind === "money");
  // The actions the server's rules name, each once. A delete that goes to the Trash is an action too, but it can be taken back.
  const actions = [...new Set(matched.flatMap((r) => r === "delete-outside" ? ["delete"] : r === "send-mail" || r === "send-message" ? ["send"]
    : r === "publish" ? ["publish"] : r === "git-push" ? ["push"] : r === "upload" ? ["upload"] : []))];
  const deleteFinal = matched.includes("delete-outside") && (deleteMode ? deleteMode === "sandboxed" : true);
  // The button is named for the action only when exactly one action rule matched (and a delete only when the delete itself cannot be
  // undone); several actions, or none, keep the neutral name. Money is "pay".
  const only = actions.length === 1 ? actions[0] : null;
  const actionKey = permKind === "money" && !actions.length ? "pay"
    : only === "delete" ? (deleteFinal ? "delete" : null) : only && only !== "upload" ? only : null;
  // D7's lists: each action's own targets under its own label. The deleted entries are the delete's; what else the command
  // touches is the other action's when there is exactly one other, else listed under the neutral label. Never the machine.
  const deleted = deleteTargets?.length ? deleteTargets.filter((x) => x !== remoteHost) : [];
  const rest = [...new Set(summary.touches)].filter((x) => x !== remoteHost && !deleted.includes(x));
  const others = actions.filter((a) => a !== "delete");
  const lists: { key: string; items: string[] }[] = [
    ...(actions.includes("delete") ? [{ key: "delete", items: deleted.length ? deleted : others.length ? [] : rest }] : []),
    ...(others.length === 1 ? [{ key: others[0], items: rest }] : []),
    ...(others.length !== 1 && (others.length > 1 || !actions.includes("delete")) ? [{ key: "other", items: actions.includes("delete") && !deleted.length ? [] : rest }] : []),
  ].filter((l) => l.items.length);
  const riskText = risk.keys.map(k => t(`runcmd.risk.${k.key}`, k.params)).join(t(step ? "cards.stop" : "kit.riskJoin")) + (step ? t("cards.end") : "");
  // In the conversation a background job is the card's tag and the other machine leads its risk line, so neither is said twice.
  const context = [
    ...(background && !step ? [{ icon: lineIcon(Terminal), text: <span data-testid="runcmd-background">{t("jobs.askingBadge")}</span> }] : []),
    ...(sandbox ? [{ icon: lineIcon(ShieldAlert), text: <span data-testid="runcmd-sandbox-note">
      {t("runcmd.sandboxOutsideNote")}</span> }] : []),
    // The folders and sites a yes opens besides, always whole and in both looks: the click rests on them.
    ...(writeAlso ?? []).map((line) => ({ icon: lineIcon(ShieldAlert),
      text: <span data-testid="runcmd-write-also" className="[overflow-wrap:anywhere]"><Escaped text={line} /></span> })),
    // What the server says of the command and the command itself doesn't show: where a push goes and which CI files it changes, what a
    // click opens, which secret is set. On a card that can't be taken back they are in its lists.
    ...(step && !irreversible ? rest.filter((line) => /\s/.test(line) || !pretty.includes(line)).map((line) => ({ icon: lineIcon(Globe2),
      text: <span data-testid="runcmd-says" className="[overflow-wrap:anywhere]"><Escaped text={line} /></span> })) : []),
    ...(isRemote && !step ? [{ icon: lineIcon(Globe2), text: <span data-testid="runcmd-remote-note">{t("runcmd.remoteWarning")}</span> }] : []),
  ];
  return (
    <AskCard testId="runcmd-card" icon={isRemote ? Server : Terminal} attrs={isRemote ? { "data-remote": "true" } : undefined}
      who={background ? t("jobs.askingBadge") : t("kit.whoArslan")}
      title={<span data-testid="runcmd-purpose"><Escaped text={purpose} /></span>}
      purposeFrom={leadsWithWhy ? "arslan" : "command"}
      said={leadsWithReading && said ? said : undefined} saidTestId="runcmd-why"
      command={step ? pretty : undefined} commandWhole={whole}
      // The owner (2026-12-13): money is D7 as well (red, no rows, Cancel first, no ⌘⏎), the button keeps its name.
      irreversible={permKind === "money" || undefined} touchesLabel=""
      touchesHost={step && remoteHost ? remoteHost : undefined}
      touches={step ? (lists.length ? <span data-testid="runcmd-deletes">{lists.map((l) => <span key={l.key} className="block"
        data-list={l.key}>{t(`kit.step.list.${l.key}`)}{l.items.map(item => <span key={item} className="block"><Escaped text={item} /></span>)}</span>)}
        </span> : null)
        : touched.length ? <span className="flex flex-col gap-0.5">
        {touched.slice(0, TOUCHES_MAX).map(item => <span key={item} className="font-mono text-[12px]"><Escaped text={item} /></span>)}
        {touched.length > TOUCHES_MAX ? <span className="text-muted-foreground">
          {t("kit.touchesMore", { count: touched.length - TOUCHES_MAX })}</span> : null}
      </span> : null}
      riskRow={{ level: risk.level, text: riskText }}
      // #688 review 7: opened, the command is whole (the box scrolls), so no line waits behind a second click. SMART-8
      // (Astra, simplified): a card that uses the network shows the whole command unfolded, since its reading cannot
      // say what it sends.
      folded={whole || step ? undefined
        : { testId: "runcmd-show-command", body: <CodeBox code={pretty} numbered={false} fold={Infinity} /> }}
      detail={((whole && !step) || isRemote) ? <span className="flex flex-col gap-2">
        {whole && !step ? <span data-testid="runcmd-command"><CodeBox code={pretty} numbered={false} fold={Infinity} /></span> : null}
        {isRemote ? <Fingerprints label={t("runcmd.fingerprint")} list={fingerprints ?? []} testId="runcmd-fingerprints" /> : null}
      </span> : null}
      context={context}
      // A command card's "In this conversation" is a grant for its kind of command (the rules it matched: every `rm`, every
      // `git push`), not for this one text — the same set "Always" names (approvals._command_request). It says so.
      // v0.1.66-beta.4 (D2): the card to leave the sandbox is this time only (ONCE_ONLY_KINDS), so it offers no such choice.
      options={v2 ? <ScopeChoice options={offered} value={scope} onChange={setScope} alwaysLabel={alwaysLabel}
        conversationLabel={permKind === "command" ? alwaysLabel : undefined} subSession={subSession} testId="runcmd-scope" />
        : null}
      note={v2 ? <DeclineNote testId="runcmd-note" disabled={busy}
        onDeclineWithNote={(note) => (note ? onCancel(callId, note) : onCancel(callId))} /> : undefined}
      destructive={RED_KINDS.has(permKind ?? "")}
      expiresAt={expiresAt} queue={queue} busy={busy} onOpenContext={onOpenContext}
      allowDisabled={v2 && scopeToSend(offered, scope, alwaysLabel) === undefined}
      allowLabel={irreversible && actionKey ? t(`kit.step.do.${actionKey}`) : isRemote ? t("runcmd.runRemote") : sandbox ? t("runcmd.runOutside") : t("runcmd.run")}
      declineLabel={t("runcmd.cancel")}
      allowTestId="runcmd-run" declineTestId="runcmd-cancel"
      onAllow={() => onConfirm(callId, v2 ? scopeToSend(offered, scope, alwaysLabel) : undefined)}
      onDecline={() => onCancel(callId)} />
  );
}
