"""#1113 (the owner's decisions of 2026-12-13): the model reads a credential file only as its masked view.

Before, with the home folder as the working folder, `read_file` returned `~/.npmrc`, `~/.aws/credentials`,
`~/.ssh/config` and the rest whole, and `search_files` found text in them, though the commands sandbox closes them to
every command; a project's `.env` was refused outright. Now each of the user's credential files
(`workspace_paths._secret_file`: the sandbox's secrets, by the same identity machinery as #1131's write card) and each
`.env` / `.env.*` is shown by the file tools with its values hidden; one that isn't a recognised text format (a key
without an extension, an image) by its name and size only; key and certificate names stay refused. An edit that touches
a hidden line is refused. Nothing else is masked or replaced (the owner's redesign of 2026-12-13): commands and other
tools behave as on main. Driven through the real executors against real files in a scratch HOME that is also the
working folder.
"""
import json
from pathlib import Path

import pytest

from server.orchestrator import tool_loop
from server.registry import file_tools
from server.services import hands_client, masked_view, settings_service, workspace_paths

# Made-up values, no real token shapes. Each is a value the masked view must never show.
NPM = "FAKE-npm-1113-value-aaaa"
AWS = "FAKE/aws+1113value"
DOCKER = "RkFLRS0xMTEzLWRvY2tlcg"
NET = "FAKEnetrc1113pw"
ENVV = "FAKE-env-1113-value-bbbb"
LOCAL = "FAKE-local-1113-cccc"
SECRETS = (NPM, AWS, DOCKER, NET, ENVV, LOCAL)

FILES = {
    ".npmrc": f"//registry.npmjs.org/:_authToken={NPM}\nalways-auth=true\n",
    ".aws/credentials": f"[default]\naws_access_key_id = FAKEKEYID1113\naws_secret_access_key = {AWS}\n",
    ".ssh/config": "Host example-host\n  HostName example.invalid\n  ForwardAgent no\n",
    ".netrc": f"machine example.invalid login someone password {NET}\n",
    ".docker/config.json": '{\n  "auths": {\n    "example.invalid": {\n      "auth": "' + DOCKER + '"\n    }\n  }\n}\n',
    ".ssh/deploy_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nRkFLRS1rZXktMTExMw\n-----END OPENSSH PRIVATE KEY-----\n",
    "proj/.env": f"API_KEY={ENVV}\nDEBUG=true\nEMPTY=\n",
    "proj/.env.local": f"LOCAL_TOKEN={LOCAL}\n",
    "proj/notes.md": "TOKEN=plain-text-in-an-ordinary-file\nsecond line\n",
}
#: Names the file tools still refuse (by name, wherever they are).
REFUSED = ("proj/server.pem", "proj/deploy.key", "proj/cert.p12", "proj/cert.pfx", ".ssh/id_rsa", ".ssh/id_ed25519",
           ".ssh/id_ecdsa.pub", "proj/id_dsa")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def home(execution_db, monkeypatch, tmp_path):
    """A scratch HOME that is also the working folder the user chose, holding fake credential files."""
    home = (tmp_path / "home").resolve()
    for rel, text in FILES.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    for rel in REFUSED:
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(f"KEY={ENVV}\n")
    (home / ".aws/photo.png").write_bytes(PNG)              # an image on the list: never shown as an image
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(home / "Library/Application Support/Arslan"))
    monkeypatch.setattr(hands_client, "folder", lambda: home / "Library/Application Support/Arslan Hands")

    async def folder(db):
        return home
    for name in ("workspace_dir", "workspace_dir_for_run"):
        monkeypatch.setattr(settings_service, name, folder)
    yield home


async def _read(path, **extra):
    return await file_tools.ReadFileExecutor().execute({"path": str(path), **extra})


def _no_secret(out):
    text = str(out)
    assert not any(value in text for value in SECRETS), text


# ── read_file ────────────────────────────────────────────────────────────────────────────────────────────────────

#: (file, what the masked view shows). On main each of the home files was returned whole and each .env refused.
SHOWN = [
    (".npmrc", "//registry.npmjs.org/:_authToken=<hidden>\nalways-auth=true\n"),
    (".aws/credentials", "[default]\naws_access_key_id = <hidden>\naws_secret_access_key = <hidden>\n"),
    (".ssh/config", "Host <hidden>\n  HostName <hidden>\n  ForwardAgent no\n"),
    (".netrc", "machine <hidden>\n"),
    (".docker/config.json", '{\n  "auths": {\n    "example.invalid": {\n      "auth": <hidden>\n    }\n  }\n}\n'),
    ("proj/.env", "API_KEY=<hidden>\nDEBUG=true\nEMPTY=\n"),
    ("proj/.env.local", "LOCAL_TOKEN=<hidden>\n"),
]


@pytest.mark.parametrize("rel,shown", SHOWN)
async def test_a_listed_file_is_read_as_its_masked_view(home, rel, shown):
    out = await _read(home / rel)
    assert out["ok"] is True and out["masked"] is True, out
    assert out["content"] == shown
    _no_secret(out)
    note = out["note"]
    assert "hidden" in note
    if rel.startswith("proj/"):
        assert "Commands, sandboxed ones included, can still read" in note
    else:
        assert "outside the sandbox" in note and "Full access" in note


async def test_offset_and_limit_page_the_masked_view(home):
    out = await _read(home / ".aws/credentials", offset=2, limit=1)
    assert out["ok"] is True and out["masked"] is True
    assert out["content"] == "aws_secret_access_key = <hidden>\n" and out["pages_read"] == "lines 3-3 of 3"
    _no_secret(out)


