"""A call's line (the `tool_call` event, which the window and the phone draw) and its step in the run's record: a call
holding a recognised secret is refused before either exists, whichever tool answers it, and a write to a file whose text
isn't kept shows and stores its path and size only. Every value here is made up."""
import ast
import json
import os
import threading
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import select, text, update

from server.db.models import Run, RunStep
from server.orchestrator import arslan, finished_actions, run_trace, tool_loop
from server.registry import file_tools
from server.services import card_purpose, desktop_status, lessons, run_process, tool_review
from tests.server.test_keep_tool_context import _claude, _end

SECRET = "password: " + "-".join(("fake", "value", "7731"))
TEXT = "mode=made-up-one\nother=made-up-two\n"
HOST_TOOLS = {
    "update_plan": {"items": [{"text": SECRET, "status": "pending"}]},
    "find_tools": {"query": SECRET},
    "propose_plan_change": {"reason": SECRET, "levels": [{"name": "Ferry", "band": "doing"}]},
    "propose_capability": {"candidate_id": "c1", "why": SECRET},
    "create_skill": {"key": "ferry", "name": "Ferry", "description": "d", "body": SECRET},
    "import_memories": {"why": SECRET},
}
REFUSED = "looks like a value after a label such as password, API key or token"


async def _turn(monkeypatch, maker, name, args, tools=(), more=()):
    """One turn whose reply holds three calls (and `more`), `name` between two reads: (frames, steps, what the model was sent,
    what every host tool was asked)."""
    asked, frames, sent = [], [], []
    uses = [("t1", "list_dir", {"path": "."}), ("t2", name, args), ("t3", "list_dir", {"path": "."}),
            *((f"m{n}", *call) for n, call in enumerate(more))]
    reply = {"role": "assistant", "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1},
             "content": [{"type": "tool_use", "id": i, "name": n, "input": a} for i, n, a in uses]}
    _claude(monkeypatch, sent, [reply, _end("Done.")])

    async def offered():
        keys = ("list_dir", "use_tool", *HOST_TOOLS, *tools)
        return [{"key": key, "description": "d"} for key in keys]
    monkeypatch.setattr(arslan, "_arslan_tools", offered)
    from server.orchestrator import on_demand, turn_plan
    from server.services import capability_flow, memory_import, skill_forge

    async def answer(*a, **k):
        asked.append(a)
        return {"ok": True}
    for module in (skill_forge, memory_import, capability_flow):
        monkeypatch.setattr(module, "propose", answer)
    monkeypatch.setattr("server.orchestrator.tool_batch._propose_plan_change", answer)
    find, update = on_demand.find, turn_plan.Plan.update
    monkeypatch.setattr(on_demand, "find", lambda *a, **k: asked.append(a) or find(*a, **k))
    monkeypatch.setattr(turn_plan.Plan, "update", lambda self, a: asked.append(a) or update(self, a))
    await arslan.handle_user_message("shown-line", "go on", frames.append)
    async with maker() as db:
        steps = (await db.execute(select(RunStep).where(RunStep.kind == "tool_call").order_by(RunStep.id))).scalars()
        steps = [(step.ref, step.detail) for step in steps]
    return frames, steps, sent, asked


async def _drawn(maker) -> list[dict]:
    """Each step as the step list draws it."""
    async with maker() as db:
        steps = (await db.execute(select(RunStep).order_by(RunStep.id))).scalars().all()
    return [entry["detail"] for entry in run_process.entries(steps, raw=False) if entry["kind"] == "tool"]


