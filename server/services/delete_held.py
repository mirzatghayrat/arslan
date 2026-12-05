"""#1181 redo, rule 2: a "permanent" delete Arslan read with certainty is done by Arslan, through the folders the card
judged, never by `rm` on a path.

Why (the design note, v2): a delete whose targets can't go to a Trash for a structural reason gets a "permanent" card.
Run as bash `rm`, it would look its paths up again after the click, and a folder swapped for a link in between (x06 of
#1181's round 2) makes it delete a file the card never named. Deciding again right before `rm` only narrows that
window (measured: 15-50 ms from the decision to `rm`'s own lookup; a looping swapper flips every 2 ms). So:

- the decision is made again after the click, and every target's folder and entry must be the ones the card judged,
  by identity, or nothing is deleted (`delete_to_trash.same_as_card`);
- each target's folder is held (no link in any component) and its identity checked against the card's;
- a small helper (`_HELPER`, `python -I`) gets only those descriptors and the names from Arslan's own parse (no path
  from the model, no environment from the command), runs under the same outside floor the command would have
  (`command_sandbox.outside_wrapper`), and deletes by descriptors: an entry only when it is the one the card judged;
  below a folder target by `openat(O_NOFOLLOW|O_DIRECTORY)`, never through a link and never onto another disk.
  Seatbelt judges a descriptor-relative delete by the item's real path (measured), so the floor's closed places stay
  closed, as for the command;
- it says what it deleted and what stayed, in rm's own words.

What stays as it was: a delete Arslan can't read with certainty (a glob, a variable) gets the "permanent" card and
runs as written, by path (#1183): it is not held by identity.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from server.services import delete_to_trash as dt

# The helper, run as `python -I -c`. Its input on stdin: the flags `plan` read and, for each target, the index of its
# held folder among the passed descriptors, its name, the entry's identity as the card judged it, and how to show it.
# Its output: one JSON line, what it removed and the errors, in rm's words. It imports nothing of Arslan's.
_HELPER = r'''
import json, os, stat, sys
job = json.loads(sys.stdin.read())
verb, force, recursive, empty = job["verb"], job["force"], job["recursive"], job["empty_dirs"]
removed, errors = [], []
CHANGED = "it isn't the one the card named (it was changed or replaced since), so it wasn't deleted"

def say(shown, why):
    errors.append(f"{verb}: {shown}: {why}")

def tree(parent, name, seen, shown):
    """A folder and everything in it, by descriptors: each folder opened without following a link and checked to be
    the entry looked at; never onto another disk. True when it is gone."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    except OSError as exc:
        say(shown, exc.strerror)
        return False
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (seen.st_dev, seen.st_ino):
            say(shown, CHANGED)
            return False
        whole = True
        for entry in sorted(os.listdir(fd)):
            inner = f"{shown}/{entry}"
            try:
                here = os.lstat(entry, dir_fd=fd)
            except OSError as exc:
                say(inner, exc.strerror)
                whole = False
                continue
            if stat.S_ISDIR(here.st_mode):
                if here.st_dev != seen.st_dev:
                    say(inner, "another disk is mounted here; it wasn't deleted")
                    whole = False
                    continue
                whole = tree(fd, entry, here, inner) and whole
                continue
            try:
                os.unlink(entry, dir_fd=fd)
                removed.append(inner)
            except OSError as exc:
                say(inner, exc.strerror)
                whole = False
    finally:
        os.close(fd)
    if not whole:
        return False
    try:
        os.rmdir(name, dir_fd=parent)
        removed.append(shown)
        return True
    except OSError as exc:
        say(shown, exc.strerror)
        return False

for item in job["items"]:
    fd, name, shown = item["fd"], item["name"], item["shown"]
    try:
        st = os.lstat(name, dir_fd=fd)
    except FileNotFoundError:
        if not force:
            say(shown, "No such file or directory")
        continue
    except OSError as exc:
        say(shown, exc.strerror)
        continue
    if [st.st_dev, st.st_ino] != item["entry"]:
        say(shown, CHANGED)
        continue
    try:
        if stat.S_ISDIR(st.st_mode):
            if verb == "unlink" or (verb == "rm" and not recursive and not empty):
                say(shown, "is a directory")
            elif verb == "rmdir" or not recursive:
                os.rmdir(name, dir_fd=fd)
                removed.append(shown)
            else:
                tree(fd, name, st, shown)
        elif verb == "rmdir":
            say(shown, "Not a directory")
        else:
            os.unlink(name, dir_fd=fd)
            removed.append(shown)
    except OSError as exc:
        say(shown, exc.strerror)
