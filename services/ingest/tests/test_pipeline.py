import json
from datetime import datetime, timedelta, timezone

import pytest

from app.events import Event, flatten, rows
from app.pipeline import Pipeline, COUNTERS
from app.silver import SilverWriter
from app.store import LocalStore
from app import query

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECTION = "Assets.InvestmentAccount"


class FakeSot:
    def __init__(self):
        self.calls, self.down = [], False

    def supported(self):
        return [{"section": SECTION, "attribute_path": p, "field": p} for p in ("totalValue", "contribution.annualAmount")]

    def apply(self, records, dry_run=False):
        if self.down:
            raise ConnectionError("down")
        self.calls.append((records, dry_run))
        return {**{name: 0 for name in COUNTERS}, "applied": len(records), "errors": []}


@pytest.fixture
def pipe(tmp_path):
    store = LocalStore(tmp_path)
    return Pipeline(store, SilverWriter(store), FakeSot())


def send(pipe, event_id, kind, data=None, minute=0, entity="A1"):
    body = dict(
        eventId=event_id, eventType=kind, occurredAt=(T0 + timedelta(minutes=minute)).isoformat(),
        sequence=minute, householdId="H1", clientId="C1", section=SECTION, entityId=entity, data=data or {},
    )
    return pipe.ingest(Event(**body), json.dumps(body).encode())


def latest(pipe, *paths):
    pipe.silver.flush()
    found = query.latest_values(pipe.store, SECTION, list(paths))
    return {(r["entity_id"], r["attribute_path"]): json.loads(r["value_json"]) for r in found}


def test_flatten_keeps_arrays_and_nulls():
    assert dict(flatten({"a": {"b": 1, "c": None}, "h": [{"x": 1}], "e": {}})) == {
        "a.b": 1, "a.c": None, "h": [{"x": 1}], "e": {}
    }


def test_delete_has_only_the_entity_row():
    event = Event(eventId="e", eventType="DELETE", occurredAt=T0, sequence=0, householdId="H", clientId="C",
                  section=SECTION, entityId="A", data={"x": 1})
    assert [r["attribute_path"] for r in rows(event)] == ["$entity"]


def test_duplicate_events_are_archived_once(pipe):
    assert send(pipe, "e1", "CREATE", {"totalValue": 1})["status"] == "archived"
    assert send(pipe, "e1", "CREATE", {"totalValue": 1})["status"] == "duplicate"
    assert len(pipe.store.list("raw/")) == 1
    assert len(pipe.sot.calls) == 1


def test_latest_value_wins_regardless_of_arrival_order(pipe):
    send(pipe, "e2", "UPDATE", {"totalValue": 200}, minute=5)
    send(pipe, "e1", "CREATE", {"totalValue": 100, "costBasis": 7}, minute=1)
    assert latest(pipe, "totalValue", "costBasis") == {("A1", "totalValue"): 200, ("A1", "costBasis"): 7}


def test_deleted_entities_are_excluded(pipe):
    send(pipe, "e1", "CREATE", {"totalValue": 1})
    send(pipe, "e2", "DELETE", minute=2)
    send(pipe, "e3", "CREATE", {"totalValue": 3}, entity="A2")
    assert latest(pipe, "totalValue") == {("A2", "totalValue"): 3}


def test_cleared_parent_object_clears_children(pipe):
    send(pipe, "e1", "CREATE", {"contribution": {"annualAmount": 500}})
    send(pipe, "e2", "UPDATE", {"contribution": None}, minute=1)
    assert latest(pipe, "contribution.annualAmount") == {("A1", "contribution.annualAmount"): None}


def test_failed_forward_is_retried(pipe):
    pipe.sot.down = True
    assert send(pipe, "e1", "CREATE", {"totalValue": 1})["forwarded"] is False
    pipe.sot.down = False
    assert pipe.retry_pending(min_age_seconds=0) == 1
    assert pipe.store.list("pending/") == []


def test_silver_is_rebuilt_from_raw_after_a_crash(pipe):
    send(pipe, "e1", "CREATE", {"totalValue": 1})
    pipe.silver = SilverWriter(pipe.store)  # buffer lost before flushing
    assert pipe.recover_silver() == 1
    assert pipe.recover_silver() == 0
    assert latest(pipe, "totalValue") == {("A1", "totalValue"): 1}


def test_catalog_marks_unsupported_attributes(pipe):
    send(pipe, "e1", "CREATE", {"totalValue": 1, "riskProfile": "Moderate"})
    found = {r["attribute_path"]: r["supported"] for r in pipe.catalog()}
    assert found == {"riskProfile": False, "totalValue": True}


def test_backfill_refuses_unsupported_paths(pipe):
    with pytest.raises(ValueError):
        pipe.backfill(SECTION, ["riskProfile"], dry_run=True)


def test_backfill_sends_latest_values(pipe):
    send(pipe, "e1", "CREATE", {"totalValue": 1})
    send(pipe, "e2", "UPDATE", {"totalValue": 2}, minute=1)
    out = pipe.backfill(SECTION, ["totalValue"], dry_run=True)
    assert out["found"] == 1
    records, dry_run = pipe.sot.calls[-1]
    assert dry_run and records[0]["value"] == 2


def test_one_failing_event_does_not_block_the_retry_queue(pipe):
    pipe.sot.down = True
    send(pipe, "bad", "CREATE", {"totalValue": 1})
    send(pipe, "good", "CREATE", {"totalValue": 2}, entity="A2")
    pipe.sot.down = False
    apply = pipe.sot.apply

    def reject_a1(records, dry_run=False):
        if records[0]["entity_id"] == "A1":
            raise ConnectionError("boom")
        return apply(records, dry_run)

    pipe.sot.apply = reject_a1
    assert pipe.retry_pending(min_age_seconds=0) == 1
    assert [key for key, _ in pipe.store.list("pending/")] == ["pending/bad"]
