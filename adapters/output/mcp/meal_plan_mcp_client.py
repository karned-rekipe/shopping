from __future__ import annotations

from datetime import date
import json
from typing import Any
from uuid import UUID

import fastmcp
from fastmcp.client.transports import StreamableHttpTransport
from pydantic import BaseModel

from application.security.caller_identity import downstream_headers
from domain.exceptions import MealPlanIntegrationError
from domain.models.shopping_projection import ShoppingProjection
from domain.ports.output.meal_plan_client import MealPlanClient


class MealPlanMCPClient(MealPlanClient):
    """Read Meal Planner through MCP without replacing the caller identity."""

    def __init__(self, mcp_url: str, timeout_seconds: float = 8.0) -> None:
        self._mcp_url = mcp_url
        self._timeout_seconds = timeout_seconds

    async def get_meal_plan(
        self,
        meal_plan_uuid: UUID,
    ) -> dict[str, object]:
        payload = await self._call("get_meal_plan", {"uuid": str(meal_plan_uuid)})
        if not isinstance(payload, dict):
            raise MealPlanIntegrationError(
                f"MealPlan {meal_plan_uuid} response is invalid"
            )
        return payload

    async def get_shopping_projection(
        self,
        meal_plan_uuid: UUID,
    ) -> ShoppingProjection:
        payload = await self._call(
            "get_meal_plan_shopping_projection",
            {"uuid": str(meal_plan_uuid)},
        )
        if not isinstance(payload, dict):
            raise MealPlanIntegrationError(
                f"Shopping projection for MealPlan {meal_plan_uuid} is invalid"
            )
        return ShoppingProjection.model_validate(payload)

    async def get_calendar_shopping_projection(
        self,
        date_start: date,
        date_end: date,
    ) -> ShoppingProjection:
        payload = await self._call(
            "get_calendar_shopping_projection",
            {"date_from": date_start.isoformat(), "date_to": date_end.isoformat()},
        )
        if not isinstance(payload, dict):
            raise MealPlanIntegrationError(
                "Calendar shopping projection response is invalid"
            )
        return ShoppingProjection.model_validate(payload)

    async def list_confirmed_meal_plans(
        self,
        date_start: date,
        date_end: date,
    ) -> list[dict[str, object]]:
        payload = await self._call(
            "list_meal_plans",
            {
                "status": "confirmed",
                "date_from": date_start.isoformat(),
                "date_to": date_end.isoformat(),
                "page": 1,
                "page_size": 100,
            },
        )
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise MealPlanIntegrationError(
                "Confirmed meal plan list response is invalid"
            )
        return [item for item in data if isinstance(item, dict)]

    async def _call(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        transport = StreamableHttpTransport(
            self._mcp_url,
            headers=downstream_headers(),
        )
        try:
            async with fastmcp.Client(
                transport,
                timeout=self._timeout_seconds,
            ) as client:
                result = await client.call_tool(
                    tool_name,
                    arguments,
                    timeout=self._timeout_seconds,
                )
        except Exception as exc:
            raise MealPlanIntegrationError(
                f"Meal Planner MCP call failed for {tool_name}"
            ) from exc
        return _result_data(result)


def _result_data(result: Any) -> Any:
    if result.structured_content:
        payload = result.structured_content.get("result", result.structured_content)
        return _plain_data(payload)
    if result.data is not None:
        return _plain_data(result.data)
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    return None


def _plain_data(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _plain_data(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {key: _plain_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_data(item) for item in value]
    return value