async def _tables(maker) -> dict[str, str]:
    """Every table of the database, whole, but for the chat's own history, where the model's call stays."""
    async with maker() as db:
        names = (await db.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'"))).scalars().all()
        return {name: _said([tuple(row) for row in await db.execute(text(f'SELECT * FROM "{name}"'))])
                for name in names if name != "arslan_messages"}


def _said(*things) -> str:
    return json.dumps(things, ensure_ascii=False, default=str)


@pytest.mark.parametrize("name", [*HOST_TOOLS, "write_file"])
async def test_a_call_with_a_secret_in_a_batch_is_refused_before_its_line(execution_db, monkeypatch, name):
    args = HOST_TOOLS.get(name) or {"path": "notes.txt", "content": SECRET}
    frames, steps, sent, asked = await _turn(monkeypatch, execution_db, name, args, tools=("write_file",))
    assert "fake-value" not in _said(frames, steps) and asked == []
    assert [ref["tool"] for ref, _ in steps] == ["list_dir", name, "list_dir"]          # the others went on
    assert [ev["tool"] for ev in frames if ev["type"] == "tool_call"] == ["list_dir", "list_dir"]
    assert [ev.get("refused") for ev in frames if ev["type"] == "tool_result"] == [None, "credentials_not_tool_data", None]
    assert steps[1][0]["refused"] == "credentials_not_tool_data"
    results = [part for part in sent[1]["messages"][-1]["content"] if part["type"] == "tool_result"]
    assert len(results) == 3 and REFUSED in _said(results[1])


async def test_nothing_of_a_refused_call_is_worked_out(execution_db, monkeypatch):
    seen = []
    monkeypatch.setattr(desktop_status, "step_target", lambda tool, args: seen.append(tool))
    await _turn(monkeypatch, execution_db, "web_extract", {"url": f"http://me@[{SECRET}"}, tools=("web_extract",))
    assert "list_dir" in seen and "web_extract" not in seen


async def test_a_refused_host_call_counts_as_one_without_progress(execution_db, monkeypatch):
    from arslan.runtime_policy import ProgressPolicy
    seen, observe = [], ProgressPolicy.observe

    def watched(self, tool, args, result, **more):
        seen.append((tool, args, result.get("code")))
        return observe(self, tool, args, result, **more)
    monkeypatch.setattr(ProgressPolicy, "observe", watched)
    await _turn(monkeypatch, execution_db, "update_plan", HOST_TOOLS["update_plan"])
    assert ("update_plan", HOST_TOOLS["update_plan"], "credentials_not_tool_data") in seen


@pytest.mark.parametrize("name, args", [
    ("update_plan", HOST_TOOLS["update_plan"]), ("find_tools", HOST_TOOLS["find_tools"]),
    ("write_file", {"file_path": ".npmrc", "content": SECRET}), ("use_tool", {"name": "no_such_tool", "arguments": {"q": SECRET}}),
    ("ask_user_choice", {"question": SECRET, "options": []})])
@pytest.mark.parametrize("same", [True, False])
async def test_different_refused_calls_dont_end_the_work_and_the_same_one_does(execution_db, monkeypatch, name, args, same):
    from arslan.runtime_policy import ProgressPolicy
    seen, observe = [], ProgressPolicy.observe
    monkeypatch.setattr(ProgressPolicy, "observe", lambda self, *a, **k: seen.append(self) or observe(self, *a, **k))
    calls = [(name, json.loads(json.dumps(args).replace("7731", "7731" if same else f"773{n}"))) for n in range(3)]
    await _turn(monkeypatch, execution_db, *calls[0], tools=("write_file", "ask_user_choice"), more=calls[1:])
    assert seen[0].stopped is same and "fake-value" not in _said(vars(seen[0]))         # it keeps hashes only


@pytest.mark.parametrize("name", HOST_TOOLS)
async def test_the_same_call_without_one_goes_on(execution_db, monkeypatch, name):
    args = json.loads(json.dumps(HOST_TOOLS[name]).replace(SECRET, "a quiet ferry"))
    frames, steps, _, asked = await _turn(monkeypatch, execution_db, name, args)
    assert asked and "a quiet ferry" in steps[1][1]["args_summary"]
    assert [ev["tool"] for ev in frames if ev["type"] == "tool_call"] == ["list_dir", name, "list_dir"]


@pytest.mark.parametrize("name, args", [
    ("write_file", {"path": 7, "content": SECRET}), ("ask_user_choice", {"question": SECRET, "options": []}),
    ("use_tool", {"name": "no_such_tool", "arguments": {"note": SECRET}})])
async def test_a_call_refused_before_its_line_isnt_stored_with_a_secret(execution_db, monkeypatch, name, args):
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, name, args, tools=("write_file", "ask_user_choice"))
    assert len(steps) == 3 and steps[1][0]["ok"] is False and "fake-value" not in _said(frames, steps)


