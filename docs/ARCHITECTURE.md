# Architecture

## Idea

**Archive everything with no schema; apply the schema when you read.** The archive knows nothing about
which attributes matter. The SoT API takes what it supports. Supporting more later is a query plus a
replay, not a re-extraction from MGP.

```mermaid
flowchart LR
  MGP[MGP / simulator] -->|webhook| I[Ingest]
  I -->|1. exact payload| R[(raw/ JSON)]
  I -->|2. one row per attribute| S[(silver/ Parquet)]
  I -->|3. attribute records| SOT[SoT API]
  SOT --> PG[(Postgres)]
  S -->|DuckDB: catalog, backfill| I
```

## Archive layout

| Layer | Key | Purpose |
|---|---|---|
| Raw | `raw/section=S/dt=D/<eventId>.json` | Exactly what MGP sent. Everything else can be rebuilt from it. |
| Silver | `silver/section=S/dt=D/part-*.parquet` | `event_id, event_type, occurred_at, sequence, household_id, client_id, entity_id, attribute_path, value_json, value_type` |
| Outbox | `pending/<eventId>` | Events the SoT has not yet accepted. |

One row per attribute means a new MGP attribute changes no schema. Nested objects become dot paths,
arrays are stored whole, explicit nulls are kept, and each event also has a `$entity` row
(CREATE/UPDATE/DELETE).

## Why this storage

| Option | Verdict |
|---|---|
| Object storage + Parquet | **Chosen.** Cheap to keep forever, immutable, separate from the SoT database, readable by many engines. Costs: file buffering and compaction. |
| Postgres JSONB | Simplest and fine at modest volume. History grows on the operational database and backfill scans compete with live traffic. |
| Kafka with infinite retention | No query by attribute; every backfill reads the whole log. |
| EventStoreDB / DynamoDB | Good per-entity streams, poor at one attribute across all entities. |

## Guarantees

- An event is acknowledged only after its raw payload is stored.
- Redelivery of the same `eventId` is ignored.
- A failed SoT call is retried until it succeeds.
- Parquet rows lost from memory in a crash are rebuilt from raw at startup.
- The SoT remembers `(occurred_at, sequence)` per field and applies only newer values, so retries,
  late events and repeated backfills are safe.
- Deletes are soft and win over older data. Backfill skips deleted entities.
- Live events and backfill use one write path: `POST /mgp/attribute-updates`.

## Assumptions to confirm about the real MGP feed

The event envelope here is invented. Check these before relying on the design:

1. **Does MGP push change events at all?** If it only offers snapshots or polling APIs, add a step that
   diffs snapshots and emits these events.
2. Each event has a stable unique id, and `occurredAt` plus `sequence` order changes to one entity.
3. Entity ids are stable and never reused.
4. An UPDATE carries changed attributes only (full snapshots also work), and arrays are sent whole.
5. History before go-live needs a one-off initial load. The archive only holds what it has received.

## Taking it to production (AWS)

| POC | Production |
|---|---|
| RustFS | S3 with versioning, Object Lock if required, lifecycle tiers |
| Webhook on FastAPI | API Gateway → SQS (with a dead-letter queue) → consumer |
| In-memory Parquet buffer | Firehose, or a consumer writing Iceberg |
| DuckDB over Parquet | Iceberg + Athena/Spark, with scheduled compaction |
| `pending/` markers | SQS redelivery |
| JSONB `data` column | Typed columns with migrations, if the SoT needs constraints and indexes |

Not built in this POC, and needed before real client data:

- **Security:** authentication on every endpoint (there is none), webhook signature checks,
  encryption with managed keys, access logging.
- **Privacy:** the archive holds sensitive financial data, including attributes nobody uses yet. An
  immutable archive conflicts with erasure requests and retention limits. Decide on a retention period,
  and on per-client encryption keys or a purge job.
- **Scale:** Parquet compaction, partition pruning, paged event listing, backfill as a background job.
- **Rejected values:** a value of the wrong type is logged and counted but stays only in the archive.
  Route these somewhere visible.
