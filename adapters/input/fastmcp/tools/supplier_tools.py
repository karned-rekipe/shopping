from typing import Annotated
from uuid import UUID as StdUUID

import fastmcp
from pydantic import Field
from uuid6 import UUID

from adapters.input.fastmcp.dependencies import inject_tenant_uri
from adapters.input.schemas.supplier_schema import SupplierSchema
from application.services.supplier_service import SupplierService
from arclith.domain.ports.logger import Logger


class SupplierMCP:
    """Register read-only supplier catalogue tools."""

    def __init__(
        self, service: SupplierService, logger: Logger, mcp: fastmcp.FastMCP
    ) -> None:
        self._service = service
        self._logger = logger
        self._mcp = mcp
        self._register_tools()

    @staticmethod
    def _to_uuid6(uuid: StdUUID) -> UUID:
        return UUID(str(uuid))

    def _register_tools(self) -> None:
        service = self._service
        logger = self._logger
        to_uuid6 = self._to_uuid6

        @self._mcp.tool
        async def list_suppliers(
            name: Annotated[
                str | None,
                Field(
                    default=None,
                    min_length=1,
                    max_length=120,
                    description=(
                        "Filtre partiel et insensible à la casse sur le nom. Retourne tous les candidats afin de "
                        "résoudre leur UUID avant une affectation Recipe, sans choisir en cas d'ambiguïté."
                    ),
                    examples=["Fleur d’Asie", "Carrefour", "Alfreda"],
                ),
            ] = None,
            offset: Annotated[
                int,
                Field(
                    default=0,
                    ge=0,
                    description="Nombre de fournisseurs correspondants à ignorer.",
                ),
            ] = 0,
            limit: Annotated[
                int,
                Field(
                    default=20,
                    ge=1,
                    le=100,
                    description="Nombre maximal de fournisseurs retournés, entre 1 et 100.",
                ),
            ] = 20,
            ctx: fastmcp.Context | None = None,
        ) -> dict:
            """Search active suppliers for Recipe catalogue assignments.

            Example: ``{"name": "Fleur d’Asie", "offset": 0, "limit": 20}``
            returns every matching candidate with its exact UUID. An empty ``items``
            array with ``total: 0`` is a successful search with no match.
            """
            await inject_tenant_uri(ctx)
            normalized_name = name.strip() if name is not None else None
            if name is not None and not normalized_name:
                raise ValueError("Supplier name filter cannot be blank")
            items, total = await service.find_page_filtered(
                name=normalized_name,
                offset=offset,
                limit=limit,
            )
            logger.info(
                "Suppliers listed via MCP",
                count=len(items),
                total=total,
                filter=normalized_name,
                offset=offset,
                limit=limit,
            )
            return {
                "items": [
                    SupplierSchema.model_validate(item).model_dump(mode="json")
                    for item in items
                ],
                "total": total,
                "offset": offset,
                "limit": limit,
            }

        @self._mcp.tool
        async def get_supplier(
            uuid: Annotated[
                str,
                Field(
                    description=(
                        "UUID exact du fournisseur obtenu avec list_suppliers avant une affectation Recipe."
                    ),
                    examples=["01951234-5678-7abc-def0-123456789abc"],
                ),
            ],
            ctx: fastmcp.Context | None = None,
        ) -> dict:
            """Get one active supplier by UUID for a Recipe catalogue assignment.

            Example: ``{"uuid": "01951234-5678-7abc-def0-123456789abc"}``.
            A missing or soft-deleted supplier raises an explicit not-found error.
            """
            await inject_tenant_uri(ctx)
            result = await service.read(to_uuid6(StdUUID(uuid)))
            if result is None:
                logger.warning("Supplier not found via MCP", uuid=uuid)
                raise ValueError(f"Supplier {uuid} not found or deleted")
            logger.info("Supplier fetched via MCP", uuid=uuid, name=result.name)
            return SupplierSchema.model_validate(result).model_dump(mode="json")
