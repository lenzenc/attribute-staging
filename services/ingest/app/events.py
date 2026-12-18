"""The MGP event envelope and how it flattens into attribute-level rows."""

import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

ENTITY_PATH = "$entity"
SAFE_ID = r"^[A-Za-z0-9_\-]{1,128}$"
SAFE_SECTION = r"^[A-Za-z0-9_.]{1,128}$"


class Event(BaseModel):
    eventId: str = Field(pattern=SAFE_ID)
    eventType: Literal["CREATE", "UPDATE", "DELETE"]
    occurredAt: datetime
    sequence: int = Field(ge=0)
    householdId: str
    clientId: str
    section: str = Field(pattern=SAFE_SECTION)
    entityId: str
    data: dict[str, Any] = Field(default_factory=dict)


def timestamp(value: datetime) -> str:
    """Fixed-width UTC string, so lexicographic order is chronological order."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def flatten(data: dict[str, Any], prefix: str = ""):
    """Nested objects become dot paths. Arrays stay whole. Explicit nulls are kept."""
    for name, value in data.items():
        path = f"{prefix}{name}"
        if isinstance(value, dict) and value:
            yield from flatten(value, path + ".")
        else:
            yield path, value


def value_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def rows(event: Event) -> list[dict]:
    """One row per changed attribute, plus a '$entity' row recording the operation."""
    base = {
        "event_id": event.eventId,
        "event_type": event.eventType,
        "occurred_at": timestamp(event.occurredAt),
        "sequence": event.sequence,
        "household_id": event.householdId,
        "client_id": event.clientId,
        "section": event.section,
        "entity_id": event.entityId,
    }
    attributes = [(ENTITY_PATH, event.eventType)]
    if event.eventType != "DELETE":
        attributes += list(flatten(event.data))
    return [
        {**base, "attribute_path": path, "value_json": json.dumps(value), "value_type": value_type(value)}
        for path, value in attributes
    ]


def to_record(row: dict) -> dict:
    """Silver row -> the attribute record the SoT API accepts."""
    keys = ("section", "entity_id", "client_id", "household_id", "attribute_path", "occurred_at", "sequence")
    return {**{k: row[k] for k in keys}, "value": json.loads(row["value_json"])}
