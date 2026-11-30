# Excalake SQL Query Execution Flow & Lifecycle Architecture

This document details the high-performance end-to-end lifecycle of a SQL query in the Excalake analytics engine—from client-side submission down to AST query federation, JIT database attachments, memory table materialization, progressive paging, and automatic resource release.

---

## 1. High-Level Sequence Diagram

The following sequence diagram illustrates the lifecycle of a SQL query and its interaction with Excalake's multi-backend storage and compute layers:

```mermaid
sequenceDiagram
    autonumber
    actor User as User / Client
    participant FE as Frontend React (QueryTerminal)
    participant API as Fast API / Starlette (http_routes.py)
    participant CM as Catalog Registry (catalog.py)
    participant Ice as PyIceberg Catalog (iceberg.py)
    participant Conn as Connection Proxies (connectors.py)
    participant DDB as DuckDB Session (Memory)

    User->>FE: Enter SQL & Click "Run"
    Note over FE: Phase 1: Explicit Resource Reset
    FE->>API: DELETE /api/v1/tasks/{prev_task_id} (Asynchronous release)
    API->>DDB: DROP TABLE res_{prev_task_id} (Drop previous temporary table)
    API-->>FE: 200 OK (Previous resources released)

    Note over FE: Phase 2: Statement Submission
    FE->>API: POST /api/v1/statements (Payload: SQL + active schema)
    API-->>FE: 201 Created (Return stmt_task_id)

    Note over API: Phase 3: Background Worker Thread Spawns
    loop Polling Status
        FE->>API: GET /api/v1/tasks/{stmt_task_id}
        API-->>FE: 200 OK (Status: PENDING / RUNNING)
    end

    Note over API: Phase 4: JIT Federation & AST Rewriting
    API->>API: rewrite_time_travel_query()
    API->>CM: get_catalog(namespace)
    
    alt Target is PyIceberg Catalog
        CM->>Ice: get_table_source(local.default.public.products)
        Ice->>DDB: Register dynamic read_parquet() scan
        Ice-->>API: Returns "temp_arrow_local_default_public_products"
    else Target is PostgreSQL / MySQL / MSSQL Proxy
        CM->>Conn: get_table_source(pg.test_db.public.products)
        Conn->>DDB: ATTACH 'host=... dbname=...' AS postgres_attached
        Conn-->>API: Returns "attached_temp_pg_pg_test_db.public.products"
    end

    Note over API: Phase 5: Query Execution & Materialization
    API->>DDB: CREATE TABLE res_{task_id_sanitized} AS ({rewritten_sql})
    DDB->>DDB: Describe schema & SELECT COUNT(*)
    Note over API: Phase 6: SUCCEEDED Status Update
    API-->>FE: GET /api/v1/tasks/{stmt_task_id} (Status: SUCCEEDED + column metadata & row count)

    Note over FE: Phase 7: AG Grid Server-Side Infinite Pagination
    loop Progressive Scrolling
        FE->>API: GET /api/v1/tasks/{stmt_task_id}/results?startRow=X&endRow=Y
        API->>DDB: SELECT * FROM res_{task_id_sanitized} LIMIT ? OFFSET ?
        API-->>FE: 200 OK (JSON sliced rows array)
        FE->>User: Render cells in Snowflake-style Quartz Grid
    end

    Note over FE: Phase 8: Worksheet Unmount / Tab Unload
    FE->>API: DELETE /api/v1/tasks/{stmt_task_id} (Using fetch keepalive)
    API->>DDB: DROP TABLE res_{task_id_sanitized}
    API-->>FE: 200 OK (Resources cleanly dropped)
```

---

## 2. Step-by-Step Source Code Mapping

