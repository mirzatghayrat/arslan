"""Arslan's own SSH identity (spec P3b §2.2).

One ed25519 keypair, generated on first use. The private key lives encrypted in
the settings table; the public key is plaintext because its whole purpose is to
be shown and pasted into a remote `authorized_keys`.

These rows are deliberately NOT settings. They are not in `_PLAIN_KEYS` or
`_SECRET_KEYS`, `SettingsIn` does not accept them, and the settings PUT path
cannot reach them — a generated identity is not something a client should be
able to overwrite by echoing back a GET body (that failure mode has bitten this
codebase before).

🔴 Boundary (#1216): the DECRYPTED private key never touches disk. It is generated
in memory (`_generate`, the `cryptography` package, not `ssh-keygen -f`), and for
a run it is handed on a pipe to an `ssh-agent` of that run's own (`ssh-add -`);
`ssh` reaches it through that agent's socket (`ssh_exec._agent`). It lives in this
server's memory and, for one run, in that agent's memory. `ssh -i /dev/fd/N` was
measured and doesn't work: ssh closes every inherited descriptor above 2 at start.
The agent's socket is in the run's folder in the server's temp area, which every
profile Arslan writes closes to reading and to connecting a socket (#1190), so a
sandboxed command of another conversation can't use it while it runs. A process
outside any sandbox running as this user could (it could read the database key
too); that is the same trust model as before.
"""
from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from server import crypto
from server.db.models import Setting

logger = logging.getLogger(__name__)

PRIVATE_KEY_ROW = "_ssh_identity_private"
PUBLIC_KEY_ROW = "_ssh_identity_public"

#: What the generated key is labelled with on the remote side, so a person
#: reading their own authorized_keys can tell where the line came from.
KEY_COMMENT = "arslan"


async def _row(session: AsyncSession, key: str) -> str | None:
    row = await session.get(Setting, key)
    return row.value if row else None


async def _store(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(Setting, key)
    if row:
        row.value = value
    else:
        session.add(Setting(key=key, value=value))


async def public_key(session: AsyncSession) -> str:
    """The public key to show the user, or "" when no identity exists yet."""
    return (await _row(session, PUBLIC_KEY_ROW)) or ""


async def has_identity(session: AsyncSession) -> bool:
    return bool(await _row(session, PRIVATE_KEY_ROW))


async def _generate() -> tuple[str, str]:
    """A new ed25519 identity as (private key in OpenSSH format, public line), made in memory (#1216: until v0.1.66 it
    was `ssh-keygen -f` into a temp folder and read back from disk)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption()).decode("ascii")
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                           serialization.PublicFormat.OpenSSH).decode("ascii")
    return private, f"{public} {KEY_COMMENT}"


def public_line(private_pem: str) -> str:
    """The public half of `private_pem`, as an OpenSSH public key line (no comment). Read in memory."""
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_ssh_private_key(private_pem.encode("ascii"), password=None)
    return key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                         serialization.PublicFormat.OpenSSH).decode("ascii")


async def ensure_keypair(session: AsyncSession) -> str:
    """Return the public key, generating the identity on first call.

    Idempotent: an existing private key is never regenerated, because rotating it
    would silently invalidate every authorized_keys line the user already pasted.
    """
    existing_pub = await _row(session, PUBLIC_KEY_ROW)
    if await _row(session, PRIVATE_KEY_ROW) and existing_pub:
        return existing_pub
    private, public = await _generate()
    await _store(session, PRIVATE_KEY_ROW, crypto.encrypt(private))
    await _store(session, PUBLIC_KEY_ROW, public)
    await session.commit()
    return public


async def private_key(session: AsyncSession) -> str | None:
    """The decrypted private key, or None when there is no identity yet."""
    enc = await _row(session, PRIVATE_KEY_ROW)
    if not enc:
        return None
    return crypto.decrypt(enc)


async def forget(session: AsyncSession) -> None:
    """Drop the identity entirely. Every authorized_keys line for it goes dead."""
    for key in (PRIVATE_KEY_ROW, PUBLIC_KEY_ROW):
        row = await session.get(Setting, key)
        if row:
            await session.delete(row)
    await session.commit()


def _wipe(path) -> None:
    """Remove a scratch tree, best effort; a failure is logged, not swallowed silently."""
    import shutil
    try:
        shutil.rmtree(path)
    except OSError:            # pragma: no cover - filesystem-dependent
        logger.warning("ssh_keys: could not remove scratch dir %s", path)