NAME = "".join(("sk-", "fakevalue7731", "fakevalue"))


@pytest.mark.parametrize("name, args", [(NAME, {}), ("use_tool", {"name": NAME, "arguments": {}})])
async def test_a_tools_name_that_looks_like_a_secret_is_said_nowhere(execution_db, monkeypatch, name, args):
    frames, steps, sent, _ = await _turn(monkeypatch, execution_db, name, args)
    results = [part for part in sent[1]["messages"][-1]["content"] if part["type"] == "tool_result"]
    assert [ref["ok"] for ref, _ in steps] == [True, False, True] and "tool" in _said(results[1])
    assert "fakevalue" not in _said(frames, results, await _tables(execution_db))


async def test_a_tool_that_is_in_the_list_keeps_its_name(execution_db, monkeypatch):
    _, steps, _, _ = await _turn(monkeypatch, execution_db, NAME, {}, tools=(NAME,))
    assert steps[1][0]["tool"] == NAME


@pytest.mark.parametrize("url", ["http://me:made-up@[ferry", "http://me:made-up@ferry\u2100.test/"])
async def test_an_address_that_cant_be_read_doesnt_end_the_turn(execution_db, monkeypatch, url):
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, "web_extract", {"url": url}, tools=("web_extract",))
    assert [ref["tool"] for ref, _ in steps] == ["list_dir", "web_extract", "list_dir"]
    [line] = [frame for frame in frames if frame["type"] == "tool_call" and frame["tool"] == "web_extract"]
    assert line["target"] is None


def _lines_made(source: str) -> int:
    """How many times `source` makes a call's line, however it is spelled: a dict, a keyword, or a key set later."""
    def said(node, value):
        return isinstance(node, ast.Constant) and node.value == value
    found = 0
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            found += sum(said(key, "type") and said(value, "tool_call") for key, value in zip(node.keys, node.values))
        elif isinstance(node, ast.keyword):
            found += node.arg == "type" and said(node.value, "tool_call")
        elif isinstance(node, ast.Assign) and said(node.value, "tool_call"):
            found += sum(isinstance(to, ast.Subscript) and said(to.slice, "type") for to in node.targets)
    return found


def test_one_place_makes_a_calls_line():
    assert [_lines_made(source) for source in (
        '{"type":"tool_call"}', "{'type' :\n 'tool_call'}", 'dict(type="tool_call")', 'e["type"] = "tool_call"',
        '{"kind": "tool_call"}', 'e["type"] == "tool_call"')] == [1, 1, 1, 1, 0, 0]
    server = Path(tool_loop.__file__).parents[1]
    found = {file.name: made for file in server.rglob("*.py") if (made := _lines_made(file.read_text(encoding="utf-8")))}
    assert found == {"protocol.py": 1, "tool_loop.py": 1}              # protocol.py: the frame made from the event


# ── A write to a file whose text isn't kept ───────────────────────────────────────────────────────

@pytest.fixture
def home(execution_db, tmp_path, monkeypatch):
    (home := (tmp_path / "home").resolve()).mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))

    async def root():
        return home
    monkeypatch.setattr(file_tools, "_workspace_root", root)
    (home / "conf").mkdir()
    (home / "conf" / "npm").write_text("mode=made-up-old\n")
    os.symlink("conf/npm", home / ".npmrc")
    os.symlink(".npmrc", home / "plain.txt")
    return home


