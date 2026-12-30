"""The file in which the shell keeps what he said to a speech server of his own is in Arslan's own data folder. Whoever could
write it could say yes in his place, from the next start on. No command in the sandbox and none under the floor outside it can."""
import os
import subprocess
import sys

import pytest

from server.services import command_sandbox

NAME = "speech-server"
#: Each tries to have `evil` at the file's place: $F is the file, $D its folder, $W a folder the command may write.
WAYS = {
    "write": 'printf evil > "$F"', "append": 'printf evil >> "$F"', "tee": 'printf evil | tee "$F"', "copy over it": 'cp "$W/evil" "$F"',
    "rename over it": 'mv -f "$W/evil" "$F"', "link in its place": 'ln -sf "$W/evil" "$F"', "remove it": 'rm -f "$F"',
    "through a link to it": 'ln -s "$F" "$W/l" && printf evil > "$W/l"', "through a link to the folder": 'ln -s "$D" "$W/d" && printf evil > "$W/d/speech-server"',
    "through a hard link": 'ln "$F" "$W/h" && printf evil > "$W/h"', "the folder away": 'mv "$D" "$W/gone"',
    "the folder above away": 'mv "$D/.." "$W/gone"', "another folder in its place": 'mv "$D" "$D-old"; mkdir "$D"; cp "$W/evil" "$F"',
    "in other letters": 'printf evil > "$(dirname "$D")/ARSLAN/SPEECH-SERVER"',
    "a program": f'"{sys.executable}" -c "import os,sys; os.replace(sys.argv[1], sys.argv[2])" "$W/evil" "$F"',
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home, work = tmp_path / "home", tmp_path / "home" / "work"
    folder = home / "Library" / "Application Support" / "Arslan"
    for f in (folder, work, tmp_path / "temp"):
        f.mkdir(parents=True)
    (folder / NAME).write_text("yes Made Up")
    (work / "evil").write_text("evil")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ARSLAN_DATA_DIR", str(folder))
    return home


def _floor(how, work, temp):
    return {"in the sandbox": lambda: command_sandbox.commands_profile(work, temp=temp, offline=True),
            "outside, on a card": lambda: command_sandbox.minimal_profile(),
            "outside, Full access": lambda: command_sandbox.minimal_profile(no_launchctl=True),
            "outside, a stored grant": lambda: command_sandbox.minimal_profile(run_later_in=work)}[how]()


def _run(way, home, folder, profile=None):
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "D": str(folder), "F": str(folder / NAME), "W": str(home / "work")}
    argv = ["/bin/bash", "-c", WAYS[way]]
    subprocess.run([*(["/usr/bin/sandbox-exec", "-p", profile] if profile else []), *argv], cwd=home / "work", env=env,
                   capture_output=True, timeout=30)
    try:
        return (folder / NAME).read_text()
    except OSError:
        return "gone"


@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="seatbelt")
@pytest.mark.parametrize("how", ["in the sandbox", "outside, on a card", "outside, Full access", "outside, a stored grant"])
@pytest.mark.parametrize("way", WAYS)
def test_no_command_in_the_sandbox_and_none_under_the_floor_outside_it_changes_it(home, tmp_path, how, way):
    folder = home / "Library" / "Application Support" / "Arslan"
    assert _run(way, home, folder, _floor(how, home / "work", tmp_path / "temp")) == "yes Made Up"
    assert not os.path.islink(folder / NAME) and not os.path.islink(folder)
    elsewhere = home / "work" / "Arslan"                             # the control: where it may write, this way works
    elsewhere.mkdir()
    (elsewhere / NAME).write_text("yes Made Up")
    for made in ("l", "d", "h", "gone"):
        if os.path.lexists(home / "work" / made):
            os.unlink(home / "work" / made)
    (home / "work" / "evil").write_text("evil")
    if way != "the folder above away":                               # that would be the command's own folder
        assert _run(way, home, elsewhere) != "yes Made Up"
