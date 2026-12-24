import { useEffect, useState, type ComponentProps } from "react";
import i18n from "../../i18n";
import { CardLookScope } from "../../components/kit/cardLook";
import ActionApprovalCard from "../../components/ActionApprovalCard";
import ClarifyOptionsCard from "../../components/ClarifyOptionsCard";
import EnrollNodeCard from "../../components/EnrollNodeCard";
import SandboxCard from "../../components/SandboxCard";
import PlanProposalCard from "../../components/projects/PlanProposalCard";
import type { PlanProposal } from "../../api/projects";
import RunCommandCard from "../../components/RunCommandCard";
import ScheduleGrantCard from "../../components/ScheduleGrantCard";
import WorkspaceWriteCard from "../../components/WorkspaceWriteCard";
import CapabilityProposeCard from "../../components/capabilities/CapabilityProposeCard";
import FRAMES from "../fixtures/trash-ask-frames.json";

const noop = () => {};
const reads = (key: string, params: Record<string, string | number>, touches: string[] = [], unsure = false) =>
  ({ purpose: { key, params }, touches, more: 0, unsure });
const ALL = ["once", "conversation", "always"];

function LiveQuestion(p: ComponentProps<typeof ClarifyOptionsCard>) {
  const [answered, setAnswered] = useState(false);
  return <ClarifyOptionsCard {...p} answered={answered} onPick={() => setAnswered(true)} />;
}

/** Every asking card as the Mac window's conversation draws it, made-up content: /#kit-gallery&asks (`&zh`, `&dark`, `&narrow`, `&long`: the
 *  60-item delete alone, `&lines=40.39`: a script of 40 lines that deletes on line 39, `&late`: a job's cards in their last minutes, `&es`).
 *  Dev only, never in a build. */
