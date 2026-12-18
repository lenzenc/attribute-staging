"""Ingest and backfill.

Guarantees:
- an event is acknowledged only after its raw payload is stored (bronze);
- a `pending/` marker exists until the SoT has accepted it, and is retried;
- silver rows lost from the in-memory buffer are rebuilt from bronze on startup.
"""

import json
import logging
import time
from collections import Counter

from . import query
from .events import Event, rows, timestamp, to_record

log = logging.getLogger("ingest")
COUNTERS = ("applied", "stale", "deleted", "rejected", "ignored", "entities_created", "entities_deleted")


class Pipeline:
    def __init__(self, store, silver, sot):
        self.store, self.silver, self.sot = store, silver, sot

    @staticmethod
    def raw_key(event: Event) -> str:
        day = timestamp(event.occurredAt)[:10]
        return f"raw/section={event.section}/dt={day}/{event.eventId}.json"

    def ingest(self, event: Event, payload: bytes) -> dict:
        key = self.raw_key(event)
        if self.store.exists(key):
            return {"status": "duplicate"}
        marker = f"pending/{event.eventId}"
        self.store.put(marker, key.encode())
        if not self.store.put_if_absent(key, payload):
            return {"status": "duplicate"}
        event_rows = rows(event)
        self.silver.add(event_rows)
        return {"status": "archived", "forwarded": self._forward(marker, event_rows)}

    def _forward(self, marker: str, event_rows: list[dict]) -> bool:
        try:
            result = self.sot.apply([to_record(r) for r in event_rows])
        except Exception as exc:  # SoT down or redeploying: keep the marker and retry
            log.warning("forward failed, will retry: %s", exc)
            return False
        if result.get("rejected"):
            log.warning("SoT rejected values: %s", result.get("errors"))
        self.store.delete(marker)
        return True

    def _load(self, key: str) -> Event:
        return Event.model_validate_json(self.store.get(key))

    def retry_pending(self, min_age_seconds: float = 10) -> int:
        forwarded = 0
        for marker, modified in sorted(self.store.list("pending/"), key=lambda m: m[1]):
            if time.time() - modified < min_age_seconds:
                continue  # probably still being handled by its request
            key = self.store.get(marker).decode()
            if not self.store.exists(key):
                self.store.delete(marker)  # never acknowledged, so MGP will resend it
                continue
            # Keep going on failure: one bad event must not block those behind it.
            forwarded += self._forward(marker, rows(self._load(key)))
        return forwarded

    def recover_silver(self) -> int:
        """Re-buffer any archived event that never made it into Parquet."""
        have = query.event_ids(self.store)
        missing = [
            key for key, _ in self.store.list("raw/")
            if key.rsplit("/", 1)[1].removesuffix(".json") not in have
        ]
        for key in missing:
            self.silver.add(rows(self._load(key)))
        self.silver.flush()
        return len(missing)

    def recent_events(self, limit: int) -> list[dict]:
        keys = sorted(self.store.list("raw/"), key=lambda k: k[1], reverse=True)[:limit]
        supported = {(a["section"], a["attribute_path"]) for a in self.sot.supported()}
        events = []
        for key, received in keys:
            event = self._load(key)
            attributes = [
                {
                    "path": r["attribute_path"],
                    "value": json.loads(r["value_json"]),
                    "supported": (event.section, r["attribute_path"]) in supported,
                }
                for r in rows(event)[1:]
            ]
            events.append(
                {**event.model_dump(mode="json", exclude={"data"}), "key": key, "received": received,
                 "attributes": attributes}
            )
        return events

    def catalog(self) -> list[dict]:
        self.silver.flush()
        supported = {(a["section"], a["attribute_path"]): a["field"] for a in self.sot.supported()}
        return [
            {**row, "supported": (row["section"], row["attribute_path"]) in supported,
             "field": supported.get((row["section"], row["attribute_path"]))}
            for row in query.catalog(self.store)
        ]

    def backfill(self, section: str, paths: list[str] | None, dry_run: bool, batch: int = 500) -> dict:
        supported = [a["attribute_path"] for a in self.sot.supported() if a["section"] == section]
        paths = paths or supported
        unsupported = sorted(set(paths) - set(supported))
        if unsupported or not paths:
            raise ValueError(
                f"the SoT API does not support {unsupported or section}. "
                "Add the field and mapping there, redeploy, then backfill."
            )
        self.silver.flush()
        found = query.latest_values(self.store, section, paths)
        total: Counter = Counter()
        errors: list = []
        for start in range(0, len(found), batch):
            result = self.sot.apply([to_record(r) for r in found[start : start + batch]], dry_run)
            total.update({name: result[name] for name in COUNTERS})
            errors += result["errors"]
        return {
            "section": section,
            "attribute_paths": paths,
            "dry_run": dry_run,
            "found": len(found),
            **{name: total[name] for name in COUNTERS},
            "errors": errors[:20],
        }
