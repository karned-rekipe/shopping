import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import fastmcp
import pytest
from arclith.domain.models.tenant import AdapterTenantCoords, TenantContext
from fastmcp.exceptions import ToolError
from uuid6 import uuid7

from adapters.input.fastmcp.tools import SupplierMCP
from adapters.output.memory.repository import InMemorySupplierRepository
from application.services.shopping_list_service import ShoppingListService
from application.services.supplier_service import SupplierService
from domain.models.enums import SupplierType
from domain.models.supplier import Supplier


@pytest.fixture
def mcp_app():
    return fastmcp.FastMCP("test")


@pytest.fixture
def supplier_service(logger):
    return SupplierService(InMemorySupplierRepository(), logger)


@pytest.fixture
async def client(supplier_service, logger, mcp_app):
    with (
        patch(
            "adapters.input.fastmcp.tools.supplier_tools.require_auth_mcp",
            new=AsyncMock(return_value={"sub": "test-user"}),
        ),
        patch("adapters.input.fastmcp.tools.supplier_tools.inject_tenant_uri", new=AsyncMock()),
    ):
        SupplierMCP(supplier_service, logger, mcp_app)
        async with fastmcp.Client(mcp_app) as connected_client:
            yield connected_client


def _data(result) -> dict | list | None:
    if not result.content:
        return result.data
    return json.loads(result.content[0].text)


async def test_supplier_tools_are_discoverable_and_documented(client):
    tools = {tool.name: tool for tool in await client.list_tools()}

    assert {"list_suppliers", "get_supplier"} <= tools.keys()
    assert "Recipe" in tools["list_suppliers"].description
    assert "Fleur d’Asie" in json.dumps(tools["list_suppliers"].inputSchema, ensure_ascii=False)
    assert tools["list_suppliers"].inputSchema["properties"]["limit"]["maximum"] == 100


async def test_register_tools_publishes_supplier_catalog(mcp_app, repo, supplier_service, logger, monkeypatch):
    import adapters.input.fastmcp.register as register_module

    shopping_service = ShoppingListService(repo, logger)
    monkeypatch.setattr(
        register_module,
        "build_shopping_list_service",
        lambda _arclith: (shopping_service, logger),
    )
    monkeypatch.setattr(
        register_module,
        "build_supplier_service",
        lambda _arclith: (supplier_service, logger),
    )

    register_module.register_tools(mcp_app, object())  # type: ignore[arg-type]
    async with fastmcp.Client(mcp_app) as connected_client:
        tool_names = {tool.name for tool in await connected_client.list_tools()}

    assert {"list_suppliers", "get_supplier"} <= tool_names


async def test_list_suppliers_returns_only_active_suppliers_with_structured_fields(client, supplier_service):
    flower = await supplier_service.create(
        Supplier(name="Fleur d’Asie", supplier_type=SupplierType.STORE, notes="Épicerie asiatique")
    )
    carrefour = await supplier_service.create(Supplier(name="Carrefour", supplier_type=SupplierType.STORE))
    deleted = await supplier_service.create(Supplier(name="Ancien fournisseur"))
    await supplier_service.delete(deleted.uuid)

    result = _data(await client.call_tool("list_suppliers", {}))

    assert isinstance(result, dict)
    assert result["total"] == 2
    assert result["offset"] == 0
    assert result["limit"] == 20
    assert {item["uuid"] for item in result["items"]} == {str(flower.uuid), str(carrefour.uuid)}
    assert {"uuid", "name", "supplier_type", "notes", "version"} <= result["items"][0].keys()


async def test_list_suppliers_filters_names_case_insensitively_and_distinguishes_no_match(
    client,
    supplier_service,
):
    await supplier_service.create(Supplier(name="Fleur d’Asie"))
    await supplier_service.create(Supplier(name="Carrefour"))

    match = _data(await client.call_tool("list_suppliers", {"name": "fLeUr D’AsIe"}))
    no_match = _data(await client.call_tool("list_suppliers", {"name": "Alfreda"}))

    assert isinstance(match, dict)
    assert match["total"] == 1
    assert [item["name"] for item in match["items"]] == ["Fleur d’Asie"]
    assert no_match == {"items": [], "total": 0, "offset": 0, "limit": 20}


async def test_list_suppliers_returns_reliable_pagination(client, supplier_service):
    for name in ("Alfreda", "Carrefour", "Fleur d’Asie"):
        await supplier_service.create(Supplier(name=name))

    result = _data(await client.call_tool("list_suppliers", {"offset": 1, "limit": 1}))

    assert isinstance(result, dict)
    assert result["total"] == 3
    assert result["offset"] == 1
    assert result["limit"] == 1
    assert len(result["items"]) == 1


async def test_list_suppliers_rejects_blank_filter_and_out_of_bounds_limit(client):
    with pytest.raises(ToolError, match="Supplier name filter cannot be blank"):
        await client.call_tool("list_suppliers", {"name": "   "})

    with pytest.raises(ToolError, match="less than or equal to 100"):
        await client.call_tool("list_suppliers", {"limit": 101})


async def test_get_supplier_returns_active_supplier(client, supplier_service):
    supplier = await supplier_service.create(
        Supplier(name="Alfreda", supplier_type=SupplierType.PRODUCER, notes="Producteur local")
    )

    result = _data(await client.call_tool("get_supplier", {"uuid": str(supplier.uuid)}))

    assert isinstance(result, dict)
    assert result["uuid"] == str(supplier.uuid)
    assert result["name"] == "Alfreda"
    assert result["supplier_type"] == "producer"
    assert result["notes"] == "Producteur local"
    assert result["version"] == 1


