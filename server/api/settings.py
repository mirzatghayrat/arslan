"""Settings REST endpoints."""
from __future__ import annotations

import asyncio

from pydantic import BaseModel, Field, ValidationError
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from arslan.llm.presets import provider_options
from server import auth, config, token_bootstrap
import logging

from server.auth import require_auth
from server.db.session import get_session
from server.registry.search_providers import list_providers as list_search_providers
from server.schemas import AccessTokenOut, McpTokenOut, ModelListOut, ModelPreviewIn, SearchProbeIn, SearchProbeOut, ProviderConfigIn, ProviderConfigOut, ProviderConfigUpdateIn, ProviderOption, SettingsIn, SettingsOut, TestLLMIn, TestLLMOut, TryAddressIn
# model_catalog + provider_health are Settings-only: this module is their ONLY
# allowed import site outside their own tests (Provider-round iron rule —
# never from the chat path).
from server.services import model_catalog, provider_config_service, searxng_probe, settings_service, trusted_devices
from server.services.llm_test import test_connection
from server.services.settings_service import _looks_masked
from arslan.aio import within

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_auth)])

# S1-3: the access-token endpoints must answer a caller that does not have the token
# yet (it needs to learn that one is required), so they live on a router with NO
# require_auth dependency and gate the value themselves: only a DIRECT loopback caller
# (same machine) that already presents the token sees it or may rotate it (0.1.53:
# the read used to need loopback alone). A remote caller gets `token_required` but
# never the value, and cannot reset; a packaged user's token is in the token file,
# which the desktop shell reads.
access_token_router = APIRouter()

# FIX 3: request.client.host reflects X-Forwarded-For when uvicorn runs with
# --proxy-headers, so a remote client behind a trusted proxy could spoof 127.0.0.1 and
# read/rotate the token. A GENUINE direct loopback connection never carries a
# forwarding header, so their presence disqualifies the request regardless of the
# reported client host. (Belt-and-suspenders: reset additionally requires the bearer.)
_FORWARDING_HEADERS = ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")


def _is_direct_localhost(request: Request) -> bool:
    """True only for a genuine DIRECT loopback connection (no proxy in front)."""
    client = request.client
    if not (client and token_bootstrap.is_loopback_host(client.host)):
        return False
    return not any(h in request.headers for h in _FORWARDING_HEADERS)


def _bearer_matches(request: Request, expected: str) -> bool:
    """True when the request's ``Authorization: Bearer <tok>`` matches ``expected``."""
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    token = value.strip()
    return (
        scheme.lower() == "bearer"
        and bool(token)
        and auth.token_matches(token, expected)     # a non-ASCII bearer is a mismatch, not a 500 (C11b review 3)
    )


@access_token_router.get("/settings/access-token", response_model=AccessTokenOut)
async def get_access_token(request: Request) -> AccessTokenOut:
    """Report whether auth is required, and the active token to a caller that already has it.

    ``active_token()`` returns the authoritative token — the explicit ARSLAN_API_TOKEN
    when env-managed, else the boot-minted one — so the Settings screen shows the value
    that actually gates the API (honest even under an env override).

    0.1.53: the value goes only to a DIRECT loopback caller that presents it as its
    bearer (the desktop shell reads it from the token file and injects it). Loopback
    alone is not enough: anything on this Mac can open a loopback socket, including a
    command running in the workspace sandbox, which may not read the token file but may
    reach the network. Everyone else learns only that auth is required.
    """
    active = auth.active_token()
    token = active if (active and _is_direct_localhost(request) and _bearer_matches(request, active)) else None
    return AccessTokenOut(token_required=bool(active), token=token)


@access_token_router.post("/settings/access-token/reset", response_model=AccessTokenOut)
async def reset_access_token(request: Request) -> AccessTokenOut:
    """Rotate the access token. The old token stops working.

    Rule (FIX 2 + FIX 3): allow only when the request is a DIRECT loopback connection
    (no proxy-forwarding header) AND carries the CURRENT token as a bearer. If the token
    is env-managed (ARSLAN_API_TOKEN set) the rotation cannot take effect — auth always
    prefers the env token — so we refuse with an actionable 409 instead of minting a
    dead token that would lock the user out.
    """
    if not _is_direct_localhost(request):
        raise HTTPException(status_code=403, detail="access-token reset is localhost-only")
    if config.settings.api_token:
        raise HTTPException(
            status_code=409,
            detail="Access token is set via the ARSLAN_API_TOKEN environment variable; "
                   "rotate it there, not here.")
    active = auth.active_token()
    if active and not _bearer_matches(request, active):
        raise HTTPException(
            status_code=401,
            detail="present the current access token to rotate it",
            headers={"WWW-Authenticate": "Bearer"})
    token = token_bootstrap.reset_api_token(config.settings)
    return AccessTokenOut(token_required=True, token=token)


