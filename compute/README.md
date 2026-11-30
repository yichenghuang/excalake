# Excalake Compute Engine

The high-performance analytics engine and data lakehouse coordinator powering **Excalake**, built with **Python**, **DuckDB**, **Starlette**, and **Apache Iceberg (PyIceberg)**.

---

## Architecture Overview

The compute layer operates as a lightweight, embeddable analytics engine that unifies in-memory SQL execution, open lakehouse formats, and multi-tier storage:

```
┌────────────────────────────────────────────────────────────────────────┐
│                        FastAPI / Starlette Engine                      │
│                                                                        │
│   REST Gateway: Statements · Tasks · Catalogs · Storages · Jobs        │
│   WebSocket: Columnar RecordBatchReader Binary Streaming               │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                         Query Processing Layer                         │
│                                                                        │
│   sqlglot AST Rewriter (Time-Travel FOR SYSTEM_TIME AS OF Rewriting)   │
│   DuckDB In-Memory Execution Engine & Disk-Spill Management            │
│   Zero-Copy Parquet Reading Bypass & QUERIES_DIR Caching               │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌───────────────────────────────────┴────────────────────────────────────┐
│                        Core Platform Abstractions                      │
│                                                                        │
│   Catalog           Storage             Source              Target     │
│   · PyIceberg       · Filesystem        · PostgreSQL        · Iceberg  │
│   · Polaris REST    · S3 (SeaweedFS)    · MySQL / SQLite    · Parquet  │
└────────────────────────────────────────────────────────────────────────┘
```

---

## Core Abstractions

1. **Catalog (`catalog.py`, `iceberg.py`)**:
   Defines the abstract `Catalog` capability contract.
   * `PyIcebergCatalog`: Manages local SQLite-backed Iceberg tables (`metadata.db`).
   * `PolarisCatalog`: Discovers and queries remote catalogs managed by an Apache Polaris REST server, mapping discovered storage configurations without pushing or mutating catalogs on the server.
2. **Storage (`storage.py`)**:
   Provides a unified storage interface across file protocols.
   * `FilesystemStorage`: Handles local disk storage, supporting multi-tier setups (e.g. HDD and SSD arrays).
   * `S3Storage`: Connects to generic S3-compatible object stores (SeaweedFS, MinIO, Ceph, AWS S3) and dynamically generates DuckDB temporary secrets.
3. **Source & Connector (`connectors.py`)**:
   Unified database proxy abstraction. Dynamically mounts external connections (PostgreSQL, MySQL, SQLite, MSSQL, Oracle) or flat CSV files into DuckDB sessions using just-in-time `ATTACH` queries.
4. **Transform**:
   SQL transformations transpiled through `sqlglot` AST parsing. Automatically rewrites Iceberg time-travel syntax (`FOR SYSTEM_TIME AS OF ...`) into native DuckDB snapshot reads.
5. **Target**:
   Destination configuration for table materialization. Supports **overwrite** (full create/replace) and **append** modes with optional automatic schema evolution (`schema_policy: "expand"`).
6. **Job & Task (`http_routes.py`, `cleanup_worker.py`)**:
   Asynchronous execution model. Queries and ETL transfers execute inside a managed thread pool, tracked in `ALL_TASKS`, stream results to Parquet in `QUERIES_DIR`, and are garbage-collected after 24 hours by a background worker.

---

## API Overview

The engine provides pure Starlette REST and WebSocket endpoints. For the full OpenAPI 3.0 specification, refer to **[`openapi.yaml`](./openapi.yaml)**.

### Query Execution & Streaming
* `POST /api/v1/statements`: Dispatches an asynchronous SQL statement, returning a `task_id` for client polling.
* `POST /api/v1/query`: Executes synchronous metadata or preview queries.
* `WebSocket /api/v1/query`: Bidirectional binary Arrow stream for low-latency query results using `RecordBatchReader`.

### Task Lifecycle & Results
* `GET /api/v1/tasks/{task_id}`: Polls execution status (`PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED`) and execution metrics (`row_count`, `duration_ms`).
* `GET /api/v1/tasks/{task_id}/results`: Retrieves paginated rows from the cached Parquet result file.
* `DELETE /api/v1/tasks/{task_id}`: Cancels an in-flight query using DuckDB `connection.interrupt()`.

### ETL & Table Ingestion
* `POST /api/v1/jobs`: Submits an asynchronous data transfer job from database/CSV sources or cached query results (`source.type: "parquet"`) into an Iceberg table.

### Catalog & Metadata Discovery
* `GET /api/v1/catalogs`: Lists active catalog connections and database connectors.
* `GET /api/v1/catalog/{catalog}/databases`: Lists databases within a catalog.
* `GET /api/v1/catalog/{catalog}/databases/{db}/schemas`: Lists schemas within a database.
* `GET /api/v1/schemas`: Unified schema discovery endpoint.
* `GET /api/v1/tables`: Lists tables within a catalog/database/schema.
* `GET /api/v1/schema`: Inspects column definitions and data types for a table.

### Storage Target Discovery
* `GET /api/v1/storages`: Discovers allowed storage locations for catalogs (e.g. `s3://sw-warehouse` or local paths).

---

## Environment Configurations

The engine is configured via environment variables or `.env` files:

* **`EXCALAKE_CATALOG`**: Path to the `catalog.cfg` JSON file defining S3 storage credentials and Iceberg catalogs. Supports environment variable expansion (`${VAR}`).
* **`EXCALAKE_TOKEN`**: Static workspace access token (auto-generated if omitted).
* **`EXCALAKE_UI`**: When set to `true`, serves the static frontend from `src/dist/`.
* **`EXCALAKE_CACHE`**: Root path for DuckDB spill-to-disk directories and intermediate Parquet caches.

Example `catalog.cfg`:
```json
{
  "storages": [
    {
      "type": "s3",
      "endpoint": "http://192.168.1.79:8333",
      "prefixes": ["s3://sw-warehouse"],
      "access_key_id": "${S3_SW_ACCESS_KEY}",
      "secret_access_key": "${S3_SW_SECRET_KEY}",
      "use_ssl": false
    }
  ],
  "catalogs": [
    {
      "name": "local",
      "type": "pyiceberg",
      "config": {
        "storage": {
          "type": "filesystem",
          "locations": ["./data/iceberg/hdd", "./data/iceberg/ssd"]
        }
      }
    },
    {
      "type": "polaris",
      "config": {
        "uri": "http://localhost:8181/api/catalog",
        "client_id": "${POLARIS_CLIENT_ID}",
        "client_secret": "${POLARIS_CLIENT_SECRET}",
        "warehouses": ["local-polaris", "polaris"]
      }
    }
  ]
}
```

---

## Development & Testing

This project uses **uv** for fast, reliable Python dependency and environment management.

### Setup

```bash
# Install dependencies into local virtual environment (.venv)
uv sync
```

### Running the Server

```bash
# Start backend in development reload mode
uv run uvicorn --app-dir src main:app --reload --port 8000
```

### Running Tests

```bash
# Run full pytest suite
uv run pytest
```

---

## Documentation Links

* For the technical documentation index, see **[`docs/README.md`](../docs/README.md)**.
* For query execution flow and caching details, see **[`docs/architecture/query-flow.md`](../docs/architecture/query-flow.md)**.
* For ETL ingestion and transfer lifecycle, see **[`docs/architecture/data-ingestion.md`](../docs/architecture/data-ingestion.md)**.
* For the full REST API specification, see **[`openapi.yaml`](./openapi.yaml)**.
