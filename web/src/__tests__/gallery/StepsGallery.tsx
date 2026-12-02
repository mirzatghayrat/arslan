import { useEffect } from "react";
import i18n from "../../i18n";
import ProcessList from "../../components/reply/ProcessList";
import type { ProcessEntry } from "../../lib/process";

/**
 * Dev-only gallery of a reply's step list (v0.1.66, the mock the user approved on 2026-12-02), sample content (kept
 * under __tests__/: never shipped): `npm run dev`, then /#steps-gallery (`&dark` for the dark theme, `&en` for English).
 * Not reachable in a production build (main.tsx gates it on import.meta.env.DEV).
 */
const ENTRIES: ProcessEntry[] = [
  { kind: "note", text: "我先看一下项目结构和算合计的代码。", status: "ok" },
  { kind: "tool", tool: "list_dir", status: "ok", argsSummary: '{"path": "tally"}', detail: { view: "file", path: "tally", entries: 6 } },
  { kind: "tool", tool: "read_file", status: "ok", argsSummary: '{"path": "tally/report.py"}', detail: { view: "file", path: "tally/report.py", chars: 1480 } },
  { kind: "tool", tool: "read_file", status: "ok", argsSummary: '{"path": "tests/test_report.py"}', detail: { view: "file", path: "tests/test_report.py", chars: 920 } },
  { kind: "tool", tool: "search_files", status: "ok", argsSummary: '{"query": "def total"}', detail: { view: "find", query: "def total", count: 2 } },
  { kind: "note", text: "合计把表头那一行也算进去了，出错时还悄悄返回了上周的缓存值。先跑测试确认。", status: "ok" },
  { kind: "tool", tool: "run_command", status: "error", argsSummary: '{"command": "python3 -m pytest tests/test_report.py -q", "why": "跑测试确认合计的问题"}',
    detail: { view: "command", command: "python3 -m pytest tests/test_report.py -q", exit_code: 1, why: "跑测试确认合计的问题",
      purpose: { key: "run", params: { program: "python3" } },
      head: { lines: ["F...........", "FAILED tests/test_report.py::test_total - assert 65 == 49", "1 failed, 11 passed in 0.41s"], more: 38 } } },
  { kind: "tool", tool: "edit_file", status: "ok", argsSummary: '{"path": "tally/report.py"}', detail: { view: "edit", path: "tally/report.py",
    diff: { numbered: true, added: 1, removed: 4, more: 0, lines: [
      [" ", 12, 12, "def total(rows):"], ["-", 13, null, "    try:"], ["-", 14, null, "        return sum(int(r[1]) for r in rows[0:])"],
      ["-", 15, null, "    except ValueError:"], ["-", 16, null, "        return _cached_total()"],
      ["+", null, 13, "    return sum(int(r[1] or 0) for r in rows[1:])"]] } } },
  { kind: "tool", tool: "run_command", status: "ok", argsSummary: '{"command": "python3 -m pytest tests/test_report.py -q", "why": "再跑一遍测试"}',
    detail: { view: "command", command: "python3 -m pytest tests/test_report.py -q", exit_code: 0, why: "再跑一遍测试",
      head: { lines: ["............", "12 passed in 0.38s"], more: 0 } } },
  { kind: "tool", tool: "run_command", status: "ok", argsSummary: '{"command": "python3 - <<\'EOF\'\\nimport csv\\nrows = list(csv.reader(open(\\"week.csv\\")))[1:]\\nprint([r[0] for r in rows if not r[1].str',
    detail: { view: "command", command: "python3 - <<'EOF'\nimport csv\nrows = list(csv.reader(open(\"week.csv\")))[1:]\nprint([r[0] for r in rows if not r[1].strip()])\nEOF",
      exit_code: 0, head: { lines: ["['staples-2', 'glue']"], more: 0 } } },
  { kind: "tool", tool: "run_command", status: "ok", argsSummary: '{"command": "python3 -m tally week.csv --all", "why": "生成完整周报"}',
    detail: { view: "command", command: "python3 -m tally week.csv --all", exit_code: 0, why: "生成完整周报",
      head: { lines: ["item,qty,total", "pens,12,12", "pads,7,19", "clips,30,49", "staples,4,53"], more: 116 } } },
];

type S = "pending" | "in_progress" | "done";
const PLAN_TEXT = ["看项目结构和算合计的代码", "跑测试，确认问题在哪", "修改 report.py", "再跑测试，生成周报核对"];
const plan = (...s: S[]): ProcessEntry => ({ kind: "tool", tool: "update_plan", status: "ok",
  plan: PLAN_TEXT.map((text, i) => ({ text, status: s[i] })) });
/** `&plan`: the same turn with Arslan's checklist (the plan card), stopped while item 3 is in progress. */
const PLAN_ENTRIES: ProcessEntry[] = [
  { kind: "note", text: "好，我分四步来：", status: "ok" },
  plan("in_progress", "pending", "pending", "pending"), ...ENTRIES.slice(1, 5),
  plan("done", "in_progress", "pending", "pending"), ...ENTRIES.slice(5, 7),
  plan("done", "done", "in_progress", "pending"), ENTRIES[7],
];

export default function StepsGallery() {
  useEffect(() => { void i18n.changeLanguage(location.hash.includes("&en") ? "en" : "zh"); }, []);
  return (
    <div className="min-h-screen bg-background p-8 font-sans text-foreground">
      <div className="mx-auto flex max-w-2xl flex-col gap-3">
        <div className="self-end rounded-xl bg-foreground/[0.06] px-3 py-2 text-[14px]">周报的合计数不对，帮我查一下 tally 项目，顺手修好。</div>
        <ProcessList live={location.hash.includes("&plan") ? PLAN_ENTRIES : ENTRIES} />
        <p className="text-[14px]">改好了：合计之前把表头算了进去，并且出错时悄悄返回了旧值。现在从第 1 行开始累加，出错会直接报出来。测试 12 个全部通过。</p>
      </div>
    </div>
  );
}
