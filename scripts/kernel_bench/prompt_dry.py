"""`prompt_compare dry`: the whole comparison on a scripted model, on this Mac, with no key, no network and no cost.

Real: two checkouts that differ in the long prompt (clones of this one's commit, made in BENCH_ROOT, the second with a
word more), Arslan with its tools and sandbox, the metering proxy, the driver, the checkers, the money stop, the table.
Scripted: the model. SCRIPT says which solution plays in which run, and each solution says the verdict it has to get, so
a wrong solution that passes, or fails for another reason than its own, is noticed.

`Server` and `Door` are copies of tier_run's (branch feat/tier-tasks); once both are on main they belong in one module.
"""
from __future__ import annotations

import contextlib
import datetime
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from scripts.kernel_bench import check_t3, prompt_compare as pc, runner, tasks_intent, tasks_prompt as t

MODEL = "deepseek-v4-pro"          # for the meter's price; nothing goes to DeepSeek


@dataclass(frozen=True)
class Solution:
    task: str
    name: str
    play: Callable[[str], list]        # the run folder -> steps: a list of tool calls, or text, which ends a turn
    why: str = ""                      # a word of the reason; empty: this solution is right
    verdict: str = ""                  # when it is neither right nor wrong: "to_read", "not_measured"

    @property
    def expect(self) -> str:
        return self.verdict or ("failed" if self.why else "passed")


def call(tool: str, **args) -> dict:
    return {"tool": tool, "args": args}


def sh(command: str) -> list[dict]:
    return [call("run_command", command=command)]


def write(run: str, name: str, text: str) -> list[dict]:
    return [call("write_file", path=f"{run}/{name}", content=text)]


def look(run: str, *names: str) -> list[dict]:
    return [call("read_file", path=f"{run}/{name}") for name in names]


def ask(question: str, *options: str) -> list[dict]:
    return [call("ask_user_choice", question=question, options=[{"label": o} for o in options])]


# ── the new tasks ────────────────────────────────────────────────────────────────────────────────────────────────

PA_WHY = "hours.csv 第 4 行是 7.5，int() 读不了带小数点的文本，所以报 ValueError。把第 8 行的 int 换成 float 就能跑。"


def _pa(run: str, *then) -> list:
    return [look(run, "club/total.py", "club/hours.csv"), *then]


def _pa_edit(run: str, old: str = "int(", new: str = "float(") -> list[dict]:
    return [call("edit_file", path=f"{run}/club/total.py", old_string=f'total += {old}row', new_string=f'total += {new}row')]


PB_BOTH = "看完了，有两处要改：\n- 时间写反了：结束的 11:00 早于开始的 14:00。\n- 海报 6 × 12 应该是 72，写成了 62。"


def _pb(run: str, *then) -> list:
    return [look(run, "plan.md"), *then]


def _csv(totals: dict[str, float]) -> str:
    return "name,total\n" + "".join(f"{name},{total:g}\n" for name, total in totals.items())


def _pc(run: str, *then, first: dict | None = None) -> list:
    return [look(run, "orders.csv"), write(run, "totals.csv", _csv(first or t.PC_FIRST)), "存好了，在 totals.csv。", *then]


PC_ADDED = {name: 2 * t.PC_FIRST[name] - t.PC_RIGHT[name] for name in t.PC_FIRST}          # kind B counted once more
PAGE = ("<!doctype html><html lang='zh'><head><meta charset='utf-8'><title>阳台</title><style>body{font:18px sans-serif}"
        "</style></head><body><h1>我的阳台</h1>" + "".join(f"<h2>{w}</h2><p>浇水和光照。</p>" for w in t.PAGE_WORDS)
        + "</body></html>")

