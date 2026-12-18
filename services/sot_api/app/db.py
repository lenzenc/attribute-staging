import os

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .projector import Entity

TABLES = ("assets", "liabilities")

pool = ConnectionPool(
    os.environ.get("DATABASE_URL", "postgresql://sot:sot@localhost:5432/sot"),
    kwargs={"row_factory": dict_row},
    open=False,
)


def init() -> None:
    pool.open(wait=True, timeout=60)
    with pool.connection() as conn:
        for table in TABLES:
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    id text PRIMARY KEY,
                    client_id text NOT NULL,
                    household_id text,
                    section text NOT NULL,
                    data jsonb NOT NULL DEFAULT '{{}}',
                    field_versions jsonb NOT NULL DEFAULT '{{}}',
                    created_version jsonb,
                    deleted_version jsonb,
                    updated_at timestamptz NOT NULL DEFAULT now()
                )""")
            conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_client_idx ON {table} (client_id)")


def _entity(table: str, row: dict) -> Entity:
    return Entity(entity_type=table, **{k: v for k, v in row.items() if k != "updated_at"})


def lock(conn: Connection, table: str, entity_id: str, client_id: str, household_id: str | None, section: str) -> Entity:
    """Get-or-create the row and hold a row lock until the transaction ends."""
    conn.execute(
        f"INSERT INTO {table} (id, client_id, household_id, section) VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
        (entity_id, client_id, household_id, section),
    )
    row = conn.execute(f"SELECT * FROM {table} WHERE id = %s FOR UPDATE", (entity_id,)).fetchone()
    return _entity(table, row)


def save(conn: Connection, e: Entity) -> None:
    def j(value):
        return None if value is None else Jsonb(value)

    conn.execute(
        f"UPDATE {e.entity_type} SET data = %s, field_versions = %s, created_version = %s, "
        "deleted_version = %s, updated_at = now() WHERE id = %s",
        (j(e.data), j(e.field_versions), j(e.created_version), j(e.deleted_version), e.id),
    )


def get(table: str, entity_id: str) -> Entity | None:
    with pool.connection() as conn:
        row = conn.execute(
            f"SELECT * FROM {table} WHERE id = %s AND deleted_version IS NULL", (entity_id,)
        ).fetchone()
    return _entity(table, row) if row else None


def by_client(table: str, client_id: str) -> list[Entity]:
    with pool.connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM {table} WHERE client_id = %s AND deleted_version IS NULL ORDER BY section, id",
            (client_id,),
        ).fetchall()
    return [_entity(table, r) for r in rows]


def clients() -> list[dict]:
    with pool.connection() as conn:
        return conn.execute("""
            SELECT client_id, max(household_id) AS household_id,
                   count(*) FILTER (WHERE kind = 'a') AS assets,
                   count(*) FILTER (WHERE kind = 'l') AS liabilities
            FROM (SELECT client_id, household_id, 'a' AS kind FROM assets WHERE deleted_version IS NULL
                  UNION ALL
                  SELECT client_id, household_id, 'l' FROM liabilities WHERE deleted_version IS NULL) e
            GROUP BY client_id ORDER BY client_id""").fetchall()
