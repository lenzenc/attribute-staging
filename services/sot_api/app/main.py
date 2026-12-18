from contextlib import asynccontextmanager
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from fastapi import FastAPI, HTTPException

from . import db
from .mappings import supported_attributes
from .models import MODELS
from .projector import Entity, apply_field, version_of
from .schemas import AttributeRecord, AttributeUpdates
from .service import apply_records


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    yield
    db.pool.close()


app = FastAPI(title="Source of Truth API", lifespan=lifespan)


class EntityType(str, Enum):
    assets = "assets"
    liabilities = "liabilities"


def view(e: Entity) -> dict:
    return {
        "id": e.id,
        "client_id": e.client_id,
        "household_id": e.household_id,
        "section": e.section,
        "data": e.data,
    }


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/meta/supported-attributes")
def meta():
    return supported_attributes()


@app.post("/mgp/attribute-updates")
def attribute_updates(body: AttributeUpdates):
    """Single write path for both live MGP events and backfills."""
    with db.pool.connection() as conn:
        with conn.transaction(force_rollback=body.dry_run):

            def load(table: str, r: AttributeRecord) -> Entity:
                return db.lock(conn, table, r.entity_id, r.client_id, r.household_id, r.section)

            # Stable order so concurrent batches take row locks consistently.
            records = sorted(body.records, key=lambda r: r.entity_id)
            summary, changed = apply_records(records, load)
            for entity in changed:
                db.save(conn, entity)
    return {**summary, "dry_run": body.dry_run}


@app.get("/clients")
def clients():
    return db.clients()


@app.get("/clients/{client_id}/{entity_type}")
def client_entities(client_id: str, entity_type: EntityType):
    return [view(e) for e in db.by_client(entity_type.value, client_id)]


@app.get("/{entity_type}/{entity_id}")
def get_entity(entity_type: EntityType, entity_id: str):
    entity = db.get(entity_type.value, entity_id)
    if not entity:
        raise HTTPException(404, "not found")
    return view(entity)


@app.patch("/{entity_type}/{entity_id}")
def patch_entity(entity_type: EntityType, entity_id: str, changes: dict[str, Any]):
    """Manual correction. Versioned as 'now', so older MGP data cannot overwrite it."""
    table = entity_type.value
    unknown = set(changes) - set(MODELS[table].model_fields)
    if unknown:
        raise HTTPException(422, f"unsupported fields: {sorted(unknown)}")
    if not db.get(table, entity_id):
        raise HTTPException(404, "not found")
    version = version_of(datetime.now(timezone.utc), 0)
    with db.pool.connection() as conn, conn.transaction():
        entity = db.lock(conn, table, entity_id, "", None, "")
        for name, value in changes.items():
            outcome, error = apply_field(entity, name, value, version)
            if outcome == "rejected":
                raise HTTPException(422, f"{name}: {error}")
        db.save(conn, entity)
    return view(entity)
