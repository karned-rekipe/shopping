from adapters.output.duckdb.repositories.supplier_repository import DuckDBSupplierRepository
from domain.models.supplier import Supplier


async def test_supplier_pagination_keeps_total_when_offset_exceeds_results(tmp_path):
    repository = DuckDBSupplierRepository(tmp_path)
    for name in ("Carrefour", "Carrefour City", "Carrefour Market"):
        await repository.create(Supplier(name=name))

    filtered_items, filtered_total = await repository.find_page_by_name(
        "carrefour",
        offset=3,
        limit=1,
    )
    all_items, all_total = await repository.find_page(offset=3, limit=1)

    assert filtered_items == []
    assert filtered_total == 3
    assert all_items == []
    assert all_total == 3
