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

## MCP Server

Excalake includes a built-in [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server powered by FastMCP, enabling AI assistants (such as Claude Desktop, Grok, and Cursor) to safely inspect schemas and run analytical queries over DuckDB and Apache Iceberg catalogs.

### Connection Configurations

**Local Process (`stdio`)** — for Claude Desktop or Cursor:

```json
{
  "mcpServers": {
    "excalake": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/excalake/compute", "python", "-m", "mcp.server"],
      "env": {
        "EXCALAKE_TOKEN": "your-access-token",
        "EXCALAKE_CATALOG_CONFIG": "/path/to/excalake/compute/catalog.cfg"
      }
    }
  }
}
```

**Remote HTTP / SSE** — for Grok, LibreChat, or tunneling:
* **URL**: `https://<host>/mcp` *(or `https://<host>/sse`)*
* **Header**: `Authorization: Bearer <EXCALAKE_TOKEN>` *(or `?token=<EXCALAKE_TOKEN>`)*

### Available Tools

| Tool | Description | Key Parameters |
| :--- | :--- | :--- |
| `list_tables` | Lists all tables and views in DuckDB and registered Iceberg catalogs. | *None* |
| `get_table_schema` | Returns column names, data types, and up to 3 sample rows. | `table_name` (*string*, required) |
| `query_data` | Executes read-only SQL queries (`SELECT`/`WITH`) capped to 100 rows. | `sql` (*string*, required) |

*(Resources & Prompts: None. Excalake uses dynamic analytical tools.)*

### Example Prompts

- *"What tables are available in my Excalake warehouse?"*
- *"Show me the schema and sample rows for the transactions table."*
- *"Calculate the top 5 users by total transaction amount."*

For detailed setup, dual-transport routing, and troubleshooting, see the [MCP Server Guide](./docs/mcp.md).

## Documentation

Explore the documentation for more details:

| Documentation | Description |
| :--- | :--- |
| [Technical Documentation](./docs/README.md) | Architecture guides, workflows, and technical references. |
| [MCP Server Guide](./docs/mcp.md) | AI agent integration, client setups, and tool references. |
| [Query Execution](./docs/architecture/query-flow.md) | SQL execution, query processing, and result caching. |
| [Data Ingestion](./docs/architecture/data-ingestion.md) | Database and CSV ingestion workflows. |
| [Backend Documentation](./compute/README.md) | Backend architecture, components, and development. |
| [Frontend Documentation](./control/README.md) | React UI architecture and frontend development. |
| [REST API](./compute/openapi.yaml) | OpenAPI specification for backend endpoints. |