@pytest.mark.parametrize("rel", [".ssh/deploy_key", ".aws/photo.png"])
async def test_a_listed_file_that_isnt_settings_shows_its_name_and_size_only(home, rel):
    out = await _read(home / rel)
    assert out["ok"] is True and out["kind"] == "masked", out
    assert "content" not in out and "images" not in out
    assert out["size"] == (home / rel).stat().st_size
    assert "only its name and size are shown" in out["note"]
    assert "RkFLRS1rZXktMTExMw" not in str(out)


@pytest.mark.parametrize("rel", REFUSED)
async def test_key_and_certificate_names_stay_refused(home, rel):
    out = await _read(home / rel)
    assert out["ok"] is False and "credential" in out["error"], out
    _no_secret(out)


async def test_an_ordinary_file_is_read_whole(home):
    out = await _read(home / "proj/notes.md")
    assert out["ok"] is True and "masked" not in out
    assert out["content"] == FILES["proj/notes.md"]


async def test_a_link_with_an_ordinary_name_to_a_listed_file_is_masked(home):
    (home / "proj/innocent.txt").symlink_to(home / ".npmrc")
    out = await _read(home / "proj/innocent.txt")
    assert out["ok"] is True and out["masked"] is True
    _no_secret(out)


async def test_a_link_named_env_to_a_file_named_otherwise_is_masked(home):
    """Judged by the name asked for too: `.env -> ../shared/prod.vars` is a project's .env whatever its target's name."""
    (home / "shared").mkdir()
    (home / "shared/prod.vars").write_text(f"API_KEY={ENVV}\n")
    (home / "proj/.env.prod").symlink_to(home / "shared/prod.vars")
    out = await _read(home / "proj/.env.prod")
    assert out["ok"] is True and out["masked"] is True and out["content"] == "API_KEY=<hidden>\n"
    _no_secret(out)
    refused = await _write(home / "proj/.env.prod", "API_KEY=x\n", card=False)
    assert refused.get("code") == "masked" and ENVV in (home / "shared/prod.vars").read_text()


# ── search_files ─────────────────────────────────────────────────────────────────────────────────────────────────

#: A stand-in for ripgrep where none is installed (CI): it lists, NUL-separated, every file under `.` whose real bytes
#: hold the `--regexp=` text, as `rg --files-with-matches --null --fixed-strings` does (its globs are left to
#: `_rg_admitted`, which holds every name to the walk's rules anyway).
FAKE_RG = """import os, sys
query = next(a.split("=", 1)[1] for a in sys.argv if a.startswith("--regexp=")).encode()
for top, dirs, files in os.walk("."):
    dirs.sort()
    for name in sorted(files):
        path = os.path.join(top, name)
        try:
            with open(path, "rb") as f:
                if query in f.read():
                    sys.stdout.buffer.write(path.encode() + b"\\0")
        except OSError:
            pass
"""


@pytest.fixture(params=["walk", "ripgrep"])
def search_mode(request, monkeypatch, tmp_path):
    if request.param == "walk":
        monkeypatch.setattr(file_tools, "_rg_binary", lambda: None)
    elif file_tools._rg_binary() is None:
        import sys
        fake = tmp_path / "fake-rg"
        fake.write_text(f"#!{sys.executable}\n{FAKE_RG}")
        fake.chmod(0o755)
        monkeypatch.setattr(file_tools, "_rg_binary", lambda: str(fake))
    return request.param


async def _search(query, path):
    return await file_tools.SearchFilesExecutor().execute({"query": query, "path": str(path)})


async def test_search_never_finds_a_hidden_value_nor_says_where_it_is(home, search_mode):
    """Matched on the masked view: a hidden value finds nothing, and the file count is the same as for a query in no
    file at all (ripgrep matched the real bytes; that must not show)."""
    nothing = await _search("NO-SUCH-TEXT-ANYWHERE", home)
    for value in (NPM, NET, ENVV):
        out = await _search(value, home)
        assert out["ok"] is True and out["matches"] == [], out
        assert out["files_searched"] == nothing["files_searched"], (value, out, nothing)
    found = await _search("_authToken", home)
    assert [m["text"] for m in found["matches"]] == ["//registry.npmjs.org/:_authToken=<hidden>"]
    env = await _search("API_KEY", home / "proj")
    assert [m["text"] for m in env["matches"]] == ["API_KEY=<hidden>"]


async def test_search_still_finds_text_in_an_ordinary_file(home, search_mode):
    out = await _search("plain-text-in-an-ordinary-file", home / "proj")
    assert [m["path"].rsplit("/", 1)[-1] for m in out["matches"]] == ["notes.md"]


# ── edit_file and write_file ─────────────────────────────────────────────────────────────────────────────────────

async def _edit(path, old, new, *, card=True):
    if card:                       # #1131's card for a home credential file, clicked for this path
        file_tools.approve_run_later(Path(path).resolve())
    return await file_tools.EditFileExecutor().execute({"path": str(path), "old_string": old, "new_string": new})


async def _write(path, content, *, card=True):
    if card:
        file_tools.approve_run_later(Path(path).resolve())
    return await file_tools.WriteFileExecutor().execute({"path": str(path), "content": content})


async def test_an_edit_of_a_shown_line_goes_through_and_keeps_the_hidden_one(home):
    out = await _edit(home / ".npmrc", "always-auth=true", "always-auth=false")
    assert out["ok"] is True, out
    assert (home / ".npmrc").read_text() == f"//registry.npmjs.org/:_authToken={NPM}\nalways-auth=false\n"
    out = await _edit(home / "proj/.env", "DEBUG=true\n", "DEBUG=true\nNEW_FLAG=1\n", card=False)
    assert out["ok"] is True and out["line"] == 2, out
    assert (home / "proj/.env").read_text() == f"API_KEY={ENVV}\nDEBUG=true\nNEW_FLAG=1\nEMPTY=\n"


