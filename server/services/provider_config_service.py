"""CRUD for multi-key BYOK provider configs. One row is always is_primary."""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from server import crypto
from server.db.models import ProviderConfig
from server.services.secret_state import secret_state
from server.services.settings_service import _looks_masked, mask_secret

logger = logging.getLogger(__name__)


def _safe(enc: str) -> str:
    try:
        return crypto.decrypt(enc)
    except Exception:  # noqa: BLE001 — undecryptable key treated as unset for display
        return ""


#: The shared three-state predicate. This module implemented it FIRST, for the BYOK
#: provider rows; it now lives in server.services.secret_state so the settings-level
#: secrets use the same vocabulary instead of a second copy that could drift.
_key_status = secret_state


def _require_custom_base_url(provider: str, base_url: str) -> None:
    """P3: a "custom" config has no preset to fall back on — expand_preset
    passes it through verbatim, so a blank base_url would silently talk to
    api.openai.com (OpenAIProvider's default). Refuse it at the door.

    Raises ValueError; the API layer maps it to HTTP 422.
    """
    if provider == "custom" and not (base_url or "").strip():
        raise ValueError("custom provider 必须填写 base_url")


def _refuse_masked_key(api_key: str, own: str = "") -> None:
    """Refuse a masked key ("sk-...WXYZ") copied from a provider's own list: it is no key. Skipped in silence, it would
    leave the old key in use, beside a new address sent with it, while the page shows the new ending. Only the mask of the
    row's own key (`own`) may come back, from a client that sends the row as it read it.

    Raises ValueError; the API layer maps it to HTTP 422.
    """
    key = (api_key or "").strip()
    if _looks_masked(key) and key != mask_secret(own):
        raise ValueError("enter the real API key, not a masked one")


def _to_public(row: ProviderConfig) -> dict:
    return {
        "id": row.id, "label": row.label, "provider": row.provider, "model": row.model,
        "base_url": row.base_url or "", "is_primary": bool(row.is_primary),
        "api_key": mask_secret(_safe(row.api_key)),
        # Honest key state so the UI can distinguish "no key" from "stored but
        # undecryptable" (secret changed) instead of showing a misleading "requires key".
        "key_status": _key_status(row.api_key),
        # P4: last connectivity probe (null until the first probe)
        "last_health": row.last_health,
        "last_health_detail": row.last_health_detail,
        "last_health_at": row.last_health_at.isoformat() if row.last_health_at else None,
    }


async def count_undecryptable_keys(session: AsyncSession) -> int:
    """Count provider configs whose api_key is STORED but cannot be decrypted (encrypted
    under a now-changed ARSLAN_SECRET_KEY). A non-zero count means every affected BYOK key
    silently reads as empty. A boot canary reads this to warn the operator."""
    rows = (await session.execute(select(ProviderConfig))).scalars().all()
    return sum(1 for r in rows if _key_status(r.api_key) == "undecryptable")


async def list_configs(session: AsyncSession) -> list[dict]:
    rows = (await session.execute(select(ProviderConfig).order_by(ProviderConfig.id))).scalars().all()
    return [_to_public(r) for r in rows]


def what_a_verdict_is_about(row) -> tuple:
    """The part of a row a verdict answers for: change any of it, and an older answer says nothing about the row."""
    return row.provider, row.model or "", row.base_url or "", row.api_key


async def record_test_verdict(session: AsyncSession, config_id: int, asked: tuple, *, ok: bool,
                              detail: str | None) -> None:
    """Persist one chat-test verdict on a config row, if the row is still what was `asked`. The ONLY writer of
    last_health / last_health_at / last_health_detail.

    A provider can take seconds, and by then the row may have a new address, model or key, or be another model's under
    the same id. One UPDATE with its condition, so that nothing changes between the look and the write.

    ``detail`` is the human-readable reason from llm_errors (or None on success);
    it is stored rather than kept in frontend memory so that the reason a model
    is unusable survives a remount — "failed" with no reason is only marginally
    better than a green dot that lies.
    """
    provider, model, base_url, api_key = asked
    await session.rollback()
    await session.execute(update(ProviderConfig).where(
        ProviderConfig.id == config_id, ProviderConfig.provider == provider,
        func.coalesce(ProviderConfig.model, "") == model, func.coalesce(ProviderConfig.base_url, "") == base_url,
        ProviderConfig.api_key == api_key,
    ).values(last_health="ok" if ok else "failed", last_health_at=datetime.utcnow(), last_health_detail=detail))
    await session.commit()


def host_of(provider: str, base_url: str) -> str:
    """The host a config's requests go to, for the log: never the rest of the address, which can carry a sign-in."""
    from urllib.parse import urlsplit

    from arslan.llm.presets import expand_preset
    try:
        return urlsplit(expand_preset(provider or "", "", base_url or "")[2] or "").hostname or "(no host)"
    except ValueError:
        return "(no host)"


def note_endpoint(provider: str, base_url: str | None) -> None:
    """#1266 review: a configured model on this Mac (an Ollama preset left blank included) has its port closed to
    sandboxed binds as soon as it is saved, before any request goes to it."""
    from arslan.llm.locality import note_local_endpoint
    from arslan.llm.presets import expand_preset
    note_local_endpoint(expand_preset(provider or "", "", base_url or "")[2])


