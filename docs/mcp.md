# Model Context Protocol (MCP) Server

Excalake includes a built-in **Model Context Protocol (MCP)** server built on [FastMCP](https://github.com/modelcontextprotocol/python-sdk). It enables AI agents (such as Claude Desktop, Grok, Cursor, Windsurf, or custom LLM orchestrators) to securely discover schemas and run analytical queries across DuckDB and registered Apache Iceberg catalogs.

---

## 1. Architecture & Transport Modes

The Excalake MCP server supports both network-based HTTP transports and local stdio process execution:

```
┌────────────────────────────────────────────────────────┐
│               AI Clients & Connectors                  │
│   (Grok, Claude Desktop, Cursor, Windsurf, Custom)     │
└──────────────┬──────────────────────────┬──────────────┘
               │                          │
       HTTP / SSE Transport         stdio Transport
               │                          │
┌──────────────▼──────────────────────────▼──────────────┐
│                  Excalake MCP Server                   │
│                    (FastMCP Engine)                    │
│                                                        │
│  - Token Authentication (Bearer / Query Param)         │
│  - AST Safety Filter (sqlglot read-only validation)    │
│  - Dynamic Iceberg Catalog Resolution                  │
└──────────────┬──────────────────────────┬──────────────┘
               │                          │
         Local DuckDB             Apache Iceberg
       In-Memory Engine           Table Catalogs
```

### Supported Transports

1. **Dual HTTP Transport (`/mcp`)**:
   * **Streamable HTTP**: Modern MCP transport (MCP 2024-11-05 spec) supporting `POST /mcp` JSON-RPC and `DELETE /mcp` session termination.
   * **Server-Sent Events (SSE)**: Classic MCP SSE transport mounted at `/sse`, `/messages`, `/mcp/sse`, and `/mcp/messages`. The `/mcp` root automatically dispatches `GET`/`HEAD` requests to the SSE handler.
2. **Standard I/O (`stdio`)**:
   * Direct standard input/output execution for local agent workflows.

---

## 2. Setup & Authentication

### Environment Variables

| Variable | Description | Default |
| :--- | :--- | :--- |
| `EXCALAKE_TOKEN` | Bearer token required for all MCP HTTP endpoints. | Auto-generated on startup |
| `EXCALAKE_CATALOG_CONFIG` | Path to the storage and catalog configuration file (`catalog.cfg`). | `./catalog.cfg` |
| `PORT` | HTTP port for the Excalake backend service. | `8000` |

### Authentication Modes

* **Authorization Header**: `Authorization: Bearer <EXCALAKE_TOKEN>`
* **URL Query Parameter**: `https://<host>/mcp?token=<EXCALAKE_TOKEN>` (ideal for web connectors that do not permit custom headers)

---

## 3. Client Connection Configurations

### Option A: Local Process (`stdio`)

Add this configuration to your client's MCP configuration file (e.g. `claude_desktop_config.json` for Claude Desktop, or `.cursor/mcp.json` for Cursor):

```json
{
  "mcpServers": {
    "excalake": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "/absolute/path/to/excalake/compute",
        "python",
        "-m",
        "mcp.server"
      ],
      "env": {
        "EXCALAKE_CATALOG_CONFIG": "/absolute/path/to/excalake/compute/catalog.cfg",
        "EXCALAKE_TOKEN": "your-secure-token-here"
      }
    }
  }
}
```

### Option B: Remote HTTP / SSE Service (Grok, LibreChat, Tailscale Funnel)

For remote web connectors like **Grok (xAI)**, connect via your Excalake HTTP endpoint:

* **URL**: `https://<your-host>/mcp` *(or `https://<your-host>/sse`)*
* **Headers**:
  ```json
  {
    "Authorization": "Bearer <EXCALAKE_TOKEN>"
  }
  ```
* **Query Parameter Alternative**: If the client does not support custom headers, supply the token directly in the URL:
  `https://<your-host>/mcp?token=<EXCALAKE_TOKEN>`

---

## 4. MCP Tools Reference

The Excalake MCP server provides three read-only analytical tools:

| Tool Name | Description | Key Parameters | Return Type |
| :--- | :--- | :--- | :--- |
| `list_tables` | Lists all available tables and views in DuckDB and registered Iceberg catalogs (including recursive schemas). | *None* | JSON array of table metadata objects |
| `get_table_schema` | Validates a table identifier, returning column names, data types (via `DESCRIBE`), and up to 3 sample rows. | `table_name` (*string*, required): Name or identifier of table (e.g. `'transactions'`, `'local.default.public.transactions'`) | JSON object with `table`, `columns`, and `sample_rows` |
| `query_data` | Executes a read-only SQL query against DuckDB and registered catalogs. Rejects DDL/DML, caps results at 100 rows, and returns syntax errors for agent self-correction. | `sql` (*string*, required): Read-only SQL `SELECT` or `WITH` statement | JSON object with `columns`, `row_count`, `rows`, and `capped_at_100` |

### Resources & Prompts

* **Resources**: None. Excalake uses dynamic SQL tools rather than static file resources.
* **Prompts**: None registered. System prompts are determined by the calling LLM agent.

---

## 5. Security & Safety Model

1. **Read-Only Enforcement**: Every query passed to `query_data` is parsed into an Abstract Syntax Tree (AST) using `sqlglot`. Disallowed statement types (`INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `ALTER`, `ATTACH`, `DETACH`, `COPY`, `PRAGMA`) are immediately rejected.
2. **Row Capping**: Query results are capped at 100 rows to prevent memory exhaustion and token-context overflow in client LLMs.
3. **AST Table Federation**: When an agent references an Iceberg table by name (e.g. `SELECT * FROM transactions`), the server automatically resolves and binds the table to a temporary Arrow view in DuckDB on demand.
4. **Scanner Protection**: The server automatically filters scanner noise and returns `404 Not Found` for unauthorized path scans (`/.env`, `/.git`, `*.sql`, `*.key`), keeping logs clean when exposed through tunneling services.

---

## 6. Example Natural Language Prompts

You can use the following prompts with your connected AI agent:

* **Discovery**:
  > *"What tables and views are currently available in my Excalake warehouse?"*
* **Inspection**:
  > *"Inspect the schema and give me 3 sample records from the transactions table."*
* **Analysis**:
  > *"Find the top 5 users by total transaction volume and calculate their average spend."*

---

## 7. Troubleshooting

* **`401 Unauthorized`**: Verify that your `Authorization: Bearer <token>` header or `?token=<token>` parameter matches the active `EXCALAKE_TOKEN` displayed in the Excalake startup banner.
* **`405 Method Not Allowed` on session exit**: Ensure the backend is running the latest build supporting the HTTP `DELETE` method on `/mcp`.
* **Host Header Mismatch / DNS Rebinding**: When running behind Tailscale Funnel or reverse proxies, ensure requests route to `/mcp` or `/sse`. FastMCP DNS rebinding protection is disabled by default in Excalake to allow proxy hostnames (`*.ts.net`).
