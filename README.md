# MGP Attribute Staging (proof of concept)

Capture **every** attribute change from Money Guide Pro (MGP), store only what the Source of Truth
(SoT) API supports today, and backfill newly supported attributes later from the archive.
Scope: Assets and Liabilities. MGP is simulated.

## Run

    docker compose up -d --build

| What | URL |
|---|---|
| UI | http://localhost:8080 |
| Ingest API docs | http://localhost:8000/docs |
| SoT API docs | http://localhost:8001/docs |
| Simulator docs | http://localhost:8002/docs |
| Archive browser (RustFS console, pocadmin / pocsecret123) | http://localhost:9001 |

Credentials in `docker-compose.yml` are local-only throwaways.

## How attributes are staged in S3 vs. the SoT API

One MGP event is stored in S3 twice (raw and flattened) and sent to the SoT API as only the attributes it
supports. The bucket holds three prefixes:

    s3://<bucket>/
    ├── raw/section=Assets.InvestmentAccount/dt=2026-03-02/<eventId>.json      exact MGP payload
    ├── silver/section=Assets.InvestmentAccount/dt=2026-03-02/part-<uuid>.parquet   one row per attribute
    └── pending/<eventId>                                                       not yet accepted by the SoT

`section` and `dt` (the day of `occurredAt`, UTC) are partition folders, so `section` is not a column inside the Parquet file.

Take this MGP event:

```json
{
  "eventId": "evt-123", "eventType": "UPDATE",
  "occurredAt": "2026-03-02T14:05:00Z", "sequence": 7,
  "householdId": "H-2001", "clientId": "C-2001-1",
  "section": "Assets.InvestmentAccount", "entityId": "A-1",
  "data": {
    "description": "Brokerage",
    "totalValue": 250000,
    "costBasis": 180000,
    "contribution": { "annualAmount": 12000 }
  }
}
```

**`raw/`** keeps that JSON byte for byte. Everything else can be rebuilt from it.

**`silver/`** flattens it to one row per changed attribute. Nested objects become dot paths, arrays stay whole,
explicit nulls are kept, and a `$entity` row records the operation. Values are JSON-encoded strings.

| event_id | event_type | occurred_at | sequence | household_id | client_id | entity_id | attribute_path | value_json | value_type |
|---|---|---|---|---|---|---|---|---|---|
| evt-123 | UPDATE | 2026-03-02T14:05:00.000000Z | 7 | H-2001 | C-2001-1 | A-1 | `$entity` | `"UPDATE"` | string |
| evt-123 | UPDATE | … | 7 | … | … | A-1 | `description` | `"Brokerage"` | string |
| evt-123 | UPDATE | … | 7 | … | … | A-1 | `totalValue` | `250000` | number |
| evt-123 | UPDATE | … | 7 | … | … | A-1 | `costBasis` | `180000` | number |
| evt-123 | UPDATE | … | 7 | … | … | A-1 | `contribution.annualAmount` | `12000` | number |

A new MGP attribute is just a new `attribute_path` value, so the S3 schema never changes.

**The SoT API** only receives attributes listed in `services/sot_api/app/mappings.py`, one record each
(`POST /mgp/attribute-updates`), and stores them under its own field names:

```json
{ "records": [
  { "section": "Assets.InvestmentAccount", "entity_id": "A-1", "client_id": "C-2001-1", "household_id": "H-2001",
    "attribute_path": "totalValue", "value": 250000, "occurred_at": "2026-03-02T14:05:00Z", "sequence": 7 }
] }
```

| | S3 (silver) | SoT API |
|---|---|---|
| Granularity | every attribute MGP sends | only mapped attributes |
| Names | MGP paths: `totalValue`, `contribution.annualAmount` | SoT fields: `market_value`, `annual_contribution` |
| `costBasis` | stored | not stored until it is added to `models.py` and `mappings.py` |
| Shape | rows, append-only, never updated | one entity per id, latest value per field |
| Deletes | a `$entity` row with `DELETE` | soft delete |

Backfill reads `silver/` with DuckDB, keeps the latest value per attribute, and sends it through the same
endpoint, so a newly mapped attribute catches up from history.

## Supporting a new attribute (engineer workflow)

MGP has been sending `costBasis` all along. S3 archived it, and the SoT API ignored it. To start supporting it:

**1. Check what history exists.** `silver/` has one row per attribute, so one attribute's history is a filter on
`attribute_path`. `section` comes from the partition folder. This works in any DuckDB session pointed at the bucket
(for local RustFS, set an S3 secret with endpoint `localhost:9000`, `URL_STYLE 'path'`, `USE_SSL false` and the
credentials from `docker-compose.yml`):

```sql
SELECT entity_id, occurred_at, sequence, value_json, value_type
FROM read_parquet('s3://mgp-events/silver/section=Assets.InvestmentAccount/*/*.parquet',
                  hive_partitioning = true)
WHERE attribute_path = 'costBasis'
ORDER BY entity_id, occurred_at, sequence;
```

Look at `value_type`. If the values are not what the new SoT field will hold (strings like `"N/A"` or `"5%"`
for a number), expect the SoT to reject those rows. They stay archived. The **Attribute catalog** in the UI
shows the same overview for every attribute without writing SQL.

