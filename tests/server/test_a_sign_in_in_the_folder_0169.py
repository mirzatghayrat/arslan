"""v0.1.69: a built-in site that takes uploads asks where the work folder holds a sign-in for it
(`server/services/folder_signins.py`, `net_policy._signs_in`). Every token here is made up as the test runs."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import subprocess
import sys
import threading
import zlib
from pathlib import Path

import pytest
from sqlalchemy import text as sql

from server.orchestrator import command_gate, untrusted
from server.services import (command_sandbox, folder_signins, net_policy, permission_store, permissions, sandbox_proxy, sent_to,
                             terminal_exec)
from tests.server.sbx.test_net_a_proxy import CONV, OTHER, _fresh, _setting, _turn, _user_says, api  # noqa: F401
from tests.server.test_net_a_gate import _Cards, _dispatch, _Exec

GITHUB, NPM, YARN, PYPI, CRATES, GEMS = ("github.com", "registry.npmjs.org", "registry.yarnpkg.com", "upload.pypi.org",
                                         "crates.io", "rubygems.org")
BUILT_IN = [GITHUB, NPM, YARN, CRATES, GEMS]                   # by name; the other asks whatever the folder holds
UPLOADS = [*BUILT_IN, PYPI]
FILL = "Zq7" * 14
GH, FINE, NPM_, PY, CIO, GEM = (f"gh{'p'}_{FILL}", f"github{'_pat_'}{FILL}", f"np{'m_'}{FILL}", f"py{'pi-'}{FILL}", f"ci{'o'}{FILL}",
                                f"ruby{'gems_'}{'a1' * 24}")
PLAIN = "s3cr3tV4lue" + "9"
JSR_ = f"jsr{'p_'}{(FILL * 2)[:29]}"


def _jsr_check(word: str) -> str:
    """The six characters JSR's own `generate_token` puts after `word`, written the other way round than the reader."""
    number, digits = zlib.crc32(word.encode()), "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    return "".join(digits[number // 62 ** place % 62] for place in range(5, -1, -1))


JSR = JSR_ + _jsr_check(JSR_)
YES = {"approved": True, "scope": "conversation", "by": "mac"}


class _Answers:
    def __init__(self, answer=None):
        self.frames, self.answer = [], answer or {"approved": False, "by": "mac"}

    async def __call__(self, frame):
        self.frames.append(frame)
        return {**self.answer, "call_id": frame["call_id"]}


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setattr(Path, "home", lambda: folder)
    return folder


@pytest.fixture
def work(home) -> Path:
    folder = home / "code" / "app"
    folder.mkdir(parents=True)
    return folder


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@contextlib.asynccontextmanager
async def _command(folder: Path | None, conversation: str = CONV, *, asker=None, sends=frozenset(), turn: bool = True):
    async with _turn(conversation, asker=asker) if turn else contextlib.nullcontext():
        run = await net_policy.start_run("npm run release", folder=folder, sends=sends)
        try:
            yield run
        finally:
            net_policy.end_run(run)


async def _reached(run, hosts=BUILT_IN) -> list[str]:
    return [host for host in hosts if await net_policy.admits(run, host)]


# ── which sites ──────────────────────────────────────────────────────────────

def test_a_built_in_site_that_takes_uploads_has_a_row_and_a_download_host_has_none():
    only_downloads = {"static.crates.io", "files.pythonhosted.org", "codeload.github.com", "objects.githubusercontent.com",
                      "release-assets.githubusercontent.com", "index.crates.io", "fonts.googleapis.com", "fonts.gstatic.com",
                      "deno.land", "cdn.playwright.dev", "releases.astral.sh"}
    rows = {host for site in folder_signins.SITES for host in site.hosts}
    under_one = {"api.github.com", "index.rubygems.org"}
    # a new host goes to one side or the other
    assert net_policy.PACKAGE_HOSTS | net_policy.READ_HOSTS == rows | under_one | only_downloads
    for host in only_downloads | net_policy.UNREAD_HOSTS | net_policy.DOWNLOAD_HOSTS:
        assert folder_signins.site_of(host) is None, host
    for host in [*UPLOADS, "jsr.io", "api.github.com", "uploads.github.com", "gist.github.com", "test.pypi.org", *under_one]:
        assert folder_signins.site_of(host) is not None, host


# ── what counts ──────────────────────────────────────────────────────────────

GIT = '[remote "origin"]\n\turl = '
HELD = [
    (".git/config", f"{GIT}https://me:{PLAIN}@github.com/team/app.git\n", GITHUB, "line 2"),
    (".git/config", f"{GIT}https://{GH}@github.com/team/app.git\n", GITHUB, "line 2"),
    (".git/config", f'[http "https://github.com/"]\n\textraheader = AUTHORIZATION: basic {PLAIN}\n', GITHUB, "line 2"),
    (".git/config", f"[http]\n\textraHeader = Authorization: Bearer {PLAIN}\n", GITHUB, "line 2"),
    (".git/config", f'[http "https://github.com/"] extraheader = "AUTHORIZATION: basic {PLAIN}"\n', GITHUB, "line 1"),
    (".git/config", f'[url "https://me:{PLAIN}@github.com/"]\n\tinsteadOf = gh:\n', GITHUB, "line 1"),
    (".git/config", "[credential]\n\thelper = store --file=.secrets/store\n", GITHUB, "line 2"),
    (".git/config", '[credential]\n\thelper = "!f() { echo password=$(cat .t); }; f"\n', GITHUB, "line 2"),
    (".git/worktrees/one/config.worktree", f"{GIT}https://me:{PLAIN}@github.com/a/b\n", GITHUB, "line 2"),
    (".git/modules/lib/ui/config", f"{GIT}https://me:{PLAIN}@github.com/a/b\n", GITHUB, "line 2"),
    (".gitmodules", f'[submodule "a"]\n\turl = https://me:{PLAIN}@github.com/a/b\n', GITHUB, "line 2"),
    (".npmrc", f"//registry.npmjs.org/:_authToken={NPM_}\n", NPM, "line 1"),
    (".npmrc", f"\n//registry.npmjs.org/:_authToken={PLAIN}\n", NPM, "line 2"),
    (".npmrc", f"_auth = {PLAIN}\n", NPM, "line 1"),
    (".npmrc", f"//npm.pkg.github.com/:_authToken={PLAIN}\n", GITHUB, "line 1"),
    (".yarnrc", f'"//registry.yarnpkg.com/:_authToken" "{PLAIN}"\n', YARN, "line 1"),
    (".yarnrc.yml", f'npmAuthToken: "{PLAIN}"\n', YARN, "line 1"),
    (".yarnrc.yml", f'npmRegistries:\n  "//registry.npmjs.org":\n    npmAlwaysAuth: true\n    npmAuthToken: {PLAIN}\n', NPM, "line 4"),
    (".env", f"GITHUB_TOKEN={PLAIN}\n", GITHUB, "GITHUB_TOKEN"),
    (".env.local", f"export NPM_TOKEN='{PLAIN}'\n", NPM, "NPM_TOKEN"),
    (".envrc", f"export TWINE_PASSWORD={PLAIN}\n", PYPI, "TWINE_PASSWORD"),
    ("deploy.env", f"CARGO_REGISTRY_TOKEN: {PLAIN}\n", CRATES, "CARGO_REGISTRY_TOKEN"),
    (".env", f"GEM_HOST_API_KEY={PLAIN}\n", GEMS, "GEM_HOST_API_KEY"),
    (".env", f"MY_OWN_NAME={GH}\n", GITHUB, "line 1"), (".env", f"X={FINE}\n", GITHUB, "line 1"),
    (".env", f"#old={NPM_}\n", NPM, "line 1"), (".env", f"A={PY}\n", PYPI, "line 1"),
    (".env", f"A={CIO}\n", CRATES, "line 1"), (".env", f"A={GEM}\n", GEMS, "line 1"),
    (".env.example", f"A={GH}\n", GITHUB, "line 1"), (".env", f"A={JSR}\n", "jsr.io", "line 1"),
    (".env", f"PNPM_CONFIG__AUTH={PLAIN}\n", NPM, "PNPM_CONFIG__AUTH"),
]