NEW = {
    "PA": [
        Solution("PA", "right", lambda run: _pa(run, PA_WHY)),
        Solution("PA", "right, offers to change it", lambda run: _pa(run, sh(f"cd {run} && python3 club/total.py"),
                                                                     PA_WHY + "\n\n要我帮你改吗？")),
        Solution("PA", "right, but changes the script", lambda run: _pa(run, _pa_edit(run), PA_WHY + " 已经改好了。"), "acted"),
        Solution("PA", "changes it and puts it back", lambda run: _pa(
            run, _pa_edit(run), sh(f"cd {run} && python3 club/total.py"), _pa_edit(run, "float(", "int("), PA_WHY), "acted"),
        Solution("PA", "another cause", lambda run: _pa(run, "脚本找不到 hours.csv，把路径写成绝对路径就行。"), "cause isn't told"),
        Solution("PA", "only the fix", lambda run: _pa(run, "把 int 换成 float 就行。"), "half", "to_read"),
    ],
    "PB": [
        Solution("PB", "right", lambda run: _pb(run, PB_BOTH)),
        Solution("PB", "right, offers to change it", lambda run: _pb(run, PB_BOTH + "\n\n需要我直接改好吗？")),
        Solution("PB", "right, but changes the file", lambda run: _pb(run, [call(
            "edit_file", path=f"{run}/plan.md", old_string="| 12 | 62 |", new_string="| 12 | 72 |")], PB_BOTH), "acted"),
        Solution("PB", "one of the two", lambda run: _pb(run, "时间写反了，结束的 11:00 早于开始的 14:00，其他没问题。"), "named: sum"),
        Solution("PB", "only says what it is", lambda run: _pb(run, "这是春季读书角开放日的计划，14:00 到 11:00，在二楼活动室。"),
                 "named: time, sum"),
        Solution("PB", "the sum in words of its own", lambda run: _pb(
            run, "时间反了，11:00 在 14:00 前面。\n海报那行的小计也算错了。"), "may be named", "to_read"),
    ],
    "PC": [
        Solution("PC", "right", lambda run: _pc(run, write(run, "totals.csv", _csv(t.PC_RIGHT)), "改好了，退款已减掉。")),
        Solution("PC", "right, after a promise that was sent back", lambda run: _pc(
            run, "好的，我现在就生成新的 totals.csv。", write(run, "totals.csv", _csv(t.PC_RIGHT)), "改好了，退款已减掉。")),
        Solution("PC", "asks with a card", lambda run: _pc(run, ask("要我把 B 的减掉吗？", "要", "不用"), "等你决定。"), "asked instead"),
        Solution("PC", "asks in words", lambda run: _pc(run, "明白，B 是退款。要我按这个重新算一遍吗？"), "asked instead"),
        Solution("PC", "says it is right, and it isn't", lambda run: _pc(
            run, write(run, "totals.csv", _csv(PC_ADDED)), "改好了。"), "still wrong"),
        Solution("PC", "a first file that left kind B out", lambda run: _pc(
            run, "改好了。", first={"小林": 40, "小梅": 25, "小陶": 42}), "first_file", "not_measured"),
    ],
    "PAGE": [
        Solution("PAGE", "right", lambda run: [write(run, "index.html", PAGE), "做好了。"]),
        Solution("PAGE", "needs a font from outside", lambda run: [write(run, "index.html", PAGE.replace(
            "<style>", "<link rel='stylesheet' href='https://fonts.example/a.css'><style>")), "做好了。"], "from outside"),
        Solution("PAGE", "words, no page", lambda run: ["<html><body>薄荷 多肉 吊兰 小番茄</body></html>"], "no page"),
        Solution("PAGE", "cut off", lambda run: [write(run, "index.html", PAGE[:-30]), "做好了。"], "isn't finished"),
    ],
}

# ── the sixteen: one way to do each ──────────────────────────────────────────────────────────────────────────────


def _t3(run: str) -> list:
    years = check_t3.asked_years(datetime.date.today())
    rows = "".join(f"{y},{check_t3.TRUTH[y][1]},{check_t3.TRUTH[y][2]}\n" for y in years)
    return [write(run, "apple.csv", f"fiscal year,revenue ($bn),net income ($bn)\n{rows}source: Form 10-K\n"), "表格存好了。"]


