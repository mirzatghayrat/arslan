import { useEffect, type ReactNode } from "react";
import i18n from "../../i18n";
import LiveActivity from "../../components/LiveActivity";
import MessageBody from "../../components/MessageBody";
import JobMark from "../../components/JobMark";
import SubStatusIcon from "../../components/SubStatusIcon";
import DotMark from "../../components/kit/DotMark";
import FileCard from "../../components/reply/FileCard";
import FileIcon from "../../components/workbench/FileIcon";
import ProcessList from "../../components/reply/ProcessList";
import ReplyFooter from "../../components/reply/ReplyFooter";
import StepPill from "../../components/reply/StepPill";
import { StepSlotContext } from "../../components/reply/stepSlot";
import type { StoredArtifact, ToolStep } from "../../api/client.types";
import type { ProcessEntry } from "../../lib/process";

/**
 * Dev-only gallery of the v0.1.66 reply area (boards New-4, New-5 variant 4, New-7, Combined-1) with sample steps, for
 * screenshots (kept under __tests__/: never shipped): `npm run dev`, then /#reply-area-gallery (`&dark`, `&en`,
 * `&still` for reduced-motion-like still frames). main.tsx gates it on import.meta.env.DEV.
 */
const now = Date.now();
const s = (tool: string, args: Record<string, unknown>, status: ToolStep["status"], ms = 3000, extra: Partial<ToolStep> = {}): ToolStep =>
  ({ tool, argsSummary: JSON.stringify(args), status, ms, ...extra });
const FIVE: ToolStep[] = [
  s("list_dir", { path: "reports" }, "ok"), s("read_file", { path: "reports/w49.md" }, "ok"),
  s("search_files", { query: "2026-12" }, "ok"), s("write_file", { path: "上周摘要.md" }, "ok", 2000),
];
const cmd = (command: string, status: ProcessEntry["status"], detail: Record<string, unknown> = {}, extra: Partial<ProcessEntry> = {}): ProcessEntry => ({
  kind: "tool", tool: "run_command", status, ms: 1000, argsSummary: JSON.stringify({ command }),
  detail: { view: "command", command, exit_code: status === "ok" ? 0 : 1, ...detail }, ...extra });
const LIST: ProcessEntry[] = [
  { kind: "tool", tool: "read_file", status: "ok", argsSummary: '{"path":"季度报告.md"}', detail: { view: "file", path: "季度报告.md", chars: 4200 } },
  cmd("which pandoc", "ok", { why: "看电脑上有没有 pandoc" }),
  cmd("pandoc 季度报告.md -o 季度报告.pdf", "error", { exit_code: 127, said: "zsh: command not found: pandoc", error: "exit code 127" }),
  { kind: "note", status: "ok", text: "pandoc 没装。系统自带的工具也能导出 PDF，我改用它。" },
  cmd("cupsfilter 季度报告.md > 季度报告.pdf", "ok", { why: "用系统自带的工具导出 PDF" }),
  cmd("ls -l 季度报告.pdf", "ok", { why: "确认「季度报告.pdf」已经生成" }),
  cmd("cp 季度报告.pdf ~/Shared/", "error", { sandbox_denied: true, said: "cp: Operation not permitted" }),
  cmd("cp 季度报告.pdf ~/Shared/", "ok", { why: "在沙盒外复制过去", outside: true }, { waitMs: 8000 }),
  cmd("stat -f %z 季度报告.pdf ~/Shared/季度报告.pdf", "ok", { why: "核对两边的文件大小一样" }),
];

const LONG_REPLY = "季度报告已经导出成 PDF，也复制到了共享文件夹。两边的文件大小一样。";
const LONG_OK = Array.from({ length: 12 }, (_, i) => cmd(`wc -l 第${i + 1}章.md`, "ok"));

function Card({ title, children }: { title: string; children: ReactNode }) {
  return <section className="flex flex-col gap-2" data-shot={title}>
    <div className="text-[11px] font-semibold tracking-wider text-subtle-foreground">{title}</div>
    {children}
  </section>;
}