# S4.1-C: dedicated inbound-MCP token (separate from the app api_token, see
# server/mcp_server/token_store.py). Generating one is localhost-only and, like rotating the
# access token, needs the CURRENT access token as the bearer when auth is on (C11): anything
# on this Mac can open a loopback socket, and a fresh MCP token is a key to the brain. Show-once (spec Q3 detail 2): the
# full plaintext is returned ONLY by generate, exactly once; GET never re-shows it.
mcp_token_router = APIRouter()


@mcp_token_router.get("/settings/mcp-token", response_model=McpTokenOut)
async def get_mcp_token(db: AsyncSession = Depends(get_session)) -> McpTokenOut:
    # Show-once: GET reports only whether a token exists + the enabled flag; the full
    # token value is returned ONLY by the generate endpoint, once.
    from server.mcp_server import token_store
    enabled = await settings_service.mcp_server_enabled(db)
    return McpTokenOut(enabled=enabled, token_set=bool(token_store.read_mcp_token()), token=None)


@mcp_token_router.post("/settings/mcp-token/generate", response_model=McpTokenOut)
async def generate_mcp_token(request: Request, db: AsyncSession = Depends(get_session)) -> McpTokenOut:
    if not _is_direct_localhost(request):
        raise HTTPException(status_code=403, detail="MCP token generation is localhost-only")
    active = auth.active_token()
    if active and not _bearer_matches(request, active):
        raise HTTPException(
            status_code=401,
            detail="present the current access token to generate an MCP token",
            headers={"WWW-Authenticate": "Bearer"})
    from server.mcp_server import token_store
    token = token_store.generate_mcp_token()
    enabled = await settings_service.mcp_server_enabled(db)
    return McpTokenOut(enabled=enabled, token_set=True, token=token)


@mcp_token_router.post("/settings/mcp-token/disable", response_model=McpTokenOut)
async def disable_mcp_token(request: Request, db: AsyncSession = Depends(get_session)) -> McpTokenOut:
    if not _is_direct_localhost(request):
        raise HTTPException(status_code=403, detail="MCP token control is localhost-only")
    active = auth.active_token()
    if active and not _bearer_matches(request, active):
        raise HTTPException(
            status_code=401,
            detail="present the current access token to disable the MCP token",
            headers={"WWW-Authenticate": "Bearer"})
    from server.mcp_server import token_store
    token_store.clear_mcp_token()
    enabled = await settings_service.mcp_server_enabled(db)
    return McpTokenOut(enabled=enabled, token_set=False, token=None)


@router.get("/settings/ssh-identity", response_model=dict)
async def get_ssh_identity(db: AsyncSession = Depends(get_session)) -> dict:
    """Report Arslan's SSH public key. Unlike the MCP token this is NOT show-once —
    a public key is meant to be read repeatedly and pasted onto every machine the
    user wants reachable."""
    from server.services import ssh_keys
    return {"public_key": await ssh_keys.public_key(db),
            "enabled": await settings_service.ssh_enabled(db)}


@router.post("/settings/ssh-identity", response_model=dict)
async def create_ssh_identity(db: AsyncSession = Depends(get_session)) -> dict:
    """Create the identity if it does not exist. Idempotent: re-posting returns the
    same key rather than rotating it, because rotating would quietly kill every
    authorized_keys line the user has already pasted."""
    from server.services import ssh_keys
    try:
        public = await ssh_keys.ensure_keypair(db)
    except (RuntimeError, TimeoutError) as exc:
        raise HTTPException(status_code=500, detail=f"could not create an SSH key: {exc}") from exc
    return {"public_key": public, "enabled": await settings_service.ssh_enabled(db)}


