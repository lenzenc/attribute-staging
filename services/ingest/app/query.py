"""DuckDB queries over the silver Parquet layer."""

import duckdb


def _run(store, sql: str, params: list) -> list[dict]:
    if not store.list("silver/"):
        return []
    con = duckdb.connect()
    try:
        store.configure_duckdb(con)
        source = store.uri("silver/**/*.parquet").replace("'", "''")
        con.execute(
            f"CREATE VIEW silver AS SELECT * FROM read_parquet('{source}', "
            "hive_partitioning = true, hive_types_autocast = false)"
        )
        cursor = con.execute(sql, params)
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    finally:
        con.close()


def event_ids(store) -> set[str]:
    return {r["event_id"] for r in _run(store, "SELECT DISTINCT event_id FROM silver", [])}


def catalog(store) -> list[dict]:
    """Every attribute MGP has ever sent, supported or not."""
    return _run(
        store,
        """
        SELECT section, attribute_path,
               count(DISTINCT event_id) AS events,
               count(DISTINCT entity_id) FILTER (WHERE value_type <> 'null') AS entities,
               max(occurred_at) AS last_seen,
               arg_max(value_json, occurred_at) FILTER (WHERE value_type <> 'null') AS sample
        FROM silver
        WHERE attribute_path <> '$entity'
        GROUP BY section, attribute_path
        ORDER BY section, attribute_path
        """,
        [],
    )


def latest_values(store, section: str, paths: list[str]) -> list[dict]:
    """Latest value per (entity, attribute) across all history, skipping deleted entities.

    A null on a parent object (contribution = null) counts as a null on its children.
    """
    return _run(
        store,
        """
        WITH history AS (
            SELECT *, occurred_at || lpad(sequence::VARCHAR, 20, '0') AS version
            FROM silver WHERE section = $section
        ),
        deleted AS (
            SELECT entity_id FROM history WHERE attribute_path = '$entity'
            GROUP BY entity_id
            HAVING max(version) FILTER (WHERE event_type = 'DELETE')
                   > coalesce(max(version) FILTER (WHERE event_type = 'CREATE'), '')
        ),
        wanted AS (SELECT unnest($paths::VARCHAR[]) AS path),
        candidates AS (
            SELECT history.*, wanted.path, history.value_json AS value
            FROM history JOIN wanted ON history.attribute_path = wanted.path
            UNION ALL
            SELECT history.*, wanted.path, 'null' AS value
            FROM history JOIN wanted ON starts_with(wanted.path, history.attribute_path || '.')
            WHERE history.value_type = 'null'
        )
        SELECT section, entity_id, client_id, household_id, path AS attribute_path,
               value AS value_json, occurred_at, sequence
        FROM candidates
        WHERE entity_id NOT IN (SELECT entity_id FROM deleted)
        QUALIFY row_number() OVER (PARTITION BY entity_id, path ORDER BY version DESC) = 1
        ORDER BY entity_id, attribute_path
        """,
        {"section": section, "paths": paths},
    )
