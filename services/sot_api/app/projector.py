"""Pure, idempotent application of attribute-level records onto an entity.

Every field remembers the (occurred_at, sequence) that last wrote it, so live
events, retries, out-of-order delivery and backfills can all be replayed safely:
a record is applied only if it is newer than what is already stored.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from pydantic import TypeAdapter, ValidationError

from .models import MODELS

ENTITY_PATH = "$entity"


@dataclass
class Entity:
    id: str
    entity_type: str
    client_id: str
    household_id: str | None = None
    section: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    field_versions: dict[str, list] = field(default_factory=dict)
    created_version: list | None = None
    deleted_version: list | None = None

    @property
    def deleted(self) -> bool:
        return self.deleted_version is not None


def version_of(occurred_at: datetime, sequence: int) -> list:
    """Sortable, JSON-friendly version: fixed-width UTC timestamp, then sequence."""
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    return [occurred_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"), sequence]


def apply_entity_op(entity: Entity, op: str, version: list) -> str | None:
    """Apply a CREATE/DELETE marker. Returns 'created', 'deleted' or None."""
    if op == "DELETE":
        newer_than_create = entity.created_version is None or version > entity.created_version
        newer_than_delete = entity.deleted_version is None or version > entity.deleted_version
        if newer_than_create and newer_than_delete:
            entity.deleted_version = version
            return "deleted"
    elif op == "CREATE":
        if entity.created_version is None or version > entity.created_version:
            if entity.deleted_version is not None:
                if version <= entity.deleted_version:
                    return None
                entity.deleted_version = None
            entity.created_version = version
            return "created"
    return None


def apply_field(entity: Entity, name: str, value: Any, version: list) -> tuple[str, str | None]:
    """Returns (outcome, error) where outcome is applied/stale/deleted/rejected."""
    if entity.deleted:
        return "deleted", None
    current = entity.field_versions.get(name)
    if current is not None and version <= current:
        return "stale", None
    annotation = MODELS[entity.entity_type].model_fields[name].annotation
    adapter = TypeAdapter(annotation)
    try:
        clean = adapter.dump_python(adapter.validate_python(value), mode="json")
    except ValidationError as exc:
        return "rejected", exc.errors()[0]["msg"]
    entity.data[name] = clean
    entity.field_versions[name] = version
    return "applied", None