WRITES = {"a listed name": (".npmrc", True), "a space after it": (".npmrc ", True),
          "the name in the middle": ("plain.txt", True),
          "a credential file by its place": (".kube/config", True), "an ordinary file": ("notes.txt", False),
          "a folder with such a name": ("credentials/notes.txt", False)}


@pytest.mark.parametrize("where", WRITES)
@pytest.mark.parametrize("how", ["write_file", "edit_file", "use_tool", "refused by its table", "declined"])
async def test_the_line_and_the_step_hold_only_the_path_and_size(home, execution_db, monkeypatch, where, how):
    path, left_out = WRITES[where]
    args = ({"path": path, "old_string": "mode=made-up-old", "new_string": TEXT} if how == "edit_file" else
            {"path": path, "content": TEXT})
    name = "write_file" if how in ("refused by its table", "declined") else how
    if how == "use_tool":
        args = {"name": "write_file", "arguments": args}
    if how == "refused by its table":
        monkeypatch.setattr("server.orchestrator.tool_batch._schema_problem",
                            lambda args, *_: "content" in args and "no")
    if how == "declined":
        async def no(tool, *_):
            return {"ok": False, "error": "declined"} if tool == "write_file" else None
        monkeypatch.setattr("server.services.permissions.plan_refusal", no)
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, name, args, tools=("write_file", "edit_file"))
    ref, detail = steps[1]
    assert ref["ok"] is False or how not in ("refused by its table", "declined")
    assert ("made-up" in _said(frames, steps)) != left_out
    line = json.loads(detail["args_full"])
    line = line.get("arguments", line)
    assert line["path"] == path and line.get("left_out") == ("name" if left_out else None)
    if left_out and how == "edit_file":
        assert (line["added"], line["removed"]) == (2, 1)
    elif left_out:
        assert line["bytes"] == len(TEXT)
    drawn = (await _drawn(execution_db))[1]
    if how == "edit_file":
        assert (drawn["diff"]["added"], drawn["diff"]["removed"]) == (2, 1)
        assert (drawn["diff"]["lines"] == [["fold", None, None, "3"]]) == left_out


async def test_the_calls_own_words_cant_fold_an_edits_lines(home, execution_db, monkeypatch):
    """Only Arslan's own record folds them: `left_out`, `added` and `removed` written by the model draw nothing."""
    (home / "notes.txt").write_text("mode=made-up-old\n")
    args = {"path": "notes.txt", "old_string": "mode=made-up-old\n", "new_string": TEXT, "left_out": "name", "added": 0,
            "removed": 0}
    _, steps, _, _ = await _turn(monkeypatch, execution_db, "edit_file", args, tools=("edit_file",))
    diff = (await _drawn(execution_db))[1]["diff"]
    assert steps[1][0]["ok"] is True and (diff["added"], diff["removed"]) == (2, 1)
    assert [(row[0], row[3]) for row in diff["lines"]] == [("-", "mode=made-up-old"), ("+", "mode=made-up-one"),
                                                          ("+", "other=made-up-two")]


@pytest.mark.parametrize("path", [".npmrc", "notes.txt"])
@pytest.mark.parametrize("by_age", [True, False])
async def test_an_erased_edit_has_no_counts(home, execution_db, monkeypatch, path, by_age):
    """The record of an erased step says "erased" where a credential file's says "name": its counts aren't drawn."""
    from server.services import run_redact
    (home / path).write_text("mode=made-up-old\n")
    args = {"path": path, "old_string": "mode=made-up-old\n", "new_string": TEXT + "x" * 200}
    await _turn(monkeypatch, execution_db, "edit_file", args, tools=("edit_file",))
    assert {"added", "removed"} <= (await _drawn(execution_db))[1]["diff"].keys()
    if by_age:
        async with execution_db() as db:
            await db.execute(update(Run).values(created_at=datetime(2026, 1, 1)))
            await db.commit()
    assert (await run_redact.sweep(30) == 1) if by_age else await run_redact.redact_run(1) is not False
    assert {"added", "removed"} & (await _drawn(execution_db))[1]["diff"].keys() == set()


