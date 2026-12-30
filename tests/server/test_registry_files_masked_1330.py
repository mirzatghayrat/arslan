"""#1330: a project's own `.npmrc`, `.pypirc` and `.yarnrc.yml` read as its `.env` does, as the masked view, in any
folder. Their registry and scope lines stay readable, since a project is worked on with them: only the sign-ins are
hidden. The user's own at home keep every value hidden (#1113)."""
import json

import pytest

from server.orchestrator import tool_loop
from server.registry import file_tools
from server.services import masked_view, workspace_paths
from tests.server.test_masked_read_1113 import home  # noqa: F401 — a scratch HOME that is the working folder

TOKEN, IDENT, PW = "FAKE-registry-1330-aaaa", "someone:FAKE-1330-bbbb", "FAKEpw1330"
FILES = {
    ".npmrc": (f"""registry=https://registry.example/npm/
@acme:registry=https://npm.acme.example/
//npm.acme.example/:_authToken={TOKEN}
//npm.acme.example/:always-auth=true
//registry.example/:_password="{PW}"
_auth = {TOKEN}
//ci.example/:_authToken=${{NPM_TOKEN}}
https-proxy=http://someone:{PW}@proxy.example:8080/
proxy=someone:{PW}@proxy.example
node-linker=hoisted
save-exact=true
# old: {TOKEN}
""", """registry=https://registry.example/npm/
@acme:registry=https://npm.acme.example/
//npm.acme.example/:_authToken=<hidden>
//npm.acme.example/:always-auth=true
//registry.example/:_password=<hidden>
_auth = <hidden>
//ci.example/:_authToken=${NPM_TOKEN}
https-proxy=<hidden>
proxy=<hidden>
node-linker=hoisted
save-exact=true
<hidden line>
"""),
    ".pypirc": (f"""[distutils]
index-servers = acme
[acme]
repository = https://pypi.acme.example/simple/
username = __token__
password = {TOKEN}
[other]
repository: https://someone:{PW}@pypi.example/
password =
    {PW}
[third]
password = {PW}
    more = {PW}
""", """[distutils]
index-servers = acme
[acme]
repository = https://pypi.acme.example/simple/
username = __token__
password = <hidden>
[other]
repository: <hidden>
password =
    <hidden line>
[third]
password = <hidden>
    <hidden line>
"""),
    ".yarnrc.yml": (f"""nodeLinker: node-modules
yarnPath: .yarn/releases/yarn-4.5.0.cjs
npmRegistryServer: "https://registry.example/npm/"
npmAuthToken: {TOKEN}
npmScopes:
  acme:
    npmRegistryServer: 'https://npm.acme.example'
    npmAuthIdent: "{IDENT}"
    npmAlwaysAuth: true
npmRegistries:
  "//npm.acme.example":
    npmAuthToken: "${{NPM_TOKEN:-{PW}}}"
httpProxy: "http://someone:{PW}@proxy.example"
plugins:
  - path: .yarn/plugins/one.cjs
    spec: "@yarnpkg/plugin-one"
""", """nodeLinker: node-modules
yarnPath: .yarn/releases/yarn-4.5.0.cjs
npmRegistryServer: "https://registry.example/npm/"
npmAuthToken: <hidden>
npmScopes:
  acme:
    npmRegistryServer: 'https://npm.acme.example'
    npmAuthIdent: <hidden>
    npmAlwaysAuth: true
npmRegistries:
  "//npm.acme.example":
    npmAuthToken: <hidden>
httpProxy: <hidden>
plugins:
  - path: .yarn/plugins/one.cjs
    spec: "@yarnpkg/plugin-one"
"""),
}
#: (file, a line read_file shows in full, what it becomes).
EDITS = [(".npmrc", "node-linker=hoisted", "node-linker=isolated\n//b.example/:_authToken=${B_TOKEN}"),
         (".pypirc", "https://pypi.acme.example/simple/", "https://pypi.acme.example/legacy/"),
         (".yarnrc.yml", "nodeLinker: node-modules", "nodeLinker: pnp")]


@pytest.fixture(params=["app", "app/packages/one"])
def folder(home, request):  # noqa: F811
    """A project's folder, or one deeper in it, that holds the three files."""
    (at := home / request.param).mkdir(parents=True)
    for name, (text, _) in FILES.items():
        (at / name).write_text(text)
    return at


def _clean(out):
    assert not any(value in str(out) for value in (TOKEN, IDENT, PW, "bbbb")), out


@pytest.mark.parametrize("name", FILES)
async def test_a_projects_registry_file_is_read_with_only_its_sign_ins_hidden(folder, name):
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / name)})
    assert out["ok"] is True and out["masked"] is True and out["content"] == FILES[name][1]
    assert f"{name} is a project's package registry file" in out["note"]
    _clean(out)


@pytest.mark.parametrize("name", FILES)
async def test_a_search_goes_by_what_is_shown(folder, name, monkeypatch):
    for rg in (file_tools._rg_binary(), None):
        monkeypatch.setattr(file_tools, "_rg_binary", lambda rg=rg: rg)
        for query, found in ((TOKEN, False), (PW, False), ("acme.example", True)):
            out = await file_tools.SearchFilesExecutor().execute({"query": query, "path": str(folder), "glob": name})
            assert out["ok"] and bool(out["matches"]) is found
            _clean({**out, "query": ""})


