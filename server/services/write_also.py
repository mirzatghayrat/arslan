"""run_command's `write_also`: folders one command in the sandbox may write besides its own places, once the user said yes
to a card that names them. Nothing is stored: the next command has them closed again.

Three steps, each on the same `Folder`: `read` resolves what the model named, once, and refuses what never opens, before
any card; the card names `Folder.path`; `make`, after the yes, makes the ones that aren't there yet and refuses any place
where something else is now. `command_sandbox.commands_profile` asks `refusal` again, so a list with a place that never
opens builds no profile, whoever asks for one.

What never opens (`refusal`) is what has a card of its own or belongs to Arslan. There is no list of tools or of good
folders: a folder refused here for being unknown would only send the same command outside the sandbox."""
from __future__ import annotations

import os
import re
import sys
import time
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from server.services import root_pin, run_later

#: As many as the user's allowed folders: a card that lists more isn't read.
MOST = 5
#: The longest path a card shows whole.
_SHOWN = 1000
#: macOS's `_PC_CASE_SENSITIVE`, which Python doesn't name.
_CASE_SENSITIVE = 11
#: The folders that each of `command_sandbox.CACHE_ENV` stands for: a command has that tool's cache in Arslan's own, and
#: what it wrote here a program outside would install from. A shared cache folder never opens whole; any other folder in
#: one is one tool's own and can.
_REDIRECTED = {"npm_config_cache": (".npm",), "XDG_CACHE_HOME": (), "UV_CACHE_DIR": (".cache/uv",),
               "PIP_CACHE_DIR": (".cache/pip", "Library/Caches/pip"), "GOCACHE": (".cache/go-build", "Library/Caches/go-build")}


@dataclass(frozen=True)
class Folder:
    """One folder as the card shows it and the profile opens it: its real path; and what was there when it was read: the
    folder itself, or for one that isn't there yet the nearest folder above it."""
    path: Path
    there: Path
    identity: tuple[int, int]

    @property
    def new(self) -> bool:
        return self.there != self.path


class Refused(ValueError):
    """A folder `write_also` doesn't open; the text says which and why."""


def _home(names: Iterable[str]) -> list[Path]:
    return [Path.home() / name for name in names]


def _spelled(places: Iterable[Path]) -> list[Path]:
    """Each place as spelled and where its links lead, both as the kernel reports them."""
    from server.services.sandbox_profile import real, reported
    return list(dict.fromkeys(reported(form) for p in places for form in (p, real(p))))


#: What Arslan runs from in a checkout.
_CHECKOUT = ("server", "arslan", "web", "desktop", "packaging", "scripts", "spawns", ".venv")


def _program(here: Path) -> list[Path]:
    """Arslan's own program, by a file of `server/services`: the app it is in (Arslan Hands and the other helpers are in
    it too), or in a checkout the folders it runs from and the Python its `.venv` was made with. What a command changed
    there runs outside every sandbox."""
    found = []
    for form in dict.fromkeys((here, Path(os.path.realpath(here)))):
        apps = [p for p in form.parents if p.suffix.casefold() == ".app"]
        found += apps[-1:] or [*(form.parents[2] / name for name in _CHECKOUT), Path(sys.base_prefix)]
    return found


#: Where this server runs from, read once.
_PROGRAM = _program(Path(__file__))


#: What macOS keeps for Arslan's window and helpers in ~/Library, by their bundle ids. WebKit's cache there holds the
#: window's own scripts, and the window can say yes to any card.
_KEPT_FOR_IT = tuple(f"Library/{place}/com.arslan.desktop{part}" for part in ("", ".hands", ".cat", ".bridge")
                     for place in ("Caches", "WebKit", "HTTPStorages", "Application Support", "Containers"))


def _by_name(path: Path, place: Path) -> bool:
    """`workspace_paths._within` with nothing looked at."""
    from server.services.workspace_paths import _folded
    return _folded(path.parts)[:len(place.parts)] == _folded(place.parts)


def _never(closed: Iterable[Path], workspace: Path) -> list[Path]:
    """What is never opened, nor a folder in it, nor one that holds it. Arslan's own program but for what lies in the
    working folder, which its commands write as it is (a checkout)."""
    from server.services import command_sandbox as cs, workspace_paths
    from server.services.sandbox_profile import private_roots
    return _spelled([
        *cs._arslan_spellings(), *cs.arslan_protected(), *cs.restore_folders(), *cs.cap6b_spellings(),
        *private_roots().values(), *closed,
        *(p for p in (*_PROGRAM, cs.SANDBOX_BIN, cs.SANDBOX_PYTHON) if not workspace_paths._within(p, workspace)),
        *map(Path, (*cs._SYSTEM_PLACES, "/System", "/dev", "/.vol")),
        *_home((*_KEPT_FOR_IT, *cs._NEVER_OPENED, *run_later.HOME_STARTUP_FILES, *run_later.HOME_STARTUP_FOLDERS,
                *run_later.HOME_TOOL_FOLDERS, *sum(_REDIRECTED.values(), ()), *(name for _app, names in cs._APP_DATA for name in names)))])