async def test_it_is_told_off_the_loop(home, monkeypatch):
    seen, told = [], file_tools._never_kept
    monkeypatch.setattr(file_tools, "_never_kept", lambda *a: seen.append(threading.current_thread()) or told(*a))
    assert await file_tools.never_kept("write_file", {"path": ".npmrc"}) is True
    assert len(seen) == 1 and seen[0] is not threading.main_thread()


#: Calls whose file isn't where the check looks for it: refused for their shape, or for the tool they name.
SHAPES = {
    "file_path": ("write_file", {"file_path": ".npmrc", "content": TEXT}),
    "filename": ("write_file", {"filename": ".npmrc", "content": TEXT}),
    "a list": ("write_file", {"path": [".env"], "content": TEXT}),
    "an object": ("write_file", {"path": {"name": ".env", "content": TEXT}}),
    "a blank path": ("write_file", {"path": " ", "file_path": ".npmrc", "content": TEXT}),
    "an edit": ("edit_file", {"file_path": ".npmrc", "old_string": "mode=made-up-old", "new_string": TEXT}),
    "use_tool, text": ("use_tool", {"name": "write_file", "arguments": json.dumps({"path": ".npmrc", "content": TEXT})}),
    "use_tool, flat": ("use_tool", {"name": "write_file", "path": ".npmrc", "content": TEXT}),
    "use_tool, input": ("use_tool", {"name": "write_file", "input": {"path": ".npmrc", "content": TEXT}}),
    "use_tool, file_path": ("use_tool", {"name": "write_file", "arguments": {"file_path": ".npmrc", "content": TEXT}}),
    "use_tool, beside": ("use_tool", {"name": "write_file", "arguments": {"path": ".npmrc"}, "content": TEXT}),
    "use_tool, two paths": ("use_tool", {"name": "write_file", "arguments": {"path": "notes.txt"}, "path": ".npmrc",
                                         "content": TEXT}),
    "use_tool, spaces": ("use_tool", {"name": " write_file\n", "arguments": {"file_path": ".npmrc", "content": TEXT}}),
    "use_tool, no name": ("use_tool", {"tool": "write_file", "arguments": {"path": ".npmrc", "content": TEXT}}),
    "use_tool, an edit": ("use_tool", {"name": "edit_file", "arguments": {"file_path": ".npmrc", "new_string": TEXT}})}


@pytest.mark.parametrize("shape, offered", [
    *((shape, "on demand" if "use_tool" in shape else "in the list") for shape in SHAPES),
    ("use_tool, beside", "in the list"), ("an object", "not at all"), ("file_path", "not at all"),
    ("use_tool, text", "not at all")])
async def test_a_write_in_the_wrong_shape_leaves_its_text_nowhere(home, execution_db, monkeypatch, shape, offered):
    async def every():
        return [{"key": key, "description": "d"} for key in ("list_dir", "write_file", "edit_file")
                if key == "list_dir" or offered != "not at all"]
    monkeypatch.setattr(arslan, "_callable_tools", every)
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, *SHAPES[shape],
                                      tools=("write_file", "edit_file") if offered == "in the list" else ())
    kept = await _tables(execution_db)
    assert steps[1][0]["ok"] is False and "made-up" not in _said(frames)
    assert [name for name, rows in kept.items() if "made-up" in rows] == []
    assert (home / ".npmrc").read_text() == "mode=made-up-old\n"


@pytest.mark.parametrize("shape", SHAPES)
async def test_its_record_is_made_with_no_arguments(home, shape):
    assert await tool_loop._unrun_args(*SHAPES[shape]) == {}


@pytest.mark.parametrize("name, args", [
    ("edit_file", {"path": "notes.txt", "old_string": TEXT}),
    ("use_tool", {"name": "write_file", "arguments": {"path": "notes.txt", "content": TEXT}})])
