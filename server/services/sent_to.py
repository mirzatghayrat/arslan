"""v0.1.69: the sites a command's own card is about, so that the user's click on it opens those, and no other, to that
run (`net_policy.Run.sends`), whatever sign-in the work folder holds: the registry a publish goes to, the remote a push
goes to, the address an upload names. A registry only a project's file names isn't one: the card doesn't show it.
Only the first place of the line that the card's sentence can be about: the sentence and this read it with one function
(`terminal_policy.told_step`). A line without that sentence opens the address of its first upload. The site is then open
to the whole run, as every site is; no other step's site opens with it. Where only outside content named the site, the
click opens a push's alone (`command_gate._opened_by_the_click`).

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
_HOST = re.compile(r"""//(?:[^/@\s"']*@)?([^/\s"':]+(?::\d{1,5})?)""")
#: An option that has the tool work on another folder or read other settings than the ones looked at here.
_ELSEWHERE = re.compile(r"-[CwF]|--(?:prefix|workspaces?|filter|dir|cwd|directory|project|manifest-path|package|config|"
                        r"config-file|userconfig|globalconfig|recursive)(?:=.*)?")
_MAX_FILE = 1 << 20
#: A word that is what it reads as, or a pattern of file names that can't turn into an option (`dist/*`).
_PLAIN = re.compile(r"[\w./@:=+,-]+|[\w./][\w./+*?-]*", re.A)
#: A line that chooses a registry for some packages only: npm's for a scope, or one set under another key in Yarn's file.
_FOR_SOME = re.compile(r"""@[^\s:="']+:registry|.\bnpm\w*regist""", re.I)


def sites(command: str, folder: Path) -> frozenset[str]:
    """The sites `command`, run in `folder`, publishes, pushes or uploads to, as `net_policy.at_port` writes them.
    Reads files and asks git: off the event loop."""
    from server.services import shell_grammar
    from server.services import terminal_policy as policy
    reading, found = shell_grammar.read(command), set()
    if not reading.understood:
        return frozenset()
    if step := policy.told_step(reading.commands, command):
        found.add(_published(reading, command, folder, *step[:2]))
    elif not policy.consequence(command):
        found.add(_uploaded(reading.commands))
    return _as_sites(found) | pushes(command, folder)


def pushes(command: str, folder: Path) -> frozenset[str]:
    """Of `sites`, those a `git push` in it goes to: the ones its card shows as "Push destination"
    (`command_confirm._pushed_ci`)."""
    from server.services import git_read
    from server.services import terminal_policy as policy
    found = set()
    if "git-push" in policy.ask_rules(command, cwd=folder):
        for url in git_read.push_destination(folder, command) or ():
            try:
                found.add(urllib.parse.urlsplit(url).netloc.rpartition("@")[2])
            except ValueError:
                continue
    return _as_sites(found)


def push_later(command: str, folder: Path) -> tuple[str, str, list[str]] | None:
    """The one site that a push which isn't alone in its line goes to, as `folder` stands now (`git_read.push_urls`), and
    its address for the card, "" where it may be one of several there or isn't plain and short (a repository's text
    doesn't speak on a card), and every address. None: more than one site, none by http, or not known."""
    from server.services import git_read
    urls = dict.fromkeys(git_read.push_urls(folder, command) or ())
    parts = [urllib.parse.urlsplit(url) for url in urls]
    sites = _as_sites(part.netloc.rpartition("@")[2] for part in parts)
    if len(sites) != 1 or any(part.scheme not in ("https", "http") or not part.hostname for part in parts):
        return None
    [url, *more] = urls
    return next(iter(sites)), url if not more and re.fullmatch("[!-~]{1,200}", url) else "", [*urls]


def _as_sites(found) -> frozenset[str]:
    from server.services import net_policy
    return frozenset(net_policy.at_port(name, port) for name, port in map(net_policy.split_port, found) if name)


def _published(reading, command: str, folder: Path, i: int, step: tuple[str, ...]) -> str | None:
    """The host the step the card tells of publishes to; None where it is no publish (a deploy, a secret), and where the
    host can't be told."""
    from server.services import terminal_policy as policy
    if step != reading.commands[i]:         # what a package runner starts; the reader has it as the next command
        # An option in front of it may choose the registry for what it starts.
        front = reading.commands[i][:-len(step)]
        if reading.commands[i + 1:i + 2] != (step,) or (*front, *step) != reading.commands[i] or any(
                word.startswith("-") and word not in ("-y", "--yes") for word in front):
            return None
    (program, *words), folders = step, reading.folders[i]
    args = tuple(words)
    told = (program in _TOOLS and policy._place(program, args, policy._REGISTRY_VERBS)
            and (reading.fixed[i] or all(map(_PLAIN.fullmatch, args))) and len(folders) == 1 and not folders[0].startswith("~"))
    return _registry(program, args, command, folder / folders[0]) if told else None


#: The rules of a step that sends something out.
_SENDS = frozenset({"publish", "secret-write", "upload"})


#: More options with a value than `terminal_policy._OPTION_VALUES` has, and that value is never an address, so a variable
#: there is no second place. Not here: what names a proxy, a host to connect to, or a file with addresses or settings.
_NO_ADDRESS = {
    "curl": frozenset("""-b --cookie -c --cookie-jar -C --continue-at -D --dump-header -E --cert --key --cacert --capath -m --max-time
        --connect-timeout --retry --retry-delay --retry-max-time --limit-rate --max-filesize --max-redirs -r --range -w --write-out
        --oauth2-bearer --output-dir""".split()),
    "wget": frozenset("""-P --directory-prefix -t --tries -T --timeout -w --wait --certificate --private-key --ca-certificate
        --http-password""".split())}


def _uploaded(commands: tuple[tuple[str, ...], ...]) -> str | None:
    """The one host the line's first upload names; None where it names another as well, or can't be read."""
    from server.services import net_policy
    from server.services import terminal_policy as policy
    for program, *words in commands:
        args = tuple(words)
        if program.lower() in policy._READ_THROUGH:         # what it starts is a command of its own
            continue
        if any(policy._own_rules(started) & _SENDS for started in policy._started((program, *args))):
            return None
        if not policy._own_rules((program, *args)) & _SENDS:
            continue
        hosts: set[str | None] = set()
        if program in ("curl", "wget"):
            for option, value in policy._options(args, policy._OPTION_VALUES[program] | _NO_ADDRESS[program]):
                if option in ("", "--url"):
                    address = value.partition("?")[0]
                    hosts.update({None} if policy._expands(address) else net_policy.command_hosts(address))
        return hosts.pop() if len(hosts) == 1 else None
    return None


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