@router.delete("/settings/ssh-identity", response_model=dict)
async def delete_ssh_identity(db: AsyncSession = Depends(get_session)) -> dict:
    """Forget the identity. The user should also remove the pasted line on the far
    side — we cannot reach in and do that for them, and the UI says so."""
    from server.services import ssh_keys
    await ssh_keys.forget(db)
    return {"public_key": "", "enabled": await settings_service.ssh_enabled(db)}


@router.get("/settings/providers", response_model=list[ProviderOption])
async def list_providers() -> list[ProviderOption]:
    """Available LLM providers for the Settings dropdown (Tier-0 presets + native)."""
    return [ProviderOption(**o) for o in provider_options()]


@router.get("/settings/search-providers", response_model=list[str])
async def search_providers() -> list[str]:
    """Registered web-search providers for the Settings dropdown (Tavily default)."""
    return list_search_providers()


@router.get("/settings/crypto-health", response_model=dict)
async def crypto_health(session: AsyncSession = Depends(get_session)) -> dict:
    """Why stored secrets cannot be read, as a machine verdict the UI localizes.

    Read-only, and it carries no plaintext and no salt bytes — see
    ``crypto_boot.diagnose``. Deliberately a verdict KEY rather than a sentence: the
    one hard-coded sentence this replaces (``settings.keyUndecryptableReason``) named
    ARSLAN_SECRET_KEY as the cause of what was actually a salt change, and a specific
    wrong cause costs more than no cause at all.
    """
    from server.services import crypto_boot

    # session.connection(), not session.run_sync(): the latter hands the callable a
    # sync *Session*, and diagnose() speaks to a *Connection* (exec_driver_sql). Every
    # unit test drives it with a connection already, so only an over-the-wire test
    # could surface this — which is what caught it.
    conn = await session.connection()
    return await conn.run_sync(crypto_boot.diagnose)


@router.get("/settings/ocr-languages", response_model=dict)
async def ocr_languages() -> dict:
    """What THIS machine's text recognition can read, asked at request time.

    Not a constant, and not a list we maintain: the set grows with the macOS
    version, so a hardcoded one would describe the developer's machine and
    promise the user something their system may not do. On a host without the
    framework the list is empty and the UI says so rather than offering
    choices that would do nothing.

    `max_selectable` is a MEASURED limit, not tidiness. Recognition degrades as
    the requested list grows and CJK is the first casualty: asking for all
    thirty supported languages returns only the English line from a mixed
    Chinese/English image, and nothing at all from a Japanese one, while
    ("zh-Hans", "en-US") reads both. A picker with no ceiling would let someone
    destroy the capability they were trying to widen.
    """
    from server.services import ocr_vision

    return {
        "available": list(ocr_vision.supported_languages()),
        "max_selectable": ocr_vision.MAX_REQUESTED_LANGUAGES,
        "platform_supported": ocr_vision.is_available(),
    }


async def _settings_out(session: AsyncSession) -> SettingsOut:
    from pathlib import Path

    from server.services import checkpoints
    data = await settings_service.get_settings(session)
    # S5a: the default mode as the server reads it.
    data["default_permission_mode"] = await settings_service.default_permission_mode(session)
    data["default_permission_mode_unread"] = await settings_service.default_mode_unread(session)
    # S3b: the folder as set (Arslan's own when empty), never created by reading Settings; the check reads
    # the disk, so off the event loop (⓪Plan's review 🟡10). A folder that isn't there reads False.
    raw = str(data.get("workspace_dir") or "").strip()
    folder = Path(raw).expanduser() if raw else settings_service.default_workspace()
    data["workspace_other_volume"] = await asyncio.to_thread(checkpoints.other_volume, folder)
    return SettingsOut(**data)


@router.get("/settings", response_model=SettingsOut)
async def read_settings(session: AsyncSession = Depends(get_session)) -> SettingsOut:
    return await _settings_out(session)


@router.put("/settings", response_model=SettingsOut)
async def write_settings(
    body: SettingsIn, session: AsyncSession = Depends(get_session)
) -> SettingsOut:
    data = body.model_dump(exclude_none=True)
    await settings_service.update_settings(session, data)
    # Keep the heartbeat's scheduled task in step with its settings. Best-effort:
    # a settings write must still succeed if the sync fails, and sync_task is
    # idempotent, so the next write (or boot) repairs it.
    try:
        from server.services import heartbeat

        await heartbeat.sync_task()
    except Exception as exc:  # noqa: BLE001
        logger.warning("heartbeat sync failed (non-fatal): %s", exc)
    return await _settings_out(session)


