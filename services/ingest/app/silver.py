"""Buffers attribute rows and writes them as hive-partitioned Parquet files."""

import io
import threading
import uuid
from collections import defaultdict

import pyarrow as pa
import pyarrow.parquet as pq

# `section` is not in the file: it comes from the partition path.
SCHEMA = pa.schema(
    [
        (name, pa.int64() if name == "sequence" else pa.string())
        for name in (
            "event_id", "event_type", "occurred_at", "sequence", "household_id",
            "client_id", "entity_id", "attribute_path", "value_json", "value_type",
        )
    ]
)


class SilverWriter:
    def __init__(self, store, max_rows: int = 2000):
        self.store = store
        self.max_rows = max_rows
        self._rows: list[dict] = []
        self._lock = threading.RLock()

    def add(self, rows: list[dict]) -> None:
        with self._lock:
            self._rows.extend(rows)
            if len(self._rows) >= self.max_rows:
                self.flush()

    def flush(self) -> int:
        with self._lock:
            partitions: dict[tuple[str, str], list[dict]] = defaultdict(list)
            for row in self._rows:
                partitions[(row["section"], row["occurred_at"][:10])].append(row)
            written = 0
            for (section, day), rows in partitions.items():
                buffer = io.BytesIO()
                pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), buffer, compression="zstd")
                self.store.put(f"silver/section={section}/dt={day}/part-{uuid.uuid4().hex}.parquet", buffer.getvalue())
                # Drop rows only once their file is stored, so a failed write is retried.
                self._rows = [r for r in self._rows if (r["section"], r["occurred_at"][:10]) != (section, day)]
                written += len(rows)
            return written
