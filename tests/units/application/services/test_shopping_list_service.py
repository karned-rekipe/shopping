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


def member_routine_projection() -> ShoppingProjection:
    ingredient_uuid = uuid4()
    routine_uuid = uuid4()
    member_uuid = uuid4()
    occurrence_uuid = uuid4()
    recipe_uuid = uuid4()
    return ShoppingProjection.model_validate(
        {
            "meal_plan_uuid": str(uuid4()),
            "period": {"start": "2026-01-05", "end": "2026-01-05"},
            "generated_at": datetime.now(timezone.utc),
            "totals": {"headcount_days": 1, "ingredients_count": 1, "groups_count": 0},
            "ingredients": [
                {
                    "ingredient_uuid": str(ingredient_uuid),
                    "name": "Lait",
                    "lines": [
                        {
                            "source_type": "member_routine",
                            "source_uuid": str(routine_uuid),
                            "routine_uuid": str(routine_uuid),
                            "routine_label": "Cappuccino",
                            "occurrence_uuid": str(occurrence_uuid),
                            "member_id": str(member_uuid),
                            "slot_date": "2026-01-05",
                            "slot_code": "breakfast",
                            "source_food_type": "recipe",
                            "recipe_uuid": str(recipe_uuid),
                            "unit_quantity": 166.67,
                            "occurrence_count": 3,
                            "scaled_quantity": 500.01,
                            "unit": "ml",
                            "scale_factor": 3,
                            "headcount": 1,
                        },
                    ],
                    "aggregated": {"quantity": 500.01, "unit": "ml"},
                },
            ],
            "warnings": [
                {
                    "code": "missing_quantity",
                    "status": "to_check",
                    "ingredient_uuid": str(uuid4()),
                    "routine_uuid": str(routine_uuid),
                    "member_id": str(member_uuid),
                    "details": "La quantité doit être renseignée explicitement.",
                },
            ],
        },
    )


def test_member_routine_provenance_and_warning_survive_materialization(service):
    projection = member_routine_projection()

    generated = service._list_from_projection(projection, "Courses")
    regenerated = service._list_from_projection(projection, "Courses")
    line = generated.items[0].lines[0]
    warning = generated.warnings[0]

    assert generated.items[0].model_dump(exclude={"uuid"}) == regenerated.items[0].model_dump(exclude={"uuid"})
    assert line.source_type == "member_routine"
    assert line.source_uuid == line.routine_uuid
    assert line.routine_label == "Cappuccino"
    assert line.occurrence_uuid is not None
    assert line.member_id is not None
    assert line.recipe_uuid is not None
    assert line.source_food_type == "recipe"
    assert line.unit_quantity == pytest.approx(166.67)
    assert line.occurrence_count == 3
    assert line.scaled_quantity == pytest.approx(500.01)
    assert warning.code == "missing_quantity"
    assert warning.status == "to_check"
    assert warning.routine_uuid == line.routine_uuid
    assert warning.member_id == line.member_id
    assert generated.status == ShoppingListStatus.TO_CHECK


def test_plan_generation_preserves_projection_warnings_without_duplicates(service):
    projection = member_routine_projection()
    duplicate_warning_projection = projection.model_copy(
        update={"warnings": [projection.warnings[0], projection.warnings[0]]},
    )

    generated = service._list_from_projection(duplicate_warning_projection, "Courses")

    assert [warning.code for warning in generated.warnings] == ["missing_quantity"]
    assert generated.warnings[0].status == "to_check"
    assert generated.status == ShoppingListStatus.TO_CHECK


def test_period_generation_preserves_projection_warnings_without_duplicates(service):
    projection = member_routine_projection()

    generated = service._list_from_period_projection(
        [projection, projection],
        date_start=date(2026, 1, 5),
        date_end=date(2026, 1, 5),
        name="Courses semaine",
    )

    assert [warning.code for warning in generated.warnings] == ["missing_quantity"]
    assert generated.warnings[0].status == "to_check"
    assert generated.status == ShoppingListStatus.TO_CHECK
