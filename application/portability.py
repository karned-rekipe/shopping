from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError


MAX_COLLISION_SAMPLES = 100


class EntityService(Protocol):
    async def find_all(self) -> list[Any]: ...

    async def read(self, uuid: Any) -> Any | None: ...

    async def create(self, entity: Any) -> Any: ...

    async def update(self, entity: Any) -> Any: ...


@dataclass(frozen=True, slots=True)
class EntityBinding:
    name: str
    model: type[BaseModel]
    service: EntityService
    stream: Callable[[], AsyncIterator[Any]] | None = None
    count: Callable[[], Awaitable[int]] | None = None


class PortabilityValidationError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ShoppingPortabilityService:
    schema_version = "1.0"

    def __init__(self, bindings: tuple[EntityBinding, ...]) -> None:
        self.bindings = bindings
        self._by_name = {binding.name: binding for binding in bindings}

    async def export_lines(self, expected_count: int | None = None) -> AsyncIterator[bytes]:
        exported = 0
        for binding in self.bindings:
            async for entity in self._entities(binding):
                envelope = {
                    "type": binding.name,
                    "schema_version": self.schema_version,
                    "data": entity.model_dump(
                        mode="json", exclude_computed_fields=True
                    ),
                }
                yield json.dumps(
                    envelope, ensure_ascii=False, separators=(",", ":")
                ).encode() + b"\n"
                exported += 1
        if expected_count is not None and exported != expected_count:
            raise PortabilityValidationError(
                "export_changed", "Le nombre d'objets a changé pendant l'export"
            )

    async def object_count(self) -> int:
        count = 0
        for binding in self.bindings:
            count += await self._count(binding)
        return count

    @staticmethod
    async def _entities(binding: EntityBinding) -> AsyncIterator[Any]:
        if binding.stream is not None:
            async for entity in binding.stream():
                yield entity
        else:
            for entity in await binding.service.find_all():
                yield entity

    @staticmethod
    async def _count(binding: EntityBinding) -> int:
        if binding.count is not None:
            return await binding.count()
        return len(await binding.service.find_all())

    async def validate(
        self,
        lines: AsyncIterator[bytes],
        *,
        expected_sha256: str,
    ) -> dict[str, Any]:
        digest = hashlib.sha256()
        counts = {binding.name: 0 for binding in self.bindings}
        planned = {"create": 0, "update": 0, "unchanged": 0}
        identical = {binding.name: 0 for binding in self.bindings}
        target_state = hashlib.sha256()
        collisions: list[dict[str, str]] = []
        with _SeenIdentifiers() as seen:
            async for raw_line in lines:
                digest.update(raw_line)
                binding, entity = self._parse_line(raw_line)
                key = (binding.name, str(entity.uuid))
                if not seen.add(*key):
                    raise PortabilityValidationError(
                        "duplicate_uuid", f"UUID dupliqué : {key}"
                    )
                counts[binding.name] += 1
                existing = await binding.service.read(entity.uuid)
                version = None if existing is None else getattr(existing, "version", None)
                if existing is not None and (type(version) is not int or version < 1):
                    raise PortabilityValidationError(
                        "target_version_invalid", "Version de la donnée cible invalide"
                    )
                target_state.update(json.dumps(
                    [binding.name, str(entity.uuid), version],
                    ensure_ascii=True, separators=(",", ":"),
                ).encode() + b"\n")
                if existing is None:
                    planned["create"] += 1
                elif _same_entity(existing, entity):
                    planned["unchanged"] += 1
                    identical[binding.name] += 1
                else:
                    planned["update"] += 1
                    if len(collisions) < MAX_COLLISION_SAMPLES:
                        collisions.append({"type": binding.name, "uuid": str(entity.uuid)})
        if digest.hexdigest() != expected_sha256:
            raise PortabilityValidationError(
                "content_checksum_invalid", "Checksum invalide"
            )
        target_counts = {binding.name: await self._count(binding) for binding in self.bindings}
        empty_import_ready = all(
            target_counts[binding.name] == identical[binding.name] for binding in self.bindings
        )
        return {
            "valid": True,
            "writes_performed": False,
            "object_count": sum(counts.values()),
            "counts": counts,
            "target_counts": target_counts,
            "empty_import_ready": empty_import_ready,
            "planned": planned,
            "target_state_sha256": target_state.hexdigest(),
            "collisions": collisions,
            "collision_count": planned["update"],
            "collisions_truncated": planned["update"] > len(collisions),
            "warnings": (["La liste des conflits est limitée aux 100 premiers éléments."]
                         if planned["update"] > len(collisions) else []),
        }

    async def apply(
        self,
        lines: AsyncIterator[bytes] | None,
        *,
        expected_sha256: str,
        strategy: str,
        source_path: Path | None = None,
    ) -> dict[str, Any]:
        if strategy not in {"reject", "merge", "replace_empty_tenant"}:
            raise PortabilityValidationError(
                "collision_strategy_invalid", "Stratégie invalide"
            )
        if (lines is None) == (source_path is None):
            raise ValueError("Exactly one input source is required")
        result = {"created": 0, "updated": 0, "unchanged": 0}
        with source_path.open("rb") if source_path else tempfile.TemporaryFile() as spool:
            await self._index_source(lines, source_path, spool, expected_sha256)
            if strategy == "replace_empty_tenant":
                await self._require_empty_or_replay(spool)
            spool.seek(0)
            for raw_line in spool:
                binding, entity = self._parse_line(raw_line)
                current = await binding.service.read(entity.uuid)
                if current is None:
                    await binding.service.create(entity)
                    await self._verify_persisted(binding, entity)
                    result["created"] += 1
                elif _same_entity(current, entity):
                    result["unchanged"] += 1
                elif strategy == "merge":
                    imported = entity.model_copy(update={"version": current.version})
                    await binding.service.update(imported)
                    await self._verify_persisted(binding, entity)
                    result["updated"] += 1
                else:
                    raise PortabilityValidationError(
                        "uuid_collision", f"Collision {binding.name}:{entity.uuid}",
                    )
        return {**result, "verified": True, "idempotent": True}

    async def _index_source(
        self, lines: AsyncIterator[bytes] | None, source_path: Path | None,
        spool: Any, expected_sha256: str,
    ) -> None:
        digest = hashlib.sha256()
        source = _file_lines(spool) if source_path else lines
        assert source is not None
        with _SeenIdentifiers() as seen:
            async for raw_line in source:
                digest.update(raw_line)
                binding, entity = self._parse_line(raw_line)
                if not seen.add(binding.name, str(entity.uuid)):
                    raise PortabilityValidationError("duplicate_uuid", "UUID dupliqué")
                if source_path is None:
                    spool.write(raw_line)
        if digest.hexdigest() != expected_sha256:
            raise PortabilityValidationError("content_checksum_invalid", "Checksum invalide")

    async def _require_empty_or_replay(self, spool: Any) -> None:
        counts = {binding.name: await self._count(binding) for binding in self.bindings}
        matched = dict.fromkeys(counts, 0)
        spool.seek(0)
        for raw_line in spool:
            binding, entity = self._parse_line(raw_line)
            if not counts[binding.name]:
                continue
            current = await binding.service.read(entity.uuid)
            if current is None:
                continue
            if not _same_entity(current, entity):
                raise PortabilityValidationError("tenant_not_empty", "Le tenant cible n'est pas vide")
            matched[binding.name] += 1
        for binding in self.bindings:
            if matched[binding.name] != counts[binding.name] or await self._count(binding) != counts[binding.name]:
                raise PortabilityValidationError("tenant_not_empty", "Le tenant cible n'est pas vide")

    @staticmethod
    async def _verify_persisted(binding: EntityBinding, entity: Any) -> None:
        persisted = await binding.service.read(entity.uuid)
        if persisted is None or not _same_entity(persisted, entity):
            raise PortabilityValidationError(
                "persisted_mismatch",
                f"Objet importé non vérifié : {binding.name}:{entity.uuid}",
            )

    def _parse_line(self, raw_line: bytes) -> tuple[EntityBinding, Any]:
        try:
            payload = json.loads(raw_line)
            if not isinstance(payload, Mapping):
                raise TypeError
            if payload.get("schema_version") != self.schema_version:
                raise PortabilityValidationError(
                    "schema_incompatible", "Version incompatible"
                )
            binding = self._by_name[str(payload["type"])]
            return binding, binding.model.model_validate(payload["data"])
        except PortabilityValidationError:
            raise
        except (
            KeyError,
            TypeError,
            ValueError,
            ValidationError,
            json.JSONDecodeError,
        ) as exc:
            raise PortabilityValidationError(
                "invalid_ndjson",
                "Flux Shopping invalide",
            ) from exc