async def note_every_endpoint(session: AsyncSession) -> None:
    """At start: every configured model's endpoint, the legacy flat setting's, and every enabled remote (HTTP) MCP
    server's URL, before any command or MCP server starts."""
    from server.db.models import MCPServer, Setting
    for provider, base_url in (await session.execute(select(ProviderConfig.provider, ProviderConfig.base_url))).all():
        note_endpoint(provider, base_url)
    from server.services import settings_service
    settings_service.note_endpoints(dict((await session.execute(select(Setting.key, Setting.value).where(
        Setting.key.in_(("llm_provider", "llm_base_url", "search_base_url"))))).all()))
    # #1274: `supervisor.start_all` starts servers concurrently, so a stdio server with network could otherwise start
    # (under a profile without this port's deny) before the HTTP server's connect notes its URL (`mcp/session.py`).
    # Last, and each server on its own: one that can't be read never keeps another endpoint from being noted.
    from arslan.llm.locality import note_local_endpoint
    from server.mcp.discovery import runtime_dict
    for server in (await session.execute(select(MCPServer).where(
            MCPServer.transport == "http", MCPServer.host_allowed.is_(True)))).scalars():
        try:
            note_local_endpoint(runtime_dict(server)["url"] or "")     # a `${NAME}` placeholder filled, as at connect
        except Exception as exc:  # noqa: BLE001 — its connect notes it (`mcp/session.py`)
            logger.warning("MCP server %s: its URL was not read at start (%s)", server.id, type(exc).__name__)


async def add_config(session: AsyncSession, *, label: str, provider: str, model: str,
                     base_url: str, api_key: str) -> dict:
    _require_custom_base_url(provider, base_url)
    _refuse_masked_key(api_key)
    note_endpoint(provider, base_url)
    first = (await session.execute(select(ProviderConfig).limit(1))).scalar_one_or_none() is None
    row = ProviderConfig(label=label, provider=provider, model=model, base_url=base_url or None,
                         api_key=crypto.encrypt(api_key.strip()), is_primary=first)
    from server.services.voice import google
    await google.recheck(session)      # before the row has its number
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _to_public(row)


async def update_config(session: AsyncSession, config_id: int, *, label: str | None = None,
                        provider: str | None = None, model: str | None = None,
                        base_url: str | None = None, api_key: str | None = None) -> dict | None:
    row = await session.get(ProviderConfig, config_id)
    if row is None:
        return None
    # P3: validate the EFFECTIVE (row ∘ patch) state BEFORE mutating anything,
    # so a rejected patch leaves the row untouched.
    effective_provider = provider if provider is not None else row.provider
    effective_base_url = base_url if base_url is not None else (row.base_url or "")
    _require_custom_base_url(effective_provider, effective_base_url)
    _refuse_masked_key(api_key or "", own=_safe(row.api_key))
    note_endpoint(effective_provider, effective_base_url)
    if label is not None:
        row.label = label
    if provider is not None:
        row.provider = provider
    if model is not None:
        row.model = model
    if base_url is not None:
        row.base_url = base_url or None
    key = (api_key or "").strip()
    key_changed = bool(key) and not _looks_masked(key)
    if key_changed:
        row.api_key = crypto.encrypt(key)
    # A verdict is about the exact configuration that produced it. Change the
    # provider, the model, where it points, or the key, and the stored "ok" is
    # vouching for something nobody has tried — the same class of lie as a green
    # dot from a public model list. Clear it back to "never tested"; the next
    # launch (or the Test button) refills it with something that means anything.
    # `label` is deliberately NOT in this set: renaming a row changes nothing
    # about whether it works.
    if (provider is not None or model is not None
            or base_url is not None or key_changed):
        row.last_health = None
        row.last_health_at = None
        row.last_health_detail = None
    from server.services.voice import google
    await google.recheck(session)
    await session.commit()
    await session.refresh(row)
    return _to_public(row)


async def set_primary(session: AsyncSession, config_id: int) -> None:
    rows = (await session.execute(select(ProviderConfig))).scalars().all()
    for r in rows:
        r.is_primary = (r.id == config_id)
    await session.commit()


async def delete_config(session: AsyncSession, config_id: int) -> bool:
    """Delete a provider config.  Returns False (and does NOT delete) if it is the only row.

    The caller should translate False → HTTP 400.  Returns True on success.
    Returns True (no-op) when config_id does not exist (already gone).
    """
    row = await session.get(ProviderConfig, config_id)
    if row is None:
        return True  # already absent — nothing to do
    # Guard: refuse to delete the last remaining config
    count_result = await session.execute(select(ProviderConfig))
    all_rows = count_result.scalars().all()
    if len(all_rows) <= 1:
        return False
    was_primary = row.is_primary
    await session.delete(row)
    await session.flush()
    from server.services.voice import google
    await google.recheck(session)
    await session.commit()
    if was_primary:
        survivor = (await session.execute(
            select(ProviderConfig).order_by(ProviderConfig.id).limit(1))).scalar_one_or_none()
        if survivor is not None:
            survivor.is_primary = True
            await session.commit()
    return True


async def get_decrypted_key(session: AsyncSession, config_id: int) -> str:
    row = await session.get(ProviderConfig, config_id)
    return _safe(row.api_key) if row else ""