@pytest.mark.parametrize("name, old, new", EDITS)
async def test_an_ordinary_line_is_edited_and_a_hidden_one_is_not(folder, name, old, new):
    edit = file_tools.EditFileExecutor()
    file_tools.approve_run_later((folder / name).resolve())
    out = await edit.execute({"path": str(folder / name), "old_string": old, "new_string": new})
    assert out["ok"] is True, out
    assert (folder / name).read_text() == FILES[name][0].replace(old, new)
    hidden = next(line for line in FILES[name][1].splitlines() if "<hidden>" in line)
    for gone in (hidden, hidden.split("<")[0] + TOKEN):
        file_tools.approve_run_later((folder / name).resolve())
        out = await edit.execute({"path": str(folder / name), "old_string": gone, "new_string": "x"})
        assert out["ok"] is False and out["code"] == "masked", out
        _clean(out)
    file_tools.approve_run_later((folder / name).resolve())
    out = await file_tools.WriteFileExecutor().execute({"path": str(folder / name), "content": "x"})
    assert out["ok"] is False and out["code"] == "masked"
    assert (folder / name).read_text() == FILES[name][0].replace(old, new)


async def test_one_that_holds_no_sign_in_is_written_whole(folder):
    (folder / ".yarnrc.yml").write_text("nodeLinker: node-modules\n")
    file_tools.approve_run_later((folder / ".yarnrc.yml").resolve())
    out = await file_tools.WriteFileExecutor().execute({"path": str(folder / ".yarnrc.yml"), "content": "nodeLinker: pnp\n"})
    assert out["ok"] is True and (folder / ".yarnrc.yml").read_text() == "nodeLinker: pnp\n"


async def test_the_link_check_and_a_link_read_it_the_same_way(folder):
    rel = folder.relative_to(folder.parents[len(folder.parts) - 1 - folder.parts.index("app")])
    assert await tool_loop._read_saved(str(rel / ".npmrc")) == FILES[".npmrc"][1]
    (folder / "plain.txt").symlink_to(folder / ".npmrc")
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / "plain.txt")})
    assert out["content"] == FILES[".npmrc"][1]
    (folder / ".npmrc").rename(folder / "kept")
    (folder / ".npmrc").symlink_to(folder / "kept")          # by the name asked for, too
    out = await file_tools.ReadFileExecutor().execute({"path": str(folder / ".npmrc")})
    assert out["content"] == FILES[".npmrc"][1] and ".npmrc is a project's package registry file" in out["note"]
    assert "its tokens, passwords and other sign-ins hidden" in out["note"] and "every value" not in out["note"]
    file_tools.approve_run_later((folder / "kept").resolve())
    out = await file_tools.EditFileExecutor().execute(
        {"path": str(folder / ".npmrc"), "old_string": "linker=hoisted", "new_string": "linker=pnp"})
    assert out["ok"] is True and "linker=pnp" in (folder / "kept").read_text()
    found = await file_tools.SearchFilesExecutor().execute({"query": "linker=pnp", "path": str(folder), "glob": ".npmrc"})
    assert found["matches"] and TOKEN not in str(found)


@pytest.mark.parametrize("name", [".npmrc", ".pypirc"])
@pytest.mark.parametrize("linked", [False, True])
async def test_the_users_own_at_home_hides_every_value_still(home, name, linked):  # noqa: F811
    (home / "dotfiles").mkdir()
    (home / name).unlink(missing_ok=True)
    if linked:
        (home / name).symlink_to(home / "dotfiles" / name[1:])
    (home / name).write_text(FILES[name][0])
    out = await file_tools.ReadFileExecutor().execute({"path": str(home / name)})
    assert out["masked"] is True and "https://" not in out["content"] and "one of the user's credential files" in out["note"]
    assert not workspace_paths.own_registry_file(home / name)


async def test_yarns_own_at_home_is_on_no_list_and_reads_as_a_projects(home):  # noqa: F811
    (home / ".yarnrc.yml").write_text(FILES[".yarnrc.yml"][0])
    out = await file_tools.ReadFileExecutor().execute({"path": str(home / ".yarnrc.yml")})
    assert out["content"] == FILES[".yarnrc.yml"][1]          # before, it was read whole


@pytest.mark.parametrize("line", [
    "registry=https://a.example/?key=FAKE", "registry=https://npm.example/Ab1Cd2Ef/me/", "x=ghp" + "_" + "a1" * 12,
    "registry=//someone@a.example", 'registry="https://a.example', "acme: {npmAuthToken: FAKE}", "key=FAKE", "cafile=-----BEGIN",
    "otp=123456", "a=b=FAKE", "registry=https://a.example # FAKE", "cookie: FAKE", "npmPublishRegistry: ${A:-FAKE}"])
def test_a_value_that_could_hold_a_sign_in_is_hidden(line):
    view = masked_view.mask(f"a=true\n{line}\nb=true\n", registry=True)
    assert view.lines[1].hidden and "FAKE" not in view.text and "someone" not in view.text


def test_the_other_masked_files_are_as_they_were():
    text = "registry=https://a.example/\nTOKEN=${TOKEN}\n"
    assert masked_view.mask(text).text == "registry=<hidden>\nTOKEN=<hidden>\n"
    assert json.dumps(sorted(workspace_paths._REGISTRY_FILES)) == '[".npmrc", ".pypirc", ".yarnrc.yml"]'
