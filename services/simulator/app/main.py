"""Stands in for Money Guide Pro: keeps its own entities and pushes change events."""

import os
import random
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import count
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from .scenarios import build
from .sections import MUTABLE, SECTIONS

INGEST_URL = os.environ.get("INGEST_URL", "http://localhost:8000")

app = FastAPI(title="MGP Simulator")
entities: dict[str, dict] = {}
sequence = count(int(time.time() * 1000))
lock = threading.RLock()
last_event: dict | None = None


def send(event: dict) -> dict:
    global last_event
    try:
        response = httpx.post(f"{INGEST_URL}/webhooks/mgp", json=event, timeout=30).raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"ingest rejected or unavailable: {exc}")
    last_event = event
    return response.json()


def emit(kind: str, entity: dict, data: dict, occurred_at: datetime | None = None, event_id: str | None = None) -> dict:
    event = {
        "eventId": event_id or uuid.uuid4().hex,
        "eventType": kind,
        "occurredAt": (occurred_at or datetime.now(timezone.utc)).isoformat(),
        "sequence": next(sequence),
        "householdId": entity["householdId"],
        "clientId": entity["clientId"],
        "section": entity["section"],
        "entityId": entity["entityId"],
        "data": data,
    }
    return {"event": event, "result": send(event)}


def create(household: int, section: str) -> dict:
    entity = {
        "entityId": f"{section.split('.')[1][:3].upper()}-{uuid.uuid4().hex[:8]}",
        "section": section,
        "householdId": f"H-{household}",
        "clientId": f"C-{household}",
        "data": SECTIONS[section](),
    }
    out = emit("CREATE", entity, entity["data"])
    entities[entity["entityId"]] = entity
    return out


def require_entities() -> list[dict]:
    if not entities:
        raise HTTPException(409, "no entities yet: seed some households first")
    return list(entities.values())


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/entities")
def list_entities():
    return [
        {k: e[k] for k in ("entityId", "section", "clientId")} | {"description": e["data"].get("description")}
        for e in list(entities.values())
    ]


@app.get("/sections")
def sections():
    return list(SECTIONS)


class Seed(BaseModel):
    households: int = 3


@app.post("/simulate/seed")
def seed(body: Seed):
    with lock:
        first = 1001 + len({e["householdId"] for e in entities.values()})
        sent = 0
        for household in range(first, first + min(body.households, 50)):
            for section, how_many in (("Assets.InvestmentAccount", 2), ("Assets.OtherAsset", 1), ("Liabilities.Liability", 2)):
                for _ in range(how_many):
                    create(household, section)
                    sent += 1
    return {"sent": sent}


@app.post("/simulate/scenarios")
def scenarios():
    """Load a deterministic year of history that exercises every behaviour. Safe to run twice: event ids repeat."""
    with lock:
        if any(e["householdId"] == "H-2001" for e in entities.values()):
            raise HTTPException(409, "the demo data is already loaded; run `make reset` to start clean")
        plan = build()
        sent: dict[str, dict] = {}
        by_case: Counter = Counter()
        outcomes: Counter = Counter()
        # History first, then late and corrected events, then redeliveries; sequence follows send order.
        for spec in sorted(plan.specs, key=lambda s: (s.phase, s.at)):
            if spec.redeliver:
                result = send(sent[spec.redeliver])
            else:
                out = emit(spec.kind, spec.entity, spec.data, spec.at, spec.event_id)
                sent[spec.event_id], result = out["event"], out["result"]
            by_case[spec.case] += 1
            outcomes[result["status"]] += 1
        for entity in plan.surviving():
            entities[entity["entityId"]] = entity
    return {"sent": outcomes["archived"], "duplicates": outcomes["duplicate"], "by_case": dict(by_case)}


class Burst(BaseModel):
    count: int = 20


@app.post("/simulate/burst")
def burst(body: Burst):
    with lock:
        require_entities()
        total = min(body.count, 500)
        for _ in range(total):
            roll = random.random()
            if roll < 0.08 or not entities:
                create(1001 + random.randrange(3), random.choice(list(SECTIONS)))
                continue
            entity = random.choice(list(entities.values()))
            if roll < 0.13:
                emit("DELETE", entity, {})
                del entities[entity["entityId"]]
                continue
            fresh = SECTIONS[entity["section"]]()
            names = random.sample(MUTABLE[entity["section"]], random.randint(1, 3))
            changes = {n: fresh[n] for n in names if n in fresh}
            emit("UPDATE", entity, changes)
            entity["data"].update(changes)
    return {"sent": total}


class EntityUpdate(BaseModel):
    entityId: str
    attribute: str  # dot path, e.g. contribution.annualAmount; may be brand new
    value: Any = None


def nested(path: str, value: Any) -> dict:
    for name in reversed(path.split(".")):
        value = {name: value}
    return value


@app.post("/simulate/entity-update")
def entity_update(body: EntityUpdate):
    with lock:
        entity = entities.get(body.entityId)
        if not entity:
            raise HTTPException(404, "unknown entity")
        return emit("UPDATE", entity, nested(body.attribute, body.value))


class EntityCreate(BaseModel):
    household: int = 1001
    section: str


@app.post("/simulate/entity-create")
def entity_create(body: EntityCreate):
    """Send a CREATE for a new entity with generated attributes."""
    if body.section not in SECTIONS:
        raise HTTPException(422, f"unknown section: {body.section}")
    with lock:
        return create(body.household, body.section)


class EntityDelete(BaseModel):
    entityId: str


@app.post("/simulate/entity-delete")
def entity_delete(body: EntityDelete):
    """Send a DELETE. The entity is forgotten here, as MGP would."""
    with lock:
        entity = entities.get(body.entityId)
        if not entity:
            raise HTTPException(404, "unknown entity")
        out = emit("DELETE", entity, {})
        del entities[body.entityId]
        return out


@app.post("/simulate/duplicate")
def duplicate():
    """Redeliver the last event exactly as before."""
    if not last_event:
        raise HTTPException(409, "nothing sent yet")
    return {"event": last_event, "result": send(last_event)}


@app.post("/simulate/out-of-order")
def out_of_order():
    """Deliver a day-old value change late. It must not overwrite the newer value."""
    with lock:
        entity = random.choice(require_entities())
        name = {"Assets.InvestmentAccount": "totalValue", "Assets.OtherAsset": "currentValue",
                "Liabilities.Liability": "currentBalance"}[entity["section"]]
        return emit("UPDATE", entity, {name: 1.0}, datetime.now(timezone.utc) - timedelta(days=1))
