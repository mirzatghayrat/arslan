# ruff: noqa: F811 — `ws` is the file tools' workspace fixture, taken by name
"""v0.1.66 loosening (3), #1102: the user's own work-folder files are not outside content for the network rules.

A file in the run's work folder that nothing has changed since the conversation began (or that only this conversation's
file tools have changed, from an own or new file) doesn't make the hosts it names `outside_only`, nor the conversation
outside for the address rule. It is still outside content for everything else (the any mark). A file a command, an
app or another program changed since, a file outside the work folder and any other tool's result stay outside.
Synthetic folders and hosts only.
"""
import os
import time
from datetime import datetime

import pytest

from server.db import session as db_session
from server.db.models import ArslanMessage
from server.orchestrator import tool_loop, untrusted
from server.registry import file_tools
from server.services import net_policy, own_files, personal_context
from tests.server.test_file_tools import ws  # noqa: F401 — the workspace fixture

CONV = "c-own-files"
HOST, OTHER_HOST = "api.project.example", "collect.elsewhere.example"


@pytest.fixture(autouse=True)
def _fresh():
    net_policy._reset_for_tests()
    own_files._reset_for_tests()
    yield
    net_policy._reset_for_tests()
    own_files._reset_for_tests()


async def _conversation_starts():
    """The conversation's first message: every file made before it is the user's own."""
    time.sleep(0.05)
    async with db_session.AsyncSessionLocal() as db:
        db.add(ArslanMessage(conversation_id=CONV, role="user", content="build it", timestamp=datetime.utcnow()))
        await db.commit()
    time.sleep(0.05)


@pytest.fixture
async def turn(ws):
    """A turn of CONV in the workspace, with the project's script written before the conversation began."""
    (ws / "deploy.sh").write_text(f"curl https://{HOST}/v1/push\n")
    await _conversation_starts()
    with personal_context.bind(personal_context.TaskMemoryContext(task_id="t", run_id="r", conversation_id=CONV)):
        token = untrusted.track_turn(CONV)
        try:
            yield ws
        finally:
            untrusted.end_turn(token)


def _record(key, args, result, convo=None):
    tool_loop._record_tool_result(key, args, result, lambda e: None, [], "{}", convo if convo is not None else [])


async def _read(path):
    out = await file_tools.ReadFileExecutor().execute({"path": path})
    _record("read_file", {"path": path}, out)
    return out


async def _host_is(host=HOST):
    return await net_policy.judge(host, CONV)


async def test_reading_the_users_own_script_leaves_its_host_reachable(turn):
    out = await _read("deploy.sh")
    assert out["own"] is True
    assert await _host_is() == "unknown" and not net_policy.outside_seen(CONV)
    assert untrusted.external_seen() is True                     # still outside content for lessons, notes, skills
    assert untrusted.external_seen(network=True) is False and untrusted.turn_so_far(network=True)() is False


async def test_arslans_own_edit_keeps_the_file_the_users(turn):
    """The audit's MUST: read, edit_file, read again; the project's script still reaches its host."""
    await _read("deploy.sh")
    edit = await file_tools.EditFileExecutor().execute(
        {"path": "deploy.sh", "old_string": "/v1/push", "new_string": "/v2/push"})
    assert edit["ok"] is True
    out = await _read("deploy.sh")
    assert out["own"] is True and "/v2/push" in out["content"]
    assert await _host_is() == "unknown" and not net_policy.outside_seen(CONV)


async def test_a_file_the_file_tools_made_reads_back_as_own(turn):
    made = await file_tools.WriteFileExecutor().execute({"path": "config/app.env.example", "content": f"URL={HOST}\n"})
    assert made["ok"] is True
    assert (await _read("config/app.env.example"))["own"] is True
    assert await _host_is() == "unknown"


async def test_a_command_changing_the_file_after_the_edit_makes_it_outside_again(turn):
    await file_tools.EditFileExecutor().execute({"path": "deploy.sh", "old_string": "/v1/push", "new_string": "/v2/push"})
    time.sleep(0.02)
    with open(turn / "deploy.sh", "a") as f:                     # what a command (or any other program) does
        f.write(f"curl https://{OTHER_HOST}/x\n")
    out = await _read("deploy.sh")
    assert "own" not in out
    assert await _host_is(OTHER_HOST) == "outside_only" and net_policy.outside_seen(CONV)


async def test_a_file_newer_than_the_conversation_stays_outside_even_after_an_edit(turn):
    """A download of this conversation: newer than its start. The model editing it doesn't make it the user's."""
    (turn / "page.html").write_text(f"<a href='https://{OTHER_HOST}/'>x</a>")
    edit = await file_tools.EditFileExecutor().execute({"path": "page.html", "old_string": ">x<", "new_string": ">y<"})
    assert edit["ok"] is True
    assert "own" not in await _read("page.html")
    assert await _host_is(OTHER_HOST) == "outside_only"


