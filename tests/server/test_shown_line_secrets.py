"""A call's line (the `tool_call` event, which the window and the phone draw) and its step in the run's record: a call
holding a recognised secret is refused before either exists, whichever tool answers it, and a write to a file whose text
isn't kept shows and stores its path and size only. Every value here is made up."""
import json
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from server.db.models import RunStep
from server.orchestrator import arslan, finished_actions, run_trace, tool_loop
from server.registry import file_tools
from server.services import card_purpose, lessons, run_process, tool_review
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
REFUSED = "Credentials cannot be passed as ordinary tool arguments"


async def _turn(monkeypatch, maker, name, args, tools=()):
    """One turn whose reply holds three calls, `name` between two reads: (frames, steps, what the model was sent,
    what every host tool was asked)."""
    asked, frames, sent = [], [], []
    uses = [("t1", "list_dir", {"path": "."}), ("t2", name, args), ("t3", "list_dir", {"path": "."})]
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


def _said(*things) -> str:
    return json.dumps(things, ensure_ascii=False, default=str)


@pytest.mark.parametrize("name", [*HOST_TOOLS, "write_file"])
async def test_a_call_with_a_secret_in_a_batch_is_refused_before_its_line(execution_db, monkeypatch, name):
    args = HOST_TOOLS.get(name) or {"path": "notes.txt", "content": SECRET}
    frames, steps, sent, asked = await _turn(monkeypatch, execution_db, name, args, tools=("write_file",))
    assert "fake-value" not in _said(frames, steps) and asked == []
    assert [ref["tool"] for ref, _ in steps] == ["list_dir", name, "list_dir"]          # the others went on
    assert [ev["tool"] for ev in frames if ev["type"] == "tool_call"] == ["list_dir", "list_dir"]
    results = [part for part in sent[1]["messages"][-1]["content"] if part["type"] == "tool_result"]
    assert len(results) == 3 and REFUSED in _said(results[1])


async def test_a_refused_host_call_counts_as_one_without_progress(execution_db, monkeypatch):
    from arslan.runtime_policy import ProgressPolicy
    seen, observe = [], ProgressPolicy.observe

    def watched(self, tool, args, result, **more):
        seen.append((tool, args, result.get("code")))
        return observe(self, tool, args, result, **more)
    monkeypatch.setattr(ProgressPolicy, "observe", watched)
    await _turn(monkeypatch, execution_db, "update_plan", HOST_TOOLS["update_plan"])
    assert ("update_plan", {}, "credentials_not_tool_data") in seen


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


def test_one_place_makes_a_calls_line():
    server, found = Path(tool_loop.__file__).parents[1], []
    for file in server.rglob("*.py"):
        text = file.read_text()
        found += [file.name] * (text.count('"type": "tool_call"') + text.count("'type': 'tool_call'"))
    assert sorted(found) == ["protocol.py", "tool_loop.py"]            # protocol.py: the frame made from the event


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
    drawn = run_process.plain(ref["tool"], run_process._args(detail), run_process._result(detail), ok=ref["ok"])
    if how == "edit_file":
        assert (drawn["diff"]["added"], drawn["diff"]["removed"]) == (2, 1)
        assert (drawn["diff"]["lines"] == [["fold", None, None, "3"]]) == left_out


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
