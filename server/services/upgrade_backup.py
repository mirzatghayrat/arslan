"""Stopped/startup profile backup, before any schema write; no secret access."""
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4
import hashlib

import sqlalchemy as sa

from server.profile_paths import app_version
from server.services import artifact_store, backup

ERROR = "database_upgrade_backup_failed"
#: The settings row with the version that ran last on this database, which the next one's backup is named after.
VERSION_KEY = "last_app_version"
_prepared: dict[tuple, tuple[Path, str]] = {}


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def check_space(database: Path, *, include_uploads: bool = True) -> None:
    """Room for the backup: three times what it will hold, and 64 MiB. D4: the pasted pictures (`backup.OPTIONAL_DIRS`)
    count only where the backup takes them: never for the upgrade backup (`include_uploads=False`), and for a regular
    one only within the backup's limits (past them it skips the folder). A link among them is left out, as the backup
    leaves it, never a refusal. Tools' pictures (`backup.TOOL_PICTURES`) the same, with everything that must be there."""
    size = database.stat().st_size
    must, must_files, pictures = size, 1, []
    for name in backup.ASSET_DIRS:
        optional = name in backup.OPTIONAL_DIRS
        if optional and not include_uploads:
            continue
        root = database.parent / name
        if root.is_symlink():
            if optional:
                continue
            raise ValueError("unsafe assets")
        if root.exists():
            files = 0
            folder = 0
            aside = artifact_store.tool_picture_files(root.rglob("*.manifest.json")) if name == "artifacts" else ()
            for path in root.rglob("*"):
                if path.is_symlink():
                    if optional:
                        continue
                    raise ValueError("unsafe asset")
                if path.is_file():
                    one = path.stat().st_size
                    if path in aside:
                        pictures.append(one)
                        continue
                    if optional and one > backup.MAX_FILE:
                        folder = None
                        break
                    files += 1
                    folder += one
            if optional and (folder is None or files > backup.MAX_FILES or folder > backup.MAX_TOTAL):
                continue                    # the backup skips it (`backup.create`)
            size += folder
            if not optional:
                must, must_files = must + folder, must_files + files
    if include_uploads and must_files + len(pictures) <= backup.MAX_FILES and must + sum(pictures) <= backup.MAX_TOTAL:
        size += sum(pictures)
    wal = database.with_name(database.name + "-wal")
    if wal.exists():
        size += wal.stat().st_size
    required = size * 3 + 64 * 1024 * 1024
    if any(shutil.disk_usage(p).free < required for p in (database.parent, tempfile.gettempdir())):
        raise OSError("insufficient backup space")


async def note_version(session) -> None:
    from server.db.models import Setting
    version = app_version()
    if (row := await session.get(Setting, VERSION_KEY)) is None:
        session.add(Setting(key=VERSION_KEY, value=version))
    else:
        row.value = version
    await session.commit()


def ran_last(conn) -> str:
    """The version that ran last on this database, "" when it can't be read: v0.1.68 and earlier didn't note theirs, and no
    start fails over a backup's name."""
    try:
        return str(conn.execute(sa.text("SELECT value FROM settings WHERE key = :key"), {"key": VERSION_KEY}).scalar() or "")
    except sa.exc.SQLAlchemyError:
        return ""


def _in_a_name(version: str) -> str:
    return re.sub(r"[^0-9A-Za-z.+_-]", "", version)[:40]


def create(database: Path, previous: str, target: str, made_by: str = "") -> Path:
    """`previous` and `target` are schemas, `made_by` the version it comes from (`ran_last`)."""
    try:
        data = database.parent
        fingerprint = tuple(digest(p) if p.exists() else None
                            for p in (database, database.with_name(database.name + "-wal")))
        identity = (str(database.resolve()), previous, target, fingerprint)
        cached = _prepared.get(identity)
        if cached is not None and cached[0].is_file():
            if cached[0].is_symlink() or digest(cached[0]) != cached[1]:
                raise ValueError("backup changed before migration")
            return cached[0]
        directory = data / "backups"
        if directory.is_symlink():
            raise ValueError("unsafe backup directory")
        check_space(database, include_uploads=False)     # D4: the archive leaves the pictures out
        directory.mkdir(mode=0o700, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        came_from = f"{previous}-version-{version}" if (version := _in_a_name(made_by)) else previous
        runs_now = _in_a_name(app_version()) or "unknown"
        destination = directory / (f"upgrade-from-schema-{came_from}-to-{runs_now}-schema-{target}-{timestamp}-"
                                   f"{uuid4().hex[:8]}.zip")
        # D4: no pasted pictures (migrations never touch them; a large folder must never stop the app's start)
        backup.create(data, destination, db_path=database, include_uploads=False)
        # Only our automatic upgrade archives, whatever version they name (up to v0.1.68 each said 0.1.40); never delete
        # manual/user backups.
        archives = sorted((p for p in directory.glob("upgrade-from-schema-*-to-*-schema-*.zip")
                           if p.is_file() and not p.is_symlink()), key=lambda p: p.name)
        archives.sort(key=lambda p: p.stat().st_mtime_ns)
        for old in archives[:-3]:
            old.unlink()
        _prepared[identity] = (destination, digest(destination))
        return destination
    except Exception:
        raise RuntimeError(ERROR) from None
