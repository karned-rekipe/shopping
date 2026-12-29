from __future__ import annotations

from collections.abc import AsyncIterator
import asyncio
from hashlib import sha256
from pathlib import Path
import tempfile
from uuid import UUID, uuid4

from fastapi import FastAPI
import httpx
from pydantic import BaseModel
import pytest

from adapters.input.fastapi.routers.portability_router import PortabilityRouter
from application.portability import (
    EntityBinding,
    PortabilityValidationError,
    ShoppingPortabilityService,
)


class PortableItem(BaseModel):
    uuid: UUID
    name: str
    version: int = 1


class FakeService:
    def __init__(self) -> None:
        self.items: dict[UUID, PortableItem] = {}
        self.streamed = 0

    async def find_all(self) -> list[PortableItem]:
        return list(self.items.values())

    async def stream_portability(self) -> AsyncIterator[PortableItem]:
        for item in self.items.values():
            self.streamed += 1
            yield item

    async def count_portability(self) -> int:
        return len(self.items)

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


@pytest.mark.parametrize("use_file", [False, True])
async def test_empty_tenant_import_resumes_an_identical_subset(
    tmp_path: Path, use_file: bool,
) -> None:
    source, target = FakeService(), FakeService()
    first = PortableItem(uuid=UUID(int=101), name="premier")
    second = PortableItem(uuid=UUID(int=102), name="second")
    source.items.update({first.uuid: first, second.uuid: second})
    target.items[first.uuid] = first
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])
    digest = sha256(content).hexdigest()
    source_path = tmp_path / "source.ndjson"
    source_path.write_bytes(content)
    async def apply():
        return await importer.apply(None if use_file else _lines(content),
                                    source_path=source_path if use_file else None,
                                    expected_sha256=digest, strategy="replace_empty_tenant")
    resumed = await apply()
    assert resumed["created"] == 1 and resumed["unchanged"] == 1 and resumed["verified"] is True
    assert target.items == source.items
    replay = await apply()
    assert replay["created"] == 0 and replay["unchanged"] == 2


@pytest.mark.parametrize("foreign", [False, True])
async def test_empty_tenant_import_refuses_conflicts_before_writes(foreign: bool) -> None:
    source, target = FakeService(), FakeService()
    first = PortableItem(uuid=UUID(int=101), name="premier")
    second = PortableItem(uuid=UUID(int=102), name="second")
    source.items.update({first.uuid: first, second.uuid: second})
    existing = PortableItem(uuid=UUID(int=103) if foreign else first.uuid, name="autre")
    target.items[existing.uuid] = existing
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])
    before = dict(target.items)
    with pytest.raises(PortabilityValidationError) as error:
        await importer.apply(_lines(content), expected_sha256=sha256(content).hexdigest(),
                             strategy="replace_empty_tenant")
    assert error.value.code == "tenant_not_empty"
    assert target.items == before


async def test_apply_checks_checksum_and_duplicate_ids_before_writes() -> None:
    source, target = FakeService(), FakeService()
    item = PortableItem(uuid=UUID(int=101), name="test")
    source.items[item.uuid] = item
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])
    with pytest.raises(PortabilityValidationError) as error:
        await importer.apply(_lines(content), expected_sha256="0" * 64, strategy="merge")
    assert error.value.code == "content_checksum_invalid" and not target.items
    duplicate = content + content
    with pytest.raises(PortabilityValidationError) as error:
        await importer.apply(_lines(duplicate), expected_sha256=sha256(duplicate).hexdigest(),
                             strategy="merge")
    assert error.value.code == "duplicate_uuid" and not target.items


@pytest.mark.parametrize("mode", ["validate", "apply"])
async def test_temporary_index_is_removed_on_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    target = FakeService()
    service = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    item = PortableItem(uuid=UUID(int=101), name="test")
    content = (b'{"type":"item","schema_version":"1.0","data":'
               + item.model_dump_json().encode() + b"}\n")

    async def interrupted() -> AsyncIterator[bytes]:
        yield content
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        if mode == "validate":
            await service.validate(interrupted(), expected_sha256=sha256(content).hexdigest())
        else:
            await service.apply(interrupted(), expected_sha256=sha256(content).hexdigest(), strategy="merge")
    assert not list(tmp_path.iterdir())
    assert target.items == {}


async def test_validation_detects_duplicate_at_end_of_large_stream() -> None:
    target = FakeService()
    service = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))

    def line(number: int) -> bytes:
        item = PortableItem(uuid=UUID(int=number + 1), name="test")
        return (b'{"type":"item","schema_version":"1.0","data":'
                + item.model_dump_json().encode() + b"}\n")

    async def stream() -> AsyncIterator[bytes]:
        for number in range(10_000):
            yield line(number)
        yield line(0)

    with pytest.raises(PortabilityValidationError) as error:
        await service.validate(stream(), expected_sha256="0" * 64)
    assert error.value.code == "duplicate_uuid"
    assert target.items == {}


