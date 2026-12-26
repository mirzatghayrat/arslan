"""v0.1.69: the sites a command's own card is about, so that the user's click on it opens those, and no other, to that
run (`net_policy.Run.sends`), whatever sign-in the work folder holds: the registry a publish goes to, the remote a push
goes to, the address an upload names. A registry only a project's file names isn't one: the card doesn't show it.
Only a step that the card came for counts, by the rule that brought it (`terminal_policy._own_rules`, which the card's
sentence reads too): never another step of the line. The sentence names one publish, so a line that publishes to two
places opens neither.

Read twice, by the words and by the project's files: as the card is shown and as it is clicked
(`command_gate._command_card`). Only a site both readings give is opened, and the proxy holds the run to it by its exact
name, so a file that changes later opens nothing. What can't be told is left out, and the site's own card comes."""
from __future__ import annotations

import re
import urllib.parse
from pathlib import Path


class _Tool:
    def __init__(self, host: str, files: tuple[str, ...], line: str, also: tuple[str, ...] = ()):
        self.host, self.files, self.line = host, files, re.compile(line, re.I)
        self.public = {host, *also}


_NPM_FILES = (".npmrc", ".yarnrc", ".yarnrc.yml", "package.json", "pnpm-workspace.yaml")
_NPM = _Tool("registry.npmjs.org", _NPM_FILES, "registr")
_PYPI = _Tool("upload.pypi.org", ("pyproject.toml", "uv.toml"), r"publish-url")
#: Each registry tool: the public registry it publishes to, the files in its folder and those above that can choose
#: another, and what a line that does so says.
_TOOLS = {"npm": _NPM, "pnpm": _NPM, "yarn": _Tool("registry.yarnpkg.com", _NPM_FILES, "registr", ("registry.npmjs.org",)),
          "cargo": _Tool("crates.io", ("Cargo.toml", ".cargo/config.toml", ".cargo/config"),
                         r"registr|replace-with|^\s*publish\s*="),
          "twine": _PYPI, "uv": _PYPI, "poetry": _PYPI, "gem": _Tool("rubygems.org", ("*.gemspec",), "push_host")}
#: A line that signs in to a registry, or the heading over such lines, chooses none.
_NO_CHOICE = re.compile(r"""\s*(?:["']?(?:https?:)?//|npmRegistries\s*:\s*$|#)""")
_HOST = re.compile(r"""//([^/\s"':]+)""")
#: An option that has the tool work on another folder or read other settings than the ones looked at here.
_ELSEWHERE = re.compile(r"-[CwF]|--(?:prefix|workspaces?|filter|dir|cwd|directory|project|manifest-path|package|config|"
                        r"config-file|userconfig|globalconfig|recursive)(?:=.*)?")
_MAX_FILE = 1 << 20
#: A word that is what it reads as, or a pattern of file names that can't turn into an option (`dist/*`).
_PLAIN = re.compile(r"[\w./@:=+,-]+|[\w./][\w./+*?-]*", re.A)
#: A line that chooses a registry for some packages only: npm's for a scope, or one set under another key in Yarn's file.
_FOR_SOME = re.compile(r"""@[^\s:="']+:registry|.\bnpm\w*regist""", re.I)


def sites(command: str, folder: Path) -> frozenset[str]:
    """The hosts `command`, run in `folder`, publishes, pushes or uploads to, as `net_policy.normalize` writes them.
    Reads files and asks git: off the event loop."""
    from server.services import git_read, net_policy, shell_grammar
    from server.services import terminal_policy as policy
    reading, found, published = shell_grammar.read(command), set(), set()
    if not reading.understood:
        return frozenset()
    for (program, *words), folders, fixed in zip(reading.commands, reading.folders, reading.fixed):
        args = tuple(words)
        rules = policy._own_rules((program, *args))
        if "publish" in rules:
            told = (program in _TOOLS and policy._place(program, args, policy._REGISTRY_VERBS)
                    and (fixed or all(map(_PLAIN.fullmatch, args))) and len(folders) == 1 and not folders[0].startswith("~"))
            published.add(_registry(program, args, command, folder / folders[0]) if told else None)
        elif any("publish" in policy._own_rules(started) and not _read_itself((program, *args), started, reading.commands)
                 for started in policy._started((program, *args))):
            published.add(None)
        if "upload" in rules and program in ("curl", "wget"):
            for option, value in policy._options(args, policy._OPTION_VALUES[program]):
                if option in ("", "--url") and not policy._expands(value):
                    found.update(net_policy.command_hosts(value))
    if len(published) == 1:
        found |= published
    if "git-push" in policy.ask_rules(command, cwd=folder):
        for url in git_read.push_destination(folder, command) or ():
            try:
                found.add(urllib.parse.urlsplit(url).hostname)
            except ValueError:
                continue
    return frozenset(filter(None, (net_policy.normalize(host) for host in found if host)))


def _read_itself(runner: tuple[str, ...], started: tuple[str, ...], commands: tuple[tuple[str, ...], ...]) -> bool:
    """What a package runner starts is a command of the line for the reader too (`npx npm publish`), so it is read there. Not
    with an option in front of it: that may choose the registry for what it starts."""
    front = runner[:-len(started)]
    return started in commands and (*front, *started) == runner and not any(
        word.startswith("-") and word not in ("-y", "--yes") for word in front)


def _registry(program: str, args: tuple[str, ...], command: str, folder: Path) -> str | None:
    """The one host this publish goes to; None where the words or the files leave it open, and where it is another than
    the tool's public one and only a file names it."""
    from server.services import terminal_policy as policy
    tool, named = _TOOLS[program], policy._registry(program, args, command)
    if named == "" or any(map(_ELSEWHERE.fullmatch, args)):
        return None
    words = {host for word in args for host in _HOST.findall(word)} & tool.public
    chosen = {named} if named else words
    try:
        for place in [folder, *folder.parents, *(folder / word for word in args if not word.startswith("-"))]:
            for pattern in tool.files:
                for path in sorted(place.glob(pattern)) if place.is_dir() else ():
                    chosen |= _chosen(path, tool)
    except (OSError, ValueError):
        return None
    if not chosen:
        return tool.host
    one = next(iter(chosen)) if len(chosen) == 1 else None
    return one if one == named or one in tool.public else None


def _chosen(path: Path, tool: _Tool) -> set[str | None]:
    """The hosts a file's lines choose; None among them: a choice that can't be read, or that holds for some packages
    only."""
    if not path.is_file():
        return set()
    if path.stat().st_size > _MAX_FILE:
        return {None}
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return {host for line in lines if tool.line.search(line) and not _NO_CHOICE.match(line)
            for host in [*(_HOST.findall(line) or [None]), *([None] if _FOR_SOME.search(line) else [])]}
