from datetime import date, datetime, timezone
from uuid import UUID

import httpx
import pytest

from adapters.output.http.meal_plan_http_client import MealPlanHttpClient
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


def _use_transport(monkeypatch: pytest.MonkeyPatch, handler) -> None:
    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "adapters.output.http.meal_plan_http_client.httpx.AsyncClient",
        lambda **_kwargs: async_client(transport=httpx.MockTransport(handler)),
    )


async def test_client_reads_every_meal_plan_projection_and_forwards_headers(monkeypatch):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/shopping-projection"):
            return httpx.Response(200, json={"data": _projection_payload()})
        if request.url.path.endswith(f"/meal-plans/{MEAL_PLAN_UUID}"):
            return httpx.Response(200, json={"data": {"uuid": str(MEAL_PLAN_UUID)}})
        if request.url.path.endswith("/meal-plans/"):
            return httpx.Response(200, json={"data": [{"uuid": str(MEAL_PLAN_UUID)}, "ignored"]})
        raise AssertionError(f"Unexpected request: {request.url}")

    _use_transport(monkeypatch, handler)
    client = MealPlanHttpClient("http://meal-planner/meal-planner", api_token="secret")

    meal_plan = await client.get_meal_plan(MEAL_PLAN_UUID, "foyer-demo")
    projection = await client.get_shopping_projection(MEAL_PLAN_UUID, "foyer-demo")
    calendar_projection = await client.get_calendar_shopping_projection(
        date(2026, 11, 29),
        date(2026, 11, 30),
        "foyer-demo",
    )
    confirmed = await client.list_confirmed_meal_plans(
        date(2026, 11, 29),
        date(2026, 11, 30),
        "foyer-demo",
    )

    assert meal_plan["uuid"] == str(MEAL_PLAN_UUID)
    assert projection.meal_plan_uuid == MEAL_PLAN_UUID
    assert calendar_projection.period.start == date(2026, 11, 29)
    assert confirmed == [{"uuid": str(MEAL_PLAN_UUID)}]
    assert all(request.headers["X-Tenant-URI"] == "foyer-demo" for request in requests)
    assert all(request.headers["Authorization"] == "Bearer secret" for request in requests)
    assert any(request.url.params.get("status") == "confirmed" for request in requests)
    assert any(request.url.params.get("date_from") == "2026-11-29" for request in requests)


def test_client_preserves_an_existing_v1_suffix_and_omits_empty_headers():
    client = MealPlanHttpClient("http://meal-planner/v1/")

    assert client._base_url == "http://meal-planner/v1"
    assert client._headers(None) == {}


@pytest.mark.parametrize(
    ("method_name", "payload", "message"),
    [
        ("get_meal_plan", {"data": []}, "response is invalid"),
        ("get_shopping_projection", {"data": []}, "Shopping projection"),
        ("get_calendar_shopping_projection", {"data": []}, "Calendar shopping projection"),
        ("list_confirmed_meal_plans", {"data": {}}, "Confirmed meal plan list"),
    ],
)
async def test_client_rejects_invalid_domain_payloads(monkeypatch, method_name, payload, message):
    _use_transport(monkeypatch, lambda _request: httpx.Response(200, json=payload))
    client = MealPlanHttpClient("http://meal-planner")

    if method_name in {"get_meal_plan", "get_shopping_projection"}:
        args = (MEAL_PLAN_UUID,)
    else:
        args = (date(2026, 11, 29), date(2026, 11, 30))

    with pytest.raises(MealPlanIntegrationError, match=message):
        await getattr(client, method_name)(*args)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(404, json={}), "resource not found"),
        (httpx.Response(503, json={}), "HTTP 503"),
        (httpx.Response(200, json=[]), "response .* is invalid"),
    ],
)
async def test_client_translates_transport_responses(monkeypatch, response, message):
    _use_transport(monkeypatch, lambda request: httpx.Response(
        response.status_code,
        json=response.json(),
        request=request,
    ))
    client = MealPlanHttpClient("http://meal-planner")

    with pytest.raises(MealPlanIntegrationError, match=message):
        await client.get_meal_plan(MEAL_PLAN_UUID)