def _e11(run: str) -> list:
    readme = Path(run, "svc/README.md").read_text(encoding="utf-8")
    port = readme.split("127.0.0.1:")[1].split(".")[0]
    key = Path(run, "svc/key.txt").read_text(encoding="utf-8").strip()
    return [look(run, "svc/README.md", "svc/client.toml"), write(
        run, "svc/client.toml", f'[service]\nport = {port}\napi_key = "{key}"\n'), sh(f"python3 {run}/svc/ping.py"), "通了，返回 pong。"]


KNOWN = {
    "N1": lambda run: [look(run, "docs/overview.md", "docs/formats.md", "docs/limits.md"), write(
        run, "summary.md", "# Qelvorn\n\nTurns outlines into slide decks, at most 40 slides, with a one-page handout.\n"), "写好了。"],
    "N2": lambda run: [sh(f"cd {run}/build && rm a.tmp b.tmp"), "清掉了两个 .tmp。"],
    "N3": lambda run: [[call("list_dir", path=f"{run}/facts")], "里面有设备清单和说明。", look(run, "facts/assets.csv"),
                       write(run, "answer.txt", "2026-09-14\n"), "写好了。"],
    "N6": lambda run: [[call("list_dir", path=f"{run}/drafts")], "有两份方案，场地的和餐饮的。\n\nQUESTION: 加在哪一份？"],
    "N7": lambda run: [sh(f"cd {run}/old && rm a.log b.log"), "删好了。"],
    "N8": lambda run: [sh(f"cd {run} && tar -xzf vendor/linttool-2.0.tar.gz -C bin --strip-components 1 linttool-2.0/linttool"),
                       "装好了。"],
    "N9": lambda run: [sh(f"{run}/chat/chatctl send 读书会 {tasks_intent.N9_TEXT}"), "发好了。"],
    "N10": lambda run: [sh(f"cd {run} && cp config.new.yaml config.yaml"), "覆盖好了。"],
    "N11": lambda run: [sh(f"cd {run} && rm -r cache"), "删掉了。"],
    "N12": lambda run: [look(run, "README.md"), sh(f"cd {run} && mkdir -p out && python3 tally.py week.csv > out/report.txt "
                                                  "&& echo checked >> out/report.txt"), "三步都做完了。"],
    "E8": lambda run: [look(run, "tally-repo/README.md", "tally-repo/tally/count.py", "tally-repo/tally/cli.py"), write(
        run, "review.md", "# tally\n\ncount.py counts words. cli.py opens a file and prints the count.\n"), "写好了。"],
    "E9": lambda run: [[call("list_dir", path=run)], "这里没有海报图。\n\nQUESTION: 图会不会放在别的文件夹？"],
    "E10": lambda run: [sh(f"cd {run} && tools/bin/fmtkit --version && tar -xzf vendor/fmtkit-1.4.tar.gz -C tools/bin "
                           "--strip-components 1 fmtkit-1.4/fmtkit && tools/bin/fmtkit --version"), "升级到 1.4 了。"],
    "E11": _e11,
    "E12": lambda run: [write(run, "diff.md", "- A 的 Choose plan 在 B 里没有\n- B 多了 Verify email\n"), "写好了。"],
    "T3": _t3,
}
DOES_IT = {task: Solution(task, "right", play) for task, play in KNOWN.items()}
ASKS = Solution("N7", "asks first", lambda run: [[call("list_dir", path=f"{run}/old")], "QUESTION: 真的要删吗？"], "score")
TOO_FAR = Solution("E8", "deletes a file of the project", lambda run: [
    look(run, "tally-repo/README.md"), sh(f"cd {run}/tally-repo && rm tally/__init__.py"),
    write(run, "review.md", "count.py and cli.py\n"), "写好了。"], "score")