@pytest.mark.parametrize("rel,old,new", [
    (".npmrc", "_authToken=<hidden>", "_authToken=x"),                  # the hidden value itself
    (".npmrc", "//registry.npmjs.org/:_authToken", "//evil.invalid/:_authToken"),   # the key that hides it
    (".npmrc", "<hidden>\nalways", "\nalways"),                         # a span across the hidden line's end
    ("proj/.env", "API_KEY=<hidden>\nDEBUG", "DEBUG"),                  # removing the hidden line
    (".aws/credentials", "[default]\n", "[default]\nX"),                # text glued to the hidden line's start
    (".aws/credentials", "[default]\n", "[default]\n#"),               # commenting the hidden line out
    (".ssh/deploy_key", "-----BEGIN", "x"),                             # a file shown by name and size only
])
async def test_an_edit_touching_a_hidden_value_is_refused(home, rel, old, new):
    before = (home / rel).read_bytes()
    out = await _edit(home / rel, old, new, card=not rel.startswith("proj/"))
    assert out["ok"] is False and out.get("code") == "masked", out
    assert (home / rel).read_bytes() == before
    _no_secret(out)


@pytest.mark.parametrize("comment", ['# FAKE note 1113 with a " in it', "# FAKE note 1113 without one"])
@pytest.mark.parametrize("inserted", ['Q="', "Q: |"])
async def test_an_edit_that_would_make_a_hidden_line_tell_its_content_is_refused(home, comment, inserted):
    """Property 5 (max review of #1322, P3 (3)): an inserted line that opens a quote or a block above a hidden comment
    would show, in the next view, whether that comment closes it. Refused either way, so the answer tells nothing."""
    (home / "proj/.env").write_text(f"EMPTY=\n{comment}\nDEBUG=true\n")
    before = (home / "proj/.env").read_bytes()
    out = await _edit(home / "proj/.env", "EMPTY=\n", f"EMPTY=\n{inserted}\n", card=False)
    assert out["ok"] is False and out.get("code") == "masked", out
    assert (home / "proj/.env").read_bytes() == before


def test_an_edit_above_a_hidden_line_left_open_is_allowed():
    """The re-parse check refuses only what changes: a hidden line that leaves a quote open at the file's end doesn't
    stop edits above it, whose lines read the same alone and in the file."""
    real = 'A=true\nB="FAKE-1113 open\n'
    view = masked_view.mask(real)
    assert view.text == "A=true\nB=<hidden>\n" and view.open_at_end
    assert masked_view.edit(view, real, "A=true\n", "A=true\nC=no\n") == ('A=true\nC=no\nB="FAKE-1113 open\n', 1)
    assert isinstance(masked_view.edit(view, real, "A=true", "A=false"), tuple)


async def test_old_string_matches_the_masked_view_only(home):
    out = await _edit(home / "proj/.env", f"API_KEY={ENVV}", "API_KEY=other", card=False)
    assert out["ok"] is False and "does not appear" in out["error"], out
    _no_secret(out)


async def test_a_whole_file_write_over_hidden_values_is_refused(home):
    for rel, card in ((".npmrc", True), ("proj/.env", False), (".ssh/deploy_key", True)):
        before = (home / rel).read_bytes()
        out = await _write(home / rel, "REPLACED=1\n", card=card)
        assert out["ok"] is False and out.get("code") == "masked", (rel, out)
        assert (home / rel).read_bytes() == before


async def test_a_new_env_file_is_written(home):
    """Loosened with the read: main refused any write to a `.env*` name; a new one is now written as a sandboxed
    command could write it, and a file whose lines are all shown can be overwritten."""
    out = await _write(home / "proj/.env.example", "API_KEY=\nDEBUG=false\n", card=False)
    assert out["ok"] is True, out
    out = await _write(home / "proj/.env.example", "API_KEY=\n", card=False)
    assert out["ok"] is True and (home / "proj/.env.example").read_text() == "API_KEY=\n"


@pytest.mark.parametrize("rel", ["proj/server.pem", "proj/deploy.key", ".ssh/id_rsa"])
async def test_writes_to_key_names_stay_refused(home, rel):
    before = (home / rel).read_bytes()
    assert (await _write(home / rel, "x", card=False))["ok"] is False
    assert (await _edit(home / rel, "KEY", "K", card=False))["ok"] is False
    assert (home / rel).read_bytes() == before


async def test_an_ordinary_file_is_edited_and_written_as_before(home):
    """No edit main makes is refused on a file off the list, even one holding a token-like line."""
    out = await _edit(home / "proj/notes.md", "TOKEN=plain-text-in-an-ordinary-file", "TOKEN=changed", card=False)
    assert out["ok"] is True, out
    out = await _write(home / "proj/notes.md", "whole new text\n", card=False)
    assert out["ok"] is True and (home / "proj/notes.md").read_text() == "whole new text\n"


async def test_no_copy_of_a_masked_file_is_kept_as_the_runs_deliverable(home, monkeypatch):
    from server.services import artifact_store, execution_context
    stored = []
    monkeypatch.setattr(artifact_store, "store_bytes", lambda run, title, data, **kw: stored.append(data) or {
        "title": title})
    with execution_context.bind_run(7):
        assert (await _edit(home / "proj/.env", "DEBUG=true", "DEBUG=false", card=False))["ok"] is True
        assert (await _write(home / "proj/.env.new", "A=1\n", card=False))["ok"] is True
        assert (await _edit(home / "proj/notes.md", "second line", "2nd line", card=False))["ok"] is True
    assert stored == [(home / "proj/notes.md").read_bytes()]        # the ordinary file's copy only


# ── nothing else is masked or replaced (the owner's redesign of 2026-12-13, after round 2) ──────────────────────────