@pytest.mark.parametrize("existing", [False, True])
async def test_import_rejects_an_unpersisted_change(existing: bool) -> None:
    class SilentFailureService(FakeService):
        async def create(self, entity: PortableItem) -> PortableItem:
            return entity

        async def update(self, entity: PortableItem) -> PortableItem:
            return entity

    source = FakeService()
    target = SilentFailureService()
    item = PortableItem(uuid=UUID(int=86), name="imported")
    source.items[item.uuid] = item
    if existing:
        target.items[item.uuid] = item.model_copy(update={"name": "old"})
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])

    with pytest.raises(PortabilityValidationError) as error:
        await importer.apply(_lines(content), expected_sha256=sha256(content).hexdigest(),
                             strategy="merge")

    assert error.value.code == "persisted_mismatch"


async def test_export_streams_without_loading_all() -> None:
    source = FakeService()
    for number in range(250):
        item = PortableItem(uuid=UUID(int=number + 1), name=f"item-{number}")
        source.items[item.uuid] = item
    exporter = ShoppingPortabilityService((EntityBinding(
        "item", PortableItem, source, source.stream_portability, source.count_portability
    ),))

    assert await exporter.object_count() == 250
    stream = exporter.export_lines()
    first = await anext(stream)
    assert b'"name":"item-0"' in first
    assert source.streamed == 1
    remaining = [line async for line in stream]
    assert len(remaining) == 249
    assert source.streamed == 250


async def test_export_fails_if_object_count_changes() -> None:
    source = FakeService()
    for number in range(101):
        item = PortableItem(uuid=UUID(int=number + 1), name=f"item-{number}")
        source.items[item.uuid] = item
    exporter = ShoppingPortabilityService((EntityBinding(
        "item", PortableItem, source, source.stream_portability, source.count_portability
    ),))
    stream = exporter.export_lines(expected_count=102)
    with pytest.raises(PortabilityValidationError, match="changé"):
        _ = [line async for line in stream]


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


async def test_portability_http_contract_verifies_before_writing() -> None:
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
    app = FastAPI()
    app.include_router(PortabilityRouter(importer).router)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        exported = await client.get("/v1/portability/export")
        unsupported = await client.post(
            f"/v1/portability/imports/{uuid4()}/dry-run",
            content=content,
            headers={
                "Content-Type": "text/plain",
                "X-Rekipe-Content-Sha256": digest,
            },
        )
        altered = await client.post(
            f"/v1/portability/imports/{uuid4()}/apply",
            content=content,
            headers={
                "Content-Type": "application/x-ndjson",
                "X-Rekipe-Content-Sha256": "0" * 64,
                "X-Rekipe-Collision-Strategy": "merge",
            },
        )
        assert target.items == {}
        dry_run = await client.post(
            f"/v1/portability/imports/{uuid4()}/dry-run",
            content=content,
            headers={
                "Content-Type": "application/x-ndjson",
                "X-Rekipe-Content-Sha256": digest,
            },
        )
        applied = await client.post(
            f"/v1/portability/imports/{uuid4()}/apply",
            content=content,
            headers={
                "Content-Type": "application/x-ndjson",
                "X-Rekipe-Content-Sha256": digest,
                "X-Rekipe-Collision-Strategy": "merge",
            },
        )

    assert exported.status_code == 200
    assert exported.headers["X-Rekipe-Object-Count"] == "0"
    assert unsupported.status_code == 415
    assert altered.status_code == 422
    assert target.items == {item.uuid: item}
    assert dry_run.json()["writes_performed"] is False
    assert applied.json()["created"] == 1


async def test_collision_strategies_and_invalid_streams_fail_closed() -> None:
    target = FakeService()
    current = PortableItem(
        uuid=UUID("019b2e68-0000-7000-8000-000000000086"),
        name="current",
    )
    imported = current.model_copy(update={"name": "imported"})
    target.items[current.uuid] = current
    service = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = (
        b'{"type":"item","schema_version":"1.0","data":'
        + imported.model_dump_json().encode()
        + b"}\n"
    )
    digest = sha256(content).hexdigest()

    report = await service.validate(_lines(content), expected_sha256=digest)
    with pytest.raises(PortabilityValidationError, match="Collision"):
        await service.apply(_lines(content), expected_sha256=digest, strategy="reject")
    with pytest.raises(PortabilityValidationError, match="pas vide"):
        await service.apply(
            _lines(content),
            expected_sha256=digest,
            strategy="replace_empty_tenant",
        )
    with pytest.raises(PortabilityValidationError, match="Stratégie"):
        await service.apply(_lines(content), expected_sha256=digest, strategy="unknown")
    with pytest.raises(PortabilityValidationError, match="incompatible"):
        await service.validate(
            _lines(b"{}\n"), expected_sha256=sha256(b"{}\n").hexdigest()
        )
    duplicated = content + content
    with pytest.raises(PortabilityValidationError, match="dupliqué"):
        await service.validate(
            _lines(duplicated),
            expected_sha256=sha256(duplicated).hexdigest(),
        )
    merged = await service.apply(
        _lines(content), expected_sha256=digest, strategy="merge"
    )

    assert report["collisions"] == [{"type": "item", "uuid": str(current.uuid)}]
    assert merged["updated"] == 1
    assert target.items[current.uuid].name == "imported"


