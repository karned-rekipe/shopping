from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from adapters.output.mcp.meal_plan_mcp_client import MealPlanMCPClient
from application.security.caller_identity import (
    CallerIdentity,
    reset_current_caller_identity,
    set_current_caller_identity,
)
from domain.exceptions import MealPlanIntegrationError


MEAL_PLAN_UUID = UUID("11111111-1111-4111-8111-111111111111")


def _projection_payload() -> dict:
    return {
        "meal_plan_uuid": str(MEAL_PLAN_UUID),
        "period": {"start": "2026-11-29", "end": "2026-11-30"},
        "generated_at": datetime(2026, 11, 29, tzinfo=timezone.utc).isoformat(),
        "totals": {"headcount_days": 2, "ingredients_count": 0, "groups_count": 0},
        "ingredients": [],
        "warnings": [],
    }


def _install_client(monkeypatch, responder, captured: list[dict] | None = None) -> None:
    class Client:
        def __init__(self, transport, *, timeout):
            if captured is not None:
                captured.append(
                    {
                        "url": transport.url,
                        "headers": transport.headers,
                        "timeout": timeout,
                    }
                )

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def call_tool(self, name, arguments, *, timeout):
            if captured is not None:
                captured[-1].update(
                    {"name": name, "arguments": arguments, "call_timeout": timeout}
                )
            payload = responder(name, arguments)
            return SimpleNamespace(
                structured_content={"result": payload},
                data=None,
                content=[],
            )

    monkeypatch.setattr(
        "adapters.output.mcp.meal_plan_mcp_client.fastmcp.Client",
        Client,
    )


async def test_client_reads_every_projection_and_forwards_caller(monkeypatch):
    captured: list[dict] = []

    def responder(name, _arguments):
        if name == "get_meal_plan":
            return {"uuid": str(MEAL_PLAN_UUID)}
        if name in {
            "get_meal_plan_shopping_projection",
            "get_calendar_shopping_projection",
        }:
            return _projection_payload()
        if name == "list_meal_plans":
            return {"data": [{"uuid": str(MEAL_PLAN_UUID)}, "ignored"]}
        raise AssertionError(name)

    _install_client(monkeypatch, responder, captured)
    caller_token = set_current_caller_identity(
        CallerIdentity(
            authorization="Bearer caller-token",
            tenant_id="fc880718-cfc4-57e4-b7c5-2ceaad4199af",
            request_id="request-1",
        )
    )
    try:
        client = MealPlanMCPClient("http://meal-planner:8011/mcp")
        meal_plan = await client.get_meal_plan(MEAL_PLAN_UUID)
        projection = await client.get_shopping_projection(MEAL_PLAN_UUID)
        calendar_projection = await client.get_calendar_shopping_projection(
            date(2026, 11, 29), date(2026, 11, 30)
        )
        confirmed = await client.list_confirmed_meal_plans(
            date(2026, 11, 29), date(2026, 11, 30)
        )
    finally:
        reset_current_caller_identity(caller_token)

    assert meal_plan["uuid"] == str(MEAL_PLAN_UUID)
    assert projection.meal_plan_uuid == MEAL_PLAN_UUID
    assert calendar_projection.period.start == date(2026, 11, 29)
    assert confirmed == [{"uuid": str(MEAL_PLAN_UUID)}]
    assert {item["name"] for item in captured} == {
        "get_meal_plan",
        "get_meal_plan_shopping_projection",
        "get_calendar_shopping_projection",
        "list_meal_plans",
    }
    assert all(
        item["headers"]
        == {
            "Authorization": "Bearer caller-token",
            "X-Rekipe-Tenant-Id": "fc880718-cfc4-57e4-b7c5-2ceaad4199af",
            "X-Request-Id": "request-1",
        }
        for item in captured
    )


@pytest.mark.parametrize(
    ("method_name", "payload", "message"),
    [
        ("get_meal_plan", [], "response is invalid"),
        ("get_shopping_projection", [], "Shopping projection"),
        ("get_calendar_shopping_projection", [], "Calendar shopping projection"),
        ("list_confirmed_meal_plans", {}, "Confirmed meal plan list"),
    ],
)
async def test_client_rejects_invalid_domain_payloads(
    monkeypatch, method_name, payload, message
):
    _install_client(monkeypatch, lambda _name, _arguments: payload)
    monkeypatch.setattr(
        "adapters.output.mcp.meal_plan_mcp_client.downstream_headers",
        lambda: {},
    )
    client = MealPlanMCPClient("http://meal-planner:8011/mcp")
    args = (
        (MEAL_PLAN_UUID,)
        if method_name in {"get_meal_plan", "get_shopping_projection"}
        else (date(2026, 11, 29), date(2026, 11, 30))
    )
    with pytest.raises(MealPlanIntegrationError, match=message):
        await getattr(client, method_name)(*args)


async def test_client_translates_mcp_transport_failures(monkeypatch):
    class FailingClient:
        def __init__(self, *_args, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def call_tool(self, *_args, **_kwargs):
            raise TimeoutError("downstream timeout")

    monkeypatch.setattr(
        "adapters.output.mcp.meal_plan_mcp_client.fastmcp.Client",
        FailingClient,
    )
    monkeypatch.setattr(
        "adapters.output.mcp.meal_plan_mcp_client.downstream_headers",
        lambda: {},
    )
    with pytest.raises(MealPlanIntegrationError, match="MCP call failed"):
        await MealPlanMCPClient("http://meal-planner:8011/mcp").get_meal_plan(
            MEAL_PLAN_UUID
        )