**2. Add the field to the SoT API.** In `services/sot_api/app/models.py` add the field, for example
`cost_basis: float | None = None`. In `services/sot_api/app/mappings.py` map it:
`"costBasis": "cost_basis"`. The service refuses to start if a mapping points at a field the model does not have.
New events carrying `costBasis` are now sent to the SoT automatically. Nothing is lost while you do this:
S3 already has the history.

**3. Redeploy only the SoT API** (`docker compose up -d --build --no-deps sot-api`).

**4. Dry run, then backfill.** Backfill is an ingest endpoint, so you do not run the query above yourself.

    curl -X POST localhost:8000/backfill -H 'Content-Type: application/json' \
      -d '{"section":"Assets.InvestmentAccount","attribute_paths":["costBasis"],"dry_run":true}'

Check `found`, `applied` and `rejected`, then send it again with `"dry_run": false`. It refuses attributes the
SoT does not support yet (step 2 first).

**What backfill does differently from the query above.** It does not replay every historical row. It runs a
fuller query (`latest_values` in `services/ingest/app/query.py`) that keeps only the latest value per entity
and attribute, ordered by `occurred_at` then `sequence`. It also skips entities whose latest `$entity` row is a
`DELETE`, and treats a `null` on a parent object (`contribution = null`) as a null on its children. The result goes
through the same `POST /mgp/attribute-updates` endpoint as live events, in batches of 500. A value older than what
the SoT already holds is ignored as stale, so running it twice, or while live traffic is flowing, is safe.

**5. Verify.** Source of Truth now shows `cost_basis`. A second backfill reports 0 applied.

If something looks wrong in `silver/`, it can be rebuilt from `raw/`, which is the source of truth.

## Demo: add an attribute and backfill it

1. UI → **Simulator** → *Seed*, then *Send burst*.
2. **Attribute catalog**: `costBasis` has values but is *not supported*. **Source of Truth** has no such column.
3. Uncomment `cost_basis` in `services/sot_api/app/models.py` and `"costBasis"` in
   `services/sot_api/app/mappings.py`.
4. Redeploy only the SoT API: `docker compose up -d --build --no-deps sot-api`
5. **Attribute catalog** → `costBasis` → *Dry run*, then *Backfill*.
6. **Source of Truth** now shows `cost_basis`. Backfill again: 0 applied.

The same from a terminal:

    curl -X POST localhost:8000/backfill -H 'Content-Type: application/json' \
      -d '{"section":"Assets.InvestmentAccount","attribute_paths":["costBasis"],"dry_run":true}'

Other things to try in the Simulator tab: *Create an entity* (sends a `CREATE`), *Delete entity* (sends a
`DELETE` for the entity selected above it), *Redeliver last event* (detected as a duplicate), *Send stale
event* (does not overwrite newer data), and *Change one attribute* with a name that has never existed.
To see retries, `docker compose stop sot-api`, send a burst, then start it again.

## Demo data

`make seed` (or **Load full demo data** in the Simulator tab) loads a repeatable year of history, Dec 2025 to
Dec 2026: about 1,200 events, all three types: 180 `CREATE`, 1,018 `UPDATE` and 10 `DELETE`. `make reset` runs it for you (`SEED=0` skips it). Calling it again returns 409. It does not touch the random *Seed* button.

| Household | Look at | What you will see |
|---|---|---|
| H-2001 Morgan | Catalog, backfill | Monthly value history. Backfill takes the latest. `costBasis` and `contribution.annualAmount` have real history |
| H-2002 Patel | Source of Truth | Loans paying down. A refinance changes `lender`, rate and `originalAmount` |
| H-2003 Nguyen | Catalog | Nested `rentalIncome.*` paths. Liabilities with `linkedAssetId` pointing at real assets |
| H-2004 Garcia | Backfill | A closed account and a sold car: backfill skips them, so `found` leaves them out |
| H-2005 Okafor | Source of Truth | An account deleted, then created again under the same id: it comes back |
| H-2006 Schmidt | Backfill | `"N/A"`, a bad date and `"5%"`: archived, but *rejected* by the SoT |
| H-2007 Lee | Backfill | `contribution` set to `null` clears `annual_contribution`. A late value does not undo it |
| H-2008 Rossi | Event stream, catalog | Attributes MGP never sent before, and a new section `Assets.InsurancePolicy` (archived only) |
| H-2009 Kim | Source of Truth | One household with two clients (`C-2009-1`, `C-2009-2`) |
| H-3001 to H-3020 | Catalog | Random but repeatable background volume |

Creates and deletes: every entity starts with a `CREATE`. The `DELETE` events are the closed account, sold
car and paid-off loan (H-2004), the account deleted and re-created (H-2005), and six in the background
households. The random *Seed* button sends `CREATE` events only, and *Send burst* mixes in `UPDATE` and
`DELETE`.

It also sends a few late events (stale, no effect), a same-instant correction (higher sequence wins) and
three redeliveries (duplicates).

## Tests

    (cd services/sot_api && uv run pytest)
    (cd services/ingest  && uv run pytest)

## Reset

    make reset           # docker compose down -v, rebuild, start, then load the demo data
    make reset SEED=0    # same, but start with an empty archive

`make reset` wipes all data, then runs the UI and APIs in the foreground. Ctrl-C stops them; Postgres and
S3 keep running in the background. `docker compose down` stops those too, and `docker compose down -v` also
deletes their data.

The simulator remembers its entities in memory only, so restarting it means seeding again.

Design and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
