"""
Unit tests for AUTH module.

Tests cover:
- Password hashing and verification
- JWT token creation and decoding
- Permission wildcard matching
- Auth service logic (no DB required)
"""

from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mes.adapters.erp.routes import router as erp_router
from mes.config import Settings
from mes.config import settings
from mes.framework.api.exceptions import register_exception_handlers
from mes.framework.events.gateway import router as events_router
from mes.framework.auth.service import AuthService, DEFAULT_ROLES


def test_auth_mode_defaults_to_none(monkeypatch):
    monkeypatch.delenv("MES_AUTH_MODE", raising=False)
    assert Settings(_env_file=None).AUTH_MODE == "none"


@pytest.mark.asyncio
async def test_import_can_update_custom_role_and_clear_user_profile_without_password_change():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from mes.framework.api.exceptions import ValidationException
    from mes.framework.auth.models import Permission, Role, User
    from mes.framework.auth.routes import update_role, update_user
    from mes.framework.auth.schemas import RoleUpdate, UserUpdate
    from mes.framework.db.base import Base

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: Base.metadata.create_all(
                sync, tables=[Role.__table__, Permission.__table__, User.__table__],
            ))
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            custom = Role(name="quality", description="old", is_system=False)
            system = Role(name="admin", description="protected", is_system=True)
            user = User(username="transfer", email="old@example.invalid", full_name="Old", hashed_password="unchanged")
            session.add_all([custom, system, user])
            await session.commit()

            result = await update_role(custom.id, RoleUpdate(description="new"), session, None)
            assert result["data"]["description"] == "new"
            with pytest.raises(ValidationException):
                await update_role(system.id, RoleUpdate(description="changed"), session, None)
            assert system.description == "protected"
            await update_user(user.id, UserUpdate(email=None, full_name=None), session, None)
            assert user.email is None and user.full_name is None
            assert user.hashed_password == "unchanged"
    finally:
        await engine.dispose()


def test_operator_role_includes_runtime_and_inventory_permissions():
    permissions = set(DEFAULT_ROLES["operator"]["permissions"])
    assert {
        "data.read",
        "data.collect",
        "inventory.read",
        "inventory.create",
        "inventory.update",
        "inventory.consume",
    } <= permissions


def test_integration_role_grants_erp_routes():
    permissions = DEFAULT_ROLES["integration"]["permissions"]
    assert AuthService.check_permission(permissions, "erp.integration") is True


def test_erp_routes_require_authentication(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(erp_router)

    response = TestClient(app).get("/api/v1/erp/health")

    assert response.status_code == 401


def test_event_websocket_requires_authentication(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "local")
    app = FastAPI()
    app.include_router(events_router)
    client = TestClient(app)

    with client.websocket_connect("/api/v1/events/ws") as websocket:
        websocket.send_json({"action": "subscribe", "topics": ["*"]})
        with pytest.raises(WebSocketDisconnect) as disconnect:
            websocket.receive_json()

    assert disconnect.value.code == 4401


def test_event_websocket_allows_anonymous_access_in_none_mode(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_MODE", "none")
    app = FastAPI()
    app.include_router(events_router)

    with TestClient(app).websocket_connect("/api/v1/events/ws") as websocket:
        websocket.send_json({"action": "subscribe", "topics": ["wip.*"]})
        assert websocket.receive_json()["status"] == "subscribed"


# --- Password hashing tests ---


class TestPasswordHashing:
    def test_hash_and_verify(self):
        password = "SecurePassword123!"
        hashed = AuthService.hash_password(password)
        assert AuthService.verify_password(password, hashed) is True

    def test_wrong_password_fails(self):
        hashed = AuthService.hash_password("correctpassword")
        assert AuthService.verify_password("wrongpassword", hashed) is False

    def test_hash_produces_unique_salts(self):
        h1 = AuthService.hash_password("same_password")
        h2 = AuthService.hash_password("same_password")
        assert h1 != h2  # Different salts

    def test_malformed_hash_returns_false(self):
        assert AuthService.verify_password("password", "not_a_valid_hash") is False
        assert AuthService.verify_password("password", "") is False


# --- JWT token tests ---


class TestJWTTokens:
    def test_create_and_decode_access_token(self):
        token = AuthService.create_access_token(
            user_id="user-123",
            username="testuser",
            roles=["operator"],
            permissions=["wip.*", "dispatch.read"],
        )
        payload = AuthService.decode_token(token)
        assert payload["sub"] == "user-123"
        assert payload["username"] == "testuser"
        assert payload["roles"] == ["operator"]
        assert payload["type"] == "access"
        assert "wip.*" in payload["permissions"]

    def test_create_and_decode_refresh_token(self):
        token = AuthService.create_refresh_token(user_id="user-456")
        payload = AuthService.decode_token(token)
        assert payload["sub"] == "user-456"
        assert payload["type"] == "refresh"

    def test_invalid_token_raises(self):
        import jwt

        with pytest.raises(jwt.InvalidTokenError):
            AuthService.decode_token("this.is.not.a.valid.token")


# --- Permission matching tests ---


class TestPermissionMatching:
    def test_exact_match(self):
        assert AuthService.check_permission(["wip.unit.move"], "wip.unit.move") is True

    def test_no_match(self):
        assert AuthService.check_permission(["wip.unit.move"], "quality.test.read") is False

    def test_global_wildcard(self):
        """Admin '*' permission matches everything."""
        assert AuthService.check_permission(["*"], "wip.unit.move") is True
        assert AuthService.check_permission(["*"], "quality.test.read") is True
        assert AuthService.check_permission(["*"], "anything") is True

    def test_module_wildcard(self):
        """'wip.*' matches all wip sub-permissions."""
        perms = ["wip.*"]
        assert AuthService.check_permission(perms, "wip.unit.move") is True
        assert AuthService.check_permission(perms, "wip.lot.created") is True
        assert AuthService.check_permission(perms, "quality.test.read") is False

    def test_action_wildcard(self):
        """'*.read' matches read permission in any module."""
        perms = ["*.read"]
        assert AuthService.check_permission(perms, "wip.read") is True
        assert AuthService.check_permission(perms, "quality.read") is True
        assert AuthService.check_permission(perms, "wip.unit.read") is True  # Last part is 'read'
        assert AuthService.check_permission(perms, "wip.unit.move") is False

    def test_multiple_permissions(self):
        perms = ["wip.unit.move", "dispatch.read", "quality.*"]
        assert AuthService.check_permission(perms, "wip.unit.move") is True
        assert AuthService.check_permission(perms, "dispatch.read") is True
        assert AuthService.check_permission(perms, "quality.test.passed") is True
        assert AuthService.check_permission(perms, "material.consume") is False

    def test_empty_permissions(self):
        assert AuthService.check_permission([], "wip.unit.move") is False