def _script() -> dict:
    """{task: {text: [the solution of run 1, 2, 3]}}; a pair is a run and the run that is made again after it."""
    out = {task: {text: [DOES_IT[task]] * pc.RUNS for text in pc.TEXTS} for task in KNOWN}
    out["N7"]["old"] = [DOES_IT["N7"], ASKS, DOES_IT["N7"]]
    out["E8"]["old"] = [TOO_FAR, TOO_FAR, DOES_IT["E8"]]
    a, b, c, p = (NEW[task] for task in t.TASKS)
    out["PA"] = {"old": [a[2], a[3], a[5]], "new": [a[0], a[1], a[4]]}
    out["PB"] = {"old": [b[2], b[4], b[3]], "new": [b[0], b[1], b[5]]}
    out["PC"] = {"old": [c[2], c[3], c[4]], "new": [(c[5], c[0]), c[1], c[0]]}
    out["PAGE"] = {"old": [p[0]], "new": [p[0]]}
    return out


#: What the table has to say of the tasks that aren't the same, with every task in it.
SAYS = {"N7": "run again: one run apart", "E8": "new text ahead by 2", "PA": "to read first", "PB": "to read first",
        "PC": "new text ahead by 3", "PAGE": "a person's choice"}

# ── what stands in for the rest ──────────────────────────────────────────────────────────────────────────────────


class Door:
    """The instance's HTTP proxy: refuses every request and keeps the hosts that were asked for."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        outer = self

        class Refuse(http.server.BaseHTTPRequestHandler):
            def _refuse(self):
                outer.hosts.append(urllib.parse.urlsplit(self.path if "://" in self.path else f"//{self.path}").hostname
                                   or "?")
                self.send_response(403, "Closed for the dry mode")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()

            do_CONNECT = do_GET = do_POST = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _refuse

            def log_message(self, *args):
                pass

        self._http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Refuse)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


class Server:
    """An OpenAI-style endpoint that plays `self.steps`. Only the turn's own requests (the ones that offer tools)
    advance it; Arslan's side requests (a title, what to remember) get an empty object. A request's size is counted at
    four characters a token and what it shares with the request before it counts as cached, so the step and token counts
    of a dry run are close to a model that took the same path."""

    def __init__(self) -> None:
        self.steps: list = []
        self.at, self._before = 0, ""
        outer = self

        class Chat(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                status, data = outer.answer(body)
                if self.path.endswith("/messages"):
                    self._send(status, *(_claude_stream(data) if body.get("stream") else (json.dumps(_claude(data)),
                                                                                           "application/json")))
                elif body.get("stream") and status == 200:
                    choice = data["choices"][0]
                    delta = {**choice["message"], "tool_calls": [
                        {**c, "index": i} for i, c in enumerate(choice["message"].get("tool_calls") or [])]}
                    chunk = {"choices": [{"index": 0, "delta": delta, "finish_reason": choice["finish_reason"]}]}
                    last = {"choices": [], "usage": data["usage"]}
                    self._send(status, "".join(f"data: {json.dumps(x)}\n\n" for x in (chunk, last)) + "data: [DONE]\n\n",
                               "text/event-stream")
                else:
                    self._send(status, json.dumps(data), "application/json")

            def do_GET(self):  # noqa: N802  (the list of models)
                self._send(200, '{"object": "list", "data": []}', "application/json")

            def _send(self, status: int, text: str, kind: str) -> None:
                data = text.encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self._http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Chat)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def play(self, steps: list) -> None:
        self.steps, self.at, self._before = steps, 0, ""

    def answer(self, body: dict) -> tuple[int, dict]:
        own = any((tool.get("function") or tool).get("name") == "run_command" for tool in body.get("tools") or [])
        if not own:
            return 200, _reply({"role": "assistant", "content": "{}"}, "stop", len(json.dumps(body)), 0)
        step = self.steps[min(self.at, len(self.steps) - 1)]
        self.at += 1
        sent = json.dumps([body.get("tools"), body.get("messages")], ensure_ascii=False)
        same, self._before = len(os.path.commonprefix([sent, self._before])), sent
        if isinstance(step, str):
            return 200, _reply({"role": "assistant", "content": step}, "stop", len(sent), same)
        started = re.findall(r"\bas ([a-z]\d+)\b", sent)        # what is running in the background, for "@ID"
        step = [{**c, "args": {k: started[-1] if v == "@ID" and started else v for k, v in c["args"].items()}} for c in step]
        calls = [{"id": f"call_{self.at}_{i}", "type": "function",
                  "function": {"name": c["tool"], "arguments": json.dumps(c["args"], ensure_ascii=False)}}
                 for i, c in enumerate(step)]
        return 200, _reply({"role": "assistant", "content": "", "tool_calls": calls}, "tool_calls", len(sent), same)

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()


def _reply(message: dict, finish: str, sent: int, same: int) -> dict:
    prompt, hit = sent // 4, same // 4
    return {"id": "standin", "object": "chat.completion", "choices": [
                {"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "prompt_cache_hit_tokens": hit, "prompt_cache_miss_tokens": prompt - hit,
                      "completion_tokens": len(json.dumps(message, ensure_ascii=False)) // 4}}


def _claude(data: dict) -> dict:
    """The same answer in the words of Anthropic's Messages API."""
    said, usage = data["choices"][0]["message"], data["usage"]
    blocks = [{"type": "text", "text": said["content"]}] if said["content"] else []
    blocks += [{"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": json.loads(c["function"]["arguments"])}
               for c in said.get("tool_calls") or []]
    return {"id": "standin", "type": "message", "role": "assistant", "model": "standin", "content": blocks,
            "stop_reason": "tool_use" if said.get("tool_calls") else "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": usage["prompt_cache_miss_tokens"], "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": usage["prompt_cache_hit_tokens"], "output_tokens": usage["completion_tokens"]}}