@router.get("/settings/model-unpriced")
async def model_unpriced(provider: str = Query(max_length=100), model: str = Query(max_length=200)) -> dict:
    """Whether this model has no known price (arslan.llm.prices.is_unpriced): the one answer the model pickers
    and Add model read, so no model list lives in the web code."""
    from arslan.llm import prices
    return {"unpriced": prices.is_unpriced(model.strip(), provider.strip())}


@router.get("/settings/provider-configs", response_model=list[ProviderConfigOut])
async def list_provider_configs(session: AsyncSession = Depends(get_session)):
    return await provider_config_service.list_configs(session)


@router.post("/settings/provider-configs", response_model=ProviderConfigOut)
async def add_provider_config(body: ProviderConfigIn, session: AsyncSession = Depends(get_session)):
    try:
        return await provider_config_service.add_config(
            session, label=body.label, provider=body.provider, model=body.model,
            base_url=body.base_url, api_key=body.api_key)
    except ValueError as exc:  # P3: custom without base_url
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.put("/settings/provider-configs/{config_id}", response_model=ProviderConfigOut)
async def update_provider_config(config_id: int, body: ProviderConfigUpdateIn,
                                 session: AsyncSession = Depends(get_session)):
    try:
        updated = await provider_config_service.update_config(
            session, config_id, label=body.label, provider=body.provider, model=body.model,
            base_url=body.base_url, api_key=body.api_key)
    except ValueError as exc:  # P3: patch would leave a custom config without base_url
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if updated is None:
        raise HTTPException(status_code=404, detail="config not found")
    return updated


@router.patch("/settings/provider-configs/{config_id}/primary")
async def set_primary_provider_config(config_id: int, session: AsyncSession = Depends(get_session)):
    await provider_config_service.set_primary(session, config_id)
    return {"ok": True}


@router.delete("/settings/provider-configs/{config_id}")
async def delete_provider_config(config_id: int, session: AsyncSession = Depends(get_session)):
    deleted = await provider_config_service.delete_config(session, config_id)
    if not deleted:
        raise HTTPException(status_code=400, detail="cannot delete the only provider config")
    return {"ok": True}


@router.post("/settings/provider-models/preview", response_model=ModelListOut)
async def preview_provider_models(body: ModelPreviewIn) -> ModelListOut:
    """MODEL1 (v0.1.64): the provider's live model list for Add model, fetched once with the key just typed.

    Nothing is stored, and the key goes only where the saved config would send it: a preset's own endpoint, or the
    base URL typed for a custom provider. A failure answers with the built-in list (source="static") and the reason,
    never a 5xx. A masked echo is refused (422) rather than sent.
    """
    api_key = body.api_key.strip()          # what was pasted: a trailing newline is not part of a key
    if api_key and _looks_masked(api_key):
        raise HTTPException(status_code=422, detail="enter the real API key, not a masked one")
    result = await model_catalog.preview_models(body.provider, body.base_url, api_key)
    try:
        return ModelListOut(**result)
    except ValidationError:                 # a list the provider sent in a shape we can't show; its text may quote the key
        return ModelListOut(**await model_catalog.preview_unreadable(body.provider))


@router.get("/settings/provider-configs/{config_id}/models", response_model=ModelListOut)
async def list_provider_config_models(
    config_id: int, refresh: bool = False,
    session: AsyncSession = Depends(get_session),
) -> ModelListOut:
    """Dynamic model list for one saved provider config (Provider-P2).

    Cache-first (5min fresh / 24h stale-ok, local hosts refetch eagerly);
    ``?refresh=true`` forces a live fetch. Never 5xx on network failure —
    degrades to the stale cache, then the static seed (source="static").
    """
    try:
        result = await model_catalog.get_models(session, config_id, refresh=refresh)
    except LookupError:
        raise HTTPException(status_code=404, detail="provider config not found") from None
    return ModelListOut(**result)


