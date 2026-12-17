from __future__ import annotations

from collections.abc import AsyncIterator
from hashlib import sha256
from uuid import UUID

from pydantic import BaseModel

from application.portability import EntityBinding, ShoppingPortabilityService


class PortableItem(BaseModel):
    uuid: UUID
    name: str
    version: int = 1


class FakeService:
    def __init__(self) -> None:
        self.items: dict[UUID, PortableItem] = {}

    async def find_all(self) -> list[PortableItem]:
        return list(self.items.values())

    async def read(self, uuid: UUID) -> PortableItem | None:
        return self.items.get(uuid)

    async def create(self, entity: PortableItem) -> PortableItem:
        self.items[entity.uuid] = entity
        return entity

    async def update(self, entity: PortableItem) -> PortableItem:
        self.items[entity.uuid] = entity
        return entity


async def _lines(content: bytes) -> AsyncIterator[bytes]:
    for line in content.splitlines(keepends=True):
        yield line


async def test_export_import_replay_does_not_duplicate_objects() -> None:
    source = FakeService()
    target = FakeService()
    item = PortableItem(
        uuid=UUID("019b2e68-0000-7000-8000-000000000086"),
        name="portable",
    )
    source.items[item.uuid] = item
    exporter = ShoppingPortabilityService(
        (EntityBinding("item", PortableItem, source),)
    )
    importer = ShoppingPortabilityService(
        (EntityBinding("item", PortableItem, target),)
    )
    content = b"".join([line async for line in exporter.export_lines()])
    digest = sha256(content).hexdigest()

    dry_run = await importer.validate(_lines(content), expected_sha256=digest)
    first = await importer.apply(
        _lines(content), expected_sha256=digest, strategy="merge"
    )
    replay = await importer.apply(
        _lines(content), expected_sha256=digest, strategy="merge"
    )

    assert dry_run["writes_performed"] is False
    assert first["created"] == 1
    assert replay["unchanged"] == 1
    assert list(target.items.values()) == [item]
