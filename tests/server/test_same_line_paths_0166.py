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
    (folder / "up").symlink_to("..")                      # a committed link to the folder above
    (folder / "realdir").mkdir()                          # a real folder: only the line's order can change it
    (folder / "Documents").write_text("a file, so bash retries `up/../Documents` through the link")
    (tmp_path / "Documents").mkdir()
    return folder


def _rules(command: str, wf: Path, *, outside: bool) -> set[str]:
    return set(tp.ask_rules(command.replace("<wf>", str(wf)), cwd=wf, outside=outside))


@pytest.mark.parametrize("command", [
    "cd <wf> && rm -rf x", "cd <wf> && rmdir d", "cd <wf>/sub && rm -rf x", "cd <wf>/sub/d && rm -rf x",
    "rm -rf x", "cd sub && rm -rf x", "cd . && rm -rf x",
    "mkdir -p new && cd new && rm -rf x", "mkdir new; cd new; rm -rf ./x", "ls && cd sub && rm -rf x",
    "cd '<wf>' && rm -rf x",                              # quotes the reader removed: the same literal path
    "rm -rf a && rm -rf sub/*"])                          # another delete changes no path
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_inside_the_working_folder_reads_inside(wf, command, outside):
    assert DELETE not in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("command", [
    "cd <wf>/out && rm -rf x", "cd $X && rm -rf x", "cd ~/x && rm -rf y", "cd <wf>/../other && rm -rf x",
    "cd <wf>/s* && rm -rf x",
    "cd <wf>/inner && rm -rf x",                          # #1109 review 6: a link on the way, even back inside
    "cd <wf>/sub/.. && rm -rf x",                         # #1109 review 1: an absolute cd written with `..`
    "cd <wf>/up/../Documents && rm -rf *",                # ... which bash 3.2 retries unfolded through `up -> ..`
    "cd <wf>/Documents && rm -rf *"])                     # a part that isn't a directory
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


# ── #1109 max review round 1 ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("command", [
    "cd up/../Documents && rm -rf *",                                        # 1: relative, the folded part a file
    "for i in 1 2; do rm -rf realdir/*; rm -rf realdir; ln -s ~/Documents realdir; done",          # 2: a loop
    "{ head -c 10 /dev/zero | wc -c; rm -rf realdir/*; } & rm -rf realdir; ln -s ~/Documents realdir; wait",  # 2: &
    "rm -rf sub/* && npm run build",                                         # 2: a later command counts too
    "ln -s ~/Documents d && find d/. -delete",                               # 3: `d/.` goes through d
    "ln -s ~/Documents d && find sub d/ -delete",                            # 3: every start, not the first
    "ln -s ~/Documents ./-x && rm -rf -- -x/* sub",                          # 3: what follows `--`
    "mkdir -p '*' && rm -rf */*",                                            # 3: a glob on the way
    "ln -s ~/repo d && git -C d clean -fdx",                                 # 4: git's -C as a cd
    "git -C /somewhere/else clean -fd", "cd /somewhere/else && git clean -fd", "git --work-tree=/elsewhere clean -fd",
    "cd inner && rm -rf x"])                                                 # 6: a link on the way
def test_review_round_1_outside_the_sandbox_reads_outside(wf, command):
    assert DELETE in _rules(command, wf, outside=True)


def test_a_committed_glob_named_folder_reads_outside(wf):
    (wf / "*").mkdir()
    assert DELETE in _rules("rm -rf */*", wf, outside=True)


@pytest.mark.parametrize("command", [
    "for i in 1 2; do rm -rf realdir/*; rm -rf realdir; ln -s ~/Documents realdir; done",
    "ln -s ~/repo d && git -C d clean -fdx", "git -C /somewhere/else clean -fd", "rm -rf sub/* && npm run build"])
def test_in_the_sandbox_these_stay_card_free(wf, command):
    """S1: in the sandbox the kernel holds a delete to the writable folders, so the line's own changes don't card."""
    assert DELETE not in _rules(command, wf, outside=False)


@pytest.mark.parametrize("command", [
    "git -C sub clean -fd", "git -C <wf>/sub clean -fd", "cd sub && git clean -fd", "git clean -fd"])
def test_a_git_clean_inside_the_working_folder_doesnt_ask(wf, command):
    assert DELETE not in _rules(command, wf, outside=True)


@pytest.mark.parametrize("command", ["find sub /etc -delete", "rm -rf -- /etc/x"])
@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_every_find_start_and_every_target_after_dashdash_is_read(wf, command, outside):
    assert DELETE in _rules(command, wf, outside=outside)


@pytest.mark.parametrize("outside", [False, True], ids=["in the sandbox", "outside"])
def test_a_cd_elsewhere_keeps_the_protected_write(wf, outside):
    """#1109 review 5 (M2): a cd to a folder outside the working folder is never read relative to it."""
    assert "protected-write" in _rules("cd /Users/someone && cp evil .zshrc", wf, outside=outside)


def test_a_working_folder_with_a_space_in_its_path(tmp_path):
    """#1109 review 5 (M1): a working folder with a space reads like any other: `cd '<wf>' && rm -rf x` doesn't ask."""
    folder = Path(os.path.realpath(tmp_path)) / "My Project"
    (folder / "sub").mkdir(parents=True)
    for outside in (False, True):
        assert DELETE not in set(tp.ask_rules(f"cd '{folder}' && rm -rf x", cwd=folder, outside=outside))
        assert DELETE not in set(tp.ask_rules(f"cd '{folder}/sub' && rm -rf x", cwd=folder, outside=outside))