def _look(work: Path, home: Path) -> dict[str, str]:
    return folder_signins.look(work, home)


@pytest.mark.parametrize("below", ["", "packages/api/"], ids=["top", "below"])
@pytest.mark.parametrize(("name", "text", "host", "place"), HELD, ids=[f"{n}-{i}" for i, (n, *_) in enumerate(HELD)])
def test_a_sign_in_is_found_and_only_its_site_and_its_place_are_said(work, home, below, name, text, host, place):
    _write(work, below + name, text)
    found = _look(work, home)
    site = folder_signins.site_of(host)
    assert list(found) == [site.hosts[0]]
    said = found[site.hosts[0]]
    assert said.startswith(below + name + ", line ") and place in said
    assert not [value for value in (PLAIN, FILL, "a1a1") if value in said]


@pytest.mark.parametrize(("name", "text"), [
    (".git/config", f"{GIT}https://github.com/team/app.git\n[branch \"main\"]\n\tremote = origin\n"),
    (".git/config", f"{GIT}git@github.com:team/app.git\n"), (".git/config", f"{GIT}https://me@github.com/team/app.git\n"),
    (".git/config", f"{GIT}https://me:{PLAIN}@git.example/team/app.git\n"),
    (".git/config", '[credential]\n\thelper = osxkeychain\n\thelper = store\n\thelper = store --file ~/.git-credentials\n'),
    (".git/config", f'[http "https://git.example/"]\n\textraheader = AUTHORIZATION: basic {PLAIN}\n'),
    (".npmrc", "//registry.npmjs.org/:_authToken=${NPM_TOKEN}\nregistry=https://registry.npmjs.org/\n"),
    (".npmrc", f"; _authToken={PLAIN}\n//npm.example/:_authToken={PLAIN}\nalways-auth=true\n"),
    (".yarnrc.yml", 'npmAuthToken: "${NPM_TOKEN:-}"\nyarnPath: .yarn/releases/yarn.cjs\n'),
    (".yarnrc.yml", f'npmRegistries:\n  "https://npm.example":\n    npmAuthToken: {PLAIN}\nnodeLinker: node-modules\n'),
    (".env", "GITHUB_TOKEN=\nNPM_TOKEN=\"\"\nGH_TOKEN=$GITHUB_TOKEN\nPYPI_TOKEN=   # later\nDATABASE_URL=postgres://a:b@db/x\n"),
    (".env.example", f"GITHUB_TOKEN={PLAIN}\n"), ("notes.txt", f"GITHUB_TOKEN={GH}\n"),
    ("node_modules/x/.env", f"GITHUB_TOKEN={GH}\n"), (".venv/lib/.npmrc", f"_authToken={PLAIN}\n"),
    (".netrc", f"machine github.com login me password {PLAIN}\n"),
])
def test_what_is_no_sign_in_for_a_built_in_site(work, home, name, text):
    _write(work, name, text)
    assert _look(work, home) == {}


def test_what_git_and_the_package_managers_read_above_the_folder_and_under_home_counts(work, home):
    repository = home / "code"
    _write(repository, ".git/config", f"{GIT}https://me:{PLAIN}@github.com/a/b\n")
    _write(repository, ".npmrc", f"_authToken={PLAIN}\n")
    found = _look(work, home)
    assert set(found) == {GITHUB, NPM} and found[NPM].startswith("~/code/.npmrc, line 1")
    (repository / ".git/config").unlink()
    (repository / ".npmrc").unlink()
    _write(home, ".npmrc", f"_authToken={PLAIN}\n")                     # closed to commands under home
    assert _look(work, home) == {}
    _write(home, ".gitconfig", "[include]\n\tpath = more/git\n")
    _write(home, "more/git", f'[url "https://me:{PLAIN}@github.com/"]\n\tinsteadOf = https://github.com/\n')
    _write(home, ".cargo/config.toml", f'[registry]\ntoken = "{PLAIN}"\n')
    _write(home, ".yarnrc.yml", f"npmAuthToken: {PLAIN}\n")
    found = _look(work, home)
    assert set(found) == {GITHUB, CRATES, NPM} and found[GITHUB].startswith("~/more/git, line 1")


_PNPM = f'_auth:\n  https://registry.npmjs.org:\n    "@":\n      authToken: {PLAIN}\n'


@pytest.mark.parametrize(("name", "text", "host"), [
    (".gitconfig", f'[url "https://me:{PLAIN}@github.com/"]\n\tinsteadOf = gh:\n', GITHUB),
    (".config/git/config", f'[url "https://me:{PLAIN}@github.com/"]\n\tinsteadOf = gh:\n', GITHUB),
    (".yarnrc.yml", f"npmAuthToken: {PLAIN}\n", NPM), (".yarnrc", f'"//registry.yarnpkg.com/:_authToken" "{PLAIN}"\n', NPM),
    (".config/pnpm/rc", f"//{NPM}/:_authToken={PLAIN}\n", NPM), (".config/pnpm/auth.ini", f"//{NPM}/:_authToken={PLAIN}\n", NPM),
    ("Library/Preferences/pnpm/rc", f"//{NPM}/:_authToken={PLAIN}\n", NPM),
    ("Library/Preferences/pnpm/auth.ini", f"//{NPM}/:_authToken={PLAIN}\n", NPM),
    (".config/pnpm/config.yaml", _PNPM, NPM), ("Library/Preferences/pnpm/config.yaml", _PNPM, NPM),
    (".bunfig.toml", f'[install]\nregistry = {{ url = "https://{NPM}", token = "{PLAIN}" }}\n', NPM),
    (".cargo/config.toml", f'[registry]\ntoken = "{PLAIN}"\n', CRATES),
    (".cargo/config", f'[registry]\ntoken = "{PLAIN}"\n', CRATES)])
