"""Token authentication tests for REST and WebSocket."""
import importlib

import pytest
from httpx import ASGITransport, AsyncClient

from server import auth, config, main


def _set_token(monkeypatch, token: str) -> None:
    """`server.auth` reads the token at each call. It is not reloaded: the routes built already keep its functions."""
    monkeypatch.setenv("ARSLAN_API_TOKEN", token)
    monkeypatch.setattr(auth, "_bootstrapped_token", None)
    importlib.reload(config)


def _make_client(monkeypatch, token: str):
    """Build a client whose app sees ARSLAN_API_TOKEN=token."""
    _set_token(monkeypatch, token)
    app = main.create_app()
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_protected_route_rejects_missing_token(monkeypatch):
    async with _make_client(monkeypatch, "secret123") as client:
        resp = await client.get("/api/v1/_authcheck")
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_protected_route_accepts_valid_token(monkeypatch):
    async with _make_client(monkeypatch, "secret123") as client:
        resp = await client.get(
            "/api/v1/_authcheck",
            headers={"Authorization": "Bearer secret123"},
        )
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_auth_disabled_when_token_unset(monkeypatch):
    async with _make_client(monkeypatch, "") as client:
        resp = await client.get("/api/v1/_authcheck")
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_validate_ws_token_logic(monkeypatch):
    _set_token(monkeypatch, "tok")
    assert auth.is_ws_token_valid("tok") is True
    assert auth.is_ws_token_valid("nope") is False
    assert auth.is_ws_token_valid(None) is False


@pytest.mark.asyncio
async def test_ws_token_valid_when_auth_disabled(monkeypatch):
    _set_token(monkeypatch, "")
    assert auth.is_ws_token_valid(None) is True
    assert auth.is_ws_token_valid("anything") is True
