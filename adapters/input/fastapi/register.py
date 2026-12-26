from typing import Any

from pydantic import BaseModel

from adapters.input.fastapi.routers import (
    AdminRouter,
    PortabilityRouter,
    ShoppingListRouter,
    SupplierRouter,
)
from adapters.input.fastapi.dependencies import (
    require_authenticated_request,
    require_portability_request,
)
from application.portability import EntityBinding, ShoppingPortabilityService
from arclith import Arclith
from fastapi import Depends, FastAPI
from infrastructure.containers.shopping_list_container import (
    build_shopping_list_service,
    build_supplier_service,
)
from infrastructure.purge_registry import purge_registry
from domain.models.shopping_list import ShoppingList
from domain.models.supplier import Supplier


def _portability_binding(name: str, model: type[BaseModel], repository: Any) -> EntityBinding:
    stream = getattr(repository, "stream_portability", None)
    count = getattr(repository, "count_portability", None)
    if callable(stream) and callable(count):
        return EntityBinding(name, model, repository, stream=stream, count=count)
    return EntityBinding(name, model, repository)


def register_routers(app: FastAPI, arclith: Arclith) -> None:
    protected = [Depends(require_authenticated_request)]
    service, logger = build_shopping_list_service(arclith)
    supplier_service, _ = build_supplier_service(arclith)
    purge_registry.register("shopping_lists", service.purge)
    purge_registry.register("suppliers", supplier_service.purge)
    app.include_router(
        ShoppingListRouter(service, logger).router, dependencies=protected
    )
    app.include_router(
        SupplierRouter(supplier_service, logger).router, dependencies=protected
    )
    app.include_router(AdminRouter(purge_registry).router, dependencies=protected)
    portability = ShoppingPortabilityService(
        (
            _portability_binding("supplier", Supplier, supplier_service.repository),
            _portability_binding("shopping_list", ShoppingList, service.repository),
        )
    )
    app.include_router(
        PortabilityRouter(portability).router,
        dependencies=[Depends(require_portability_request)],
    )