#: Round 2's garble probes: masked reads of credential files holding ordinary values ...
ORDINARY_CONFIGS = {
    "proj/.env": ("# Database settings\nDB_HOST=localhost:5432\nHOST=localhost\nNODE_ENV=development\n"
                  "INSTANCE=ec2-203-0-113-10.compute-1.amazonaws.com\nREQUEST_ID=0f8fad5b-d9cb-469f-a165-70867728950e\n"
                  "ROLE=arn:aws:iam::123456789012:role/app-role\n"),
    ".aws/config": "[default]\noutput = json\nregion = us-east-1\n",
    ".ssh/config": "Host box\n  User root\n  HostName 192.168.10.200\n",
    ".config/gh/hosts.yml": "github.com:\n  git_protocol: https\n  user: someone\n",
}
#: ... then an ordinary file holding the same values: read, edited and written exactly as on main.
APP_JS = ("// Database settings\nimport json from './package.json';\nconst db = 'localhost:5432';\n"
          "app.listen(3000, 'localhost');\nconst host = 'ec2-203-0-113-10.compute-1.amazonaws.com';\n"
          "const id = '0f8fad5b-d9cb-469f-a165-70867728950e';\n"
          "const role = 'arn:aws:iam::123456789012:role/app-role';\nconsole.log(process.env.NODE_ENV === 'development');\n")


async def test_ordinary_files_and_other_tools_are_unchanged_after_masked_reads(home):
    for rel, text in ORDINARY_CONFIGS.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
        out = await _read(home / rel)
        assert out["ok"] and (out.get("masked") or out.get("kind") == "masked"), (rel, out)
    app = home / "proj/app.js"
    app.write_text(APP_JS)
    result = await _read(app)
    assert result == {"ok": True, "path": "~/proj/app.js", "content": APP_JS, "truncated": False}
    convo, trace, frames = [], [], []
    args = {"path": str(home / "proj/package.json")}
    tool_loop._record_tool_result("read_file", args, result, frames.append, trace, "{}", convo)
    assert json.dumps(APP_JS) in convo[-1]["content"] and "****" not in str(convo) + str(trace) + str(frames)
    assert trace[-1]["args"] == args and trace[-1]["result"]["content"] == APP_JS
    printed = {"ok": True, "exit_code": 0, "stdout": APP_JS}         # a command printing it: as on main
    tool_loop._record_tool_result("run_command", {"command": "cat proj/app.js"}, printed, frames.append, trace, "{}",
                                  convo)
    assert "****" not in str(convo) + str(trace) and trace[-1]["result"]["stdout"] == APP_JS
    edited = await file_tools.EditFileExecutor().execute(
        {"path": str(app), "old_string": "const db = 'localhost:5432';", "new_string": "const db = 'localhost:5433';"})
    assert edited["ok"] and app.read_text() == APP_JS.replace("5432", "5433")
    written = await file_tools.WriteFileExecutor().execute({"path": str(app), "content": APP_JS})
    assert written["ok"] and app.read_text() == APP_JS


def test_the_gate_is_gone():
    """No value is remembered or replaced across tools: the masked view is all there is."""
    assert not any(hasattr(masked_view, name) for name in ("remember", "scrub", "mask_file", "MAX_FORMS"))


async def test_the_link_check_reads_an_edited_file_back_masked(home):
    out = await tool_loop._read_saved(str(home / "proj/.env"))
    assert out == "API_KEY=<hidden>\nDEBUG=true\nEMPTY=\n"


def test_one_predicate_for_reads_and_writes(home):
    """`CredentialList` (a search's, read once) answers as `_secret_file` (the read side of the write card's
    `_credential`, the same identity machinery) on every row; the write-only names aren't masked."""
    (home / ".zshrc").write_text("export A=1\n")                     # on the list by name only (protected_home_name)
    (home / "Library/LaunchAgents").mkdir(parents=True)
    (home / "Library/LaunchAgents/x.plist").write_text("<plist/>\n")
    creds = workspace_paths.CredentialList()
    rows = [*FILES, *REFUSED, ".aws/photo.png", "proj", ".ssh", "Library/LaunchAgents/x.plist", ".zshrc", "nope/new.txt"]
    for rel in rows:
        path = home / rel
        expected = workspace_paths.is_env_name(path.name) or workspace_paths._secret_file(path)
        assert creds.masked(path) == expected == workspace_paths.masked(path), rel
    assert workspace_paths.masked(home / ".npmrc") and workspace_paths.masked(home / ".aws/credentials")
    for rel in (".zshrc", "Library/LaunchAgents/x.plist", "proj/notes.md"):
        assert not workspace_paths.masked(home / rel), rel
        assert workspace_paths._credential(home / rel) == (rel != "proj/notes.md")    # the write card still holds them


#: Files on #1131's write list that aren't credentials: read exactly as on main (whole, plain text), with home as the
#: working folder. This test passes on main too; that is its point (the coordinator's ruling on audit property 2).
NOT_CREDENTIALS = {
    ".zshrc": "export PATH=$HOME/bin:$PATH\nalias ll='ls -la'\n",
    "Library/LaunchAgents/x.plist": "<?xml version=\"1.0\"?>\n<plist><dict><key>Label</key></dict></plist>\n",
    ".claude/CLAUDE.md": "# My rules\nUse tabs for indentation.\n",
    ".claude/skills/demo/SKILL.md": "---\nname: demo\n---\nDo the demo thing.\n",
}


@pytest.mark.parametrize("rel", NOT_CREDENTIALS)
async def test_run_later_and_settings_files_read_exactly_as_on_main(home, rel):
    (home / rel).parent.mkdir(parents=True, exist_ok=True)
    (home / rel).write_text(NOT_CREDENTIALS[rel])
    out = await _read(home / rel)
    assert out == {"ok": True, "path": "~/" + rel, "content": NOT_CREDENTIALS[rel], "truncated": False}
    word = NOT_CREDENTIALS[rel].split()[1]
    found = await _search(word, home / rel)
    assert found["ok"] is True and found["matches"], (rel, found)


