from arclith.adapters.output.duckdb.repository import DuckDBRepository
from domain.models.supplier import Supplier
from domain.ports.output.supplier_repository import SupplierRepository


class DuckDBSupplierRepository(DuckDBRepository[Supplier], SupplierRepository):
    def __init__(self, path: str) -> None:
        super().__init__(path, Supplier)

    async def find_by_name(self, name: str) -> list[Supplier]:
        rows = self._fetch(
            f"SELECT * FROM {self._table} WHERE deleted_at IS NULL AND lower(name) LIKE ?",  # nosec B608
            [f"%{name.lower()}%"],
        )
        return [self._row_to_entity(row) for row in rows]

    def _find_page(
        self,
        where_clause: str,
        params: list[str],
        offset: int,
        limit: int | None,
    ) -> tuple[list[Supplier], int]:
        count_rows = self._fetch(
            f"SELECT COUNT(*) AS __total FROM {self._table} {where_clause}",  # nosec B608
            params,
        )
        total = int(count_rows[0]["__total"]) if count_rows else 0
        limit_clause = f"LIMIT {limit}" if limit is not None else ""
        rows = self._fetch(
            f"SELECT * FROM {self._table} {where_clause} "  # nosec B608
            f"ORDER BY rowid {limit_clause} OFFSET {offset}",
            params,
        )
        return [self._row_to_entity(row) for row in rows], total

    async def find_page(
        self,
        offset: int = 0,
        limit: int | None = None,
    ) -> tuple[list[Supplier], int]:
        return self._find_page("WHERE deleted_at IS NULL", [], offset, limit)

    async def find_page_by_name(
        self,
        name: str,
        offset: int = 0,
        limit: int | None = None,
    ) -> tuple[list[Supplier], int]:
        return self._find_page(
            "WHERE deleted_at IS NULL AND lower(name) LIKE ?",
            [f"%{name.lower()}%"],
            offset,
            limit,
        )
