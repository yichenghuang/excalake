# Excalake Technical Documentation Index

Welcome to the technical documentation for **Excalake**. This index organizes the architectural specifications, workflow diagrams, API references, and subsystem developer guides across the project.

---

## 1. Architecture & Execution Workflows

In-depth technical architecture documents featuring complete Mermaid sequence diagrams, state machines, and source code mapping tables:

* **[SQL Query Execution Flow & Caching Architecture](./architecture/query-flow.md)**
  * Details client-side SQL submission, session token routing, DuckDB execution, zero-copy Parquet read bypass, intermediate Parquet result caching (`QUERIES_DIR`), and background 24-hour TTL file garbage collection.
* **[Data Ingestion & ETL Transfer Architecture](./architecture/data-ingestion.md)**
  * Details the end-to-end data transfer lifecycle from external database connectors (PostgreSQL, MySQL, SQLite) or flat CSV files into local PyIceberg or Apache Polaris-managed Iceberg tables (backed by SeaweedFS/Generic S3 or local filesystem storage).
* **[Model Context Protocol (MCP) Server](./mcp.md)**
  * Details the AI agent integration architecture, FastMCP dual HTTP/SSE/stdio transports, Bearer authentication, AST safety validations, and read-only analytical tool reference.

---

## 2. API References & Schemas

Machine-readable OpenAPI 3.0 contracts defining REST endpoints, payload schemas, and response types:

* **[Backend OpenAPI Specification](../compute/openapi.yaml)**
  * Authoritative OpenAPI 3.0 specification for the Python backend engine, covering statements, tasks, ETL jobs, catalog discovery, table maintenance, and storage mappings.
* **[Frontend OpenAPI Contract](../control/openapi.yaml)**
  * Frontend API client schema mapping task statuses, columnar preview rows, and stage explore/inspect payloads.

---

## 3. Subsystem Development Guides

Implementation guides and build instructions for local development:

* **[Backend Engine & Abstractions (`compute/`)](../compute/README.md)**
  * Details the Python backend architecture, core abstractions (`Catalog`, `Storage`, `Source`, `Transform`, `Target`, `Job`, `Task`), environment configuration (`EXCALAKE_CATALOG`), and `uv`-based development tooling.
* **[Frontend Dashboard & Worksheet UI (`control/`)](../control/README.md)**
  * Details the React + Vite + TypeScript frontend architecture, Accordion navigation, Table Explorer, virtualized grid rendering (AG Grid / VirtualTable), and `pnpm`-based build instructions.