async def test_dry_run_counts_creations_updates_and_unchanged_without_writes() -> None:
    source, target = FakeService(), FakeService()
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    created = PortableItem(uuid=UUID(int=101), name="new")
    updated = PortableItem(uuid=UUID(int=102), name="updated")
    unchanged = PortableItem(uuid=UUID(int=103), name="same")
    source.items.update({item.uuid: item for item in (created, updated, unchanged)})
    target.items[updated.uuid] = updated.model_copy(update={"name": "old"})
    target.items[unchanged.uuid] = unchanged
    before = dict(target.items)
    content = b"".join([line async for line in exporter.export_lines()])
    digest = sha256(content).hexdigest()

    report = await importer.validate(_lines(content), expected_sha256=digest)
    assert report["planned"] == {"create": 1, "update": 1, "unchanged": 1}
    assert target.items == before
    target.items[updated.uuid] = target.items[updated.uuid].model_copy(update={"version": 2})
    changed = await importer.validate(_lines(content), expected_sha256=digest)
    assert changed["planned"] == report["planned"]
    assert changed["target_state_sha256"] != report["target_state_sha256"]
    target.items[updated.uuid] = before[updated.uuid]
    result = await importer.apply(_lines(content), expected_sha256=digest, strategy="merge")
    assert (result["created"], result["updated"], result["unchanged"]) == (1, 1, 1)
    replay = await importer.validate(_lines(content), expected_sha256=digest)
    assert replay["planned"] == {"create": 0, "update": 0, "unchanged": 3}


@pytest.mark.parametrize("state,ready", [("empty", True), ("partial", True), ("foreign", False), ("changed", False)])
async def test_empty_import_preview_detects_existing_target_data(state: str, ready: bool) -> None:
    source, target = FakeService(), FakeService()
    first = PortableItem(uuid=UUID(int=101), name="premier")
    second = PortableItem(uuid=UUID(int=102), name="second")
    source.items.update({first.uuid: first, second.uuid: second})
    if state == "partial":
        target.items[first.uuid] = first
    elif state == "foreign":
        foreign = PortableItem(uuid=UUID(int=103), name="autre")
        target.items[foreign.uuid] = foreign
    elif state == "changed":
        target.items[first.uuid] = first.model_copy(update={"name": "modifié"})
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])
    original = dict(target.items)

    report = await importer.validate(_lines(content), expected_sha256=sha256(content).hexdigest())

    assert report["empty_import_ready"] is ready
    assert report["target_counts"] == {"item": len(original)}
    assert target.items == original


@pytest.mark.parametrize("count", [0, 100, 101, 250])
async def test_collision_report_is_bounded_and_complete(count: int) -> None:
    source, target = FakeService(), FakeService()
    for number in range(count):
        item = PortableItem(uuid=UUID(int=number + 1), name=f"new-{number}")
        source.items[item.uuid] = item
        target.items[item.uuid] = item.model_copy(update={"name": f"old-{number}"})
    exporter = ShoppingPortabilityService((EntityBinding("item", PortableItem, source),))
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))
    content = b"".join([line async for line in exporter.export_lines()])
    before = dict(target.items)
    report = await importer.validate(_lines(content), expected_sha256=sha256(content).hexdigest())
    assert report["collision_count"] == report["planned"]["update"] == count
    assert len(report["collisions"]) == min(count, 100)
    assert report["collisions_truncated"] is (count > 100)
    assert bool(report["warnings"]) is (count > 100)
    assert target.items == before
    if count > 100:
        last = UUID(int=count)
        target.items[last] = target.items[last].model_copy(update={"version": 2})
        changed = await importer.validate(_lines(content), expected_sha256=sha256(content).hexdigest())
        assert changed["target_state_sha256"] != report["target_state_sha256"]


async def test_ten_thousand_collisions_do_not_accumulate_in_python_memory() -> None:
    import tracemalloc
    target = FakeService()
    count = 10_000
    for number in range(count):
        item = PortableItem(uuid=UUID(int=number + 1), name="old")
        target.items[item.uuid] = item
    importer = ShoppingPortabilityService((EntityBinding("item", PortableItem, target),))

    def line(number: int) -> bytes:
        item = PortableItem(uuid=UUID(int=number + 1), name="new")
        return (b'{"type":"item","schema_version":"1.0","data":'
                + item.model_dump_json().encode() + b"}\n")

    digest = sha256()
    for number in range(count):
        digest.update(line(number))

    async def stream() -> AsyncIterator[bytes]:
        for number in range(count):
            yield line(number)

    tracemalloc.start()
    try:
        report = await importer.validate(stream(), expected_sha256=digest.hexdigest())
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert report["collision_count"] == count and len(report["collisions"]) == 100
    assert report["collisions_truncated"] is True
    assert peak < 8 * 1024 * 1024
