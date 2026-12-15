from abc import ABC, abstractmethod
from datetime import date
from uuid import UUID

from domain.models.shopping_projection import ShoppingProjection


class MealPlanClient(ABC):
    @abstractmethod
    async def get_meal_plan(self, meal_plan_uuid: UUID) -> dict[str, object]:
        pass

    @abstractmethod
    async def get_shopping_projection(
        self,
        meal_plan_uuid: UUID,
    ) -> ShoppingProjection:
        pass

    @abstractmethod
    async def get_calendar_shopping_projection(
        self,
        date_start: date,
        date_end: date,
    ) -> ShoppingProjection:
        pass

    @abstractmethod
    async def list_confirmed_meal_plans(
        self,
        date_start: date,
        date_end: date,
    ) -> list[dict[str, object]]:
        pass