def refusal(folder: Path, workspace: Path, *, closed: Iterable[Path] = (), by_name: bool = False) -> str | None:
    """Why `folder` never opens for a command in `workspace`, or None. Both sides in every form (`_spelled`), compared by
    what is on disk and, for what isn't there, by name in any letter case (`workspace_paths._within`). `by_name`: `folder`,
    a real path, is not looked at (`offer`). Nor is another disk's Trash: it is one by its name (`is_trash`)."""
    from server.services import command_sandbox as cs, workspace_paths
    from server.services.sandbox_profile import VOLUMES, is_trash
    within = _by_name if by_name else workspace_paths._within

    def inside(path: Path, places: Iterable[Path]) -> bool:
        return any(within(path, place) for place in places)

    def holds(places: Iterable[Path]) -> bool:
        return any(within(place, form) for place in places for form in forms)

    def by_its_name(path: Path) -> bool:
        return any(part.casefold() in (".trash", ".trashes") or cs._is_restore_name(part) for part in path.parts)
    forms = [folder] if by_name else _spelled([folder])
    try:
        never = _never(closed, workspace)
        if any(inside(form, [*never, *_spelled(_home([".Trash"]))])
               or (by_its_name(form) if by_name else is_trash(form) or cs.in_a_restore(form)) for form in forms):
            return "it stays closed to commands in the sandbox"
        # The sign-ins: never one of them or in one. A folder may hold one of its own directly (~/.cargo), which the
        # profile keeps closed in it; one further up (~/.local/share) is no tool's own folder.
        signins = _spelled(_home((*cs._SECRETS, *cs._UNREAD_SECRETS)))
        if any(inside(form, signins) for form in forms):
            return "it holds a sign-in, which stays closed to commands in the sandbox"
        # where a restore works (by a link to Arslan's data too), /Volumes and macOS's temp folder: not themselves, but a
        # folder in them opens
        if holds([*never, *_spelled([*cs._beside_the_data(), VOLUMES, *filter(None, [cs.per_user_temp()])])]):
            return "it holds a place that stays closed to commands in the sandbox"
        if holds(p for p in signins if not any(within(form, p.parent) for form in forms)):
            return "it holds more than one tool's folder, sign-ins among them"
        if holds([workspace]) and not any(inside(form, [workspace]) for form in forms):
            return "it holds the working folder"
    except (workspace_paths.PathEscape, OSError):
        return "Arslan can't tell what is there"
    return None


def _writable_already(folder: Path, workspace: Path, temp: Path | None) -> bool:
    from server.services import command_sandbox as cs, workspace_paths
    own = [workspace, *([temp] if temp is not None else []), *(Path(root.path) for root in cs.shared_tmp())]
    return (any(workspace_paths._within(folder, p) for p in own)
            and not any(workspace_paths._within(folder, p) for p in cs.shared_caches()))


def read(named, workspace: Path, *, closed: Iterable[Path] = (), temp: Path | None = None) -> tuple[Folder, ...]:
    """The folders the model named, each by its real path, which is what the card shows and what opens; those the command
    writes anyway left out. Refused when one never opens, isn't a folder, or can't be shown on a card as it is."""
    from server.services import card_purpose, workspace_paths
    from server.services.sandbox_profile import reported
    if not isinstance(named, list) or not all(isinstance(name, str) and name.strip() for name in named):
        raise Refused("write_also takes a list of folder paths")
    if len(named) > MOST:
        raise Refused(f"write_also takes {MOST} folders at most")
    closed, found, spelled = list(closed), {}, {}
    for name in named:
        name = name.strip()
        said = card_purpose.shown_name(name, 200)
        path = Path(name).expanduser() if name == "~" or name.startswith("~/") else Path(name)
        if not path.is_absolute() or "\x00" in name:
            raise Refused(f"{said} isn't a whole path (/… or ~/…)")
        real = reported(Path(os.path.realpath(path)))
        try:
            if temp is not None and workspace_paths._within(real, temp):
                continue
            already = _writable_already(real, workspace, temp)
        except workspace_paths.PathEscape:
            already = False
        for form in (Path(os.path.normpath(path)), real):
            if (why := refusal(form, workspace, closed=() if already else closed)) is not None:
                raise Refused(f"{said} can't be opened: {why}")
        if already:
            continue
        folder = _one_spelling(_as_it_is(real, said), spelled)
        if not _shows(folder.path):
            raise Refused(f"{said} has characters a card can't show as they are")
        found.setdefault(folder.path, folder)
    return tuple(found.values())