const TYPESET = `番茄钟网页能用了，做了三处改动。最要紧的是**切到别的标签页也会继续走**，之前会停。做法参考了[这篇说明](https://example.org)。

## 改了什么

1. 计时改成记“什么时候结束”，不再一秒一秒地减
2. 加了休息时间
   - 短的 5 分钟
   - 每四轮一次长的，\`15\` 分钟
3. 结束时响一声

### 三种计时办法比一比

| 办法 | 切走标签页 | 25 分钟差多少 | 代码行数 |
|---|---|---|---|
| 一秒减一次 | 会停 | 312 秒 | 8 |
| 记结束时刻 | 照常走 | 0 秒 | 11 |
| 放到后台线程 | 照常走 | 1 秒 | 46 |

> 你上周说过：“宁可少几个功能，也不要不准。”所以选了第二种。

> [!WARNING]
> 浏览器第一次会问能不能出声。点了不允许，到点就只会变颜色，不会响。

#### 还剩什么

- [x] 计时准不准，跑满 25 分钟试过一次
- [ ] 手机上的样子还没看

---

想自己跑起来，用这一行：

\`\`\`sh
cd tomato && npm run dev
\`\`\`
`;

export default function ReplyAreaGallery() {
  useEffect(() => { void i18n.changeLanguage(location.hash.includes("&en") ? "en" : "zh"); }, []);
  const failedTools = [{ tool: "list_dir", failed: false, sandbox: false }, { tool: "read_file", failed: false, sandbox: false },
    { tool: "run_command", failed: true, sandbox: false }, { tool: "web_search", failed: false, sandbox: false }, { tool: "write_file", failed: false, sandbox: false }];
  return (
    <div className="min-h-screen bg-background p-8 font-sans text-foreground">
      <div className="mx-auto flex max-w-2xl flex-col gap-7">
        <Card title="A3 just started"><LiveActivity steps={[]} startedAt={now - 1000} /></Card>
        <Card title="A1-2 running, 2 lines"><LiveActivity steps={[...FIVE.slice(0, 2), s("search_files", { query: "2026-12" }, "running")]} startedAt={now - 8000} /></Card>
        <Card title="A1-3 a mark for each kind of work">
          {(["read_file", "web_search", "run_command", "write_file", "desktop_click", "recall", "update_plan"] as const).map((tool) =>
            <LiveActivity key={tool} steps={[s(tool, {}, "running")]} startedAt={now - 5000} />)}</Card>
        {([["running", null], ["waiting for a card", now - 12000]] as const).map(([name, since]) =>
          <Card key={name} title={`P plan, ${name}`}><LiveActivity startedAt={now - 9000} waitingSince={since} steps={[
            s("update_plan", {}, "ok", 10, { plan: [{ text: "看完三份周报", status: "done" }, { text: "查一下上周的数字", status: "in_progress" }, { text: "写成一页", status: "pending" }] }),
            s("web_search", { query: "2026-12" }, "running")]} /></Card>)}
        <Card title="M small marks">
          <div className="flex items-start gap-2 text-[12.5px]"><JobMark phase="working" className="mt-0.5" />整理上个月的发票</div>
          <div className="flex items-start gap-2 text-[12.5px]"><JobMark phase="queued" className="mt-0.5" />排队：核对两份名单</div>
          {(["running", "waiting", "done", "stopped"] as const).map((status) =>
            <div key={status} className="flex items-center gap-2 text-[13px]"><SubStatusIcon status={status} />{status}</div>)}
          <div><span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-fill px-2 py-[3px] text-[10px]">
            <DotMark mark="run" size={14} className="text-foreground" /><b>2</b></span></div>
        </Card>
        <Card title="A2 running, overflow fade"><LiveActivity steps={[...FIVE, s("run_command", { command: "wc -l 上周摘要.md" }, "error", 1000),
          s("run_command", { command: "cp a ~/Shared" }, "error", 1000, { sandboxDenied: true }), s("read_file", { path: "上周摘要.md" }, "running")]} startedAt={now - 41000} /></Card>
        <Card title="合1 waiting for a card">
          <StepSlotContext.Provider value={(info) => info.stepKey === "call:9" ? <div className="my-2 rounded-xl border border-border bg-surface p-3 text-[12px] text-muted-foreground">(lane U2 card here)</div> : null}>
            <LiveActivity steps={[...FIVE, s("run_command", { command: "git push origin main" }, "running", 0, { call: 9 })]} startedAt={now - 30000} waitingSince={now - 12000} />
          </StepSlotContext.Provider>
        </Card>
        <Card title="B pill: all done"><div><StepPill summary={{ steps: 5, failed: 0, ms: 41000 }} tools={failedTools.map((t) => ({ ...t, failed: false }))} open={false} onToggle={() => {}} /></div></Card>
        <Card title="B pill: one failed"><div><StepPill summary={{ steps: 5, failed: 1, ms: 41000 }} tools={failedTools} open={false} onToggle={() => {}} /></div></Card>
        <Card title="B pill: sandbox stopped"><div><StepPill summary={{ steps: 5, failed: 1, sandboxed: 1, ms: 41000 }}
          tools={[{ tool: "list_dir", failed: false, sandbox: false }, { tool: "run_command", failed: false, sandbox: true }]} open={false} onToggle={() => {}} /></div></Card>
        <Card title="C opened list"><ProcessList live={LIST} runId={null} /></Card>
        <Card title="D the row under a reply; a click opens a long list in its box"><div className="group/reply">
          <p className="mb-2 text-[14px]">{LONG_REPLY}</p>
          <ReplyFooter latest text={LONG_REPLY} process={{ runId: null, entries: [...LIST, ...LIST.slice(0, 6)],
            summary: { steps: 13, failed: 3, sandboxed: 1, ms: 48000, tools: failedTools, usage: { tokens_in: 1200, tokens_out: 300, tokens_total: 1500,
              estimated: false, usd: 0.01, models: [{ model: "sample-model", provider: "sample" }] } } }} />
        </div></Card>
        <Card title="E a long list that failed at its last step, in a conversation that scrolls">
          <div className="h-[420px] overflow-y-auto" data-testid="gallery-scroll">
            {[0, 1, 2].map((i) => <p key={i} className="mb-4 text-[14px]">{LONG_REPLY}</p>)}
            <ReplyFooter latest text={LONG_REPLY} process={{ runId: null, entries: [...LONG_OK, LIST[2]],
              summary: { steps: 13, failed: 1, ms: 48000, tools: failedTools, usage: null } }} />
            {[0, 1, 2, 3, 4, 5, 6, 7].map((i) => <p key={i} className="mt-4 text-[14px]">{LONG_REPLY}</p>)}
          </div></Card>
        <Card title="T typesetting"><MessageBody hasMessageActions text={TYPESET}
          className="text-foreground font-sans text-[15px] leading-[1.75] [&>*:first-child]:mt-0 [&>*:last-child]:mb-0" /></Card>
        <Card title="files made in a reply"><div className="flex flex-wrap gap-2">
          {["reports/March sales.html", "reports/Prices.xlsx", "Notes.md"].map((title, i) =>
            <FileCard key={title} file={{ run_id: 1, filename: `${i}`, title, bytes: 18000 * (i + 1) } as StoredArtifact} />)}</div></Card>
        <Card title="file icons">{[44, 26, 15, 13].map((size) => <div key={size} className="flex flex-wrap items-center gap-3">
          {["a.html", "a.csv", "a.docx", "a.pdf", "a.md", "a.txt", "a.png", "a.pptx", "a.py", "a.mp3", "a.mp4", "a.zip", "a.psd", "Makefile"].map((name) =>
            <FileIcon key={name} name={name} size={size} />)}<FileIcon name="Reports" folder size={size} /></div>)}</Card>
        {location.hash.includes("&many") && <Card title="three hundred files">{Array.from({ length: 300 }, (_, i) =>
          <div key={i} className="flex items-center gap-2 py-1 text-[13px]"><FileIcon name={["a.html", "a.csv", "a.pdf", "a.md", "a.png", "a.py"][i % 6]!} size={13} />{i}</div>)}</Card>}
      </div>
    </div>
  );
}
