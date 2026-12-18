from datetime import datetime, timedelta, timezone

from app.mappings import supported_attributes
from app.projector import Entity
from app.schemas import AttributeRecord
from app.service import apply_records

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECTION = "Assets.InvestmentAccount"


class Store:
    def __init__(self):
        self.entities: dict[str, Entity] = {}

    def load(self, table, r):
        return self.entities.setdefault(
            r.entity_id, Entity(id=r.entity_id, entity_type=table, client_id=r.client_id, section=r.section)
        )

    def apply(self, *records):
        return apply_records(list(records), self.load)[0]


def rec(path, value, minute=0, seq=0, section=SECTION):
    return AttributeRecord(
        section=section, entity_id="A1", client_id="C1", attribute_path=path, value=value,
        occurred_at=T0 + timedelta(minutes=minute), sequence=seq,
    )


def test_supported_applied_and_unsupported_ignored():
    s = Store()
    out = s.apply(rec("$entity", "CREATE"), rec("totalValue", 100), rec("somethingNew", 5))
    assert (out["applied"], out["ignored"]) == (1, 1)
    assert s.entities["A1"].data == {"market_value": 100.0}


def test_replay_and_older_records_are_noops():
    s = Store()
    s.apply(rec("totalValue", 100, minute=5))
    assert s.apply(rec("totalValue", 100, minute=5))["stale"] == 1
    assert s.apply(rec("totalValue", 1, minute=1))["stale"] == 1
    assert s.entities["A1"].data["market_value"] == 100.0


def test_older_value_still_fills_a_field_never_written():
    s = Store()
    s.apply(rec("totalValue", 100, minute=5))
    assert s.apply(rec("owner", "Client", minute=1))["applied"] == 1


def test_sequence_breaks_timestamp_ties():
    s = Store()
    s.apply(rec("totalValue", 100, seq=1))
    s.apply(rec("totalValue", 200, seq=2))
    assert s.entities["A1"].data["market_value"] == 200.0


def test_delete_wins_over_older_and_later_updates():
    s = Store()
    s.apply(rec("$entity", "CREATE"), rec("totalValue", 100))
    s.apply(rec("$entity", "DELETE", minute=10))
    assert s.entities["A1"].deleted
    assert s.apply(rec("totalValue", 5, minute=4))["deleted"] == 1


def test_late_delete_does_not_remove_a_newer_create():
    s = Store()
    s.apply(rec("$entity", "CREATE", minute=10))
    s.apply(rec("$entity", "DELETE", minute=1))
    assert not s.entities["A1"].deleted


def test_invalid_value_is_rejected_without_failing_the_batch():
    s = Store()
    out = s.apply(rec("totalValue", "lots"), rec("owner", "Client"))
    assert (out["rejected"], out["applied"]) == (1, 1)


def test_null_clears_a_value():
    s = Store()
    s.apply(rec("totalValue", 100))
    s.apply(rec("totalValue", None, minute=1))
    assert s.entities["A1"].data["market_value"] is None


def test_unsupported_only_records_do_not_create_entities():
    s = Store()
    s.apply(rec("$entity", "UPDATE"), rec("somethingNew", 1))
    assert s.entities == {}


def test_every_mapping_is_listed():
    assert all(a["field"] for a in supported_attributes())