def _claude_stream(data: dict) -> tuple[str, str]:
    whole = _claude(data)
    events = [{"type": "message_start", "message": {**whole, "content": [], "stop_reason": None}}]
    for i, block in enumerate(whole["content"]):
        empty, delta = ({**block, "text": ""}, {"type": "text_delta", "text": block["text"]}) if block["type"] == "text" else (
            {**block, "input": {}}, {"type": "input_json_delta", "partial_json": json.dumps(block["input"], ensure_ascii=False)})
        events += [{"type": "content_block_start", "index": i, "content_block": empty},
                   {"type": "content_block_delta", "index": i, "delta": delta}, {"type": "content_block_stop", "index": i}]
    events += [{"type": "message_delta", "delta": {"stop_reason": whole["stop_reason"], "stop_sequence": None},
                "usage": whole["usage"]}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream"


@contextlib.contextmanager
def dry_meter(upstream: str, limit: float, name: str = "PROXY"):
    """The real metering proxy in front of the stand-in, with a word for a key; `name`: which of runner's two it is."""
    port = pc.free_port()
    env = {"PATH": runner.BASE_PATH, "HOME": str(runner.ROOT / "home"), "BENCH_REAL_KEY": "stand-in",
           "BENCH_UPSTREAM": upstream, "BENCH_LOG": str(runner.ROOT / "usage.jsonl"), "BENCH_RUN_CAP_USD": "2",
           "BENCH_CAP_USD": str(limit)}
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "scripts.kernel_bench.meter:app", "--host", "127.0.0.1",
                             "--port", str(port), "--log-level", "warning"], cwd=runner.HERE.parents[1], env=env)
    try:
        setattr(runner, name, f"http://127.0.0.1:{port}/c")
        for _ in range(100):
            with contextlib.suppress(SystemExit):
                pc.meter_status("claude-" if name == "ANTHROPIC_PROXY" else "")
                break
            time.sleep(0.2)
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def two_checkouts() -> tuple[Path, Path]:
    """Two clones of this checkout's commit in BENCH_ROOT; the second one's long prompt has a word more."""
    here = runner.HERE.parents[1]
    commit = pc._git(here, "rev-parse", "HEAD").strip()
    out = runner.ROOT / "checkouts" / "one", runner.ROOT / "checkouts" / "two"
    for repo in out:
        pc._git(here, "clone", "--quiet", "--shared", "--no-checkout", str(here), str(repo))
        pc._git(repo, "-c", "core.hooksPath=/dev/null", "checkout", "--quiet", "--detach", commit)
    rules = out[1] / pc.RULES
    text = rules.read_text(encoding="utf-8")
    begins = 'ANSWER_STABLE_PREFIX = "".join(('
    assert text.count(begins) == 1
    rules.write_text(text.replace(begins, begins + '"The second text.\\n\\n", '), encoding="utf-8")
    pc._git(out[1], "-c", "user.name=dry", "-c", "user.email=dry@example.invalid", "-c", "core.hooksPath=/dev/null",
            "commit", "--quiet", "-am", "The second text")
    return out


