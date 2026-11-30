# Excalake Data Ingestion & ETL Transfer Architecture

This document details the end-to-end data ingestion lifecycle in Excalake—from selecting a database source (PostgreSQL, MySQL, SQLite) or flat file (CSV) in the frontend UI to executing an asynchronous ETL job in DuckDB and persisting data into a local PyIceberg catalog or Apache Polaris-managed Iceberg table (backed by SeaweedFS/Generic S3 or local filesystem storage).

---

## 1. High-Level Sequence Diagram

The following sequence diagram illustrates the lifecycle of a data ingestion job, covering metadata discovery, asynchronous job dispatch, DuckDB stream extraction, schema alignment, and Iceberg table commit:

```mermaid
sequenceDiagram
    autonumber
    actor User as User / Client
    participant FE as Frontend React (JobBuilder / tasks.ts)
    participant API as FastAPI Gateway (http_routes.py)
    participant Worker as Background Thread (_job_worker)
    participant DDB as DuckDB Session (In-Memory)
    participant Src as Source Connector (PG / MySQL / CSV)
    participant Storage as Storage Layer (storage.py)
    participant Cat as Catalog (PyIceberg / Polaris)
    participant S3 as S3 / Filesystem Storage

    Note over FE: Phase 1: Pre-Transfer Metadata Discovery
    FE->>API: GET /api/v1/remote-namespaces
    API-->>FE: 200 OK (Registered catalogs & database proxies)
    FE->>API: GET /api/v1/schemas?catalog=postgres&database=public
    API-->>FE: 200 OK (Source database schemas)
    FE->>API: GET /api/v1/tables?catalog=postgres&database=public&schema=public
    API-->>FE: 200 OK (Source table names list)
    FE->>API: GET /api/v1/schema?catalog=postgres&table=users
    API-->>FE: 200 OK (Source columns & types for mapping)
    FE->>API: GET /api/v1/storages?catalog=polaris
    API-->>FE: 200 OK (Target storage paths e.g. s3://sw-warehouse)

    Note over FE: Phase 2: Asynchronous Job Dispatch
    User->>FE: Configure Target & Click "Start Pipeline"
    FE->>API: POST /api/v1/jobs (JobConfigPayload: source, transform, target)
    API->>Worker: Enqueue task in ThreadPoolExecutor
    API-->>FE: 202 Accepted ({ "task_id": "job_...", "status": "PENDING" })

    Note over FE: Phase 3: Client-Side Task Polling
    loop Poll Task Status
        FE->>API: GET /api/v1/tasks/{task_id}
        API-->>FE: 200 OK (Status: PENDING / RUNNING)
    end

    Note over Worker: Phase 4: Source Extraction via DuckDB JIT Attachment
    Worker->>DDB: ATTACH 'host=... dbname=...' AS pg_source (or read_csv)
    Worker->>DDB: Execute query: SELECT * FROM pg_source.public.users [WHERE col > watermark]
    DDB->>Src: Stream database rows
    DDB-->>Worker: PyArrow Table (arrow_table)

    Note over Worker: Phase 5: Schema Mapping & Target Storage Resolution
    Worker->>Worker: arrow_to_iceberg_schema(arrow_table.schema)
    Worker->>Cat: resolve target catalog (local or polaris)
    Worker->>Storage: get_storage(target_location) (S3Storage / FilesystemStorage)
    Storage->>Storage: build_table_paths(s3://sw-warehouse, db, schema, tbl)

    alt Mode: Create / Overwrite Table
        Worker->>Cat: create_namespace((target_db, target_schema))
        Worker->>Cat: create_table(table_id, schema, location, properties)
        Cat->>S3: Write initial metadata.json
    else Mode: Append Table
        Worker->>Cat: load_table(table_id)
        opt Schema Evolution Enabled (schema_policy == "expand")
            Worker->>Cat: update_schema.add_column(...) (Auto-commit new fields)
        end
    end

    Note over Worker: Phase 6: Iceberg Data Write & Snapshot Commit
    Worker->>Cat: append(arrow_table)
    Cat->>S3: Write compressed parquet data files (ZSTD) to write.data.path
    Cat->>Cat: Commit new snapshot to Iceberg catalog metadata
    Worker->>API: Update task status: SUCCEEDED (row_count, duration_ms)

    Note over FE: Phase 7: Completion & UI Tree Refresh
    FE->>API: GET /api/v1/tasks/{task_id}
    API-->>FE: 200 OK (Status: SUCCEEDED)
    FE->>API: GET /api/v1/tables?catalog=polaris&database=default&schema=public
    API-->>FE: 200 OK (Updated tables list)
    FE->>User: Display success banner & updated Table Explorer
```