def _shows(path: Path) -> bool:
    """A card can show it as it is."""
    from server.orchestrator import untrusted
    from server.services import card_purpose
    return untrusted.clean_name(card_purpose.shown(str(path)), _SHOWN) == str(path)


def _one_spelling(folder: Folder, spelled: dict[str, str]) -> Folder:
    """`folder` with each part that isn't there yet as the list spelled it first (`spelled`, kept for the list), where the
    disk takes two spellings for one folder: another letter case, or another Unicode form."""
    if not folder.new or sys.platform != "darwin":
        return folder
    try:
        cased = os.pathconf(folder.there, _CASE_SENSITIVE) != 0
    except OSError:
        cased = True
    path = folder.there
    for name in folder.path.relative_to(folder.there).parts:
        whole = str(path / name)
        path = Path(spelled.setdefault(unicodedata.normalize("NFD", whole if cased else whole.casefold()), whole))
    return replace(folder, path=path)


def _as_it_is(real: Path, said: str) -> Folder:
    """`real` as the disk spells it, with what is there now."""
    from server.services import workspace_paths
    there = real
    while not os.path.lexists(there):
        there = there.parent
    try:
        fd = root_pin.open_folder(str(there))
    except OSError:
        raise Refused(f"{said} isn't a folder Arslan can open") from None
    try:
        info, spelled = os.fstat(fd), workspace_paths.fd_path(fd) or there
    finally:
        os.close(fd)
    rest = real.relative_to(there)
    if rest.parts and not os.access(spelled, os.W_OK | os.X_OK):
        raise Refused(f"{said} isn't there, and only an administrator can make it")
    return Folder(spelled / rest, spelled, (info.st_dev, info.st_ino))


def make(folders: Sequence[Folder]) -> dict[Path, tuple[int, int]]:
    """After the yes, right before the command starts: each folder is what it was when the card was made, and one that
    wasn't there is made now, through descriptors, so no link on the way or at its place is followed. `root_pin.Swapped`,
    and nothing starts, when anything else is there: a link, a file, another folder, also one made since. What it made, for
    `pin`."""
    made: dict[Path, tuple[int, int]] = {}
    for folder in folders:
        here = folder.there
        try:
            fd = root_pin.open_folder(str(here))
        except OSError:
            raise root_pin.Swapped(here, "isn't the folder it was when the user was asked") from None
        try:
            if root_pin._identity(os.fstat(fd)) != folder.identity:
                raise root_pin.Swapped(here, "isn't the folder it was when the user was asked")
            for name in folder.path.relative_to(here).parts:
                here = here / name
                if here not in made:
                    try:
                        os.mkdir(name, dir_fd=fd)
                    except FileExistsError:
                        raise root_pin.Swapped(here, "is there now and wasn't when the user was asked") from None
                    except OSError as exc:
                        raise root_pin.Swapped(here, f"can't be made ({exc.strerror})") from None
                try:
                    inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                except OSError:
                    raise root_pin.Swapped(here, "was replaced while it was made") from None
                os.close(fd)
                fd = inner
                if made.setdefault(here, root_pin._identity(os.fstat(fd))) != root_pin._identity(os.fstat(fd)):
                    raise root_pin.Swapped(here, "was replaced while it was made")
        finally:
            os.close(fd)
    return made


def pin(folder: Folder, made: dict[Path, tuple[int, int]]) -> root_pin.Pin:
    """`folder` pinned (`root_pin`) for the profile: at its own path, and still the folder it was or the one `make` made."""
    found = root_pin.pin(folder.path)
    if found.path != folder.path or found.identity != made.get(folder.path, folder.identity):
        root_pin.release([found])
        raise root_pin.Swapped(folder.path, "isn't the folder it was when the user was asked")
    return found


#: Where a refusal line names a path: quoted, or between two colons, or to the line's end.
_QUOTED = re.compile(r"""['"‘“`]((?:~)?/[^'"’”`]+)['"’”`]""")
_BARE = re.compile(r"(?:^|\s)((?:~)?/\S.*?)[\s.]*$")
#: `unable to create ~/.rustup` is rustup's; `cannot create ~/.x` is a shell's, of a file.
_A_FOLDER = re.compile(r"""\bmkdir\b|\bdirector(?:y|ies)\b|\bfolder\b|\bcreate_dir|\bunable to create ['"]?[~/]""", re.I)
#: What a command prints is as long as it likes, and each name is judged on the disk (about 10 ms).
_LINE, _NAMES = 2000, 12
#: The part of a name that isn't there yet is the command's own words in Arslan's note: a name, not a sentence.
_NAME = re.compile(r"(?!(?:\S*\s){3}).{0,200}")
#: Where macOS asks the user before Arslan may look (or a disk may not answer), in the home folder and outside it.
_MACOS_ASKS = ("Desktop", "Documents", "Downloads", "Library/Mobile Documents", "Library/CloudStorage", "Library/Containers",
               "Library/Group Containers")