class _SeenIdentifiers:
    """Use a private on-disk index so duplicate detection does not grow in RAM."""

    def __enter__(self) -> _SeenIdentifiers:
        self._directory = tempfile.TemporaryDirectory(prefix="shopping-portability-index-")
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(Path(self._directory.name) / "seen.sqlite")
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("CREATE TABLE seen (kind TEXT, identifier TEXT, PRIMARY KEY(kind, identifier))")
        except BaseException:
            if connection is not None:
                connection.close()
            self._directory.cleanup()
            raise
        assert connection is not None
        self._connection = connection
        return self

    def add(self, kind: str, identifier: str) -> bool:
        cursor = self._connection.execute(
            "INSERT OR IGNORE INTO seen VALUES (?, ?)", (kind, identifier),
        )
        return cursor.rowcount == 1

    def __exit__(self, *_: object) -> None:
        try:
            self._connection.close()
        finally:
            self._directory.cleanup()


async def _file_lines(source: Any) -> AsyncIterator[bytes]:
    while line := source.readline():
        yield line


def _same_entity(left: BaseModel, right: BaseModel) -> bool:
    ignored = {"version", "created_at", "updated_at"}
    return left.model_dump(
        mode="json", exclude=ignored, exclude_computed_fields=True
    ) == right.model_dump(
        mode="json",
        exclude=ignored,
        exclude_computed_fields=True,
    )