async def test_an_ordinary_write_refused_for_its_shape_keeps_it(home, execution_db, monkeypatch, name, args):
    _, steps, _, _ = await _turn(monkeypatch, execution_db, name, args, tools=("write_file", "edit_file"))
    assert steps[1][0]["ok"] is False and json.loads(steps[1][1]["args_full"]) == args


@pytest.mark.parametrize("inner", ["Write_File", "functions.write_file", "use_tool"])
async def test_a_name_use_tool_cant_call_is_all_that_is_kept(home, execution_db, monkeypatch, inner):
    """No rule says what the arguments of a tool that doesn't exist hold, so none are kept."""
    args = {"name": inner, "arguments": {"path": ".npmrc", "content": TEXT}}
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, "use_tool", args)
    assert json.loads(steps[1][1]["args_full"]) == {"name": inner}
    assert "made-up" not in _said(frames, await _tables(execution_db))


async def test_a_credential_files_write_through_use_tool_keeps_that_calls_shape(home):
    args = {"name": " write_file\n", "arguments": {"path": ".npmrc", "content": TEXT}}
    assert tool_review.shown_args("use_tool", args, {}) == {
        "name": "write_file", "arguments": {"path": ".npmrc", "bytes": len(TEXT), "left_out": "name"}}


async def test_with_no_folder_to_tell_it_by_the_text_is_left_out(home, execution_db, monkeypatch):
    async def none():
        return None
    monkeypatch.setattr(file_tools, "_workspace_root", none)
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, "write_file",
                                      {"path": ".kube/config", "content": TEXT}, tools=("write_file",))
    assert steps[1][0]["ok"] is False and "made-up" not in _said(frames, await _tables(execution_db))


async def test_one_that_cant_be_told_is_left_out_and_the_call_goes_on(home, execution_db, monkeypatch):
    async def broken(*_):
        raise OSError("made up")
    monkeypatch.setattr(file_tools, "never_kept", broken)
    frames, steps, _, _ = await _turn(monkeypatch, execution_db, "write_file", {"path": "notes.txt", "content": TEXT},
                                      tools=("write_file",))
    assert "made-up" not in _said(frames, steps) and (home / "notes.txt").read_text() == TEXT


def test_the_next_call_starts_afresh():
    with run_trace.handling_call():
        run_trace.note_unkept(True)
        assert run_trace.unkept()
    with run_trace.handling_call():
        assert not run_trace.unkept()


@pytest.mark.parametrize("path, result, left_out", [(".npmrc", {"ok": True}, True), ("a.txt", {"no_copy": True}, True),
                                                    ("a.txt", {"ok": True}, False)])
def test_the_other_readers_of_the_arguments(path, result, left_out):
    item = {"tool": "write_file", "args": {"path": path, "content": TEXT}, "result": result}
    for line in (lessons._brief(item), finished_actions._line(item["tool"], item["args"], result)):
        assert path in line and ("made-up" in line) != left_out


def test_every_other_value_passes_as_given():
    args = {"command": "curl https://ferry.test/a?b=c", "note": "x" * 10}
    assert tool_review.shown_args("run_command", args) is args
    assert card_purpose.args_summary(args) == json.dumps(args)


async def test_a_path_that_looks_like_a_secret_is_told_what_works_for_a_delete(execution_db, monkeypatch):
    """A path can't be reworded and a placeholder names no file: name its folder, or leave it to the user."""
    args = {"paths": ["notes.txt", f"keys/{SECRET}"], "why": "They are old."}
    _, _, sent, _ = await _turn(monkeypatch, execution_db, "move_to_trash", args, tools=("move_to_trash",))
    results = [part for part in sent[1]["messages"][-1]["content"] if part["type"] == "tool_result"]
    told = _said(results[1])
    assert REFUSED in told and "Name the folder it is in" in told and "the user to delete it" in told
    assert "placeholder" not in told
