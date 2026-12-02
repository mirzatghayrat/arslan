"""v0.1.66 (the audit's P1 on released v0.1.65, and Exec's baseline): a path reads as inside the working folder only
when the line itself can't have changed what it leads to.

- An absolute `cd` written as a literal path whose real path is inside the working folder reads from there, as `cd
  sub` does: `cd <wf> && rm -rf x` no longer asks delete-outside (four of the baseline's cards).
- Outside the sandbox, a delete through a folder the same line may have made into a link (an earlier `ln`, `mv`,
  `tar`, any program not known to be read-only, or a folder that doesn't exist and no plain `mkdir` made) reads as
  outside: `ln -s ~/Documents d && rm -rf d/*` asks delete-outside, as `rm -rf ~/Documents/*` does. In the sandbox the
  kernel holds it, so `npm run build && rm -rf dist/*` stays card-free there.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from server.services import terminal_policy as tp

DELETE = "delete-outside"


@pytest.fixture
def wf(tmp_path) -> Path:
    folder = Path(os.path.realpath(tmp_path)) / "wf"
    (folder / "sub" / "d").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    (folder / "out").symlink_to(tmp_path / "other")
    (folder / "inner").symlink_to(folder / "sub")
    return folder


def _rules(command: str, wf: Path, *, outside: bool) -> set[str]:
    return set(tp.ask_rules(command.replace("<wf>", str(wf)), cwd=wf, outside=outside))


@pytest.mark.parametrize("command", [
    "cd <wf> && rm -rf x", "cd <wf> && rmdir d", "cd <wf>/sub && rm -rf x", "cd <wf>/sub/d && rm -rf x",
    "cd <wf>/inner && rm -rf x", "rm -rf x", "cd sub && rm -rf x", "cd . && rm -rf x",
    "mkdir -p new && cd new && rm -rf x", "mkdir new; cd new; rm -rf ./x", "ls && cd sub && rm -rf x",
    "cd '<wf>' && rm -rf x",                              # quotes the reader removed: the same literal path
    "cd <wf>/sub/.. && rm -rf x"])                        # the reader folds `..` as bash's logical cd does
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_inside_the_working_folder_reads_inside(wf, command, outside):
    assert DELETE not in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("command", [
    "cd <wf>/out && rm -rf x", "cd $X && rm -rf x", "cd ~/x && rm -rf y", "cd <wf>/../other && rm -rf x",
    "cd <wf>/s* && rm -rf x"])
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_a_cd_that_isnt_a_literal_path_inside_stays_as_today(wf, command, outside):
    """A link that leads out, a variable, `~`, `..` or a glob; an allowed folder elsewhere (S4b's) stays as today too."""
    assert DELETE in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("command", [
    "ln -s ~/Documents d && rm -rf d/*", "ln -s ~/Documents d && cd d && rm -rf *", "ln -s ~/Documents d; cd d; rm -rf *",
    "ln -s ~/Documents d\ncd d\nrm -rf *", "ln -s ~/Documents d && cd d && find . -delete",
    "ln -s ~/Documents d && cd d && git clean -fdx", "ln -sfn ~/Documents sub && cd sub && rm -rf *",
    "mv lnk sub2 && cd sub2 && rm -rf *", "tar xf a.tar && cd pkg && rm -rf *", "npm run build && rm -rf dist/*",
    "mkdir -p out && cd out && rm -rf x", "cd out && rm -rf x",
    "cd inner && rm -rf x",                                # a link, even one that leads back inside
    "cd ghost && rm -rf x"])                               # a folder that isn't there and no mkdir made
def test_outside_the_sandbox_a_path_the_line_may_have_changed_reads_outside(wf, command):
    assert DELETE in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", [
    "ln -s ~/Documents d && rm -rf d/*", "tar xf a.tar && cd pkg && rm -rf *", "npm run build && rm -rf dist/*"])
def test_in_the_sandbox_the_kernel_holds_it_and_it_stays_card_free(wf, command):
    assert DELETE not in _rules(command, wf, outside=False)


def test_a_link_made_by_an_unread_command_is_asked_about_anyway(wf):
    assert tp.UNREADABLE in _rules("eval \"$(printf 'ln -s ~/D d')\" && rm -rf d/*", wf, outside=True)


def test_a_delete_through_no_folder_is_unchanged(wf):
    """The target itself is removed, not followed: `npm run build && rm -rf dist` stays as it was, outside too."""
    assert DELETE not in _rules("npm run build && rm -rf dist", wf, outside=True)