async def test_get_supplier_reports_missing_supplier(client):
    missing_uuid = str(uuid7())

    with pytest.raises(ToolError, match=rf"Supplier {missing_uuid} not found or deleted"):
        await client.call_tool("get_supplier", {"uuid": missing_uuid})


async def test_get_supplier_reports_soft_deleted_supplier(client, supplier_service):
    supplier = await supplier_service.create(Supplier(name="Fournisseur supprimé"))
    await supplier_service.delete(supplier.uuid)

    with pytest.raises(ToolError, match=rf"Supplier {supplier.uuid} not found or deleted"):
        await client.call_tool("get_supplier", {"uuid": str(supplier.uuid)})


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("list_suppliers", {}),
        ("get_supplier", {"uuid": "01951234-5678-7abc-def0-000000000000"}),
    ],
)
async def test_supplier_tools_refuse_unauthenticated_calls(
    supplier_service,
    logger,
    tool_name,
    arguments,
):
    mcp = fastmcp.FastMCP("unauthenticated-test")
    require_auth = AsyncMock(side_effect=PermissionError("401: Authentification requise"))
    inject_tenant = AsyncMock()
    with (
        patch("adapters.input.fastmcp.tools.supplier_tools.require_auth_mcp", new=require_auth),
        patch("adapters.input.fastmcp.tools.supplier_tools.inject_tenant_uri", new=inject_tenant),
    ):
        SupplierMCP(supplier_service, logger, mcp)
        async with fastmcp.Client(mcp) as connected_client:
            with pytest.raises(ToolError, match="401: Authentification requise"):
                await connected_client.call_tool(tool_name, arguments)

    require_auth.assert_awaited_once()
    inject_tenant.assert_not_awaited()


async def test_supplier_tools_keep_tenant_results_isolated(logger):
    tenant_a = SupplierService(InMemorySupplierRepository(), logger)
    tenant_b = SupplierService(InMemorySupplierRepository(), logger)
    supplier_a = await tenant_a.create(Supplier(name="Fleur d’Asie"))
    supplier_b = await tenant_b.create(Supplier(name="Carrefour"))
    active_tenant = {"service": tenant_a}
    requested_tenant = {"service": tenant_a}

    class TenantAwareSupplierService:
        async def find_page_filtered(self, name=None, offset=0, limit=None):
            return await active_tenant["service"].find_page_filtered(name, offset, limit)

        async def read(self, uuid):
            return await active_tenant["service"].read(uuid)

    async def inject_requested_tenant(_ctx):
        active_tenant["service"] = requested_tenant["service"]

    mcp = fastmcp.FastMCP("tenant-test")
    with (
        patch(
            "adapters.input.fastmcp.tools.supplier_tools.require_auth_mcp",
            new=AsyncMock(return_value={"sub": "test-user"}),
        ),
        patch(
            "adapters.input.fastmcp.tools.supplier_tools.inject_tenant_uri",
            new=AsyncMock(side_effect=inject_requested_tenant),
        ),
    ):
        SupplierMCP(TenantAwareSupplierService(), logger, mcp)  # type: ignore[arg-type]
        async with fastmcp.Client(mcp) as connected_client:
            tenant_a_result = _data(await connected_client.call_tool("list_suppliers", {}))
            requested_tenant["service"] = tenant_b
            tenant_b_result = _data(await connected_client.call_tool("list_suppliers", {}))
            with pytest.raises(ToolError, match=rf"Supplier {supplier_a.uuid} not found or deleted"):
                await connected_client.call_tool("get_supplier", {"uuid": str(supplier_a.uuid)})

    assert isinstance(tenant_a_result, dict)
    assert isinstance(tenant_b_result, dict)
    assert [item["uuid"] for item in tenant_a_result["items"]] == [str(supplier_a.uuid)]
    assert [item["uuid"] for item in tenant_b_result["items"]] == [str(supplier_b.uuid)]


async def test_both_supplier_tools_use_the_authenticated_tenant_injector(
    supplier_service,
    logger,
    monkeypatch,
):
    import adapters.input.fastmcp.dependencies as dependencies

    supplier = await supplier_service.create(Supplier(name="Carrefour"))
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

    mcp = fastmcp.FastMCP("authenticated-tenant-test")
    require_auth = AsyncMock(return_value={"sub": "foyer-auth"})
    with patch("adapters.input.fastmcp.tools.supplier_tools.require_auth_mcp", new=require_auth):
        SupplierMCP(supplier_service, logger, mcp)
        list_tool = await mcp._local_provider.get_tool("list_suppliers")
        get_tool = await mcp._local_provider.get_tool("get_supplier")
        assert list_tool is not None
        assert get_tool is not None
        try:
            with patch("arclith.adapters.input.auth_pipeline.set_tenant_context") as set_context:
                listed = await list_tool.fn(name=None, offset=0, limit=20, ctx=context)
                fetched = await get_tool.fn(uuid=str(supplier.uuid), ctx=context)
        finally:
            dependencies._get_inject_fn.cache_clear()

    assert listed["items"][0]["uuid"] == str(supplier.uuid)
    assert fetched["uuid"] == str(supplier.uuid)
    assert require_auth.await_count == 2
    assert decoder.decode.await_count == 2
    assert resolver.resolve.await_count == 2
    assert set_context.call_count == 2
    assert all(
        call.args[0].get("mongodb").get("db_name") == "shopping"
        for call in set_context.call_args_list
    )