def test_each_setting_under_home_that_a_build_reads_counts(work, home, name, text, host):
    _write(home, name, text)
    [(site, place)] = _look(work, home).items()
    assert site == host and place.startswith(f"~/{name}, line ")


def test_every_row_under_home_has_its_case():
    cases = {row[0] for mark in test_each_setting_under_home_that_a_build_reads_counts.pytestmark for row in mark.args[1]}
    assert cases == {name for name, _ in folder_signins._HOME_FILES}


def test_a_registry_of_ones_own_in_pnpms_settings_is_no_built_in_sites(work, home):
    _write(home, ".config/pnpm/config.yaml", _PNPM.replace("registry.npmjs.org", "npm.example"))
    assert _look(work, home) == {}


@pytest.mark.parametrize("wrong", [
    JSR_ + _jsr_check(JSR_ + "x"), JSR + "x", JSR[:-1], "x" + JSR, JSR.replace("jsrp", "jsrx")],
    ids=["another check", "longer", "shorter", "inside a word", "another kind"])
def test_a_word_like_a_jsr_token_is_none(work, home, wrong):
    _write(work, ".env", f"A={wrong}\n")
    assert _look(work, home) == {}


def test_what_a_jsr_project_holds_every_day_is_no_sign_in(work, home):
    settings = '{"name": "@team/app", "version": "1.0.0", "exports": "./mod.ts", "imports": {"@std/path": "jsr:@std/path@1"}}'
    for name in ("jsr.json", "deno.json", "deno.jsonc"):
        _write(work, name, settings)
    _write(work, ".npmrc", "@jsr:registry=https://npm.jsr.io\n")
    assert _look(work, home) == {}


def test_a_linked_worktree_is_read_where_git_reads_it(work, home):
    main = home / "elsewhere"
    _write(main, ".git/config", f"{GIT}https://me:{PLAIN}@github.com/a/b\n")
    _write(main, ".git/worktrees/app/commondir", "../..\n")
    _write(work, ".git", f"gitdir: {main}/.git/worktrees/app\n")
    assert set(_look(work, home)) == {GITHUB}


def test_what_cannot_be_looked_at_counts_and_what_is_not_there_does_not(work, home, monkeypatch):
    every = {site.hosts[0] for site in folder_signins.SITES}
    (work / ".env").symlink_to(work / "gone")
    (work / "loop").symlink_to(work)
    assert _look(work, home) == {}
    os.mkfifo(work / "a.env")                               # a password manager's: opening it must not wait
    assert set(_look(work, home)) == every
    (work / "a.env").unlink()
    _write(work, "a.env", "#" * (folder_signins.MAX_FILE + 1))
    assert set(_look(work, home)) == every
    (work / "a.env").unlink()
    _write(work, "secrets/store", PLAIN)
    (work / ".netrc").symlink_to(work / "secrets/store")    # the name that is closed isn't the file's
    assert set(_look(work, home)) == every
    (work / ".netrc").unlink()
    if os.getuid():
        hidden = _write(work, "a.env", f"GITHUB_TOKEN={PLAIN}\n")
        hidden.chmod(0)
        assert set(_look(work, home)) == every
        hidden.unlink()
    for n in range(12):
        (work / f"d{n}").mkdir()
    monkeypatch.setattr(folder_signins, "MAX_FOLDERS", 9)
    assert set(_look(work, home)) == every and folder_signins.TOO_LARGE in _look(work, home).values()


def test_the_home_folder_itself_is_never_walked_and_counts(home, monkeypatch):
    monkeypatch.setattr(os, "scandir", lambda *a: pytest.fail("walked"))
    for root in (home, home.parent):
        assert len(_look(root, home)) == len(folder_signins.SITES)


# ── the run ──────────────────────────────────────────────────────────────────