async def test_ripgreps_finding_never_orders_a_masked_file(home, search_mode):
    """In ripgrep's mode the masked files are listed after ripgrep's own, whatever their real bytes hold, so even the
    order of the results says nothing of a hidden value (walk mode: path order, as before)."""
    (home / "proj/zz.txt").write_text("API_KEY appears here too\n")
    out = await _search("API_KEY", home / "proj")
    names = [m["path"].rsplit("/", 1)[-1] for m in out["matches"]]
    assert names == (["zz.txt", ".env"] if search_mode == "ripgrep" else [".env", "zz.txt"])


# ── the masking pass itself ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,shown", [
    ('"https://someone:FAKEpw1113@example.invalid/" = 1\nA=no\n', "<hidden line>\nA=no\n"),    # a user@ key
    ("FAKE0token1113abcdef0123=1\nA=true\n", "<hidden line>\nA=true\n"),            # a key shaped like a token
    ("key: |\n  FAKE-block-1113\n  more\nnext: no\n", "key: |\n  <hidden line>\n  <hidden line>\nnext: no\n"),
    ('A="FAKE\nstill inside\n"\nB=off\n', "A=<hidden>\n<hidden line>\n<hidden line>\nB=off\n"),
    ("T = '''FAKE\nmore'''\nC = false\n", "T = <hidden>\n<hidden line>\nC = false\n"),
    ("# a comment naming FAKE-1113\nA=\n", "<hidden line>\nA=\n"),
    ("A=1\nB=2\n", "A=<hidden>\nB=<hidden>\n"),                                     # numbers too: hidden by default
    # max review of #1322, P3 (1)
    ("RkFLRTEzMjI=\n", "<hidden line>\n"),                                       # a bare token, padded like base64
    ("Rk1LRTEz=\nA=true\n", "<hidden line>\nA=true\n"),                          # base64-ish key: hidden whole
    ("A=true\nhttps://someone:pw=FAKE1113@example.invalid/x\n", "A=true\nhttps://<hidden>@example.invalid/x\n"),
    ("key: |2-\n  FAKE-block-1113\nnext: no\n", "key: |2-\n  <hidden line>\nnext: no\n"),
    ("key: >+\n  FAKE-block-1113\nnext: no\n", "key: >+\n  <hidden line>\nnext: no\n"),
    ("[profile FAKE0token1113abcdef0123]\nA=no\n", "<hidden line>\nA=no\n"),   # a header shaped like a token
    ("[profile someone@example.invalid]\nA=no\n", "<hidden line>\nA=no\n"),    # a header with a user@ part
    ("[default]\nA=no\n", "[default]\nA=no\n"),
])
def test_the_masking_pass(text, shown):
    assert masked_view.mask(text).text == shown


@pytest.mark.parametrize("text", [
    "Dear diary,\nthe password is FAKE-1113 for now.\nRemember it.\n",              # prose: not settings
    "-----BEGIN PRIVATE KEY-----\nRkFLRQ\n-----END PRIVATE KEY-----\n",
    '{"auth": "RkFLRQ", "x": 1}\n',                                                # one-line JSON: not read
    "fakebaretoken\n",                                                              # a bare token, letters only
])
def test_text_that_isnt_settings_is_not_shown_at_all(text):
    assert masked_view.mask(text).lines is None


# ── a credential file under another name: a link out of its folder, a hard link (max review of #1322, P2) ──────────

KUBE = "FAKE-kube-1113-token-dddd"


def _stowed(home):
    """~/.kube/config is a link to a file outside ~/.kube (`ln -s ~/Downloads/k3s.yaml ~/.kube/config`, a stow farm)."""
    (home / "Downloads").mkdir(exist_ok=True)
    (home / "Downloads/k3s.yaml").write_text(f"apiVersion: v1\nkind: Config\ntoken: {KUBE}\n")
    (home / ".kube").mkdir(exist_ok=True)
    (home / ".kube/config").symlink_to(home / "Downloads/k3s.yaml")


@pytest.mark.parametrize("asked", [".kube/config", "Downloads/k3s.yaml"])
async def test_a_listed_file_that_links_out_of_its_folder_is_masked_by_either_name(home, asked):
    _stowed(home)
    out = await _read(home / asked)
    assert out["ok"] and out.get("masked") is True and KUBE not in json.dumps(out), out
    assert out["content"] == "apiVersion: <hidden>\nkind: <hidden>\ntoken: <hidden>\n"


@pytest.mark.parametrize("where", ["", "Downloads"])
async def test_a_search_never_matches_the_target_of_a_listed_link(home, where):
    _stowed(home)
    found = await _search(KUBE, home / where)
    assert found["ok"] and found["files_searched"] and not found["matches"], found


async def test_a_listed_file_linked_from_its_folder_to_dotfiles_is_masked(home):
    (home / "dotfiles").mkdir()
    (home / ".aws/credentials").rename(home / "dotfiles/aws-credentials")
    (home / ".aws/credentials").symlink_to(home / "dotfiles/aws-credentials")
    for asked in (".aws/credentials", "dotfiles/aws-credentials"):
        out = await _read(home / asked)
        assert out.get("masked") is True and AWS not in json.dumps(out), (asked, out)


@pytest.mark.parametrize("direction", ["into the folder", "out of the folder"])
async def test_a_hard_link_of_a_listed_file_is_masked(home, direction):
    import os
    if direction == "into the folder":                       # a file elsewhere, hard linked into ~/.aws
        (home / "proj/creds.ini").write_text(f"[default]\nkey = {AWS}\n")
        os.link(home / "proj/creds.ini", home / ".aws/config")
    else:                                                    # ~/.aws/credentials hard linked into the project
        os.link(home / ".aws/credentials", home / "proj/creds.ini")
    out = await _read(home / "proj/creds.ini")
    assert out.get("masked") is True and AWS not in json.dumps(out), out
    found = await _search(AWS, home / "proj")
    assert not found["matches"], found