---

## 2. Step-by-Step Source Code Mapping

| Execution Phase | Frontend Source File & Function | Backend Source File & Function | Purpose |
| :--- | :--- | :--- | :--- |
| **1. Metadata Discovery** | `control/src/components/JobBuilder.tsx`<br>`useEffect()` | `compute/src/http_routes.py`<br>`list_remote_namespaces()`, `list_schemas()`, `list_tables()`, `get_table_schema()`, `list_storage_namespaces()` | Discovers available source databases, schemas, tables, and target storage locations (HDD/SSD/S3) before submission. |
| **2. Job Dispatch** | `control/src/components/JobBuilder.tsx`<br>`handleStartTransfer()` | `compute/src/http_routes.py`<br>`create_etl_task()` | Submits the `JobConfigPayload` defining source query, target format, catalog, mode (`overwrite`/`append`), and schema evolution policy. Returns `202 Accepted`. |
| **3. Asynchronous Polling** | `control/src/services/tasks.ts`<br>`useTaskPolling()` | `compute/src/http_routes.py`<br>`get_task_status()` | Periodically polls the task tracker until status reaches `SUCCEEDED`, `FAILED`, or `CANCELLED`. |
| **4. Task Cancellation** *(Optional)* | `control/src/components/JobBuilder.tsx`<br>`handleCancel()` | `compute/src/http_routes.py`<br>`cancel_task()` | Aborts an in-flight background transfer job upon user request. |
| **5. Source Extraction** | *N/A (Backend Background Thread)* | `compute/src/http_routes.py`<br>`_job_worker()` | Uses DuckDB JIT connector proxies (`connectors.py`) to connect to Postgres/MySQL/SQLite or load CSV files into an in-memory PyArrow table. |
| **6. Target Storage Resolution** | *N/A (Backend Background Thread)* | `compute/src/storage.py`<br>`get_storage()`, `build_table_paths()` | Resolves the target storage backend (e.g. `S3Storage` for SeaweedFS/AWS or `FilesystemStorage`) and computes directory paths (`metadata/`, `data/`). |
| **7. Table Create or Load** | *N/A (Backend Background Thread)* | `compute/src/iceberg.py`<br>`PolarisCatalog.create_table()`, `load_table()` | Routes table creation or loading through PyIceberg SQL catalog (local) or Polaris REST catalog, creating namespaces as needed. |
| **8. Schema Evolution** | *N/A (Backend Background Thread)* | `compute/src/http_routes.py`<br>`_job_worker()` | When appending with `schema_policy: "expand"`, detects new incoming fields and dynamically evolves the target table schema via `update_schema.add_column()`. |
| **9. Parquet Write & Snapshot Commit** | *N/A (Backend Background Thread)* | `compute/src/iceberg.py`<br>`IcebergTable.append()` | Appends the PyArrow table to the Iceberg table, writing compressed parquet files to S3 or disk and committing an atomic snapshot to the catalog. |
| **10. UI Tree Refresh** | `control/src/components/JobBuilder.tsx`<br>`triggerCatalogRefresh()` | `compute/src/http_routes.py`<br>`list_tables()` | Triggers a cache invalidation and re-fetches the table hierarchy in the Data Explorer sidebar. |

---

## 3. Concise Phase Descriptions (AI Agent Cheat Sheet)

