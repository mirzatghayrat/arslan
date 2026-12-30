"""Tool calling as Claude Code does it (beta.4 lane "toolcall"; investigation of real runs, 2026-12-12).

- **The file and web tools, not the shell, for file and page work**: run_command's description and the prompt's
  line on files and commands send reads, searches and edits to read_file / list_dir / search_files / edit_file / write_file and
  pages to web_extract; run_command is for what only a command does (build, test, git, conversions, scripts).
  Measured: 51% of real-run calls were run_command, about a third of them cat/ls/find/grep/heredoc/curl.
- **Do what was asked**: a question is answered, not acted on (8 user rebukes, e.g. runs 717, 754, 879).
- **Independent calls in one reply**: the prompt asks for it; reads in one reply already run together (K9a).
- **No two hops for the agent's own state and its background jobs**: my_status, whats_new, background_status and
  stop_background_work are resident (find_tools found a tool in 15 of 45 calls).
- **Gates that refused valid work**: the tool-argument credential screen flags secret-looking values, not a label
  word followed by prose (run 878: two write_file calls refused, then 28 heredoc appends); remember's parameter table
  offers only what its executor accepts (run 914 step 45).
- **Rules that sent the agent the long way**: a local folder the user names wins over GitHub (run 879); no re-reading
  a file just written (runs 878, 914).
- **The dead pre-search is gone** (`force_tools` was never set).
"""
import dataclasses
import re

import pytest

from arslan.companion import content_policy
from server.orchestrator import answer_rules, arslan, parallel_reads, turn_state
from server.registry import tool_defs
from tests.server.k7_mcp_fixture import mac_with_mcp  # noqa: F401 — the fixture

FILE_TOOLS = ("read_file", "list_dir", "search_files", "edit_file", "write_file")


def _run_command_description() -> str:
    from server.registry import tool
    [run_command] = [t for t in tool_defs.TOOLS if t.name == "run_command"]
    offer = tool.Offer(in_task=False, in_job=False, can_ask=True, browser=True, mac=True, hands=False,
                       scheduled=False, skills="", in_project=False, default_read=True, workspace=True,
                       own_folder=True, lan=False, ssh=False, enrolled=False, folders_open=True,
                       nobody_to_ask=False, fire=False, shell=True, bottom_layer=False)
    return run_command.description(offer)


[SHELL_LINE] = [line for line in answer_rules.YOUR_TOOLS.split("\n- ") if "run_command" in line]


# ── 1. the shell vs the file and web tools ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [_run_command_description(), SHELL_LINE],
                         ids=["run_command", "the prompt's line"])
def test_file_and_page_work_goes_to_the_dedicated_tools_not_the_shell(text):
    for name in FILE_TOOLS + ("web_extract",):
        assert name in text, name
    for shell_word in ("cat", "grep", "find", "ls", "heredocs?"):
        assert re.search(rf"\b{shell_word}\b", text), shell_word          # named as what not to do
    for still_shell in ("build", "test", "git", "scripts"):
        assert still_shell in text, still_shell
    assert "curl for reading" not in text and "general-purpose hand" not in text


_BANNED_FOR_FILES = {"cat", "head", "tail", "grep", "find", "ls", "sed", "awk"}


