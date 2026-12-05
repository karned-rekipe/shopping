"""Tests for adapters/input/fastmcp/dependencies.py."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fastmcp
import pytest
from arclith.domain.models.tenant import AdapterTenantCoords, TenantContext


async def test_inject_tenant_uri_with_none_context():
    """Test inject_tenant_uri when context is None."""
    from adapters.input.fastmcp.dependencies import inject_tenant_uri
    
    # Should not raise
    await inject_tenant_uri(None)


async def test_inject_tenant_uri_authenticates_and_selects_shopping_database(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    config = SimpleNamespace(
        adapters=SimpleNamespace(multitenant=True),
        tenant=SimpleNamespace(tenant_claim="sub"),
    )
    decoder = SimpleNamespace(decode=AsyncMock(return_value={"sub": "foyer-auth"}))
    tenant_context = TenantContext(adapters={
        "mongodb": AdapterTenantCoords(params={
            "db_name": "recipe",
            "shopping_db_name": "shopping",
        }),
    })
    resolver = SimpleNamespace(resolve=AsyncMock(return_value=tenant_context))
    context = SimpleNamespace(request_context=SimpleNamespace(
        request=SimpleNamespace(headers={"authorization": "Bearer token"}),
    ))

    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: False)
    monkeypatch.setattr(dependencies, "_build_jwt_decoder", lambda _config: decoder)
    monkeypatch.setattr(dependencies, "_build_license_validator", lambda _config: None)
    monkeypatch.setattr(dependencies, "_get_header_tenant_resolver", lambda: resolver)
    dependencies._get_inject_fn.cache_clear()
    try:
        with patch("arclith.adapters.input.auth_pipeline.set_tenant_context") as set_context:
            await dependencies.inject_tenant_uri(context)
    finally:
        dependencies._get_inject_fn.cache_clear()

    decoder.decode.assert_awaited_once_with("token")
    resolver.resolve.assert_awaited_once_with("foyer-auth")
    assert set_context.call_args.args[0].get("mongodb").get("db_name") == "shopping"


def test_inject_fn_is_cached():
    """Test that inject function is cached."""
    from adapters.input.fastmcp.dependencies import _get_inject_fn
    
    fn1 = _get_inject_fn()
    fn2 = _get_inject_fn()
    
    # Should return the same instance
    assert fn1 is fn2


def test_inject_fn_preserves_single_tenant_mode_without_tenant_config(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    config = SimpleNamespace(
        adapters=SimpleNamespace(multitenant=False),
        tenant=None,
    )
    jwt_builder = MagicMock(side_effect=AssertionError("JWT decoder must not be built"))
    tenant_resolver_builder = MagicMock(side_effect=AssertionError("Tenant resolver must not be built"))
    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_build_jwt_decoder", jwt_builder)
    monkeypatch.setattr(dependencies, "_get_header_tenant_resolver", tenant_resolver_builder)
    dependencies._get_inject_fn.cache_clear()
    try:
        injector = dependencies._get_inject_fn()
    finally:
        dependencies._get_inject_fn.cache_clear()

    assert callable(injector)
    jwt_builder.assert_not_called()
    tenant_resolver_builder.assert_not_called()


def test_require_auth_mcp_fn_is_cached():
    """Test that require_auth_mcp function is cached."""
    with patch("adapters.input.fastmcp.dependencies.load_config_dir") as mock_config:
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
        from adapters.input.fastmcp.dependencies import _get_config, _get_require_auth_mcp_fn
        _get_config.cache_clear()
        _get_require_auth_mcp_fn.cache_clear()
        
        fn1 = _get_require_auth_mcp_fn()
        fn2 = _get_require_auth_mcp_fn()
        
        # Should return the same instance
        assert fn1 is fn2


async def test_require_auth_mcp_with_none_context_raises():
    """Test require_auth_mcp raises when context is None."""
    from adapters.input.fastmcp.dependencies import require_auth_mcp
    
    with pytest.raises(PermissionError, match="401: Authentification requise"):
        await require_auth_mcp(None)


async def test_require_auth_mcp_with_valid_context():
    """Test require_auth_mcp basic structure."""
    # This test validates that the function exists and has proper structure
    # Full integration testing with actual JWT is done in integration tests
    from adapters.input.fastmcp.dependencies import require_auth_mcp
    
    # The function should be defined
    assert callable(require_auth_mcp)


def test_require_auth_mcp_raises_without_keycloak_config():
    """Test that _get_require_auth_mcp_fn raises when keycloak is not configured."""
    with patch("adapters.input.fastmcp.dependencies.load_config_dir") as mock_config:
        mock_cfg = MagicMock()
        mock_cfg.keycloak = None
        mock_config.return_value = mock_cfg
        
        # Clear cache
        from adapters.input.fastmcp.dependencies import _get_config, _get_require_auth_mcp_fn
        _get_config.cache_clear()
        _get_require_auth_mcp_fn.cache_clear()
        
        with pytest.raises(RuntimeError, match="config.keycloak requis"):
            _get_require_auth_mcp_fn()


async def test_require_auth_mcp_with_license_validator():
    """Test require_auth_mcp with license validation enabled."""
    with patch("adapters.input.fastmcp.dependencies.load_config_dir") as mock_config:
        # Setup mock config with license
        mock_keycloak = MagicMock()
        mock_keycloak.url = "http://keycloak:8080"
        mock_keycloak.realm = "test"
        mock_keycloak.audience = "test-api"
        
        mock_cache_config = MagicMock()
        mock_cache_config.jwks_ttl = 3600
        
        mock_license = MagicMock()
        mock_license.role = "premium"
        
        mock_cfg = MagicMock()
        mock_cfg.keycloak = mock_keycloak
        mock_cfg.cache = mock_cache_config
        mock_cfg.license = mock_license
        mock_config.return_value = mock_cfg
        
        # Clear cache
        from adapters.input.fastmcp.dependencies import _get_config, _get_require_auth_mcp_fn
        _get_config.cache_clear()
        _get_require_auth_mcp_fn.cache_clear()
        
        # Should not raise during function creation
        fn = _get_require_auth_mcp_fn()
        assert callable(fn)


def test_local_tenant_uri_depends_on_the_explicit_auth_bypass(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    monkeypatch.setenv("REKIPE_TENANT_URI", "foyer-demo")
    monkeypatch.setenv("REKIPE_AUTH_DISABLED", "true")
    assert dependencies.local_tenant_uri() == "foyer-demo"
    monkeypatch.setenv("REKIPE_AUTH_DISABLED", "false")
    assert dependencies.local_tenant_uri() is None


def test_shopping_tenant_context_uses_the_dedicated_database():
    from adapters.input.fastmcp.dependencies import _shopping_tenant_context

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


def test_extract_headers_handles_complete_missing_and_invalid_contexts():
    from adapters.input.fastmcp.dependencies import _extract_headers

    complete = SimpleNamespace(request_context=SimpleNamespace(
        request=SimpleNamespace(headers={"x-tenant-uri": "foyer-demo"}),
    ))
    assert _extract_headers(complete) == {"x-tenant-uri": "foyer-demo"}
    assert _extract_headers(SimpleNamespace(request_context=None)) == {}
    assert _extract_headers(SimpleNamespace(request_context=SimpleNamespace(request=None))) == {}
    assert _extract_headers(SimpleNamespace()) == {}


async def test_header_tenant_injection_sets_the_shopping_context(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    config = SimpleNamespace(adapters=SimpleNamespace(multitenant=True))
    tenant_context = TenantContext(adapters={
        "mongodb": AdapterTenantCoords(params={"shopping_db_name": "shopping"}),
    })
    resolver = SimpleNamespace(resolve=AsyncMock(return_value=tenant_context))
    context = SimpleNamespace(request_context=SimpleNamespace(
        request=SimpleNamespace(headers={"x-tenant-uri": "foyer-demo"}),
    ))

    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    monkeypatch.setattr(dependencies, "_get_header_tenant_resolver", lambda: resolver)
    with patch("arclith.adapters.context.set_tenant_context") as set_context:
        assert await dependencies._inject_from_tenant_header(context) is True

    resolver.resolve.assert_awaited_once_with("foyer-demo")
    assert set_context.call_args.args[0].get("mongodb").get("db_name") == "shopping"


async def test_header_tenant_injection_requires_multitenancy_auth_bypass_and_header(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    context = SimpleNamespace(request_context=SimpleNamespace(
        request=SimpleNamespace(headers={}),
    ))
    config = SimpleNamespace(adapters=SimpleNamespace(multitenant=False))
    monkeypatch.setattr(dependencies, "_get_config", lambda: config)
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies._inject_from_tenant_header(context) is False

    config.adapters.multitenant = True
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: False)
    assert await dependencies._inject_from_tenant_header(context) is False

    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies._inject_from_tenant_header(context) is False


async def test_inject_tenant_uri_uses_header_shortcut_or_default_injector(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    context = MagicMock(spec=fastmcp.Context)
    header_injector = AsyncMock(return_value=True)
    default_injector = AsyncMock()
    monkeypatch.setattr(dependencies, "_inject_from_tenant_header", header_injector)
    monkeypatch.setattr(dependencies, "_get_inject_fn", lambda: default_injector)

    await dependencies.inject_tenant_uri(context)
    default_injector.assert_not_awaited()

    header_injector.return_value = False
    await dependencies.inject_tenant_uri(context)
    default_injector.assert_awaited_once_with(context)


async def test_require_auth_mcp_supports_local_bypass_and_delegation(monkeypatch):
    import adapters.input.fastmcp.dependencies as dependencies

    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: True)
    assert await dependencies.require_auth_mcp(None) == {
        "sub": "local-dev",
        "auth_disabled": True,
    }

    delegated = AsyncMock(return_value={"sub": "user"})
    monkeypatch.setattr(dependencies, "_is_auth_disabled", lambda: False)
    monkeypatch.setattr(dependencies, "_get_require_auth_mcp_fn", lambda: delegated)
    context = MagicMock(spec=fastmcp.Context)
    assert await dependencies.require_auth_mcp(context) == {"sub": "user"}
    delegated.assert_awaited_once_with(context)
