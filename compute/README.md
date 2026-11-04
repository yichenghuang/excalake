# Excalake Data Analytics & Catalog Engine

***Excalake*** is a high-performance, lightweight analytics engine and data lakehouse catalog coordinator, powered by **DuckDB**, **Starlette**, and **Apache Iceberg (PyIceberg)**.

---

## Architecture Highlights

- **Pure Starlette REST Endpoints**: Optimized with pure Starlette for lightning-fast, zero-overhead execution of all platform metadata, storage mappings, and query orchestrations.
- **Unified 3-Tier Enterprise Catalog (`/api/v1/catalog`)**:
  - Implements a modern **`Catalog.Schema.Table`** metadata exploration structure.
  - Dynamically inspects registered Iceberg catalogs (e.g. `excalake`) and any active attached database connection session namespaces (PostgreSQL, SQLite) in real-time.
- **RESTful Connection Management (`/api/v1/catalogs`)**:
  - Opens, lists, inspects (health-pings), and disconnects database catalog connection sessions.
  - Opens connections via a DuckDB driver handshake returning `HTTP 201 Created` with a secure, ephemeral session token.
- **Time-Travel Query Rewriting AST Middleware**:
  - Leverages `sqlglot` (T-SQL reader, DuckDB writer) to recursively parse SQL statements in active WebSocket query streams and background statement executors.
  - Automatically rewrites temporal `FOR SYSTEM_TIME AS OF` queries into native, optimized DuckDB `iceberg_scan` functions pointing directly to historical snapshot metadata.
- **Bi-directional WebSocket Query Streaming (`/api/v1/query`)**:
  - Streams high-speed columnar data batches utilizing an Apache Arrow `RecordBatchReader(batch_size=10000)`.
  - Sends a schema initialization Text Frame, streams batches as high-speed Binary Frames, and closes with an End-Of-Stream (EOS) Text Frame.
- **Real-Time Cancel Capability**:
  - Provides dual-channel query cancel support via `DELETE /api/v1/tasks/{task_id}` using DuckDB's DB-API `connection.interrupt()`.
- **Physical Storage Mappings (`/app/v1/storages`)**:
  - Resolves target Parquet file destinations dynamically based on physical storage keys provided in the `EXCALAKE_STORAGE` environment variable.

---

## Environment Configurations

The engine is configured dynamically using the following environment variables (parsed as raw text or multiline JSON):

- `EXCALAKE_CATALOG`: A JSON string representing the active Iceberg catalog backend configurations. It supports both a single catalog dictionary or a list array of multiple concurrent catalog definitions (allowing you to connect to local PyIceberg and remote Apache Polaris catalogs simultaneously). If omitted, defaults to a local SQLite-backed PyIceberg catalog with a default `./data` storage location.
  
  Example structure (Single-Catalog backward-compatible format):
  ```json
  {
    "name": "excalake",
    "type": "pyiceberg",
    "config": {
      "storage": [
        {
          "type": "filesystem",
          "location": "./data"
        }
      ]
    }
  }
  ```

  Example structure (Multi-Catalog concurrent format - Local + Apache Polaris REST):
  ```json
  [
    {
      "name": "local",
      "type": "pyiceberg",
      "config": {
        "storage": {
          "type": "filesystem",
          "locations": [
            "/data/iceberg/hdd",
            "/data/iceberg/ssd"
          ]
        }
      }
    },
    {
      "name": "excalake",
      "type": "polaris",
      "config": {
        "uri": "http://192.168.1.79:8181/api/catalog",
        "warehouse": "excalake",
        "client_id": "root",
        "client_secret": "polaris"
      }
    }
  ]
  ```
  
  * **`name`**: Symmetrically used inside SQL queries and APIs to select this catalog by name (e.g., `SELECT * FROM local.db.tbl` or `SELECT * FROM excalake.db.tbl`).
  * **`type`**: Supports `"pyiceberg"` for the SQLite-backed SQL catalog, and `"polaris"` for standard Apache Polaris REST-backed Iceberg Catalogs.
  * **`config`**:
    * **For PyIceberg (`pyiceberg`)**: Configures catalog-scoped storage backends under `storage`. The system natively supports two layouts for maximum flexibility:
      * **The Compact Locations-List format (Standard):** Declares technology backend and path array, e.g., `{"type": "filesystem", "locations": ["/hdd", "/ssd"]}`. Symmetrically, this is standard and matches Polaris's allowedLocations natively.
      * **The Flat list-of-dicts format (Multi-Backend):** Declares a flat list array of dictionaries where each item specifies its own backend type and path location, e.g., `[{"type": "filesystem", "location": "/hdd"}, {"type": "s3", "location": "s3://company-data"}]`.
    * **For Polaris (`polaris`)**: Configures the REST connection parameters. PyIceberg REST Catalog automatically performs OAuth2 client credentials token handshakes using the provided credentials. `warehouse` represents the target catalog name configured on your Polaris REST Server. Storage locations are managed directly on the Polaris side (respecting its `allowedLocations`).
- `WORKSPACE_TOKEN`: Secret token used to authenticate Level 1 workstation logins.

---

## Development & Tooling

We use `uv` as our primary tool for package, project, and Python version management.

### Prerequisites

Ensure you have `uv` installed. If not, install it using:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

### Environment Setup

1. **Synchronize Dependencies**
   Automatically resolves, downloads, and installs dependencies into a local virtual environment (`.venv/`):
   ```bash
   uv sync
   ```

2. **Running the Server**
   Start the Starlette application with uvicorn via `uv run` by pointing to the app directory `src`:
   ```bash
   uv run uvicorn --app-dir src main:app --reload --port 8000
   ```

3. **Running Tests**
   Execute pytest inside the virtual environment:
   ```bash
   uv run pytest
   ```

---

## Directory Structure
```
compute/
├── pyproject.toml         # uv-compatible project definition
├── uv.lock                # Pinned lockfile
├── openapi.yaml           # OpenAPI 3.0 API specifications document
├── README.md              # Setup instructions
├── src/
│   ├── config.py          # Logger & Pydantic configurations
│   ├── state.py           # Env parsers, storage mappings, and session state
│   ├── lakehouse.py       # Global SQLite Iceberg Catalog initialization
│   ├── http_routes.py     # Starlette REST endpoints (Catalogs, tasks, statements)
│   ├── ws_routes.py       # WebSocket Query Streaming & Arrow serializers
│   └── main.py            # Starlette application entrypoint
└── tests/
    └── test_main.py       # Comprehensive pytest suite (Snapshots, AST rewriter)
```