def _descriptions(value):
    """Every description string in a parameter table, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "description" and isinstance(item, str):
                yield item
            else:
                yield from _descriptions(item)
    elif isinstance(value, list):
        for item in value:
            yield from _descriptions(item)


def test_no_example_in_a_tool_description_uses_a_banned_file_command():
    """The max review of #1301: run_command's own example was `ls -la ~/Downloads | head -20`, the very thing its
    description now tells the model not to do. Every quoted `e.g.` example of every tool is checked, each command of
    a pipeline or a list by its first word."""
    from server.registry import tool
    offer = tool.Offer(in_task=True, in_job=False, can_ask=True, browser=True, mac=True, hands=True, scheduled=False,
                       skills="- s", in_project=False, default_read=True, workspace=True, own_folder=True, lan=True,
                       ssh=True, enrolled=True, folders_open=True, nobody_to_ask=False, fire=False, shell=True,
                       bottom_layer=False)
    examples = []
    for t in tool_defs.TOOLS:
        texts = [t.description(offer) if callable(t.description) else t.description, *_descriptions(t.schema)]
        for text in texts:
            examples += [(t.name, found) for found in re.findall(r'e\.g\.,? "([^"]+)"', text)]
    assert ("run_command", "git log --oneline -5") in examples          # the check reads the example it is about
    for name, example in examples:
        for command in re.split(r"\|\|?|&&|;", example):
            words = command.split()
            assert not words or words[0] not in _BANNED_FOR_FILES, (name, example)


async def test_the_file_tools_the_rule_names_are_in_every_request_and_reach_the_folders_it_names(mac_with_mcp):  # noqa: F811
    """What the terminal rule sends file work to is shown in every request, and the folders it says those tools reach
    are the ones the read gate allows (workspace_paths.GREEN_SUBDIRS, plus the working folder)."""
    from server.services.workspace_paths import GREEN_SUBDIRS
    shown = {t["key"] for t in await arslan._arslan_tools()}
    named = {name for name in re.findall(r"[a-z_]+", SHELL_LINE) if name in tool_defs.SCHEMAS}
    assert set(FILE_TOOLS) | {"web_extract", "run_command"} <= named <= shown
    assert GREEN_SUBDIRS                                     # the folders, not whether this machine has them
    for name in GREEN_SUBDIRS:
        assert name in SHELL_LINE and name in _run_command_description(), name
    assert "glob" in tool_defs.SCHEMAS["search_files"]["properties"]


def test_the_shell_stays_for_files_outside_the_file_tools_and_for_downloads():
    for text in (_run_command_description(), SHELL_LINE):
        assert "files by name" not in text                       # search_files finds them, in the folders it reads
        assert "outside those folders" in text or "files elsewhere" in text
        assert "downloads" in text and "APIs" in text


def test_only_a_deliverable_the_user_asked_for_goes_to_a_file():
    rule = answer_rules.WHAT_YOU_WRITE
    assert "anything longer than about a screen" not in arslan._ANSWER_STABLE_PREFIX
    assert "A file, report or document they asked for is saved as a file" in rule
    assert "Anything else is answered in the chat." in rule


# ── 2. answer a question, don't act on it ───────────────────────────────────────────────────────────────────────────

def test_the_prompt_says_do_what_was_asked_and_answer_questions_before_acting():
    prefix = arslan._ANSWER_STABLE_PREFIX
    assert "do it now, all of it, at the size they asked for" in prefix
    assert "A question: look up what you need, answer it, and change nothing." in prefix
    assert "report what you found and leave it as it is" in prefix
    # the act-now bullet acts on what was asked, not on whatever "needs doing"
    assert "when something needs doing, call the tool now" not in prefix
    assert "Act in this reply. Never end with a promise, a plan, or a step you could take yourself." in prefix


# ── 3. independent calls together ───────────────────────────────────────────────────────────────────────────────────

def test_the_prompt_asks_for_independent_calls_in_one_reply():
    assert "Make calls that don't depend on each other together in one step" in arslan._ANSWER_STABLE_PREFIX


async def test_two_reads_of_one_reply_run_together_and_a_command_stays_alone():
    batch = await parallel_reads.plan([("read_file", {"path": "a.md"}), ("search_files", {"query": "x"})])
    assert batch is not None and batch.launchable(0)
    # run_command's gate decides cards and where it runs inside the gate (mode, network, folder): it stays serial
    assert await parallel_reads.plan([("run_command", {"command": "ls"}), ("read_file", {"path": "a.md"})]) is None
    assert "run_command" not in parallel_reads.READS


# ── 4. no two hops for the agent's own state and its background jobs ───────────────────────────────────────────────

async def test_status_and_background_job_tools_are_in_every_request(mac_with_mcp):  # noqa: F811
    shown = {t["key"] for t in await arslan._arslan_tools()}
    assert {"my_status", "whats_new", "background_status", "stop_background_work",
            "start_background_work", "find_tools", "use_tool"} <= shown
    # find_tools stays for MCP and rare tools
    reachable = {t["key"] for t in await arslan._callable_tools()}
    assert {"schedule_task", "render_chart", "browser_open", "mcp_2__create_issue"} <= reachable - shown


def test_the_self_line_calls_my_status_directly():
    assert "use_tool" not in answer_rules.ABOUT_YOURSELF
    assert "call my_status" in answer_rules.ABOUT_YOURSELF


# ── 5a. the credential screen on tool arguments ─────────────────────────────────────────────────────────────────────

# Values made up and joined at run time, so a secret scanner never sees a key next to a value.
_KEY = "".join(("sk-", "proj-", "A1b2C3d4E5f6G7h8J9k0"))
_GH = "".join(("ghp_", "A1b2C3d4E5f6G7h8J9k0L1m2"))
_PROSE = "## 安全\n密钥：存放在系统钥匙串里，不写进任何文件。"


@pytest.mark.parametrize("text", [
    "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n",
    f"OPENAI_API_KEY={_KEY}",
    f"token {_GH}",
    "Authorization: Bearer abcdefghijklmnop1234",
    "password: hunter22",
    'db_password = "Pa55w0rd!"',
    "Cookie: session=abcdef123456",
    "密码：hunter22",
    "验证码：\n12345678",
    "密钥：AbC123xyz789",
    # max review of #1301: a digit-holding value inside brackets, with a bracket in it, or followed by CJK text
    "(password: hunter22)",
    "[password: hunter22]",
    "password: P@ss(w0rd)9",
    "密码：hunter22请妥善保管",
    "WiFi密码：Tp886612请勿外传",
    # cloud audit of #1301: a digit or a symbol is refused whatever the value starts with or is wrapped in
    "password: $tr0ngP@ss1",
    "password: %Tp886612",
    "password: (Tp886612)",
    "password: [Tp886612]",
    "password: {Tp886612}",
    "password: <Tp886612>",
    "密码：（Tp886612）",
    "密码：【Tp886612】",
    "password: Summer(2024)!",
    "password: Pass(w0rd)9",
    "password: Abc[123]x",
    "密码：小明123456",
    "password: letmein!",
    "password: qwerty!",
    # a call or index shape passes only with no digit inside the brackets
    "password: Summer(2024)",
    "password: Abc[123]",
    "password: pw(9981)",
    # a shape is an exception only when the shape itself is clean: the name, what is inside, what follows
    "WiFi密码：Tp886612（主卧）",
    "密码：Tp886612（管理员）",
    "password: Tp886612(admin)",
    "password: hunter22(x)",
    "password: hunter22()",
    "password: hunter22[a]",
    "password: hunter22(",
    "password: pw(!@#$%^)",
    "password: Secret(@Home!)",
    "password: P(@ssword!",
    "password: abc[!!!!]",
    "password: $Summer2024",
    "password: $ecret123",
    "password: %Summer2024%",
    "password: ${Tp886612}",
    "password: $(Tp886612)",
    "password: <Summer!>",
    "password: <p@ssword>",
    # accepted cost: a hash call after a password label reads like a password
    "password: sha256(value)",
], ids=range(51))
def test_a_real_secret_in_tool_arguments_is_still_refused(text):
    assert content_policy.contains_secret_data({"path": "notes.md", "content": text})
    assert content_policy.contains_credential(text)          # the memory screen is unchanged


@pytest.mark.parametrize("text", [
    _PROSE,                                                         # run 878's kind of prose
    "密码：请到设置页面填写",
    "Password: Required",
    "api key: required for the hosted plan",
    "password = getpass.getpass()",
    'api_key = os.environ["OPENAI_API_KEY"]',
    "password: ${DB_PASSWORD}",
    "API key: <your key here>",
    "password = user_password",
    "access_token: PropTypes.string",
    "password: Optional[str] = None",
    # the user's accepted gap (2026-12-12): a plain word passes, as do variable, placeholder, mask and call shapes
    "password: sunshine",
    "password: MyDogRex",
    "password: <your password>",
    "password: ****",
    'password = os.environ["DB_PASSWORD"]',
    "password is required",
    "密钥：用于签名请求…",
    "(password: required)",
    "密码：请到设置页面填写！然后保存",
    "password = get_secret(name)",
    "password: $DB_PASSWORD",
    "password: %APPDATA%",
    "password: $AWS_KEY2",
], ids=range(24))
def test_prose_and_code_that_only_name_a_secret_pass_the_tool_screen(text):
    assert not content_policy.contains_secret_data({"path": "notes.md", "content": text})


#: Made up, and joined at run time as above.
_RUN, _HEX = "A1b2C3d4E5f6G7h8J9k0L1m2N3p4Q5r6", "0f1e2d3c4b5a69788796a5b4c3d2e1f0"


def _pem(body, kind="PRIVATE"):
    return f"-----BEGIN {kind} KEY" + f"-----\n{body}\n" + f"-----END {kind} KEY" + "-----"


def _after(prefix, *rests):
    return ["".join((prefix, rest)) for rest in rests]


#: What a plan, a skill or a search quotes that isn't a secret.
_PLACEHOLDERS = [
    *_after("OPENAI_API_KEY=sk-", "your-api-key-here", "proj-your-openai-api-key"), "Set sk-your-secret-key-here.",
    *_after("Authorization: Bearer ", "YOUR_ACCESS_TOKEN", "your-api-key-here"), "password: your-password-here",
    _pem("..."), _pem("…", "OPENSSH PRIVATE")]
#: Each has the shape of a real one, or hides one behind a placeholder.
_REAL_LOOKING = [
    *_after("sk-", _RUN, f"proj-{_RUN}", _HEX, f"ant-api03-{_RUN}", f"or-v1-{_HEX}", "abcdefghijklmnopqrst",
            "my-company-master-key", f"your-{_RUN}", f"your-api-key-{_RUN}", "your-api-key-hunter22", "your-api-key-here-9f8e",
            "your-mothers-maiden-name", "your-api-key-here:hunter22", "your-api-key-here/hunter22",
            "your-api-key-here.hunter22", "your-api-key-here|hunter22", "yours-api-key-abcdef", f"proj-your-{_RUN}"),
    *_after("Bearer ", _RUN, _HEX, "correct-horse-battery-staple", f"YOUR_ACCESS_TOKEN_{_RUN}", "YOUR_ACCESS_TOKEN.hunter22",
            "YOUR_ACCESS_TOKEN=hunter22", "YOUR_ACCESS_TOKEN/abc", "your-dog-ate-the-token",
            "eyJhbGciOiJub25lIn0.eyJhIjoxfQ.c2ln", f"your-token-here\nBearer {_RUN}"),
    *("".join((prefix, _RUN)) for prefix in ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "AIza")),
    _pem(_RUN), _pem(_RUN, "RSA PRIVATE"), _pem(_RUN, "OPENSSH PRIVATE"), _pem(f"...\n{_RUN}", "EC PRIVATE"),
    _pem(f"... {_RUN}"), _pem(""), _pem("...").partition("-----END")[0], _pem("...") + "\n" + _pem(_RUN),
    *_after("password: ", "your-password-here1", "your-Passw0rd", "your-password!", "my-password-here-please", "1990-05-12"),
    *_after("API key: ", f"https://hooks.example/services/{_RUN}", "https://console.example/keys", "2026-12-30"),
    "密码：我家3个月亮8", "验证码：482913", "验证码是6位数字"]


@pytest.mark.parametrize("text", _PLACEHOLDERS, ids=range(len(_PLACEHOLDERS)))
def test_a_placeholder_is_no_secret(text):
    assert content_policy.secret_kind({"content": f"Write this:\n{text}\nand save."}) is None
    assert content_policy.secret_kind({"content": text}) is None and content_policy.secret_kind([text]) is None


@pytest.mark.parametrize("text", _REAL_LOOKING, ids=range(len(_REAL_LOOKING)))
def test_what_looks_real_is_refused_and_only_its_kind_is_said(text):
    kinds = {*content_policy._SHAPE_KINDS, content_policy._LABELLED_KIND}
    for args in ({"content": text}, {"content": f"Write this:\n{text}\nand save."}, {"items": [{"text": text}]}):
        assert content_policy.contains_secret_data(args) and content_policy.secret_kind(args) in kinds
    assert content_policy.contains_credential(text)


@pytest.mark.parametrize("args, kind", [
    ({"content": _pem(_RUN)}, "a private key"), ({"x": [_KEY]}, "a provider's key or token"),
    ({"h": f"Bearer {_RUN}"}, "a bearer token"), ({"note": "密码：hunter22"}, content_policy._LABELLED_KIND),
    ({"password": "sunshine"}, "a value in a field named like a password, key or token"), ({"note": "a ferry"}, None)])
def test_the_kind_is_the_one_found(args, kind):
    assert content_policy.secret_kind(args) == kind and content_policy.contains_secret_data(args) == (kind is not None)


def test_the_task_journal_takes_the_prose_the_tool_screen_lets_through():
    from server.services.task_repository import TaskError, encoded_action
    assert "钥匙串" in encoded_action("write_file", {"path": "notes.md", "content": _PROSE})
    with pytest.raises(TaskError):
        encoded_action("write_file", {"path": "notes.md", "content": "password: hunter22"})


@pytest.mark.parametrize("content, runs", [(_PROSE, True), ("password: hunter22", False)])
async def test_the_tool_loop_runs_prose_and_refuses_a_secret(monkeypatch, content, runs):
    from server.orchestrator import tool_loop
    from server.orchestrator.turn_state import ToolTurn
    seen = []

    class Executor:
        async def execute(self, args):
            seen.append(args)
            return {"ok": True}

    async def resolve(_key):
        return Executor()

    async def tools():
        return [{"key": "fixture", "description": "a tool"}]
    monkeypatch.setattr(tool_loop, "resolve_executor", resolve)
    result = await tool_loop._run_tool("fixture", {"path": "notes.md", "content": content}, "", ToolTurn(
        resolve_tools=tools, emit=lambda event: None, tool_timeout_s=2, tool_trace=[], convo=[]))
    assert (result.get("code") == "credentials_not_tool_data") is (not runs)
    assert bool(seen) is runs


# ── 6. rules that sent the agent the long way ───────────────────────────────────────────────────────────────────────

def test_a_local_folder_the_user_names_wins_over_github():
    """The prompt sends questions about its own code or plans to my_status, whose `source` says it."""
    from server.services import self_status
    assert "your own code or plans), call my_status" in answer_rules.ABOUT_YOURSELF
    assert "never from a folder on this Mac" not in arslan._ANSWER_STABLE_PREFIX
    assert "unless the user points at a local folder or repository: then read that" in self_status.SOURCE["note"]
    assert "github.com/mirzatghayrat/arslan" in self_status.SOURCE["repository"]


def test_check_after_change_runs_it_and_does_not_reread_a_fresh_write():
    line = answer_rules.HOW_YOU_WORK
    assert "read back what you wrote" not in line
    assert "don't re-read a file you just wrote successfully" in line
    assert "run it, open it, load it" in line and "Say what you did not check" in answer_rules.HONESTY


# ── 7. the dead pre-search ──────────────────────────────────────────────────────────────────────────────────────────

def test_the_pre_search_switch_is_gone():
    assert "force_tools" not in {f.name for f in dataclasses.fields(turn_state.TurnRequest)}
    with pytest.raises(ImportError):
        from server.services import tool_intent  # noqa: F401
