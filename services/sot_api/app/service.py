"""Turns a batch of MGP attribute records into entity changes."""

from collections import Counter
from collections.abc import Callable
from typing import Any

from .mappings import MAPPINGS
from .projector import ENTITY_PATH, Entity, apply_entity_op, apply_field, version_of
from .schemas import AttributeRecord

# load(entity_type, record) -> Entity (new or existing)
Loader = Callable[[str, AttributeRecord], Entity]


def _targets(record: AttributeRecord, fields: dict[str, str]) -> list[tuple[str, Any]]:
    if record.attribute_path in fields:
        return [(fields[record.attribute_path], record.value)]
    if record.value is None:
        # A whole object was cleared (contribution = null): clear its mapped children.
        prefix = record.attribute_path + "."
        return [(name, None) for path, name in fields.items() if path.startswith(prefix)]
    return []


def apply_records(records: list[AttributeRecord], load: Loader) -> tuple[dict, list[Entity]]:
    counts: Counter = Counter()
    errors: list[dict] = []
    touched: dict[tuple[str, str], Entity] = {}
    changed: set[tuple[str, str]] = set()

    for record in records:
        if record.section not in MAPPINGS:
            counts["ignored"] += 1
            continue
        entity_type, fields = MAPPINGS[record.section]
        is_marker = record.attribute_path == ENTITY_PATH
        targets = [] if is_marker else _targets(record, fields)
        if is_marker and record.value == "UPDATE":
            continue
        if not is_marker and not targets:
            counts["ignored"] += 1
            continue

        key = (entity_type, record.entity_id)
        if key not in touched:
            touched[key] = load(entity_type, record)
        entity = touched[key]
        version = version_of(record.occurred_at, record.sequence)

        if is_marker:
            outcome = apply_entity_op(entity, record.value, version)
            if outcome:
                counts[f"entities_{outcome}"] += 1
                changed.add(key)
            continue

        for name, value in targets:
            outcome, error = apply_field(entity, name, value, version)
            counts[outcome] += 1
            if outcome == "applied":
                changed.add(key)
            if error:
                errors.append({"entity_id": record.entity_id, "field": name, "value": value, "error": error})

    summary = {
        name: counts[name]
        for name in ("applied", "stale", "deleted", "rejected", "ignored", "entities_created", "entities_deleted")
    }
    summary["errors"] = errors[:20]
    return summary, [touched[k] for k in touched if k in changed]
