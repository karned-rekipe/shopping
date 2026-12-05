from __future__ import annotations

from functools import cache
import os
from pathlib import Path
from typing import Callable

import fastmcp

from arclith.adapters.input.fastmcp.dependencies import make_inject_tenant_uri
from arclith.domain.models.tenant import AdapterTenantCoords, TenantContext
from arclith.domain.ports.tenant_resolver import TenantResolver
from arclith.infrastructure.config import load_config_dir

_CONFIG_PATH = Path(__file__).parent.parent.parent.parent / "config"
_TRUE_VALUES = {"1", "true", "yes", "on"}


def _is_auth_disabled() -> bool:
    return os.getenv("REKIPE_AUTH_DISABLED", "").strip().lower() in _TRUE_VALUES


def local_tenant_uri() -> str | None:
    if not _is_auth_disabled():
        return None
    return os.getenv("REKIPE_TENANT_URI")


@cache
def _get_config():
    return load_config_dir(_CONFIG_PATH)


def _build_jwt_decoder(config):
    from arclith.adapters.input.jwt.decoder import JWTDecoder
    from arclith.adapters.output.memory.cache_adapter import MemoryCacheAdapter

    keycloak = config.keycloak
    if keycloak is None:
        raise RuntimeError("config.keycloak requis pour l'authentification MCP")
    return JWTDecoder(
        jwks_uri=f"{keycloak.url}/realms/{keycloak.realm}/protocol/openid-connect/certs",
        audience=keycloak.audience,
        cache=MemoryCacheAdapter(),
        ttl_s=config.cache.jwks_ttl,
    )


def _build_license_validator(config):
    from arclith.adapters.input.license.validator import RoleLicenseValidator

    return RoleLicenseValidator(config.license.role) if config.license else None


@cache
def _get_inject_fn() -> Callable:
    config = _get_config()
    if not config.adapters.multitenant:
        return make_inject_tenant_uri(config)
    return make_inject_tenant_uri(
        config,
        jwt_decoder=_build_jwt_decoder(config),
        license_validator=_build_license_validator(config),
        tenant_resolvers=[_ShoppingTenantResolver(_get_header_tenant_resolver())],
    )


@cache
def _get_header_tenant_resolver():
    from arclith.adapters.output.memory.cache_adapter import MemoryCacheAdapter
    from arclith.adapters.output.vault.tenant_adapter import VaultTenantResolver

    config = _get_config()
    if config.tenant is None:
        raise RuntimeError("config.tenant requis en mode multitenant")
    return VaultTenantResolver(
        adapter_name="mongodb",
        addr=config.tenant.vault_addr,
        mount=config.tenant.vault_mount,
        path_prefix=config.tenant.vault_path_prefix,
        cache=MemoryCacheAdapter(),
        ttl_s=config.cache.tenant_uri_ttl,
    )


def _shopping_tenant_context(ctx: TenantContext) -> TenantContext:
    mongo = ctx.get("mongodb")
    if mongo is None:
        return ctx

    shopping_db_name = mongo.get("shopping_db_name")
    if not shopping_db_name:
        return ctx

    adapters = dict(ctx.adapters)
    params = dict(mongo.params)
    params["db_name"] = shopping_db_name
    adapters["mongodb"] = AdapterTenantCoords(params=params)
    return TenantContext(adapters=adapters)


class _ShoppingTenantResolver(TenantResolver):
    def __init__(self, delegate: TenantResolver) -> None:
        self._delegate = delegate

    async def resolve(self, tenant_id: str) -> TenantContext:
        return _shopping_tenant_context(await self._delegate.resolve(tenant_id))


def _extract_headers(ctx: fastmcp.Context) -> dict[str, str]:
    try:
        request_context = ctx.request_context
        if request_context is None:
            return {}
        request = request_context.request
        if request is None:
            return {}
        return dict(request.headers)
    except Exception:
        return {}


async def _inject_from_tenant_header(ctx: fastmcp.Context) -> bool:
    config = _get_config()
    if not config.adapters.multitenant or not _is_auth_disabled():
        return False

    headers = _extract_headers(ctx)
    tenant_id = headers.get("x-tenant-uri") or headers.get("X-Tenant-URI")
    if not tenant_id:
        return False

    from arclith.adapters.context import set_tenant_context

    set_tenant_context(_shopping_tenant_context(await _get_header_tenant_resolver().resolve(tenant_id)))
    return True


async def inject_tenant_uri(ctx: fastmcp.Context | None) -> None:
    if ctx is not None:
        if await _inject_from_tenant_header(ctx):
            return
        await _get_inject_fn()(ctx)


@cache
def _get_require_auth_mcp_fn() -> Callable:
    from arclith.adapters.input.fastmcp.auth import make_require_auth_tool

    config = _get_config()
    return make_require_auth_tool(
        jwt_decoder=_build_jwt_decoder(config),
        license_validator=_build_license_validator(config),
    )


async def require_auth_mcp(ctx: fastmcp.Context | None) -> dict:
    if _is_auth_disabled():
        return {"sub": "local-dev", "auth_disabled": True}
    if ctx is None:
        raise PermissionError("401: Authentification requise (transport stdio non supporté)")
    return await _get_require_auth_mcp_fn()(ctx)