@router.post("/settings/test-llm", response_model=TestLLMOut)
async def test_llm_raw(body: TestLLMIn) -> TestLLMOut:
    """Test a raw LLM config (provider, model, base_url, api_key) without saving it.

    Returns {ok, error, latency_ms}.  Never raises a 5xx — errors come back as
    {ok: false, error: "…"}.
    """
    # D3 empty-key unification: an empty key is a legitimate config (keyless
    # local servers) and proceeds to the real connection test — consistent
    # with the saved-config path below. Only a masked echo is rejected.
    if body.api_key and _looks_masked(body.api_key):
        return TestLLMOut(ok=False, error="enter a real API key to test")
    result = await test_connection(
        provider=body.provider,
        model=body.model,
        base_url=body.base_url,
        api_key=body.api_key.strip(),
    )
    return TestLLMOut(**result)


#: One interactive OpenRouter sign-in at a time; in-memory for the same reason as
#: the MCP oauth flows — "waiting" is bound to a live loopback listener in this
#: process, and must not survive a restart pretending the port still answers.
_openrouter_flow: dict = {"state": "idle", "error": ""}


@router.post("/settings/openrouter/oauth/start")
async def openrouter_oauth_start():
    """Begin the one-click sign-in; answer with the URL the shell must open.

    Provenance (spec ③ ruling ③A, inherited): the URL travels backend → this
    response → open_external. The flow finishes in the background — poll
    /settings/openrouter/oauth/status. Money stays on OpenRouter's side.
    """
    import asyncio

    from server.services import openrouter_oauth

    url_ready: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    _openrouter_flow.update({"state": "waiting", "error": ""})

    async def on_auth_url(url: str) -> None:
        if not url_ready.done():
            url_ready.set_result(url)

    async def run() -> None:
        try:
            result = await openrouter_oauth.run_flow(on_auth_url=on_auth_url)
            _openrouter_flow.update({"state": "done", "error": "", **result})
        except Exception as exc:  # noqa: BLE001 — the outcome IS the payload
            _openrouter_flow.update(
                {"state": "error", "error": str(exc)[:500] or type(exc).__name__}
            )
            if not url_ready.done():
                url_ready.set_exception(exc)

    asyncio.create_task(run())
    try:
        auth_url = await within(asyncio.shield(url_ready), timeout=15.0)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="no authorization URL was produced")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:500] or type(exc).__name__)
    return {"auth_url": auth_url}


@router.get("/settings/openrouter/oauth/status")
async def openrouter_oauth_status():
    return {k: v for k, v in _openrouter_flow.items() if k != "task"}


@router.post("/settings/test-search-instance", response_model=SearchProbeOut)
async def test_search_instance(body: SearchProbeIn) -> SearchProbeOut:
    """Test a self-hosted SearXNG address without saving it.

    Never raises: every failure is one of the four verdicts, because a 500 here would
    tell the user "something went wrong" — which is the sentence this endpoint exists
    to replace.
    """
    if not body.base_url.strip():
        return SearchProbeOut(verdict="unreachable",
                              detail="enter the instance address first")
    return SearchProbeOut(**await searxng_probe.probe(body.base_url.strip()))


@router.post("/settings/provider-configs/{config_id}/test", response_model=TestLLMOut)
async def test_saved_provider_config(
    config_id: int, session: AsyncSession = Depends(get_session)
) -> TestLLMOut:
    """Test a previously-saved provider config by id using its stored decrypted key.

    Returns {ok, error, latency_ms}.  Returns 404 if the id doesn't exist.
    """
    from server.db.models import ProviderConfig
    row = await session.get(ProviderConfig, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="provider config not found")
    asked = provider_config_service.what_a_verdict_is_about(row)
    api_key = provider_config_service._safe(row.api_key)
    result = await test_connection(
        provider=row.provider,
        model=row.model or "",
        base_url=row.base_url or "",
        api_key=api_key,
    )
    # Persist it: this one call is what the dot shows, so the answer has to outlive the request that produced it.
    # Unless the row was changed or deleted while the provider took its time: then it answers for something else.
    await provider_config_service.record_test_verdict(
        session, config_id, asked, ok=bool(result["ok"]), detail=result.get("error"))
    return TestLLMOut(**result)