#: macOS's other ways to write a path, which none of the places above is told by.
_ODD_ROOTS = (".nofollow", ".resolve", ".vol", ".file")
_DISKS = ("/Volumes", "/System/Volumes", "/Network", "/.vol")


def _named(line: str) -> list[str]:
    quoted = _QUOTED.findall(line)
    return quoted or [found[1] for part in re.split(r":(?:\s|$)|,\s", line) if (found := _BARE.search(part))]


def _unasked() -> tuple[set, set]:
    """Where nothing is looked at for a note, folded: the places of the home folder, and other disks (one that holds the
    home folder isn't another one)."""
    from server.services.delete_to_trash import _PRIVATE
    from server.services.move_to_trash import _mounts
    from server.services.workspace_paths import _folded
    homes = {Path.home(), Path(os.path.realpath(Path.home()))}
    disks = [where for where, _own in _mounts() if not any(where in (home, *home.parents) for home in homes)]
    return ({_folded((home / name).parts) for home in homes for name in (*_MACOS_ASKS, *_PRIVATE)},
            {_folded(Path(disk).parts) for disk in (*_DISKS, *disks)})


def _leads_to(path: Path, unasked: set) -> tuple[Path, Path | None]:
    """`path` with its links resolved, as `realpath`, but nothing in a folder of `unasked` is looked at: from there on by
    name, and that folder comes second."""
    from server.services.workspace_paths import _folded
    here, rest, links = Path("/"), [*reversed(path.parts[1:])], 0
    while rest:
        if (name := rest.pop()) == "..":
            here = here.parent
            continue
        here = here / name
        if here.parts[1].casefold() in _ODD_ROOTS:          # also behind a link or a `..`
            raise OSError(f"another way to write a path: {here}")
        if _folded(here.parts) in unasked:
            return Path(os.path.normpath(here.joinpath(*reversed(rest)))), here
        try:
            to = Path(os.readlink(here))
        except OSError:
            continue                    # no link, or nothing there
        if (links := links + 1) > 32:
            raise OSError("too many links")
        here = Path("/") if to.is_absolute() else here.parent
        rest += [name for name in reversed(to.parts) if name != "/"]
    return here, None


def offer(output: str, workspace: Path, *, opened: Iterable[Path] = (), closed: Iterable[Path] = (),
          until: float = float("inf")) -> Path | None:
    """The folder a stopped command's note names for `write_also`: the nearest one of the first refused path that can
    open, and would help. Only words for the model: what a command prints opens nothing, the user's click on the next
    command's card does. Looks at the disk, so never on the event loop; `until` (`time.monotonic`): None from then on."""
    from server.services import command_sandbox as cs, workspace_paths
    closed, opened, output, looked, places = list(closed), list(opened), cs.with_tilde(output), 0, None
    for line in output.splitlines():
        if time.monotonic() > until:
            return None
        if len(line) > _LINE or not cs._DENIED.search(line) or cs._not_started(line, output) is not None:
            continue
        for name in _named(line):
            looked += 1
            if looked > _NAMES:
                return None
            try:
                home, disks = places = places or _unasked()
                path, unasked = _leads_to(Path(os.path.expanduser(name)), home | disks)
                writes = (any(_by_name(path, p) for p in (cs._real(workspace), *opened)) if unasked else
                          _writable_already(path, workspace, None) or any(workspace_paths._within(path, p) for p in opened))
                if writes or run_later.matches(path, path.parent) or refusal(path, workspace, by_name=bool(unasked)) is not None:
                    continue
                # the folder it is in; or the one it wanted to make, where that one never opens (~/.cargo, not ~)
                for folder in ([path] if not unasked and path.is_dir() else
                               [path.parent, *([path] if _A_FOLDER.search(line) else [])]):
                    there = unasked or _above(folder)
                    if not _NAME.fullmatch(str(folder)[len(str(there)):]) or '"' in str(folder) or "\\" in str(folder):
                        continue
                    if refusal(folder, workspace, closed=closed, by_name=bool(unasked)) is not None:
                        continue
                    if unasked:         # a disk doesn't open whole
                        whole = folder.parent == Path("/Volumes") or workspace_paths._folded(folder.parts) in disks
                        if _by_name(folder, unasked) and not whole and _shows(folder):
                            return folder
                    elif (not os.path.ismount(folder) and os.access(there, os.W_OK)
                          and (found := read([str(folder)], workspace, closed=closed))):
                        return found[0].path
            except (Refused, OSError, ValueError, workspace_paths.PathEscape):
                continue
    return None


def _above(path: Path) -> Path:
    while not os.path.lexists(path):
        path = path.parent
    return path
