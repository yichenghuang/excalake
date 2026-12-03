"""
Excalake MCP Tools: Exposes read-only DuckDB and Iceberg querying tools
for AI Agents via FastMCP.
"""

import json
import logging
import datetime
import decimal
import uuid
from typing import Any, Dict, List

import sqlglot
import sqlglot.expressions as exp

from state import db_instance
from storage import init_duckdb_storage_connection
from iceberg import catalog_manager
from .server import mcp

logger = logging.getLogger("excalake.mcp.tools")


def serialize_mcp_val(val: Any) -> Any:
    """Recursively converts DuckDB result objects into JSON-serializable primitives."""
    if val is None:
        return None
    if isinstance(val, (datetime.datetime, datetime.date, datetime.time)):
        return val.isoformat()
    if isinstance(val, decimal.Decimal):
        return float(val)
    if isinstance(val, bytes):
        return val.hex()
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, (list, tuple)):
        return [serialize_mcp_val(x) for x in val]
    if isinstance(val, dict):
        return {str(k): serialize_mcp_val(v) for k, v in val.items()}
    return val


def _get_all_catalog_namespaces(raw_cat, parent: tuple = ()) -> List[tuple]:
    """Recursively retrieves all namespace tuples from a PyIceberg catalog."""
    all_ns: List[tuple] = []
    try:
        children = raw_cat.list_namespaces(parent) if parent else raw_cat.list_namespaces()
        for child in children:
            all_ns.append(child)
            all_ns.extend(_get_all_catalog_namespaces(raw_cat, child))
    except Exception:
        pass
    return all_ns


def resolve_table_in_duckdb(conn, table_name: str) -> str:
    """
    Symmetrically resolves a table identifier (e.g. 'transactions' or 'local.default.public.transactions')
    by checking DuckDB directly first, and falling back to registering Iceberg catalog tables dynamically.
    Returns the resolved SQL-executable view or table name.
    """
    clean_name = table_name.strip().strip('"').strip('`')
    # 1. Try directly in DuckDB
    try:
        conn.execute(f'DESCRIBE "{clean_name}";')
        return f'"{clean_name}"'
    except Exception:
        pass

    # 2. Check registered Iceberg catalogs
    catalogs = catalog_manager.list_catalogs() if hasattr(catalog_manager, "list_catalogs") else list(catalog_manager._catalogs.keys())
    for cat_name in catalogs:
        if cat_name in ("excaflake",):
            continue
        cat = catalog_manager.get_catalog(cat_name)
        if not cat:
            continue
        try:
            tbl_src = cat.get_table_source(conn, clean_name)
            return tbl_src
        except Exception:
            pass

    return f'"{clean_name}"'


@mcp.tool()
def list_tables() -> str:
    """
    Lists all available tables and views in DuckDB and registered Iceberg catalogs.
    Returns a formatted JSON array of available tables, schemas, and table types.
    """
    tables_result: List[Dict[str, Any]] = []
    conn = db_instance.cursor()
    try:
        init_duckdb_storage_connection(conn)

        # 1. Query DuckDB active tables and views
        try:
            rows = conn.execute("""
                SELECT table_schema, table_name, table_type
                FROM information_schema.tables
                WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
                ORDER BY table_schema, table_name;
            """).fetchall()

            for r in rows:
                schema_name, tbl_name, tbl_type = r[0], r[1], r[2]
                full_name = f"{schema_name}.{tbl_name}" if schema_name not in ("main", "memory") else tbl_name
                tables_result.append({
                    "schema": schema_name,
                    "table_name": tbl_name,
                    "type": tbl_type,
                    "full_name": full_name
                })
        except Exception as e:
            logger.debug(f"Failed to query information_schema.tables: {e}")

        # 2. Query registered Iceberg catalogs
        try:
            catalogs_to_check = catalog_manager.list_catalogs() if hasattr(catalog_manager, "list_catalogs") else list(catalog_manager._catalogs.keys())
            for cat_name in catalogs_to_check:
                if cat_name in ("excaflake",):
                    continue
                cat = catalog_manager.get_catalog(cat_name)
                if not cat or not getattr(cat, "is_connected", True):
                    continue
                try:
                    raw_cat = getattr(cat, "_catalog", None)
                    if raw_cat and hasattr(raw_cat, "list_namespaces"):
                        all_ns = _get_all_catalog_namespaces(raw_cat)
                        for ns in all_ns:
                            try:
                                for tbl_ident in raw_cat.list_tables(ns):
                                    tbl_parts = list(tbl_ident) if isinstance(tbl_ident, (tuple, list)) else [str(tbl_ident)]
                                    tbl_name = tbl_parts[-1]
                                    sch_name = ".".join(tbl_parts[:-1]) if len(tbl_parts) > 1 else "default"
                                    full_name = f"{cat_name}.{sch_name}.{tbl_name}"
                                    if not any(t.get("full_name") == full_name for t in tables_result):
                                        tables_result.append({
                                            "catalog": cat_name,
                                            "schema": sch_name,
                                            "table_name": tbl_name,
                                            "type": "ICEBERG TABLE",
                                            "full_name": full_name
                                        })
                            except Exception:
                                pass
                except Exception as cat_err:
                    logger.debug(f"Failed to list tables for catalog '{cat_name}': {cat_err}")
        except Exception as list_err:
            logger.debug(f"Failed to iterate catalogs: {list_err}")

        return json.dumps(tables_result, indent=2)
    finally:
        conn.close()