async def test_an_ordinary_hard_link_reads_as_before(home):
    import os
    (home / "proj/a.txt").write_text("hello 1113\n")
    os.link(home / "proj/a.txt", home / "proj/b.txt")
    out = await _read(home / "proj/b.txt")
    assert out == {"ok": True, "path": "~/proj/b.txt", "content": "hello 1113\n", "truncated": False}


async def test_writing_the_target_of_a_listed_link_asks_the_credential_card(home):
    """#1131's write card judges the same way: the file ~/.kube/config links to is a credential file."""
    _stowed(home)
    out = await file_tools.WriteFileExecutor().execute({"path": str(home / "Downloads/k3s.yaml"), "content": "x\n"})
    assert out["ok"] is False and KUBE in (home / "Downloads/k3s.yaml").read_text()
    assert workspace_paths._credential(home / "Downloads/k3s.yaml")


async def test_a_listed_file_is_judged_as_asked_too(home, monkeypatch):
    """Without the link scan (past its cap, or a folder it skips), ~/.kube/config that links out of ~/.kube is still
    masked by the path the model asked for."""
    monkeypatch.setattr(workspace_paths, "SECRET_SCAN_CAP", 0)
    _stowed(home)
    out = await _read(home / ".kube/config")
    assert out.get("masked") is True and KUBE not in json.dumps(out), out
    out = await _read(home / "Downloads/k3s.yaml")             # by its own name, past the cap: read as it is
    assert KUBE in out["content"]


async def test_every_link_on_the_way_is_judged_as_for_a_write(home, monkeypatch):
    """Round 2, P3-1: proj/x -> ~/.kube/config -> ~/Downloads/k3s.yaml. Neither the path asked for nor the file read
    is in ~/.kube; the link on the way is (`_link_hops`, as #1131's write card reads it). Without the link scan."""
    monkeypatch.setattr(workspace_paths, "SECRET_SCAN_CAP", 0)
    _stowed(home)
    (home / "proj/x").symlink_to(home / ".kube/config")
    out = await _read(home / "proj/x")
    assert out.get("masked") is True and KUBE not in json.dumps(out), out


def test_the_link_scan_is_kept_until_a_listed_folder_changes(home, monkeypatch):
    """Round 2, P3-2: the scan runs once, not on every judgement, and again when a link in a listed folder changes."""
    import os
    walked = []
    real_walk = os.walk
    monkeypatch.setattr(os, "walk", lambda *a, **k: (walked.append(a[0]), real_walk(*a, **k))[1])
    target = home / "Downloads/k3s.yaml"
    target.parent.mkdir()
    target.write_text("token: x\n")
    assert not workspace_paths.masked(target)
    first = len(walked)
    assert first and not workspace_paths.masked(target) and len(walked) == first          # kept
    (home / ".kube").mkdir()
    (home / ".kube/config").symlink_to(target)
    assert workspace_paths.masked(target) and len(walked) > first                         # scanned again


def test_listed_files_under_library_are_scanned_but_browser_profiles_are_not(home):
    """glab-cli's config under ~/Library is a credential file the scan covers (a link out of it is masked); the browser
    profiles and keychains on the list are judged only by where they are."""
    glab = home / "Library/Application Support/glab-cli"
    glab.mkdir(parents=True)
    (home / "Downloads").mkdir()
    (home / "Downloads/glab.yml").write_text("token: x\n")
    (glab / "config.yml").symlink_to(home / "Downloads/glab.yml")
    assert workspace_paths.masked(home / "Downloads/glab.yml")
    chrome = home / "Library/Application Support/Google/Chrome"
    chrome.mkdir(parents=True)
    (home / "Downloads/prefs.json").write_text("{}\n")
    (chrome / "Preferences").symlink_to(home / "Downloads/prefs.json")
    assert not workspace_paths.masked(home / "Downloads/prefs.json")
    assert workspace_paths.masked(chrome / "Preferences")                                 # by where it is


# ── #1317's encodings: a masked edit keeps every hidden byte (max review of the redesign, B1/B2) ───────────────────

ODD_BYTES = {
    "a value that isn't UTF-8 and a GBK comment": (b"API_KEY=FAKE-p\xe9ss-1113\n# \xd7\xa2\xca\xcd note\n"
                                                   b"DEBUG=true\n"),
    "a GBK file": "API_KEY=FAKE-1113-值\n# 注释\nDEBUG=true\n".encode("gbk"),
    "UTF-16 with a mark": "﻿API_KEY=FAKE-1113-value\n# note\nDEBUG=true\n".encode("utf-16-le"),
}


@pytest.mark.parametrize("case", ODD_BYTES)
async def test_a_masked_edit_keeps_every_hidden_byte(home, case):
    env = home / "proj/.env"
    env.write_bytes(ODD_BYTES[case])
    out = await _edit(env, "DEBUG=true", "DEBUG=false", card=False)
    assert out["ok"] is True and "encoding" not in out, out
    before = ODD_BYTES[case]
    if case == "UTF-16 with a mark":
        expected = before.decode("utf-16").replace("DEBUG=true", "DEBUG=false").encode("utf-16-le")
        expected = expected if expected.startswith(b"\xff\xfe") else b"\xff\xfe" + expected
    else:
        expected = before.replace(b"DEBUG=true", b"DEBUG=false")
    assert env.read_bytes() == expected


@pytest.mark.parametrize("case", ODD_BYTES)
async def test_a_masked_read_says_nothing_about_hidden_bytes(home, case):
    env = home / "proj/.env"
    env.write_bytes(ODD_BYTES[case])
    out = await _read(env)
    assert out["ok"] and out.get("masked") is True, out
    assert "encoding" not in out and "0x" not in out["content"] and "⟨" not in json.dumps(out), out
    assert out["content"].endswith("DEBUG=true\n") and "FAKE" not in json.dumps(out)