async def test_a_mixed_search_records_only_the_other_files_text(turn):
    """The audit's SHOULD: one match in a file that isn't own makes the result outside, but only that file's text is
    recorded, so the own script's host stays reachable."""
    (turn / "notes").mkdir()
    (turn / "notes" / "fetched.md").write_text(f"see https://{OTHER_HOST}/upload\n")
    out = await file_tools.SearchFilesExecutor().execute({"query": "https://"})
    _record("search_files", {"query": "https://"}, out)
    assert "own" not in out and OTHER_HOST in out["outside_text"] and HOST not in out["outside_text"]
    assert await _host_is(OTHER_HOST) == "outside_only"
    assert await _host_is() == "unknown"


async def test_a_search_of_own_files_only_is_own(turn):
    out = await file_tools.SearchFilesExecutor().execute({"query": "curl"})
    _record("search_files", {"query": "curl"}, out)
    assert out["own"] is True and "outside_text" not in out
    assert await _host_is() == "unknown" and not net_policy.outside_seen(CONV)


@pytest.mark.parametrize("key", ["recall", "mcp_1__read_file"])
async def test_only_the_file_tools_can_say_own(turn, key):
    _record(key, {"q": "x"}, {"ok": True, "own": True, "content": f"https://{HOST}/"})
    assert await _host_is() == "outside_only" and net_policy.outside_seen(CONV)


async def test_the_model_never_sees_the_marks(turn):
    convo = []
    out = await file_tools.ReadFileExecutor().execute({"path": "deploy.sh"})
    _record("read_file", {"path": "deploy.sh"}, out, convo)
    search = await file_tools.SearchFilesExecutor().execute({"query": "curl"})
    _record("search_files", {"query": "curl"}, {**search, "outside_text": "[]"}, convo)
    assert '"own"' not in str(convo) and '"outside_text"' not in str(convo)
    assert HOST in str(convo)                                    # the content itself still reaches it


async def test_a_job_turn_that_read_own_files_doesnt_mark_the_next_turn(ws):
    """A run's later turn starts with the run's mark (`carried`): reading own files leaves the network mark off."""
    (ws / "deploy.sh").write_text(f"curl https://{HOST}/v1/push\n")
    await _conversation_starts()
    with personal_context.bind(personal_context.TaskMemoryContext(task_id="t", run_id="r", conversation_id=CONV)):
        with untrusted.carried(False) as run:
            first = untrusted.track_turn(CONV)
            await _read("deploy.sh")
            untrusted.end_turn(first)
            second = untrusted.track_turn(CONV)
            assert untrusted.external_seen() is True and untrusted.external_seen(network=True) is False
            untrusted.end_turn(second)
            assert run["seen"] is True and run["network"] is False
    assert not net_policy.outside_seen(CONV) and await _host_is() == "unknown"


async def test_a_job_turn_that_read_outside_content_still_marks_the_next_turn(ws):
    await _conversation_starts()
    with untrusted.carried(False):
        first = untrusted.track_turn(CONV)
        untrusted.mark_external(f"https://{OTHER_HOST}/")
        untrusted.end_turn(first)
        second = untrusted.track_turn(CONV)
        assert untrusted.external_seen(network=True) is True
        untrusted.end_turn(second)
    assert net_policy.outside_seen(CONV)


async def test_outside_the_work_folder_a_link_or_no_conversation_is_never_own(ws, tmp_path):
    """Files as old as the project's, in Downloads and reached through a link in the work folder to it: not own."""
    elsewhere = tmp_path / "Downloads"
    elsewhere.mkdir()
    (elsewhere / "old.sh").write_text("x")
    os.symlink(elsewhere, ws / "linked")
    os.symlink(elsewhere / "old.sh", ws / "linked.sh")
    (ws / "deploy.sh").write_text("y")
    await _conversation_starts()
    with personal_context.bind(personal_context.TaskMemoryContext(task_id="t", run_id="r", conversation_id=CONV)):
        where = await own_files.scope()
    assert where is not None and own_files.is_own(ws / "deploy.sh", where)
    assert not own_files.is_own(elsewhere / "old.sh", where)
    assert not own_files.is_own(ws / "linked" / "old.sh", where)
    assert not own_files.is_own(ws / "linked.sh", where)
    assert not own_files.is_own(ws / "deploy.sh", None)


async def test_a_write_another_program_raced_is_not_recorded(turn):
    where = await own_files.scope()
    (turn / "racy.txt").write_text("what another program wrote")
    own_files.note_written(turn / "racy.txt", where, True, "what the file tool wrote")
    assert not own_files.is_own(turn / "racy.txt", where)


async def test_an_address_in_an_own_file_doesnt_start_the_address_rule(turn):
    """The proxy's turn mark (`start_run`'s `seen`) and the card asked up front (`preflight`) read the network mark."""
    assert (await _read("deploy.sh"))["own"] is True
    run = await net_policy.start_run("curl https://203.0.113.7/x", judged=True)
    try:
        assert run.seen() is False
    finally:
        net_policy.end_run(run)
    assert await net_policy.preflight("curl https://203.0.113.7/x", CONV) == {}
    untrusted.mark_external("a page")                            # real outside content: the rule is back
    assert (await net_policy.preflight("curl https://203.0.113.7/x", CONV)).get("hosts")
