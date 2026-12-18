from datetime import datetime
from typing import Any

from pydantic import BaseModel


class AttributeRecord(BaseModel):
    section: str
    entity_id: str
    client_id: str
    household_id: str | None = None
    attribute_path: str
    value: Any = None
    occurred_at: datetime
    sequence: int


class AttributeUpdates(BaseModel):
    records: list[AttributeRecord]
    dry_run: bool = False