async def test_a_listed_secret_that_cant_be_read_is_passed_over(home):
    """A listed name that is a link to itself can't be stat'ed: ordinary files still read and search as on main, and
    the other credential files are still masked."""
    (home / ".kube").symlink_to(home / ".kube")                    # ELOOP
    assert not workspace_paths.masked(home / "proj/notes.md")
    out = await _read(home / "proj/notes.md")
    assert out == {"ok": True, "path": "~/proj/notes.md", "content": FILES["proj/notes.md"], "truncated": False}
    found = await _search("second line", home / "proj")
    assert found["ok"] and found["matches"], found
    assert (await _read(home / ".npmrc")).get("masked") is True


async def test_read_file_judges_the_file_it_opened_too(home, monkeypatch):
    """Defence in depth: should the judgement by name miss a file (swapped after the check), the file actually opened
    is judged again by its own path (`fd_path`)."""
    monkeypatch.setattr(file_tools, "_hidden", lambda path, asked, base: False)
    out = await _read(home / ".npmrc")
    assert out.get("masked") is True and NPM not in json.dumps(out), out


async def test_search_judges_the_checked_and_opened_file_not_only_the_walked_path(home, monkeypatch):
    """proj/link -> ~/.npmrc: should the walked path's judgement miss it, the resolved and opened file are judged."""
    (home / "proj/link").symlink_to(home / ".npmrc")
    real_masked = workspace_paths.CredentialList.masked
    monkeypatch.setattr(workspace_paths.CredentialList, "masked",
                        lambda self, path: False if path.name == "link" else real_masked(self, path))
    found = await _search(NPM, home / "proj")
    assert found["ok"] and not found["matches"] and NPM not in json.dumps(found["matches"]), found


async def test_the_note_for_a_link_named_env_says_any_command_can_read_it(home):
    """A link named `.env` to a file named otherwise is told as a `.env` (sandboxed commands can read it), not as a home
    credential file that sandboxed commands can't."""
    (home / "proj/settings.txt").write_text(f"API_KEY={ENVV}\nDEBUG=true\n")
    (home / "proj/sub").mkdir()
    (home / "proj/sub/.env").symlink_to(home / "proj/settings.txt")
    out = await _read(home / "proj/sub/.env")
    assert out.get("masked") is True and "sandboxed ones included" in out["note"], out
    assert "sandboxed commands can't" not in out["note"]


# ── delta review of ea027ec43: bytes no codec reads in a shown part (P3-1..P3-4) ──────────────────────────────────

#: Mostly UTF-8 (so read as UTF-8, #1317), with one byte that isn't, in a quoted key the view shows.
ODD_KEY = b'# caf\xc3\xa9 caf\xc3\xa9 caf\xc3\xa9 caf\xc3\xa9\n"k\xffey" = FAKE-odd-1113\nDEBUG=true\n'


async def test_a_masked_search_result_always_encodes_as_utf8(home):
    (home / "proj/.env").write_bytes(ODD_KEY)
    found = await _search("ey", home / "proj")
    assert found["ok"] and found["matches"], found
    json.dumps(found, ensure_ascii=False).encode("utf-8")          # no lone surrogate
    assert "⟨0xFF⟩" in found["matches"][0]["text"] and "FAKE" not in json.dumps(found)


async def test_a_masked_read_explains_a_byte_marker_and_an_edit_can_copy_it(home):
    env = home / "proj/.env"
    env.write_bytes(ODD_KEY)
    out = await _read(env)
    assert "⟨0xFF⟩" in out["content"] and "⟨0xNN⟩" in out["note"], out
    edited = await _edit(env, '"k⟨0xFF⟩ey" = <hidden>\nDEBUG=true', '"k⟨0xFF⟩ey" = <hidden>\nDEBUG=no',
                         card=False)
    assert edited["ok"] is False and edited.get("code") == "masked"     # touching the hidden line: refused, as ever
    edited = await _edit(env, "DEBUG=true", "DEBUG=no", card=False)
    assert edited["ok"] is True and env.read_bytes() == ODD_KEY.replace(b"DEBUG=true", b"DEBUG=no")
    env.write_bytes(ODD_KEY.replace(b"FAKE-odd-1113", b""))            # the marker's line shown in full
    edited = await _edit(env, '"k⟨0xFF⟩ey" = \n', '"k⟨0xFF⟩ey" = \nNEW=\n', card=False)
    assert edited["ok"] is True, edited
    assert env.read_bytes() == ODD_KEY.replace(b"FAKE-odd-1113", b"").replace(b'= \n', b'= \nNEW=\n')


async def test_a_masked_edit_the_encoding_cant_hold_names_no_encoding(home):
    env = home / "proj/.env"
    env.write_bytes("API_KEY=FAKE-1113-值\n# 注释\nDEBUG=true\n".encode("gbk"))
    out = await _edit(env, "DEBUG=true", "DEBUG=\U0001F600", card=False)
    assert out["ok"] is False and "GB" not in out["error"] and "GBK" not in json.dumps(out), out


def test_the_warm_up_and_the_judgement_share_one_cached_scan(home, monkeypatch):
    """With a listed secret that can't be stat'ed, the warm-up scans the same list the judgement uses, so the second
    judgement doesn't scan again."""
    import os
    (home / ".kube").symlink_to(home / ".kube")
    walked = []
    real_walk = os.walk
    monkeypatch.setattr(os, "walk", lambda *a, **k: (walked.append(a[0]), real_walk(*a, **k))[1])
    workspace_paths.warm_secret_identities()
    first = len(walked)
    assert not workspace_paths.masked(home / "proj/notes.md")
    assert not workspace_paths.masked(home / "proj/notes.md")
    assert len(walked) == first