| Execution Phase | Frontend Source File & Key Function | Backend Source File & Key Function | Purpose |
| :--- | :--- | :--- | :--- |
| **1. Previous Resource Reset** | `control/src/components/QueryTerminal.tsx`<br>`handleSend()` | `compute/src/http_routes.py`<br>`delete_task()` | Purges the previous statement's materialized DuckDB table and task schema from Python memory immediately before a new query run. |
| **2. Statement Submission** | `control/src/components/QueryTerminal.tsx`<br>`handleSend()` | `compute/src/http_routes.py`<br>`execute_statement()` | Sends the SQL statement and active worksheet schema variables to the API Gateway to retrieve a unique task tracker ID. |
| **3. Polling Status** | `control/src/components/QueryTerminal.tsx`<br>`useTaskPolling()` | `compute/src/http_routes.py`<br>`get_task_status()` | Periodically polls the status of the query execution worker thread (PENDING -> RUNNING -> SUCCEEDED). |
| **4. AST Rewriting & JIT Federation** | *N/A (Backend Background Thread)* | `compute/src/http_routes.py`<br>`_statement_worker()` | Parses time-travel clauses and resolves fully-qualified namespace identifiers dynamically into queryable sources. |
| **5. JIT Table Attachments** | *N/A (Backend Background Thread)* | `compute/src/iceberg.py` / `connectors.py`<br>`get_table_source()` | Dynamically attaches PyIceberg scan wrappers or remote database connections (Postgres/MySQL) into the session context. |
| **6. Materialization & Schema Analysis** | *N/A (Backend Background Thread)* | `compute/src/http_routes.py`<br>`_statement_worker()` | Executes `CREATE TABLE res_xxx AS {sql}` inside a `:memory:` DuckDB session, and fetches column names/counts without full Python row serialization. |
| **7. Server-Side Pagination** | `control/src/components/QueryTerminal.tsx`<br>`PaginatedResultTable` (`getRows`) | `compute/src/http_routes.py`<br>`get_task_results()` | Executes parameter-bound `LIMIT ? OFFSET ?` queries against the materialized table inside DuckDB to retrieve sliced chunks. |
| **8. Component Unmount / Unload** | `control/src/components/QueryTerminal.tsx`<br>`useEffect(handleUnload)` | `compute/src/http_routes.py`<br>`delete_task()` | Sends a keepalive `DELETE` trigger to drop the materialized table from memory and close active sessions when the user switches tabs or navigates away. |

---

## 3. Concise Phase Descriptions (AI Agent Cheat Sheet)

### Phase 1: Client-Side Submission & Reset
The React workspace enforces a **Single Active Result** pattern. Clicking "Run" immediately triggers `DELETE /api/v1/tasks/{taskId}` for any active task on the backend, which drops its corresponding `res_stmt_xxx` table inside DuckDB. The new query is then sent via `POST /api/v1/statements` to spin up a background worker.

### Phase 2: AST Analysis & Query Routing
The worker thread immediately starts and parses the statement.
1. **Time-Travel Analysis:** Rewrites temporal clauses (`FOR SYSTEM_TIME AS OF`) into parameters compatible with local Iceberg historical snapshot directories.
2. **Proxy Routing Check:** Determines if the target namespace is an attached database catalog. If so, it executes a pass-through connection query. If not, it executes a federated DuckDB local analytical query.

### Phase 3: Just-In-Time Catalog Resolution
The database registry translates 3-tier and 4-tier fully qualified tables (`catalog.database.schema.table`) using `Catalog.get_table_source()`.
* **PyIceberg Catalog:** Evaluates row-level metadata, strips prefix parameters, loads the parquet file paths list dynamically, and registers a DuckDB view `temp_arrow_xxx` referencing the paths.
* **Database Connectors:** Detaches any cached configurations and executes a fresh `ATTACH` query to mount the Postgres/MySQL database instance on-the-fly.

### Phase 4: In-Memory SQL Table Materialization
Rather than fetching all query rows into high-overhead Python list-of-dictionary structures, the backend executes:
`CREATE TABLE res_{stmt_task_id_sanitized} AS ({sql});`
This compiles and materializes the query results directly inside the session's in-memory space. The worker thread then runs `DESCRIBE res_xxx` to extract column schemas, and `SELECT COUNT(*) FROM res_xxx` to record the exact row count, transition status to `SUCCEEDED`, and sleep.

### Phase 5: Progressive Server-Side Pagination
The frontend React component mounts an infinite AG Grid binding the results datasource. As the user scrolls:
1. AG Grid calls `getRows` requesting a specific offset range (e.g. rows `0` to `100`).
2. The frontend triggers `GET /api/v1/tasks/{taskId}/results?startRow=0&endRow=100`.
3. The backend executes `SELECT * FROM res_xxx LIMIT ? OFFSET ?` against the active session's materialized table, serializing only the requested 100-row slice back to the client.

### Phase 6: Background TTL & Explicit Cleanup
To prevent memory leaks:
1. **Explicit Unmounts:** Leaving the Query page or closing a result card immediately triggers a keepalive `DELETE /api/v1/tasks/{taskId}` request to drop the materialized temporary tables and garbage-collect active connections.
2. **Background TTL Worker:** A Starlette background loop runs every 5 minutes, scanning `ACTIVE_CONNECTIONS`. Any session that has been inactive for more than 30 minutes is automatically detached, closed, and garbage-collected.