print(json.dumps({"removed": removed, "errors": errors}))
sys.exit(1 if errors else 0)
'''


def run(card: dt.Decision, command: str, cwd: Path, *, closed: list[Path] = (), timeout_s: int = 120) -> dict:
    """The "permanent" delete the card showed, done through held folders (see the module). A result in run_command's
    shape; nothing is deleted when anything differs from the card."""
    found = card.found
    if card.mode != "permanent" or found is None or not card.targets:
        return _refused("this delete wasn't decided as one Arslan does itself, so nothing was deleted")
    now = dt.decide(command, cwd)
    if not dt.same_as_card(card, now):
        return _refused(dt.CHANGED)
    fds: list[int] = []
    items: list[dict] = []
    errors: list[str] = []
    try:
        for target in now.targets:
            if target.outcome == "missing":             # rule 4: rm's own error
                if not found.force:
                    errors.append(f"{found.verb}: {target.path}: No such file or directory")
                continue
            folder = dt._open_held(target.path.parent)
            fds.append(folder)
            if dt._key(os.fstat(folder)) != target.folder:
                return _refused(dt.CHANGED)
            items.append({"fd": folder, "name": target.path.name, "entry": list(target.entry or ()),
                          "shown": str(target.path)})
        job = {"verb": found.verb, "force": found.force, "recursive": found.recursive,
               "empty_dirs": found.empty_dirs, "items": items}
        report = _helper(job, fds, closed=closed, timeout_s=timeout_s) if items else {"removed": [], "errors": []}
    except OSError as exc:
        return _refused(f"a target's folder can't be held ({exc.strerror or exc})")
    finally:
        for fd in fds:
            os.close(fd)
    removed, failed = report["removed"], [*errors, *report["errors"]]
    note = "The user allowed this permanent delete; Arslan deleted the items the card named, through the folders " \
           "it had checked."
    if failed:
        note += (f" Deleted: {', '.join(removed) if removed else 'nothing'}. Not deleted, and still there: "
                 + "; ".join(failed) + ".")
    return {"ok": not failed, "exit_code": 1 if failed else 0,
            "stdout": "".join(f"{path}\n" for path in removed) if found.verbose else "",
            "stderr": "".join(f"{line}\n" for line in failed), "cwd": str(cwd), "deleted": removed, "note": note,
            "summary": f"deleted {len(removed)} item(s) permanently" + (f"; {len(failed)} not" if failed else "")}


def _helper(job: dict, fds: list[int], *, closed, timeout_s: int) -> dict:
    """`_HELPER` under the outside floor (when seatbelt can start, as the command itself would run), with only the held
    descriptors and the job on stdin. Its report, or the failure said as an error with nothing claimed deleted."""
    from server.services import command_sandbox
    prefix = command_sandbox.outside_wrapper(offline=True, closed=list(closed)) or []
    profile = command_sandbox.profile_path(prefix)
    try:
        command_sandbox.check_pins(profile)
        done = subprocess.run([*prefix, sys.executable, "-I", "-c", _HELPER], input=json.dumps(job), text=True,
                              capture_output=True, pass_fds=tuple(fds), timeout=timeout_s, cwd="/",
                              env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"})
    except subprocess.TimeoutExpired:
        return {"removed": [], "errors": [f"{job['verb']}: the delete didn't finish in {timeout_s} s; what it "
                                          "deleted before it stopped can't be told"]}
    finally:
        command_sandbox.release_pins(profile)
        command_sandbox.remove_profile(profile)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"removed": [], "errors": [f"{job['verb']}: the delete couldn't start ({done.stderr.strip()[:200]}); "
                                          "nothing is known to be deleted"]}


def _refused(why: str) -> dict:
    return {"ok": False, "executed": False, "exit_code": 1, "stdout": "", "stderr": f"{why}\n", "deleted": [],
            "note": f"Not deleted: {why}.", "error": f"nothing was deleted: {why}"}