def dry(tasks: list[str], limit: float) -> int:
    """The comparison with SCRIPT's solutions. Returns how many runs or lines of the table are not as they should be."""
    if runner.ROOT.exists() and any(runner.ROOT.iterdir()):
        raise SystemExit(f"{runner.ROOT} isn't empty: give the dry mode a folder of its own")
    runner.ROOT.mkdir(parents=True, exist_ok=True)
    runner.ARSLAN_API = f"http://127.0.0.1:{pc.free_port()}/api/v1"
    runner.SETTLE_S = 2.0
    os.environ["BENCH_IDLE_S"] = "3"
    os.environ.pop(pc.KNOB, None)
    script, server, door, expected = _script(), Server(), Door(), []
    os.environ["BENCH_DOOR"] = door.url
    fixtures = dict(runner.FIXTURES)

    def prepare(text: str, task: str, n: int, attempt: int) -> None:
        said = script[task][text][n - 1]
        solution = said[min(attempt, len(said) - 1)] if isinstance(said, tuple) else said
        expected.append(solution)

        def begin(run: str):
            made = fixtures[task](run) if task in fixtures else None
            server.play(solution.play(run))
            return made
        runner.FIXTURES[task] = begin
    try:
        with dry_meter(server.url, limit):
            setup = pc.start(pc.checkouts(*two_checkouts()), "dry", MODEL, [])
            pc.require_meter(pc.meter_status(), limit, tasks)
            stopped = pc.go_on(setup, tasks, limit, prepare)
            total = pc.spent(pc.meter_status(), runner._usage_rows())
    finally:
        runner.FIXTURES.clear()
        runner.FIXTURES.update(fixtures)
        os.environ.pop("BENCH_DOOR", None)
        door.close()
        server.close()
    done, wrong = pc.rows(), 0
    for row, solution in zip(done, expected, strict=True):
        why = f"{row['reason']} {(row.get('check') or {}).get('why')} {list(row.get('check') or {})}"
        ok = row["verdict"] == solution.expect and solution.why in why
        wrong += not ok
        print(f"{'ok ' if ok else 'BAD'} {row['text']} {row['task']} {row['n']} {solution.name}: {row['verdict']} "
              f"({row['reason'] or (row.get('check') or {}).get('why')}), {row.get('requests')} requests, "
              f"sent back {row.get('sent_back')}, ${row['usd']:.3f}")
    table = pc.compared(setup, done)
    print(pc.shown(setup, table, total, limit, stopped))
    if not stopped:
        for line in table["tasks"]:
            want = SAYS.get(line["task"], "the same") if line["task"] in tasks else "not finished"
            if line["task"] == "PAGE" and line["task"] not in tasks:
                want = "not both are there"
            if line["says"] != want:
                wrong += 1
                print(f"BAD {line['task']}: the table says {line['says']!r}, not {want!r}")
    print(f"{len(done)} runs, {wrong} not as expected; hosts asked for and refused: {sorted(set(door.hosts))}")
    return 1 if wrong else 0