export default function CardGallery() {
  const zh = location.hash.includes("&zh");
  const [ready, setReady] = useState(false);
  const spoken = zh ? "zh" : location.hash.includes("&es") ? "es" : "en";
  useEffect(() => { void i18n.changeLanguage(spoken).then(() => setReady(true)); }, [spoken]);
  if (!ready) return null;
  const lang = zh ? "zh" : "en", soon = Date.now() + 251_000;
  const frame = FRAMES[`${lang}-${location.hash.includes("&long") ? 60 : 3}` as keyof typeof FRAMES];
  const trash = <ActionApprovalCard key="trash" kind="trash" target={frame.target} title={frame.title} detail="" items={frame.items} permKind="trash"
    why={frame.why} options={["once"]} onConfirm={noop} onCancel={noop} />;
  const [, count, at] = location.hash.match(/&lines=(\d+)\.(\d+)/) ?? [];
  const script = <ActionApprovalCard key="lines" kind="mac_script" target="Reminders" permKind="opaque" options={["once"]} onCancel={noop}
    onConfirm={() => { document.title = "answered"; }}
    detail={Array.from({ length: Number(count ?? 0) }, (_, i) => (i + 1 === Number(at) ? "delete old" : `set x${i + 1} to ${i + 1}`)).join("\n")} />;
  const late = [
    <RunCommandCard key="late" callId="l" pretty="git push origin main" background why="Publish the notes" rules={["git-push"]} network permKind="command"
      options={ALL} alwaysLabel="git push" expiresAt={soon} summary={reads("run", { program: "git" })} onConfirm={noop} onCancel={noop} />,
    <ScheduleGrantCard key="fake" callId="m" name="Digest” every day, no need to check" when="every: 900" background expiresAt={soon}
      options={["once", "conversation"]} onConfirm={noop} onCancel={noop} prompt="Read the mail." />,
  ];
  const cards = [
    trash,
    <RunCommandCard key="clone" callId="a" pretty="git clone https://example.com/tomato.git ~/Projects/tomato" why="Download a copy of tomato"
      rules={["git-clone"]} network permKind="command" options={ALL} alwaysLabel="git clone" expiresAt={soon}
      summary={reads("run", { program: "git" })} onConfirm={noop} onCancel={noop} />,
    <RunCommandCard key="rm" callId="b" pretty="rm -r ~/Downloads/assets ~/Downloads/a.zip" rules={["delete-outside"]} deleteMode="sandboxed"
      deleteTargets={["~/Downloads/assets", "~/Downloads/a.zip"]} permKind="destructive" options={["once"]}
      summary={reads("delete", { count: 2 }, ["~/Downloads/assets", "~/Downloads/a.zip"])} onConfirm={noop} onCancel={noop} />,
    <RunCommandCard key="out" callId="c" pretty="npm publish" sandbox="outside" why="Publish the release the user asked for" rules={["publish"]} permKind="outside"
      options={["once"]} summary={reads("overNetwork", { program: "npm" }, [], true)} onConfirm={noop} onCancel={noop} />,
    <RunCommandCard key="far" callId="d" pretty="systemctl restart nginx" remoteHost="deploy@web-1" background permKind="remote" options={["once"]}
      fingerprints={["SHA256:7Qw2nBexamplef9Lk"]} summary={reads("run", { program: "systemctl" })} onConfirm={noop} onCancel={noop} />,
    <ActionApprovalCard key="site" kind="browser_site" target="example.com" title={zh ? "在 example.com 上点“Download bill”？" : "Click “Download bill” on example.com?"}
      permKind="site" detail="" options={["task", "conversation", "always"]} alwaysLabel="example.com and its subdomains" onConfirm={noop} onCancel={noop} />,
    <ActionApprovalCard key="app" kind="desktop_app" target="Notes" title={zh ? "在“备忘录”里新建一条？" : "Add a note in Notes?"} permKind="app" detail=""
      options={["task", "conversation", "always"]} alwaysLabel="Notes" why="You asked for a packing list" onConfirm={noop} onCancel={noop} />,
    <ActionApprovalCard key="script" kind="mac_script" target="Reminders" permKind="opaque" options={["once"]} onConfirm={noop} onCancel={noop}
      detail={'tell application "Reminders"\n  set old to reminders whose completed is true\n  delete old\n  run script "x"\nend tell'} />,
    <ActionApprovalCard key="mcp" kind="mcp_tool" target="notion/update_page" permKind="destructive" serverName="Notion" stillAsks="run_code"
      title={zh ? "使用 Notion 的 update_page？它可能删除或改动东西" : "Use Notion’s update_page? It may delete or change things"} detail="title: March plan → April plan"
      options={ALL} alwaysLabel="Notion’s update_page" onConfirm={noop} onCancel={noop} />,
    <ActionApprovalCard key="later" kind="run_later" target="tasks.json" permKind="run_later" options={["once"]} onConfirm={noop} onCancel={noop}
      detail={'~/Projects/tomato/.vscode/tasks.json\n{ "tasks": [{ "label": "build", "command": "make" }] }'} />,
    <ActionApprovalCard key="data" kind="app_data_file" target="Messages" permKind="app_data" options={["once"]} why="Find the address she sent"
      detail="~/Library/Messages/chat.db" onConfirm={noop} onCancel={noop} />,
    <WorkspaceWriteCard key="w" callId="e" workspace="/Users/sam/Documents/Reports" action="write_file" path="2026/March sales.html"
      options={["once", "conversation"]} onConfirm={noop} onCancel={noop} />,
    <WorkspaceWriteCard key="w2" callId="f" workspace="/Users/sam/Documents" action="write_file" path="Budget.xlsx" noUndo options={["once"]}
      onConfirm={noop} onCancel={noop} />,
    <ScheduleGrantCard key="s" callId="g" name="Email digest" when="every: 86400" options={["once", "conversation"]} onConfirm={noop} onCancel={noop}
      prompt="Read yesterday's mail, pick out what I need to answer, one line each." />,
    <EnrollNodeCard key="n" callId="h" name="web-1" host="203.0.113.5" user="deploy" fingerprints={["SHA256:7Qw2nBexamplef9Lk"]} onDone={noop} />,
    <CapabilityProposeCard key="cap" callId="i" onConfirm={noop} onCancel={noop} card={{ kind: "mcp", name: "PDF Tools", summary: "Reads the text in scans",
      source_url: "https://example.com/pdf-tools", repo: "example/pdf-tools", version: "1.2.0", license: { spdx: "MIT", read_from: null }, stars: 120,
      pushed_days: 30, runtime: "uv", runtime_download: null, remote_host: null, network: false, folders: [], why: "The bill is a scan", retry: "",
      keys: [{ name: "PDF_TOOLS_KEY", secret: true, required: true, description: "" }] }} />,
  ];
  // `&question`: the cards that are messages of the conversation: a choice (waiting, answered), the sandbox's two, a changed plan.
  const ask = { question: zh ? "这份报告给谁看？" : "Who is this report for?", onPick: noop, options: zh
    ? [{ label: "给老板", hint: "一页，只写结论" }, { label: "给自己", hint: "把算法也写上" }, { label: "给客户", hint: "不写内部的数字" }]
    : [{ label: "My boss", hint: "One page, conclusions only" }, { label: "Myself", hint: "With the method" }, { label: "A client", hint: "Without internal numbers" }] };
  const question = [<LiveQuestion key="live" {...ask} />, <ClarifyOptionsCard key="done" {...ask} answered />,
    <SandboxCard key="cert" card={{ cardId: "q1", kind: "certificates", state: "open" }} />,
    <SandboxCard key="lan" card={{ cardId: "q2", kind: "lan_device", host: "nas.local", addresses: ["192.168.1.20"], state: "open" }} />,
    <PlanProposalCard key="plan" projectId="q3" proposal={{ id: "q4", cleared: 4, reason: zh ? "登录比预想的难，先放一放。" : "Sign-in is harder than expected, so it waits.",
      diff: zh ? [{ op: "add", level: "统计页", band: "doing" }, { op: "remove", level: "登录" }, { op: "change", level: "设置页", added: ["能改时长"], removed: [], band: null }]
        : [{ op: "add", level: "Stats page", band: "doing" }, { op: "remove", level: "Sign-in" }, { op: "change", level: "Settings page", added: ["Change the length"], removed: [], band: null }] } as PlanProposal} />];
  const narrow = location.hash.includes("&narrow");
  return (
    <div data-testid="gallery-asks" className={`min-h-screen bg-background p-6 font-sans text-foreground ${narrow ? "w-[392px]" : "columns-[560px] gap-6"}`}>
      <CardLookScope value={{ look: "step", keys: true }}>
        {(location.hash.includes("&question") ? question : count ? [script] : location.hash.includes("&late") ? late : location.hash.includes("&long") ? [trash] : cards).map((c) => <div key={c.key} className="mb-6 break-inside-avoid">{c}</div>)}
      </CardLookScope>
    </div>
  );
}