### Phase 1: Pre-Transfer Metadata Discovery
The frontend wizard guides the user through source table selection and target configuration:
1. `GET /api/v1/remote-namespaces`: Lists registered catalogs (`local`, `polaris`) and database connectors (`postgres`, `mysql`, `sqlite`).
2. `GET /api/v1/schemas` & `GET /api/v1/tables`: Inspects the source database to populate table selectors.
3. `GET /api/v1/schema`: Inspects column types for incremental column selection and schema preview.
4. `GET /api/v1/storages?catalog={target}`: Retrieves allowed storage locations for the chosen target (e.g. `s3://sw-warehouse` for Polaris S3, or `file:///data/iceberg/hdd` for local storage).

### Phase 2: Asynchronous Job Dispatch
The frontend dispatches the ETL job via `POST /api/v1/jobs`:
```json
{
  "name": "postgres_to_polaris_users",
  "schedule": "manual",
  "source": {
    "type": "database",
    "properties": {
      "database": "postgres_source",
      "schema": "public",
      "table_name": "users"
    }
  },
  "transform": {
    "type": "sql",
    "properties": {
      "query": "SELECT * FROM users"
    }
  },
  "target": {
    "type": "iceberg",
    "catalog": "polaris",
    "namespace": "s3://sw-warehouse",
    "database": "default",
    "schema": "public",
    "table_name": "users",
    "mode": "overwrite",                // "overwrite" (create/replace) or "append"
    "schema_policy": "expand",          // "expand" (auto-add new columns) or "ignore"
    "incremental_column": "updated_at", // (Optional) incremental watermark column
    "user_filter_value": "2026-01-01"   // (Optional) watermark threshold cutoff
  }
}
```
The gateway registers the task in memory, returns `202 Accepted` with a `task_id`, and dispatches the execution to `task_executor` (`ThreadPoolExecutor`).

### Phase 3: Extraction & Stream Materialization
The background worker (`_job_worker`):
1. **JIT Attachment:** Connects to the source database proxy (PostgreSQL/MySQL/SQLite) using DuckDB `ATTACH` or reads the CSV source.
2. **Watermarking:** If incremental ingestion is configured, appends `WHERE {incremental_column} > '{watermark}'` to the source query.
3. **PyArrow Extraction:** Executes the query and materializes the dataset as a PyArrow Table in memory, bypassing Python serialization overhead.

### Phase 4: Target Resolution & Storage Path Routing
1. **Catalog Resolution:** Resolves the target via `CatalogRegistry.get_catalog(target.catalog)`:
   * **Local PyIceberg Catalog:** Uses SQLite metadata storage (`metadata.db`) and local filesystem storage.
   * **Apache Polaris REST Catalog:** Authenticates via Bearer token, routes through PyIceberg `RestCatalog`, and targets S3 (e.g. SeaweedFS) or local filesystem.
2. **Storage Routing:** Uses `get_storage(target_location)` to resolve credentials, endpoints, and bucket paths. Computes metadata directory (`s3://.../{db}/{schema}/{table}`) and data write directory (`.../data`).

### Phase 5: Table Creation, Loading & Schema Evolution
* **Create Mode (`mode: "overwrite"`):**
  1. Ensures parent namespaces exist via `catalog.create_namespace((db, schema))`.
  2. Creates the table via `catalog.create_table(...)` with `write.data.path` pointed to the resolved data directory.
* **Append Mode (`mode: "append"`):**
  1. Loads existing table via `catalog.load_table(table_id)`.
  2. If `schema_policy == "expand"`, inspects incoming PyArrow columns against the existing Iceberg schema. Any newly discovered columns are dynamically added using `update_schema.add_column()`.

### Phase 6: Data Write & Snapshot Commit
1. Calls `table.append(arrow_table)`.
2. PyIceberg writes parquet data files (compressed with ZSTD) directly to the target storage (via S3FileIO or local FileIO).
3. Commits an atomic snapshot to the catalog (Polaris REST API or local SQLite).
4. Records duration and row count in `task_status["metrics"]`, transitioning status to `SUCCEEDED`.

### Phase 7: UI Polling & Catalog Invalidation
1. The frontend `useTaskPolling` hook detects `status === 'SUCCEEDED'`.
2. The UI triggers `triggerCatalogRefresh()`, invalidating cached metadata and reloading the table tree in the Data Explorer.
