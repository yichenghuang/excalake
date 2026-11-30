# Excalake


**Your data warehouse. Your infrastructure. Your control.**

Excalake is a lightweight, self-hosted analytical data platform built on **DuckDB** and **Apache Iceberg**. It unifies data from relational databases, files, and object storage into an open, SQL-accessible environment — without requiring your data to move to a cloud-managed warehouse.

Designed for flexible deployment, Excalake runs locally, in Docker, or as a service in private cloud and Kubernetes environments. It provides SQL and REST APIs for integration with existing applications and workflows.

## Why Excalake?

- **Local-First & Self-Hosted** — Keep your data and analytics within your own infrastructure. No mandatory cloud services or external dependencies.
- **DuckDB-Powered Analytics** — Fast analytical SQL execution with efficient Parquet scanning and disk-based caching.
- **Open Data Formats** — Work with Apache Iceberg and Parquet, avoiding proprietary storage formats and vendor lock-in.
- **Flexible Storage** — Use local filesystems, multi-tier HDD/SSD storage, or S3-compatible object storage such as SeaweedFS, MinIO, and AWS S3.
- **Unified Data Access** — Connect to relational databases, Iceberg catalogs, and external data sources from one workspace.
- **Built-in Data Ingestion** — Transfer data from databases and CSV files into Iceberg tables, with automatic schema evolution.
- **Interactive SQL Workspace** — Explore datasets, execute SQL queries, inspect results, and manage your analytical tables through a browser-based interface.

## Quick Start

The easiest way to run Excalake is with Docker.

### Option 1: Docker (Recommended)

**1. Build the image**

```bash
docker build -t excalake .
```

**2. Start Excalake**

```bash
docker run -d \
  -p 8000:8000 \
  -v $(pwd)/data:/app/compute/data \
  --name excalake \
  excalake
```

**3. Open your workspace**

```bash
docker logs excalake
```

Follow the quick-connect link in the startup logs to open Excalake in your browser.

### Option 2: Local Development

**1. Build the frontend**

```bash
cd control
pnpm install
pnpm run build
cd ..
```

**2. Start the backend**

```bash
cd compute
uv sync
EXCALAKE_UI=true uv run uvicorn --app-dir src main:app --host 0.0.0.0 --port 8000
```

Open the quick-connect link printed in the terminal.

## Configuration

Excalake can be configured through environment variables or a JSON configuration file.

| Variable | Description |
| :--- | :--- |
| `EXCALAKE_TOKEN` | Workspace authentication token. Automatically generated if not specified. |
| `EXCALAKE_UI` | Enable serving the built-in React UI. |
| `EXCALAKE_CATALOG` | Path to the catalog and storage configuration file. |
| `EXCALAKE_CACHE` | Directory for query caching and DuckDB temporary files. |

See the [Configuration Guide](./docs/configuration.md) for storage, catalog, and connection settings.

## Documentation

Explore the documentation for more details:

| Documentation | Description |
| :--- | :--- |
| [Technical Documentation](./docs/README.md) | Architecture guides, workflows, and technical references. |
| [Query Execution](./docs/architecture/query-flow.md) | SQL execution, query processing, and result caching. |
| [Data Ingestion](./docs/architecture/data-ingestion.md) | Database and CSV ingestion workflows. |
| [Backend Documentation](./compute/README.md) | Backend architecture, components, and development. |
| [Frontend Documentation](./control/README.md) | React UI architecture and frontend development. |
| [REST API](./compute/openapi.yaml) | OpenAPI specification for backend endpoints. |