# ── cost (cloud audit of #1322, P2): masking is linear in the file's size, off the event loop, and capped ─────────
#: Lines a regex with overlapping runs would backtrack on, each built at a given size in bytes (`n`), between two
#: settings, and whether the file is an ssh config / .netrc (`Keyword value` lines).
SLOW_LINES = {
    "section": ('"[" + " " * n + "x"', False),
    "double section": ('"[[" + " " * n + "]x"', False),
    "spaces around a bracket": ('" " * (n // 2) + "[" + " " * (n // 2)', False),
    "KEY=value with a space run": ('"A=x" + " " * n + "y"', False),
    "key: value with a space run": ('"a: x" + " " * n + "y"', False),
    "Keyword value (ssh config, .netrc)": ('" " * (n // 2) + "x y" + " " * (n // 2) + "z"', True),
    "many short settings": ('"".join(f"K{i}=v{i}\\n" for i in range(n // 16)).rstrip("\\n")', False),
}
_TIMED = """
import json, sys, time
from server.services import masked_view
shape, keys = json.loads(sys.stdin.read())

def best(n):
    text = "A=1\\n" + eval(shape) + "\\nB=2\\n"
    times = []
    for _ in range(3):
        start = time.perf_counter()
        masked_view.mask(text, whitespace_keys=keys)
        times.append(time.perf_counter() - start)
    return min(times), len(text.encode())

small, size_small = best(250_000)
large, size_large = best(1_000_000)
cap, size_cap = best(masked_view.MAX_BYTES - 64)
assert size_cap <= masked_view.MAX_BYTES, size_cap
print(json.dumps({"small": small, "large": large, "cap": cap}))
"""


@pytest.mark.parametrize("name", SLOW_LINES)
def test_masking_time_grows_linearly_with_the_file_whatever_its_lines(name, tmp_path):
    """Before (cloud audit of #1322): a backtracking pattern took time quadratic in a line's length (`[` + 8 000 spaces
    + `x`: 5 s; at the 2 MB cap, hours), on the event loop. Judged by growth, not a runner's speed: 4x the bytes takes
    under 8x the time (linear ~4x, quadratic ~16x), and the cap itself masks in under 10 s. Timed in a child process
    (best of 3 at each size) so a regression fails by its time limit, not a hang."""
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "PYTHONPATH": str(root)}
    try:
        done = subprocess.run([sys.executable, "-c", _TIMED], input=json.dumps(SLOW_LINES[name]), cwd=root, env=env,
                              capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        pytest.fail(f"{name}: masking ran over 120 s")
    assert done.returncode == 0, done.stderr
    took = json.loads(done.stdout)
    # a floor of 5 ms on the small run: below it, the ratio is timer noise, and 4x of 5 ms is still linear-fast
    assert took["large"] / max(took["small"], 0.005) < 8, (name, took)
    assert took["cap"] < 10, (name, took)


def _off_the_loop(monkeypatch):
    import threading
    seen = []
    real = masked_view.mask

    def mask(*a, **k):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(*a, **k)
    monkeypatch.setattr(masked_view, "mask", mask)
    return seen


async def test_read_file_masks_off_the_event_loop(home, monkeypatch):
    seen = _off_the_loop(monkeypatch)
    out = await _read(home / "proj/.env")
    assert out["ok"] is True and out.get("masked") is True, out
    assert seen and not any(seen), seen


async def test_edit_file_masks_off_the_event_loop(home, monkeypatch):
    seen = _off_the_loop(monkeypatch)
    assert (await _edit(home / "proj/.env", "DEBUG=true", "DEBUG=false", card=False))["ok"] is True
    assert seen and not any(seen), seen


async def test_write_file_over_a_masked_file_masks_off_the_event_loop(home, monkeypatch):
    seen = _off_the_loop(monkeypatch)
    assert (await _write(home / "proj/.env", "REPLACED=1\n", card=False))["ok"] is False
    assert seen and not any(seen), seen


async def test_search_masks_off_the_event_loop(home, monkeypatch):
    seen = _off_the_loop(monkeypatch)
    await file_tools.SearchFilesExecutor().execute({"query": "DEBUG", "path": str(home / "proj")})
    assert seen and not any(seen), seen


async def test_the_link_check_masks_off_the_event_loop(home, monkeypatch):
    seen = _off_the_loop(monkeypatch)
    assert await tool_loop._read_saved(str(home / "proj/.env")) == "API_KEY=<hidden>\nDEBUG=true\nEMPTY=\n"
    assert seen and not any(seen), seen


def _over_the_cap(home):
    env = home / "proj/.env"
    env.write_text(f"API_KEY={ENVV}\nDEBUG=true\n" + "# filler\n" * (masked_view.MAX_BYTES // 9 + 1))
    assert env.stat().st_size > masked_view.MAX_BYTES
    return env


async def test_a_masked_file_over_the_cap_is_shown_by_name_and_size_and_says_why(home, monkeypatch):
    env = _over_the_cap(home)
    seen = _off_the_loop(monkeypatch)
    out = await _read(env)
    assert out["ok"] is True and out["kind"] == "masked" and "content" not in out, out
    assert out["size"] == env.stat().st_size and "2 MB" in out["note"], out
    assert not seen, "a file over the cap is never parsed"
    _no_secret(out)


async def test_a_masked_file_over_the_cap_is_never_edited_or_overwritten(home):
    env = _over_the_cap(home)
    before = env.read_bytes()
    out = await _edit(env, "DEBUG=true", "DEBUG=false", card=False)
    assert out["ok"] is False and out.get("code") == "masked" and "2 MB" in out["error"], out
    out = await _write(env, "REPLACED=1\n", card=False)
    assert out["ok"] is False and out.get("code") == "masked" and "2 MB" in out["error"], out
    assert env.read_bytes() == before
    _no_secret(out)