@router.post("/settings/provider-configs/{config_id}/try", response_model=TestLLMOut)
async def try_saved_key_at_address(
    config_id: int, body: TryAddressIn, session: AsyncSession = Depends(get_session)
) -> TestLLMOut:
    """Test a saved config's own key at an address (and model) that isn't saved: the old one stays in force meanwhile.

    Saves nothing and records no verdict. The key goes with the provider it was saved for, never with one from the body.
    404 if the id doesn't exist, 422 for a custom provider without an address.
    """
    from server.db.models import ProviderConfig
    row = await session.get(ProviderConfig, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail="provider config not found")
    provider, model, stored = row.provider, row.model or "", row.api_key
    base_url = body.base_url.strip()
    try:
        provider_config_service._require_custom_base_url(provider, base_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not base_url and provider not in {option["key"] for option in provider_options()}:
        # A name Arslan doesn't know has no address of its own: the client would fall back on OpenAI's.
        raise HTTPException(status_code=422, detail="base_url is required")
    await session.rollback()     # nothing of the row is held while the provider takes its time
    if provider_config_service._key_status(stored) == "undecryptable":
        from server.services import provider_error_messages, runtime_messages
        locale = await runtime_messages.selected_locale()
        return TestLLMOut(ok=False, error=provider_error_messages.render("key_unreadable", locale), code="key_unusable")
    # A saved key leaves for an address that stands nowhere else: the host is noted, and only the host.
    logger.info("provider config %s: its key is tried at %s", config_id,
                provider_config_service.host_of(provider, base_url) if base_url else "its provider's own address")
    return TestLLMOut(**await test_connection(
        provider=provider,
        model=model if body.model is None else body.model.strip(),
        base_url=base_url,
        api_key=provider_config_service._safe(stored),
    ))


# ── SBX settings: trusted local devices, and the card that offers one ─────────
# The only two ways a device becomes trusted (trusted_devices' docstring): the user's Settings action here, and the
# user's click on a card this server showed. Both are behind require_auth, as every route on this router.

class TrustedDeviceIn(BaseModel):
    device: str = Field(min_length=1, max_length=255)       # a name or a LAN IP, as typed


class SandboxCardAnswer(BaseModel):
    trust: bool
    host: str | None = Field(default=None, max_length=255)  # the device the card showed, repeated
    addresses: list[str] = Field(default_factory=list, max_length=16)


def _refused(exc: trusted_devices.Refused) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": exc.code, "value": exc.value})


@router.get("/settings/sandbox/trusted-devices", response_model=dict)
async def list_trusted_devices(db: AsyncSession = Depends(get_session)) -> dict:
    return {"devices": await trusted_devices.listed(db)}


@router.post("/settings/sandbox/trusted-devices", response_model=dict)
async def add_trusted_device(body: TrustedDeviceIn, db: AsyncSession = Depends(get_session)) -> dict:
    """The server decides: a name is resolved now and pinned to what it answers; a public address, this Mac's own and
    a name that doesn't resolve are refused, each with its code (`trusted_devices.Refused`)."""
    try:
        return {"devices": await trusted_devices.add(db, body.device)}
    except trusted_devices.Refused as exc:
        raise _refused(exc) from None


@router.delete("/settings/sandbox/trusted-devices", response_model=dict)
async def remove_trusted_device(address: str | None = Query(None, max_length=255),
                                host: str | None = Query(None, max_length=255),
                                db: AsyncSession = Depends(get_session)) -> dict:
    return {"devices": await trusted_devices.remove(db, address=address, host=host)}


@router.post("/sandbox/cards/{card_id}", response_model=dict)
async def answer_sandbox_card(card_id: str, body: SandboxCardAnswer, db: AsyncSession = Depends(get_session)) -> dict:
    """The user's click on a device card, bound to that card: 404 when no such card waits, 409 for a device it didn't
    show."""
    try:
        devices = await trusted_devices.answer(db, card_id, trust=body.trust, host=body.host, addresses=body.addresses)
    except trusted_devices.NotPending:
        raise HTTPException(status_code=404, detail={"code": "not_pending"}) from None
    except trusted_devices.NotShown:
        raise HTTPException(status_code=409, detail={"code": "not_shown"}) from None
    except trusted_devices.Refused as exc:
        raise _refused(exc) from None
    return {"devices": devices}