@mcp.tool()
def get_table_schema(table_name: str) -> str:
    """
    Validates table_name against existing tables and views, returning column names,
    data types (via DESCRIBE), and up to 3 sample rows.

    Parameters:
        table_name: The name or identifier of the table (e.g. 'transactions' or 'local.default.public.transactions').
    """
    clean_name = table_name.strip()
    if not clean_name:
        return json.dumps({"error": "Table name parameter cannot be empty."})

    conn = db_instance.cursor()
    try:
        init_duckdb_storage_connection(conn)

        resolved_tbl = resolve_table_in_duckdb(conn, clean_name)

        # Describe columns and types
        try:
            desc_res = conn.execute(f"DESCRIBE {resolved_tbl};").fetchall()
        except Exception as desc_err:
            return json.dumps({
                "error": f"Table '{table_name}' not found or cannot be described: {str(desc_err)}"
            }, indent=2)

        columns = [{"name": row[0], "type": str(row[1])} for row in desc_res]

        # Fetch up to 3 sample rows
        sample_rows_data = []
        try:
            sample_res = conn.execute(f"SELECT * FROM {resolved_tbl} LIMIT 3;").fetchall()
            sample_rows_data = [[serialize_mcp_val(v) for v in row] for row in sample_res]
        except Exception as sample_err:
            logger.debug(f"Failed to fetch sample rows for '{table_name}': {sample_err}")

        return json.dumps({
            "table": table_name,
            "columns": columns,
            "sample_rows": sample_rows_data
        }, indent=2)
    finally:
        conn.close()


@mcp.tool()
def query_data(sql: str) -> str:
    """
    Executes a read-only SQL query against DuckDB and registered catalogs.
    Enforces read-only safety (SELECT / WITH queries only; no DDL or DML).
    Caps results to 100 rows and returns descriptive DuckDB error strings on failure so the agent can self-correct.

    Parameters:
        sql: The SQL query statement to execute.
    """
    clean_sql = sql.strip().rstrip(";")
    if not clean_sql:
        return json.dumps({"error": "SQL query parameter cannot be empty."})

    # 1. Prevent raw administrative commands
    sql_upper = clean_sql.upper()
    dangerous_keywords = ["ATTACH ", "DETACH ", "COPY ", "INSTALL ", "LOAD ", "PRAGMA "]
    for kw in dangerous_keywords:
        if kw in sql_upper:
            return json.dumps({
                "error": f"Permission denied: Statement contains disallowed administrative command '{kw.strip()}'."
            }, indent=2)

    # 2. Validate read-only query using sqlglot
    try:
        statements = sqlglot.parse(clean_sql)
    except Exception as parse_err:
        return json.dumps({
            "error": f"SQL syntax parsing error: {str(parse_err)}"
        }, indent=2)

    if not statements or len(statements) != 1:
        return json.dumps({
            "error": "Only single SQL statements are allowed."
        }, indent=2)

    stmt = statements[0]
    if not isinstance(stmt, exp.Select):
        return json.dumps({
            "error": "Permission denied: Only read-only SELECT or WITH queries are permitted."
        }, indent=2)

    # Disallow DDL, DML, and dangerous modifications
    disallowed_nodes = (
        exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter,
        exp.Command, exp.Transaction, exp.Commit, exp.Rollback
    )
    for disallowed in disallowed_nodes:
        if list(stmt.find_all(disallowed)):
            return json.dumps({
                "error": f"Permission denied: Statement contains disallowed component '{disallowed.__name__}'. Query must be strictly read-only."
            }, indent=2)

    # 3. Execute query safely using a thread-safe DuckDB cursor
    conn = db_instance.cursor()
    try:
        init_duckdb_storage_connection(conn)

        # Symmetrically resolve any referenced Iceberg tables in AST
        try:
            should_rewrite = False
            for table_node in stmt.find_all(exp.Table):
                parts = [p.name for p in table_node.parts]
                if not parts:
                    continue
                tbl_part = parts[-1]
                if tbl_part and tbl_part.lower().strip() in ("iceberg_scan", "read_csv_auto", "read_parquet", "values"):
                    continue
                full_spec = ".".join(parts)
                resolved = resolve_table_in_duckdb(conn, full_spec)
                clean_resolved = resolved.strip('"').strip('`')
                if clean_resolved != full_spec and clean_resolved != tbl_part:
                    new_table = exp.Table(this=exp.to_identifier(clean_resolved, quoted=True))
                    if table_node.args.get("alias"):
                        new_table.set("alias", table_node.args["alias"])
                    table_node.replace(new_table)
                    should_rewrite = True
            if should_rewrite:
                clean_sql = stmt.sql("duckdb")
        except Exception as rewrite_err:
            logger.debug(f"Query table resolution warning: {rewrite_err}")

        try:
            rel = conn.execute(clean_sql)
            col_names = [d[0] for d in rel.description] if rel.description else []
            rows = rel.fetchmany(100)
            serialized_rows = [[serialize_mcp_val(v) for v in row] for row in rows]

            return json.dumps({
                "columns": col_names,
                "row_count": len(rows),
                "rows": serialized_rows,
                "capped_at_100": len(rows) == 100
            }, indent=2)
        except Exception as exec_err:
            # Return descriptive DuckDB error string so LLM agent can self-correct query syntax
            return json.dumps({
                "error": f"DuckDB execution error: {str(exec_err)}"
            }, indent=2)
    finally:
        conn.close()