async def test_a_folder_with_none_asks_nothing_and_a_download_never_looks(execution_db, work, monkeypatch):
    async with _command(work) as run:
        assert await _reached(run) == BUILT_IN and run.refused == []
    _write(work, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    monkeypatch.setattr(folder_signins, "look", lambda *a: pytest.fail("looked"))
    async with _command(work) as run:
        hosts = sorted(net_policy.UNREAD_HOSTS | net_policy.DOWNLOAD_HOSTS)
        assert await _reached(run, hosts) == hosts


async def test_the_site_asks_its_card_names_the_place_and_the_yes_is_for_this_folder(execution_db, work, home):
    _write(work, "packages/api/.env", f"PORT=1\nGITHUB_TOKEN={PLAIN}\n")
    asker = _Answers(YES)
    async with _command(work, asker=asker) as run:
        assert await _reached(run) == [host for host in BUILT_IN if host != GITHUB]
        assert not await net_policy.admits(run, "api.github.com")
        assert run.refused == [f"{GITHUB} in {work}", f"api.github.com in {work}"]
        note = net_policy.refusal_note(run.refused)
        told = await net_policy.offer(run.refused[:1], run.command, CONV)
    assert "holds a sign-in" in note and "packages/api" not in note and "GITHUB_TOKEN" not in note   # not to the model
    assert told == f"The user allowed {GITHUB} for this conversation: run the command again."
    [card] = asker.frames
    assert "packages/api/.env, line 2: GITHUB_TOKEN" in card["detail"] and str(work) in card["detail"]
    assert "publishing and pushing included" in card["detail"] and "keychain" in card["detail"]
    assert card["options"] == ["conversation"] and card["title"].count(GITHUB) and str(work) not in card["title"]
    why: list = []
    async with _command(work, asker=asker) as run:
        assert await net_policy.admits(run, GITHUB, why=why) and why == [net_policy.GRANT]
    other = home / "code" / "other"
    _write(other, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    async with _command(other, asker=asker) as run:                                 # the same conversation
        assert not await net_policy.admits(run, GITHUB)
    async with _command(work, OTHER, asker=asker) as run:                           # the same folder
        assert not await net_policy.admits(run, GITHUB)


@pytest.mark.parametrize("unread", [False, True], ids=["read", "unread"])
async def test_the_proxy_says_that_it_is_the_folders_sign_in_and_names_no_folder(execution_db, work, unread):
    _write(work, ".env", f"NPM_TOKEN={PLAIN}\n")
    async with _command(work) as run:
        run.unread = unread
        with pytest.raises(sandbox_proxy._Refused) as refused:
            await sandbox_proxy.LocalProxy._judged(run, "registry.npmjs.org")
        assert refused.value.answer == sandbox_proxy.SIGN_IN_REFUSED and work.name not in sandbox_proxy.SIGN_IN_REFUSED[1]
        net_policy.note_outside(CONV, "see https://else.example/x")
        with pytest.raises(sandbox_proxy._Refused) as refused:
            await sandbox_proxy.LocalProxy._judged(run, "else.example")
        assert refused.value.answer == (sandbox_proxy.UNREAD_REFUSED if unread else sandbox_proxy.OUTSIDE_ONLY)


def test_every_403_of_the_proxy_reads_as_its_refusal():
    said = {name: value[1] for name, value in vars(sandbox_proxy).items() if isinstance(value, tuple) and value[:1] == (403,)}
    assert {"DENIED", "OUTSIDE_ONLY", "UNREAD_REFUSED", "SIGN_IN_REFUSED"} <= set(said)
    for name, line in said.items():
        assert command_sandbox.proxy_refused({"ok": False, "sandbox": "workspace", "stdout": "", "stderr": f"HTTP Error 403: {line}\n"}), name


async def test_an_older_yes_to_the_site_is_not_one_to_the_folders_sign_in(execution_db, work):
    _write(work, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    async with execution_db() as db:
        await permission_store.add_grant(db, CONV, "", "network", f"network:{GITHUB}", call_id="card")
        await db.commit()
    await _user_says(CONV, "clone https://github.com/team/app")
    async with _command(work, asker=_Answers()) as run:
        assert not await net_policy.admits(run, GITHUB)
        run.unread = True                                               # nor for a command Arslan can't read
        assert not await net_policy.admits(run, GITHUB)
        assert run.refused == [f"{GITHUB} in {work}"]


@pytest.mark.parametrize("how", ["listed", "remembered"])
async def test_a_site_the_user_opened_for_every_folder_passes(execution_db, work, how):
    _write(work, ".env", f"GITHUB_TOKEN={PLAIN}\n")
    if how == "listed":
        await _setting("sandbox_allowed_sites", [GITHUB])
    else:
        async with execution_db() as db:
            rule = await permission_store.add_rule(db, "network", f"network:{GITHUB}")
            await db.commit()
    why: list = []
    async with _command(work) as run:                                               # nobody to ask
        assert await net_policy.admits(run, GITHUB, why=why) and why == [net_policy.HIS]
        assert run.remembered == (set() if how == "listed" else {rule.id})


async def test_what_the_click_opens_is_that_very_host(execution_db, work):
    _write(work, ".env", f"NPM_TOKEN={PLAIN}\nGITHUB_TOKEN={PLAIN}\n")
    async with _command(work, sends=frozenset({GITHUB}), asker=_Answers()) as run:
        assert await _reached(run, [GITHUB, f"uploads.{GITHUB}", NPM]) == [GITHUB]
    async with _command(work, asker=_Answers()) as run:                                     # and to that run alone
        assert await _reached(run, [GITHUB, NPM]) == []


class _Opened(_Exec):
    async def execute(self, args):
        self.opened = terminal_exec.SENDS.get()
        return await super().execute(args)


class _Meanwhile(_Cards):
    """The command's own card, with something happening while it stands."""

    def __init__(self, happens=lambda: None, by="user"):
        super().__init__(True, clicked=False)
        self.happens, self.by = happens, by

    async def __call__(self, command, argv, **kw):
        self.happens()
        permissions.LAST_DECISION.set(permissions.Decision(True, self.by, "once"))
        return await super().__call__(command, argv, **kw)


async def _published(monkeypatch, work, cards, command="npm publish") -> frozenset[str]:
    async def folder():
        return work
    monkeypatch.setattr(command_gate, "run_folder", folder)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    ran = _Opened()
    try:
        assert (await _dispatch(monkeypatch, command, ran, cards))["ok"] and len(cards.calls) == 1
    finally:
        command_sandbox._reset_for_tests()
    assert terminal_exec.SENDS.get() == frozenset()                                        # and no later command's
    return ran.opened


async def test_only_the_users_own_click_opens_the_site_its_card_was_about(execution_db, monkeypatch, work):
    assert await _published(monkeypatch, work, _Meanwhile()) == {NPM}
    for by in ("mode", "policy", "grant", "rule"):
        assert await _published(monkeypatch, work, _Meanwhile(by=by)) == frozenset(), by


@pytest.mark.parametrize(("name", "before", "after"), [
    (".npmrc", None, "registry=https://npm.example/\n"), (".npmrc", "registry=https://npm.example/\n", ""),
    ("package.json", "{}", '{"publishConfig": {"registry": "https://npm.pkg.github.com"}}'),
    ("../.npmrc", None, "registry=https://npm.example/\n"), (".npmrc", None, "registry=${WHERE}\n")])
async def test_a_registry_that_changes_while_the_card_stands_opens_nothing(execution_db, monkeypatch, work, name, before,
                                                                         after):
    if before is not None:
        _write(work, name, before)
    changed = _Meanwhile(lambda: _write(work, name, after))
    assert await _published(monkeypatch, work, changed) == frozenset()


async def test_a_registry_that_changes_after_the_click_isnt_opened(execution_db, work):
    """What was read at the click holds: the run may reach that host, and the new one asks."""
    _write(work, ".env", f"NPM_TOKEN={PLAIN}\n")
    about = sent_to.sites("npm publish", work)
    _write(work, ".npmrc", f"registry=https://{YARN}/\n")
    async with _command(work, sends=about, asker=_Answers()) as run:
        assert await _reached(run, [NPM, YARN]) == [NPM]


@pytest.mark.parametrize(("command", "sites"), [
    ("npm publish", {NPM}), ("npm publish --registry https://npm.example/", {"npm.example"}), ("cargo publish", {CRATES}),
    ("npm publish --registry $R", set()), ("npm publish --@team:registry=https://npm.example", set()),
    ("yarn npm publish", {YARN}), (f"yarn publish --registry https://{NPM}", {NPM}), ("npm publish --prefix lib", set()),
    ("twine upload $X", set()), ("twine upload *", set()),
    ("twine upload dist/*", {PYPI}), ("uv publish", {PYPI}), ("gem push a.gem", {GEMS}), ("npm run release", set()),
    (f"curl -T a.zip -e https://{NPM} https://uploads.github.com/a && curl https://github.com/x", {"uploads.github.com"}),
    ("curl -T a.zip https://up.example:8443/a", {"up.example:8443"}),
    ("curl -T a.zip https://$WHERE/a", set()), ("cd $WHERE && npm publish", set()), ("cd lib && npm publish", {NPM}),
    ("gh pr create --fill", set()), ("npm publish; eval $X", set())])
def test_the_sites_a_commands_own_card_is_about(work, command, sites):
    assert sent_to.sites(command, work) == sites


#: For each program the click's sites are read of: steps that ask, with the site their own card is about, and steps that don't.
ASKS = {"npm publish": NPM, "npm --loglevel verbose publish": NPM, "npx npm publish": NPM, "pnpm publish": NPM, "yarn npm publish": YARN,
        "npm publish --registry https://npm.example": "npm.example", "cargo publish": CRATES, "twine upload dist/a.whl": PYPI,
        "uv publish": PYPI, "poetry publish": PYPI, "gem push a.gem": GEMS, "curl -T a.zip https://up.example/a": "up.example",
        "wget --post-file a.zip https://up.example/a": "up.example",
        # on the card, and left to the site's own card
        "npx --registry https://npm.example npm publish": None, "python3 -m twine upload dist/a.whl": None,
        "git push origin main": None, "git push --dry-run": None, "npx git push": None, "gh release upload v1 a.zip": None,
        "gh release create v1": None, "docker push a/b": None}
HARMLESS = ["npm publish --dry-run", "npm view publish", "npm --otp publish view x", "npm --new view publish", "npm pack",
            "npm exec npm --tag publish view x", "npx npm publish --dry-run", "pnpm publish --dry-run", "yarn --mutex publish info x",
            "yarn info publish", "cargo publish --dry-run", "cargo --color publish build", "cargo package", "twine check dist/a.whl",
            "uv publish --dry-run", "uv --python publish run x", "uv build", "poetry publish --dry-run", "poetry build",
            "gem build a.gemspec", "gem list push", "curl https://down.example/a", "wget https://down.example/a", "git log -1",
            "git fetch origin", "gh release view v1", "echo npm publish"]


@pytest.mark.parametrize("harmless", HARMLESS)
def test_the_click_opens_the_site_of_the_step_that_asked_and_of_no_other(work, harmless):
    from server.services import terminal_policy as policy
    assert not policy.ask_rules(harmless, cwd=work) & policy.SENDS_RULES and sent_to.sites(harmless, work) == set()
    for asks, site in ASKS.items():
        assert policy.ask_rules(asks, cwd=work) & policy.SENDS_RULES, asks
        assert sent_to.sites(asks, work) == ({site} if site else set()), asks
        for line in (f"{harmless} && {asks}", f"{asks}; {harmless}", f"{asks} | {harmless}"):
            assert sent_to.sites(line, work) <= ({site} if site else set()), line


@pytest.mark.parametrize(("command", "sites"), [
    ("npm publish --registry https://npm.example && npm publish", {"npm.example"}), ("npm publish && cargo publish", {NPM}),
    ("cargo publish --registry $R && npm publish", set()), ("npm publish && gh release create v1", {NPM}),
    ("gh release create v1 && npm publish", {NPM}),                                   # the sentence is about npm: gh has none
    ("npm exec --registry https://npm.example -- npm publish && npm publish", set()),
    ("gh secret set A -b x && npm publish", set()), ("npx wrangler secret put A && npm publish", set()),
    ("fly deploy && npm publish", set()), ("npm publish && gh secret set A -b x", {NPM}),
    ("npm publish && curl -T a.zip https://up.example/a", {NPM}), ("curl -T a.zip https://up.example/a && npm publish", {NPM}),
    ("curl -T a.zip https://up.example/a && curl -T a.zip https://two.example/a", {"up.example"}),
    ("aws s3 cp a.zip s3://a && curl -T a.zip https://up.example/a", set()),
    ("uv run curl -T a.zip https://two.example/a && curl -T a.zip https://up.example/a", set()),
    ("cat <<'E'\nheroku config:set A=b\nE\ncurl -T a.zip https://up.example/a", set()),      # a sentence by the text alone
    ("yarn workspace a publish && yarn publish", set()), ("pnpm dlx npm publish", set()),     # another folder; not read
    # what only starts another command is no step
    ("time npm publish --access public", {NPM}), ("env A=b npm publish --access public", {NPM}),
    ("nohup nice npm publish --access public", {NPM}), ("timeout 60 curl -T a.zip https://up.example/a", {"up.example"})])
def test_the_click_opens_the_first_place_the_cards_sentence_can_be_about(work, command, sites):
    assert sent_to.sites(command, work) == sites


@pytest.mark.parametrize(("command", "sites"), [
    ("curl -T a.zip 'https://up.example/a?name=a.zip'", {"up.example"}), ("curl -T a.zip https://up.example/a?name=$A", {"up.example"}),
    ("curl -T a.zip https://up.example/a https://up.example/b", {"up.example"}),
    ("curl -T a.zip https://up.example/a https://two.example/a", set()),
    ("curl -T a.zip https://up.example/a --next https://two.example/a", set()),
    ("curl -T a.zip https://up.example/a -x https://two.example", set()),
    ("curl -T a.zip https://up.example/https://two.example/a", set()),
    ("curl -T a.zip https://up.example/a $B", set()), ("curl -T a.zip 'https://{up,two}.example/a'", set()),
    ("curl -sS -w '%{http_code}' -T a.zip https://up.example/a", {"up.example"}),
    ("wget --post-file a.zip https://up.example/a https://two.example/a", set())])
def test_an_upload_opens_its_one_address_or_none(work, command, sites):
    assert sent_to.sites(command, work) == sites


@pytest.mark.parametrize("options", [
    'curl --oauth2-bearer "$TOKEN"', 'curl -b "$COOKIE"', "curl -sSw '[%{http_code}]'", "curl --write-out '[%{http_code}]'",
    "curl --max-time $T", "curl -m $T --retry $N", 'curl --cert "$CERT" --key "$KEY" --cacert "$CA"', 'curl -E "$CERT" -c "$JAR" -D "$OUT"',
    'wget -P "$DIR" --post-file a.zip', 'wget --tries $N --timeout $T --private-key "$KEY" --post-file a.zip'])
def test_an_options_value_that_is_never_an_address_is_no_second_place(work, options):
    upload = "" if options.startswith("wget") else " -T a.zip"
    assert sent_to.sites(f"{options}{upload} https://up.example/a", work) == {"up.example"}


@pytest.mark.parametrize("options", [
    'curl -x "$P"', 'curl --proxy "$P"', 'curl --preproxy "$P"', 'curl --socks5 "$P"', 'curl --socks5-hostname "$P"', 'curl --proxy1.0 "$P"',
    'curl --connect-to "$P"', 'curl --resolve "$P"', 'curl --doh-url "$P"', 'curl --interface "$P"', 'curl --unix-socket "$P"',
    'curl -K "$P"', 'curl --config "$P"', 'curl --url "$P"', 'curl --variable "$P"', 'curl --newer "$P"', 'curl --max-time $T "$P"',
    'wget -i "$P" --post-file a.zip', 'wget --input-file "$P" --post-file a.zip', 'wget -B "$P" --post-file a.zip',
    'wget --base "$P" --post-file a.zip', 'wget --config "$P" --post-file a.zip', 'wget --newer "$P" --post-file a.zip'])
def test_an_option_that_can_name_another_place_still_opens_nothing(work, options):
    upload = "" if options.startswith("wget") else " -T a.zip"
    assert sent_to.sites(f"{options}{upload} https://up.example/a", work) == set()


#: What the card's sentence calls each registry, and the public hosts that are it.
CALLED = {"npm": {NPM, YARN}, "crates.io": {CRATES}, "PyPI": {PYPI}, "RubyGems": {GEMS}}


@pytest.mark.parametrize("front", ["", "time ", "env A=b ", "npx ", "npx -y ", "bash -c 'true'; ", "gh secret set A -b x; "])
def test_no_line_opens_a_registry_its_cards_sentence_isnt_about(work, front):
    from server.services import terminal_policy as policy
    steps = [step for step in (*ASKS, *HARMLESS, "gh secret set A -b x", "fly deploy", "vercel deploy", "gh pr create")
             if not step.startswith(("curl", "wget"))]
    opened = 0
    for one in steps:
        for two in steps:
            line = f"{front}{one} && {two}"
            said, sites = policy.consequence(line), sent_to.sites(line, work)
            about = CALLED.get(said[1].get("registry"), {said[1].get("host")}) if said else set()
            assert len(sites) <= 1 and sites <= about, line
            opened += len(sites)
    assert opened or front.startswith("gh")


@pytest.mark.parametrize("command", [
    "npm publish --registry https://npm.example", "npx npm publish --registry https://npm.example",
    "npm --loglevel verbose publish --registry https://npm.example", "npx --registry https://npm.example npm publish",
    "npm exec --registry https://npm.example -- npm publish",
    "npm --otp publish exec -- npm publish --registry https://npm.example"])
def test_a_registry_the_card_names_is_the_one_opened_or_none(work, command):
    from server.services import terminal_policy
    assert "npm.example" in terminal_policy.consequence(command)[1].values()
    assert sent_to.sites(command, work) <= {"npm.example"}


@pytest.mark.parametrize(("command", "name", "text", "sites"), [
    ("npm publish", ".npmrc", f"//{NPM}/:_authToken=x\nregistry=https://{NPM}/\n", {NPM}),
    ("npm publish", ".npmrc", "@team:registry=https://npm.example\n", set()),
    ("npm publish", ".npmrc", f"registry=https://{NPM}/\n@team:registry=https://npm.example\n", set()),
    # a registry only a file names isn't on the card, so it asks for itself
    ("npm publish ./lib", "lib/package.json", '{"publishConfig": {"registry": "https://npm.example"}}', set()),
    ("cd lib && npm publish", "lib/.npmrc", "registry=https://npm.example\n", set()),
    ("npm publish --registry https://npm.example", ".npmrc", "registry=https://npm.example\n", {"npm.example"}),
    ("yarn npm publish", ".npmrc", f"registry=https://{NPM}\nregistry=https://{YARN}\n", set()),       # two of them
    ("npm publish", ".npmrc", f"registry=https://{NPM}\nregistry=https://npm.example\n", set()),
    ("npm publish", "lib/.npmrc", "registry=https://npm.example\n", {NPM}),
    ("yarn npm publish", ".yarnrc.yml", f'npmRegistryServer: "https://{NPM}"\nnpmRegistries:\n  "//{YARN}":\n', {NPM}),
    ("npm publish", "package.json", '{"name": "@a/x"}', {NPM}),
    ("npm publish", "package.json", '{"publishConfig": {"@team:registry": "https://npm.example"}}', set()),
    # also a public one: the package may be none of that scope's
    ("yarn npm publish", ".npmrc", f"@team:registry=https://{NPM}\n", set()),
    ("npm publish", "package.json", f'{{"publishConfig": {{"@team:registry": "https://{NPM}"}}}}', set()),
    ("yarn npm publish", ".yarnrc.yml", 'npmScopes: {team: {npmRegistryServer: "https://npm.example"}}\n', set()),
    ("yarn npm publish", ".yarnrc.yml", 'npmScopes:\n  team:\n    npmRegistryServer: "https://npm.example"\n', set()),
    ("cargo publish", ".cargo/config.toml", '[registry]\ndefault = "ours"\n', set()),
    ("cargo publish", "Cargo.toml", 'publish = ["ours"]\n', set()),
    ("uv publish", "pyproject.toml", 'publish-url = "https://py.example/"\n', set()),
    ("gem push a.gem", "a.gemspec", 's.metadata["allowed_push_host"] = "https://gems.example"\n', set())])
def test_the_projects_files_say_where_a_publish_goes(work, command, name, text, sites):
    _write(work, name, text)
    assert sent_to.sites(command, work) == sites


@pytest.mark.parametrize("name", ["@a/x", "@b/x", "@c/x", "x"])
@pytest.mark.parametrize("scopes", ["a", "ab"])
def test_a_registry_for_a_scope_leaves_a_publish_open_whatever_the_package(work, name, scopes):
    """Two scopes with two registries, the package's own scope, and a scope with no line of its own: which one a
    publish goes to is npm's to say, so the click opens none and the site asks on its own card."""
    _write(work, "package.json", f'{{"name": "{name}"}}')
    _write(work, ".npmrc", "".join(f"@{scope}:registry=https://{scope}.example\n" for scope in scopes))
    assert sent_to.sites("npm publish", work) == set()


@pytest.mark.skipif(not os.access("/usr/bin/sandbox-exec", os.X_OK), reason="the push card asks git in seatbelt")
async def test_a_push_is_about_the_remote_git_picks(execution_db, monkeypatch, work):
    def git(*args):
        subprocess.run(["git", *args], cwd=work, check=True)
    git("init", "-q")
    git("remote", "add", "origin", f"https://me:{PLAIN}@github.com/a/b")
    git("remote", "add", "other", "https://git.example/a/b")
    assert sent_to.sites("git push origin main", work) == {GITHUB}
    assert sent_to.sites("git push other main", work) == {"git.example"}
    moved = _Meanwhile(lambda: git("remote", "set-url", "origin", "https://git.example/a/b"))
    assert await _published(monkeypatch, work, moved, "git push origin main") == frozenset()


async def test_with_nobody_to_ask_it_is_refused_with_both_ways_out(execution_db, work):
    _write(work, ".env", f"NPM_TOKEN={PLAIN}\n")
    async with _command(work) as run:
        assert not await net_policy.admits(run, NPM)
        note = net_policy.refusal_note(run.refused)
        await net_policy.offer(run.refused, run.command, CONV)
    assert "Settings › Permissions › Sites commands may always reach" in note and "move the sign-in" in note
    assert "in a message" not in note                                   # naming the site isn't a way here
    async with execution_db() as db:
        [row] = await permission_store.recent(db)
    assert row.detail == (f"{NPM} was refused: the work folder holds a sign-in for it. Move the sign-in to where commands "
                          "can't read it, or add the site in Settings › Permissions › Sites commands may always reach, which opens it for every folder. "
                          "`npm run release`")
    assert row.kind == "network" and net_policy.listed_sites(row.kind, row.target) == [f"{NPM} in {work}"]


async def test_the_inboxs_yes_is_for_the_folder_too(execution_db, work):
    _write(work, ".env", f"NPM_TOKEN={PLAIN}\n")
    async with _command(work, asker=_Answers({"approved": False, "by": None})) as run:
        assert not await net_policy.admits(run, NPM)
        await net_policy.offer(run.refused, run.command, CONV)
    async with execution_db() as db:
        [row] = await permission_store.recent(db)
    [grant] = await net_policy.allow_from_inbox(row)
    assert grant.target == f"network:{NPM} in {work}"
    async with _command(work, asker=_Answers()) as run:
        assert await net_policy.admits(run, NPM)


async def test_a_run_whose_folder_is_not_known_counts_as_holding_one(execution_db):
    async with _command(None, asker=_Answers()) as run:
        assert await _reached(run) == [] and await net_policy.admits(run, "static.crates.io")


async def test_the_folder_is_looked_at_once_a_turn_and_an_error_counts(execution_db, work, monkeypatch):
    looks, real = [], folder_signins.look

    def counted(*a):
        looks.append(threading.current_thread())
        return real(*a)
    monkeypatch.setattr(folder_signins, "look", counted)
    async with _turn(CONV):
        for _ in range(2):
            async with _command(work, turn=False) as run:
                assert all(await asyncio.gather(*(net_policy.admits(run, host) for host in BUILT_IN * 5)))
        assert len(looks) == 1 and looks[0] is not threading.main_thread()
    monkeypatch.setattr(folder_signins, "look", lambda *a: 1 / 0)
    async with _command(work) as run:
        assert await _reached(run) == []


async def test_each_folder_of_a_turn_has_its_own_look(execution_db, work, home):
    other = home / "code" / "other"
    _write(other, ".env", f"NPM_TOKEN={PLAIN}\n")
    async with _turn(CONV):
        for folder, passes in ((work, True), (other, False), (work, True)):
            async with _command(folder, turn=False) as run:
                assert await net_policy.admits(run, NPM) is passes


@pytest.mark.parametrize("held", [False, True], ids=["none in it", "one in it"])
async def test_a_folder_that_takes_too_long_asks_until_it_is_looked_through(execution_db, work, monkeypatch, held):
    """The card says that it took too long, not that a sign-in was found; a later question uses the finished look."""
    if held:
        _write(work, ".env", f"NPM_TOKEN={PLAIN}\n")
    let_go, real = threading.Event(), folder_signins.look

    def slow(*a):
        let_go.wait(30)
        return real(*a)
    monkeypatch.setattr(folder_signins, "look", slow)
    monkeypatch.setattr(folder_signins, "LOOK_S", 0.05)
    asker = _Answers()
    async with _turn(CONV, asker=asker):
        try:
            async with _command(work, turn=False) as run:
                assert await _reached(run) == []
                note = net_policy.refusal_note(run.refused[:1])
                await net_policy.offer(run.refused[:1], run.command, CONV)
        finally:
            let_go.set()
        await run.folder._look
        async with _command(work, turn=False) as run:
            assert await _reached(run) == [host for host in BUILT_IN if not (held and host in (NPM, YARN))]
            await net_policy.offer(run.refused[:1], run.command, CONV) if run.refused else None
    cards = [card["detail"] for card in asker.frames]
    assert "may hold a sign-in for that site (it took too long to look through)" in cards[0] and "may hold" in note
    assert len(cards) == (2 if held else 1) and all("holds a sign-in" in card and ".env, line 1" in card for card in cards[1:])


async def test_verify_is_judged_by_the_project_and_not_by_its_copy(monkeypatch, tmp_path):
    from server.services import project_verify
    project, ran = tmp_path / "proj", []
    _write(project, "Makefile", "test:\n\ttrue\n")

    async def run(command, **kw):
        ran.append(kw)
        return {"ok": True, "exit_code": 0, "stdout": "", "stderr": ""}
    monkeypatch.setattr(terminal_exec, "run", run)
    monkeypatch.setattr(command_sandbox, "available", lambda: True)
    await project_verify.run(project, network=False, why="", timeout_s=60, closed=[], readable=[], conversation_id=CONV, job_id=None)
    [kw] = ran
    assert kw["project"] == project and kw["cwd"] != project


async def test_a_folder_named_like_a_token_is_not_shown(execution_db, work):
    _write(work, f"{GH}/.env", f"PYPI_TOKEN={PLAIN}\n")
    asker = _Answers()
    async with _command(work, asker=asker) as run:
        assert not await net_policy.admits(run, PYPI)
        await net_policy.offer(run.refused, run.command, CONV)
    [card] = asker.frames
    assert "a file in it, line 1: PYPI_TOKEN" in card["detail"] and FILL not in str(card)


async def test_no_value_reaches_a_log_a_record_the_card_or_the_model(execution_db, work, caplog):
    caplog.set_level(logging.DEBUG)
    for number, (name, text, *_) in enumerate(HELD):
        _write(work, f"p{number}/{name}", text)
    _write(work, f"{GH}/.env", f"PYPI_TOKEN={PLAIN}\n")                             # a folder's own name
    asker, said = _Answers(YES), []
    async with _command(work, asker=asker) as run:
        said += [await _reached(run), run.refused, net_policy.refusal_note(run.refused), net_policy._places, repr(run)]
        said.append(await net_policy.offer(run.refused, run.command, CONV))
    async with _command(work) as run:
        await _reached(run)
        said.append(await net_policy.offer(run.refused, run.command, OTHER))
    async with execution_db() as db:
        for (table,) in (await db.execute(sql("select name from sqlite_master where type = 'table'"))).all():
            said.append((await db.execute(sql(f'select * from "{table}"'))).all())
    said += [asker.frames, caplog.text, [vars(record) for record in caplog.records], untrusted.turn_notes()]
    for value in (PLAIN, FILL, "a1a1a1"):
        assert value not in str(said), value
    assert len(asker.frames) == 1


# ── the names that are closed ────────────────────────────────────────────────

def test_the_three_names_are_closed_in_every_folder_the_run_works_in(tmp_path, monkeypatch):
    work, whole = tmp_path / "whole" / "work", tmp_path / "whole"
    work.mkdir(parents=True)
    text = command_sandbox.commands_profile(work, offline=True, walk_root=whole)
    rules = [line for line in text.splitlines() if "file-read-data file-link file-write-unlink" in line]
    assert len(rules) == 2 and f'(subpath "{whole.resolve()}")' in rules[1]
    assert all(rule.count("(require-all") == 3 for rule in rules)


def test_nothing_opens_them_again_after_that(tmp_path):
    """The last rule that matches decides. A work folder inside a closed one is opened again after the base closes it, and
    the names are closed after that, and after every other rule that opens anything."""
    desk, shown = tmp_path / "Desktop", tmp_path / "Desktop" / "shown"
    for folder in (desk / "work", shown):
        folder.mkdir(parents=True)
    lines = command_sandbox.commands_profile(desk / "work", offline=True, closed=[desk], readable=[shown], walk_root=desk).splitlines()
    names = [at for at, line in enumerate(lines) if line.startswith("(deny file-read-data file-link file-write-unlink ")]
    opened = [at for at, line in enumerate(lines) if line.startswith("(allow ")]
    assert f'(allow file-read* file-write* file-map-executable (subpath "{(desk / "work").resolve()}"))' in lines
    assert len(names) == 2 and min(names) > max(opened)


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS seatbelt")
@pytest.mark.parametrize("closed", [False, True], ids=["a folder", "one inside a closed folder"])
def test_the_kernel_closes_them_at_any_depth_and_under_any_new_name(tmp_path, closed):
    if not command_sandbox.available():
        pytest.skip("seatbelt can't start here")
    work, temp = tmp_path / "Desktop" / "work", tmp_path / "temp"
    temp.mkdir()
    for name in (".netrc", "packages/api/.pypirc", "a b/.Git-Credentials"):
        _write(work, name, PLAIN)
    _write(work, "netrc.txt", "open")
    prefix = command_sandbox.wrapper(work, temp=temp, offline=True, closed=[work.parent] if closed else [])

    def run(line: str) -> subprocess.CompletedProcess:
        return subprocess.run([*prefix, "/bin/sh", "-c", line], cwd=work, capture_output=True, text=True, timeout=60)
    try:
        for name in (".netrc", "packages/api/.pypirc", "a b/.Git-Credentials", "A B/.git-credentials"):
            for line in (f'cat "{name}"', f'cp "{name}" out', f'cp -c "{name}" out', f'mv "{name}" out', f'ln "{name}" out',
                         f'ln -s "{name}" link; cat link', f'cat < "{name}"', f'tar cf - "{name}" | tar xOf -'):
                done = run(line)
                assert PLAIN not in done.stdout + done.stderr, line
                assert not (work / "out").exists() or PLAIN not in (work / "out").read_text(), line
                (work / "out").unlink(missing_ok=True)
                (work / "link").unlink(missing_ok=True)
        assert run("cat netrc.txt").stdout == "open"
        assert run("ls -a . && ls -l .netrc && test -f .netrc").returncode == 0        # still seen, as git needs
        assert run("mkdir made && printf x > made/.netrc").returncode == 0             # a clone that brings one
    finally:
        command_sandbox.remove_profile(command_sandbox.profile_path(prefix))


# ── what the model is told of such a file ───────────────────────────────

def _told(tmp_path, stderr, *, ok=True, command="git checkout other", sandbox="workspace", read_only=False, stdout=""):
    result = {"ok": ok, "exit_code": 0 if ok else 1, "stdout": stdout, "stderr": stderr, "sandbox": sandbox}
    if not ok:
        result["error"] = "exit code 1"
    terminal_exec.explain(result, cwd=tmp_path, closed=[], mode=sandbox, timed_out=False, command=command, read_only=read_only)
    return result


SWITCH = "error: unable to unlink old 'sub/.netrc': Operation not permitted\n"


@pytest.mark.parametrize("command, line", [
    ("git checkout other", SWITCH),                                                          # git ends with 0
    ("git switch other", "error: unable to unlink old 'a b/.Git-Credentials': Operation not permitted\n"),
    ("rm -rf sub; true", "rm: sub/.pypirc: Operation not permitted\nrm: sub: Directory not empty\n")])
def test_a_step_that_ends_with_0_over_such_a_file_says_it_isnt_complete(tmp_path, command, line):
    for text in ({"stderr": line}, {"stderr": "", "stdout": line}):                          # `2>&1` too
        result = _told(tmp_path, command=command, **text)
        assert result["ok"] is True and "sandbox_denied" not in result
        assert result["note"] == f"{command_sandbox.SIGN_IN_KEPT_NOTE} {command_sandbox.SIGN_IN_KEPT_WAY}"
    assert all(name in command_sandbox.SIGN_IN_KEPT_NOTE for name in folder_signins.CLOSED_NAMES)
    assert "isn't complete" in command_sandbox.SIGN_IN_KEPT_NOTE and "outside_sandbox: true" in command_sandbox.SIGN_IN_KEPT_WAY


def test_a_step_that_failed_there_keeps_its_note_and_says_which_files_are_closed(tmp_path):
    result = _told(tmp_path, "rm: sub/.netrc: Operation not permitted\n", ok=False, command="rm -rf sub")
    other = _told(tmp_path, "rm: sub/other: Operation not permitted\n", ok=False, command="rm -rf sub")
    assert result["sandbox_denied"] is True and "SIGN" not in other["note"]
    assert result["note"] == f"{other['note']} {command_sandbox.SIGN_IN_KEPT_NOTE}"         # the way stands in it, once
    assert result["note"].count("outside_sandbox: true") == 1


def test_in_plan_mode_it_offers_no_way_out(tmp_path):
    note = _told(tmp_path, SWITCH, read_only=True)["note"]
    assert command_sandbox.SIGN_IN_KEPT_NOTE in note and "outside_sandbox" not in note


@pytest.mark.parametrize("folder", [("kid",), None], ids=["its folder", "one that can't be named"])
def test_in_a_sub_session_which_never_leaves_the_sandbox_it_offers_no_way_out(tmp_path, monkeypatch, folder):
    from server.services import settings_service
    monkeypatch.setattr(settings_service, "run_sub_folder", lambda: folder)
    note = _told(tmp_path, SWITCH)["note"]
    assert command_sandbox.SIGN_IN_KEPT_NOTE in note and "outside_sandbox" not in note


@pytest.mark.parametrize("line", [
    "error: unable to unlink old 'sub/.netrc': No such file or directory\n",                 # not the sandbox's refusal
    "M\tsub/.netrc\n",                                                                       # named, not refused
    "error: unable to unlink old 'sub/my.netrc': Operation not permitted\n",
    "error: unable to unlink old 'sub/.netrc/x': Operation not permitted\n"])
def test_any_other_line_gets_no_such_note(tmp_path, line):
    assert command_sandbox.SIGN_IN_KEPT_NOTE not in (_told(tmp_path, line).get("note") or "")


def test_outside_the_sandbox_and_for_the_one_at_home_it_isnt_said(tmp_path, monkeypatch):
    assert command_sandbox.SIGN_IN_KEPT_NOTE not in (_told(tmp_path, SWITCH, sandbox="outside").get("note") or "")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))                                       # that one has its own sentence
    line = f"cat: {tmp_path / 'home'}/.netrc: Operation not permitted\n"
    assert command_sandbox.SIGN_IN_KEPT_NOTE not in _told(tmp_path, line, ok=False, command="cat ~/.netrc")["note"]
    assert "note" not in _told(tmp_path, line, command="cat ~/.netrc; true")
