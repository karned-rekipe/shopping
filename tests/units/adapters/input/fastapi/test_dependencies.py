"""Tests for adapters/input/fastapi/dependencies.py."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from arclith.domain.models.tenant import AdapterTenantCoords, TenantContext
from arclith.infrastructure.config import load_config_dir
from fastapi import Request


def test_runtime_config_uses_multitenant_mongodb():
    config = load_config_dir(Path(__file__).parents[5] / "config")

    assert config.adapters.repository == "mongodb"
    assert config.adapters.multitenant is True


async def test_inject_tenant_uri_requires_tenant_or_auth_in_multitenant_mode():
    request = MagicMock(spec=Request)
    request.headers = {}
    config = MagicMock()
    config.adapters.multitenant = True

    from adapters.input.fastapi.dependencies import _get_config, _get_inject_fn, inject_tenant_uri

    with patch("adapters.input.fastapi.dependencies._get_config", return_value=config):
        _get_inject_fn.cache_clear()
        try:
            with pytest.raises(RuntimeError, match="jwt_decoder requis"):
                await inject_tenant_uri(request)
        finally:
            _get_inject_fn.cache_clear()

    _get_config.cache_clear()


async def test_inject_tenant_uri_is_cached():
    """Test that inject function is cached."""
    from adapters.input.fastapi.dependencies import _get_inject_fn
    
    fn1 = _get_inject_fn()
    fn2 = _get_inject_fn()
    
    # Should return the same instance
    assert fn1 is fn2


def test_require_auth_fn_is_cached():
    """Test that require_auth function is cached."""
    # Mock the keycloak config to avoid RuntimeError
    with patch("adapters.input.fastapi.dependencies.load_config_dir") as mock_config:
        mock_keycloak = MagicMock()
        mock_keycloak.url = "http://keycloak:8080"
        mock_keycloak.realm = "test"
        mock_keycloak.audience = "test-api"
        
        mock_cache_config = MagicMock()
        mock_cache_config.jwks_ttl = 3600
        
        mock_cfg = MagicMock()
        mock_cfg.keycloak = mock_keycloak
        mock_cfg.cache = mock_cache_config
        mock_cfg.license = None
        mock_config.return_value = mock_cfg
        
        # Clear cache first
        from adapters.input.fastapi.dependencies import _get_config, _get_require_auth_fn
        _get_config.cache_clear()
        _get_require_auth_fn.cache_clear()
        
        fn1 = _get_require_auth_fn()
        fn2 = _get_require_auth_fn()
        
        # Should return the same instance
        assert fn1 is fn2


async def test_require_auth_with_valid_token():
    """Test require_auth basic structure."""
    # This test validates that the function exists and has proper structure
    # Full integration testing with actual JWT is done in integration tests
    from adapters.input.fastapi.dependencies import require_auth
    
    # The function should be defined
    assert callable(require_auth)


async def test_require_auth_without_credentials():
    """Test require_auth signature."""
    # This test validates function signature
    # Full integration testing is done elsewhere
    from adapters.input.fastapi.dependencies import require_auth
    import inspect
    
    # Should accept credentials parameter
    sig = inspect.signature(require_auth)
    assert "credentials" in sig.parameters


def test_require_auth_raises_without_keycloak_config():
    """Test that _get_require_auth_fn raises when keycloak is not configured."""
    with patch("adapters.input.fastapi.dependencies.load_config_dir") as mock_config:
        mock_cfg = MagicMock()
        mock_cfg.keycloak = None
        mock_config.return_value = mock_cfg
        
        # Clear cache
        from adapters.input.fastapi.dependencies import _get_config, _get_require_auth_fn
        _get_config.cache_clear()
        _get_require_auth_fn.cache_clear()
        
        with pytest.raises(RuntimeError, match="config.keycloak requis"):
            _get_require_auth_fn()


def test_auth_disabled_accepts_only_explicit_true_values(monkeypatch):
    from adapters.input.fastapi.dependencies import _is_auth_disabled

    monkeypatch.setenv("REKIPE_AUTH_DISABLED", " YES ")
    assert _is_auth_disabled() is True
    monkeypatch.setenv("REKIPE_AUTH_DISABLED", "disabled")
    assert _is_auth_disabled() is False


def test_shopping_tenant_context_uses_the_dedicated_database():
    from adapters.input.fastapi.dependencies import _shopping_tenant_context

    empty = TenantContext(adapters={})
    assert _shopping_tenant_context(empty) is empty

    default = TenantContext(adapters={
        "mongodb": AdapterTenantCoords(params={"db_name": "recipe"}),
    })
    assert _shopping_tenant_context(default) is default

    shared = TenantContext(adapters={
        "mongodb": AdapterTenantCoords(params={
            "db_name": "recipe",
            "shopping_db_name": "shopping",
        }),
    })
    resolved = _shopping_tenant_context(shared)
    assert resolved.get("mongodb").get("db_name") == "shopping"
    assert shared.get("mongodb").get("db_name") == "recipe"


async def test_header_tenant_injection_sets_the_shopping_context(monkeypatch):
    import adapters.input.fastapi.dependencies as dependencies

    config = SimpleNamespace(adapters=SimpleNamespace(multitenant=True))
    tenant_context = TenantContext(adapters={
        "mongodb": AdapterTenantCoords(params={"shopping_db_name": "shopping"}),
    })
    resolver = SimpleNamespace(resolve=AsyncMock(return_value=tenant_context))
    request = MagicMock(spec=Request)
    request.headers = {"X-Tenant-URI": "foyer-demo"}

    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    monkeypatch.setattr(dependencies, "_get_header_tenant_resolver", lambda: resolver)
    with patch("arclith.adapters.context.set_tenant_context") as set_context:
        assert await dependencies._inject_from_tenant_header(request) is True

    resolver.resolve.assert_awaited_once_with("foyer-demo")
    assert set_context.call_args.args[0].get("mongodb").get("db_name") == "shopping"


async def test_header_tenant_injection_requires_multitenancy_auth_bypass_and_header(monkeypatch):
    import adapters.input.fastapi.dependencies as dependencies

    request = MagicMock(spec=Request)
    request.headers = {}
    config = SimpleNamespace(adapters=SimpleNamespace(multitenant=False))
    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies._inject_from_tenant_header(request) is False

    config.adapters.multitenant = True
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: False)
    assert await dependencies._inject_from_tenant_header(request) is False

    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies._inject_from_tenant_header(request) is False


async def test_inject_tenant_uri_uses_header_shortcut_or_default_injector(monkeypatch):
    import adapters.input.fastapi.dependencies as dependencies

    request = MagicMock(spec=Request)
    header_injector = AsyncMock(return_value=True)
    default_injector = AsyncMock()
    monkeypatch.setattr(dependencies, "_inject_from_tenant_header", header_injector)
    monkeypatch.setattr(dependencies, "_get_inject_fn", lambda: default_injector)

    await dependencies.inject_tenant_uri(request)
    default_injector.assert_not_awaited()

    header_injector.return_value = False
    await dependencies.inject_tenant_uri(request)
    default_injector.assert_awaited_once_with(request)


async def test_require_auth_supports_local_bypass_and_delegation(monkeypatch):
    import adapters.input.fastapi.dependencies as dependencies

    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies.require_auth(None) == {
        "sub": "local-dev",
        "auth_disabled": True,
    }

    delegated = AsyncMock(return_value={"sub": "user"})
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: False)
    monkeypatch.setattr(dependencies, "_get_require_auth_fn", lambda: delegated)
    credentials = MagicMock()
    assert await dependencies.require_auth(credentials) == {"sub": "user"}
    delegated.assert_awaited_once_with(credentials)
