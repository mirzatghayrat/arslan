"""#1188: the frozen sidecar's start removes a verify area a run left, locks and all. Never an installed app.

    python scripts/frozen_verify_sweep_smoke.py <candidate build>/dist/arslan-server/arslan-server

A disposable home folder (also the sidecar's TMPDIR, as `frozen_sidecar_smoke.start` sets it) gets verify's root and an
area in it, as a crash would leave one: a file with a deny-delete ACL, a locked (`uchg`) file and a folder with mode 000.
The sidecar starts, so its start runs `project_verify.sweep()` in the frozen build, with the frozen build's ctypes and
libc. The area must be gone once it serves. An old copy of the earlier shape, made just now, must still be there (it is
newer than six hours). Only loopback; nothing is printed but the outcome.

Everything it plants is inside its own `tempfile.mkdtemp` folder, which it removes at the end. The control is a sidecar
frozen with the ACL and flag step taken out (`_no_acl` and `_no_flags` returning at once): the same smoke fails on it,
with "the frozen start left the area" (#1188 audit: the smoke must fail when that step is skipped).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from frozen_sidecar_smoke import start, stop  # noqa: E402


def main() -> None:
    binary = Path(sys.argv[1]).resolve()
    temp = Path(tempfile.gettempdir()).resolve()
    assert binary.is_relative_to(temp) and any(part.startswith(("arslan-candidate-build.", "arslan-native-candidate."))
                                               for part in binary.parts)
    assert binary.name == "arslan-server" and binary.is_file()
    home = Path(tempfile.mkdtemp(prefix="arslan-frozen-verify.")).resolve()
    try:
        data = home / "Library" / "Application Support" / "Arslan"
        data.mkdir(parents=True)
        tag = hashlib.sha256(os.path.realpath(data).encode()).hexdigest()[:12]
        root = home / f"arslan-verify-{tag}"
        root.mkdir(mode=0o700)
        area = root / "run-frozen1" / "project" / "proj"
        (area / "closed").mkdir(parents=True)
        (area / "closed" / "in.txt").write_text("x")
        (area / "acl.txt").write_text("x")
        (area / "locked.txt").write_text("x")
        subprocess.run(["/bin/chmod", "+a", "everyone deny delete", str(area / "acl.txt")], check=True)
        subprocess.run(["/usr/bin/chflags", "uchg", str(area / "locked.txt")], check=True)
        os.chmod(area / "closed", 0)
        old = home / "arslan-verify-frzn0001"
        (old / "proj").mkdir(parents=True)
        os.chmod(old, 0o700)
        for planted in (root, area, old):           # only in this scratch folder, which is the sidecar's TMPDIR too
            assert planted.resolve().is_relative_to(home), planted
        process, client, _token = start(binary, home)
        try:
            assert not (root / "run-frozen1").exists(), "the frozen start left the area"
            assert (old / "proj").is_dir(), "the frozen start removed an old copy newer than six hours"
        finally:
            client.close()
            stop(process)
        print("frozen verify sweep: the area went at start; a recent old copy stayed")
    finally:
        subprocess.run(["/usr/bin/chflags", "-R", "nouchg", str(home)], capture_output=True)
        subprocess.run(["/bin/chmod", "-R", "-N", str(home)], capture_output=True)
        subprocess.run(["/bin/chmod", "-R", "u+rwx", str(home)], capture_output=True)
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main()
