from datetime import date, datetime, timezone

import pytest
from uuid import uuid4
from uuid6 import uuid7

from application.services.shopping_list_service import ShoppingListService
from domain.models.enums import ShoppingListStatus, ShoppingWarningCode
from domain.models.shopping_list import ShoppingList
from domain.models.shopping_projection import ShoppingProjection


@pytest.fixture
def service(repo, logger):
    return ShoppingListService(repo, logger)


async def test_create_and_read(service):
    shopping_list = await service.create(ShoppingList(name="Farine"))
    found = await service.read(shopping_list.uuid)
    assert found is not None
    assert found.name == "Farine"


async def test_update(service):
    shopping_list = await service.create(ShoppingList(name="Farine"))
    updated = await service.update(shopping_list.model_copy(update={"name": "Farine complète"}))
    assert updated.name == "Farine complète"
    assert updated.version == 2


async def test_delete_hides_from_read(service):
    shopping_list = await service.create(ShoppingList(name="Sel"))
    await service.delete(shopping_list.uuid)
    assert await service.read(shopping_list.uuid) is None


async def test_find_all(service):
    await service.create(ShoppingList(name="Farine"))
    await service.create(ShoppingList(name="Sel"))
    result = await service.find_all()
    assert len(result) == 2


async def test_find_by_name(service):
    await service.create(ShoppingList(name="Farine de blé"))
    await service.create(ShoppingList(name="Sel fin"))
    result = await service.find_by_name("farine")
    assert len(result) == 1
    assert result[0].name == "Farine de blé"


async def test_duplicate(service):
    shopping_list = await service.create(ShoppingList(name="Farine"))
    clone = await service.duplicate(shopping_list.uuid)
    assert clone.uuid != shopping_list.uuid
    assert clone.name == "Farine"


async def test_read_unknown_returns_none(service):
    assert await service.read(uuid7()) is None


async def test_find_by_name_no_results(service):
    await service.create(ShoppingList(name="Sel"))
    result = await service.find_by_name("farine")
    assert result == []


def projection_with_units(*units_and_quantities: tuple[str, float]) -> ShoppingProjection:
    ingredient_uuid = uuid4()
    return ShoppingProjection.model_validate(
        {
            "meal_plan_uuid": str(uuid4()),
            "period": {"start": date(2026, 11, 28), "end": date(2026, 11, 28)},
            "generated_at": datetime.now(timezone.utc),
            "totals": {"headcount_days": 2, "ingredients_count": len(units_and_quantities), "groups_count": 1},
            "ingredients": [
                {
                    "ingredient_uuid": str(ingredient_uuid),
                    "name": "Lait",
                    "group": "Épicerie",
                    "lines": [
                        {
                            "source_type": "recipe",
                            "source_uuid": str(uuid4()),
                            "slot_date": "2026-11-28",
                            "slot_code": "dinner",
                            "scaled_quantity": quantity,
                            "unit": unit,
                            "scale_factor": 1,
                        }
                    ],
                    "aggregated": {"quantity": quantity, "unit": unit},
                }
                for unit, quantity in units_and_quantities
            ],
            "warnings": [
                {
                    "code": "unit_mismatch",
                    "ingredient_uuid": str(ingredient_uuid),
                    "details": " vs ".join(sorted(unit for unit, _ in units_and_quantities)),
                }
            ],
        }
    )


def test_projection_merges_compatible_units_after_conversion(service):
    shopping_list = service._list_from_projection(
        projection_with_units(("cl", 20), ("ml", 50), ("c. à soupe", 1)),
        "Courses",
    )

    assert len(shopping_list.items) == 1
    assert shopping_list.items[0].quantity == 265
    assert shopping_list.items[0].unit == "ml"
    assert {line.unit for line in shopping_list.items[0].lines} == {"ml"}
    assert shopping_list.warnings == []
    assert shopping_list.status == ShoppingListStatus.VALIDATED


def test_projection_keeps_incompatible_dimensions_visible(service):
    shopping_list = service._list_from_projection(
        projection_with_units(("g", 20), ("c. à soupe", 1)),
        "Courses",
    )

    assert len(shopping_list.items) == 2
    assert shopping_list.status == ShoppingListStatus.TO_CHECK
    assert len(shopping_list.warnings) == 1
    assert shopping_list.warnings[0].code == ShoppingWarningCode.UNIT_MISMATCH
    assert shopping_list.warnings[0].details == "g vs ml"
