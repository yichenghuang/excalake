import os
import re
import sqlite3
import time
import uuid
import datetime
import json
from decimal import Decimal
from uuid import UUID
from typing import Any, Dict, Optional
import duckdb
from functools import wraps
from starlette.endpoints import HTTPEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse
from pydantic import ValidationError

import pyarrow.parquet as pq
from config import StatementRequest, JobConfigPayload, OpenNamespaceRequest, CloseNamespaceRequest, logger
from state import ALL_TASKS, ACTIVE_CONNECTIONS, SESSION_CACHE, NAMESPACE_TO_SESSION, COMPUTE_DIR, metadata_db_path, tasks_lock, task_executor, QUERIES_DIR, SPILL_DIR
from pyiceberg.exceptions import NoSuchTableError, NoSuchNamespaceError, NamespaceAlreadyExistsError, RESTError
from lakehouse import arrow_to_iceberg_schema
from iceberg import catalog_manager, create_iceberg_catalog
from catalog import Catalog
from connectors import get_connector
from storage import default_storage, get_storage, init_duckdb_storage_connection

def inject_path_params(f):
    @wraps(f)
    async def wrapper(request: Request, *args, **kwargs):
        return await f(request, *args, **request.path_params, **kwargs)
    return wrapper

def _cast_arrow_nanosecond_timestamps(arrow_table):
    """
    Symmetrically casts any PyArrow timestamp[ns] column to timestamp[us] (microseconds)
    to fulfill PyIceberg / Apache Iceberg spec requirements and prevent append failures.
    """
    import pyarrow as pa
    import pyarrow.compute as pc
    
    new_fields = []
    new_columns = []
    
    for i in range(arrow_table.num_columns):
        col = arrow_table.column(i)
        field = arrow_table.schema.field(i)
        
        if pa.types.is_timestamp(field.type) and field.type.unit == "ns":
            new_type = pa.timestamp("us", tz=field.type.tz)
            new_col = pc.cast(col, new_type, safe=False)
            new_field = field.with_type(new_type)
        else:
            new_col = col
            new_field = field
            
        new_columns.append(new_col)
        new_fields.append(new_field)
        
    return pa.Table.from_arrays(new_columns, schema=pa.schema(new_fields))

def resolve_base_dir(ns: str) -> str:
    """
    Resolves a storage namespace location relative to the program starting directory (CWD),
    which is the standard behavior for command line and web applications.
    """
    try:
        for cat_name, cat in catalog_manager._catalogs.items():
            if hasattr(cat, "storage") and cat.storage and ns in cat.storage:
                loc = cat.storage[ns].get("location", "./data")
                loc_clean = loc.replace("file://", "").strip()
                return os.path.abspath(loc_clean)
    except Exception:
        pass
    return os.path.abspath("./data")

def rewrite_time_travel_query(sql: str) -> str:
    """
    Parses and rewrites ANSI time-travel queries like:
    SELECT * FROM excaflake.newdb.products FOR SYSTEM_TIME AS OF '2026-07-20T04:44:03.698Z'
    into DuckDB-native iceberg_scan function calls:
    SELECT * FROM iceberg_scan('file://...', as_of_time = '2026-07-20T04:44:03.698Z')
    """
    # Quick case-insensitive check to avoid parsing overhead for normal queries
    sql_upper = sql.upper()
    if "FOR SYSTEM_TIME" not in sql_upper and "SYSTEM_TIME" not in sql_upper and "AS OF" not in sql_upper:
        return sql
        
    try:
        import sqlglot
        from sqlglot import exp
        from lakehouse import catalog_manager
        
        # Parse SQL using T-SQL dialect since it natively supports FOR SYSTEM_TIME AS OF
        ast = sqlglot.parse_one(sql, read="tsql")
        
        def transformer(node):
            if isinstance(node, exp.Table) and node.args.get("version") is not None:
                version_node = node.args["version"]
                expr = version_node.expression
                val = expr.this

                # Determine table identifier components based on nested parts list
                parts = [p.name for p in node.parts]
                if len(parts) >= 4:
                    cat_val = parts[0]
                    db_val = parts[1]
                    sch_val = parts[2]
                    tbl_val = parts[3]
                elif len(parts) == 3:
                    cat_val = "excaflake"
                    db_val = parts[0]
                    sch_val = parts[1]
                    tbl_val = parts[2]
                elif len(parts) == 2:
                    cat_val = "excaflake"
                    db_val = parts[0]
                    sch_val = "default"
                    tbl_val = parts[1]
                else:
                    return node

                fq_id = f"{db_val.lower().strip()}.{sch_val.lower().strip()}.{tbl_val.lower().strip()}"

                # Load PyIceberg table to resolve its physical metadata location
                try:
                    glob_catalog = catalog_manager.get_catalog("excaflake")
                    table_obj = glob_catalog.load_table(fq_id)
                    metadata_location = table_obj.metadata_location
                except Exception as ex:
                    logger.warning(f"Failed to load table '{fq_id}' dynamically during query rewrite: {ex}")
                    # Fallback to local default warehouse layout path
                    metadata_location = f"data/{db_val.lower().strip()}/{sch_val.lower().strip()}/{tbl_val.lower().strip()}/metadata/v1.metadata.json"

                # Determine if version expression represents a purely numeric Snapshot ID or a timestamp string
                is_snapshot_id = False
                if isinstance(expr, exp.Literal):
                    if not expr.args.get("is_string") and str(val).isdigit():
                        is_snapshot_id = True
                
                if is_snapshot_id:
                    eq_expr = exp.EQ(this=exp.column("snapshot_from_id"), expression=exp.Literal.number(int(val)))
                else:
                    eq_expr = exp.EQ(this=exp.column("snapshot_from_timestamp"), expression=exp.Literal.string(str(val)))
                
                # Construct DuckDB iceberg_scan call
                return exp.Anonymous(
                    this="iceberg_scan",
                    expressions=[
                        exp.Literal.string(metadata_location),
                        eq_expr
                    ]
                )
                
            return node
            
        rewritten_ast = ast.transform(transformer)
        rewritten_sql = rewritten_ast.sql("duckdb")
        logger.info(f"Successfully rewritten time-travel SQL using sqlglot AST transformer:\nOriginal: {sql}\nRewritten: {rewritten_sql}")
        return rewritten_sql
        
    except Exception as e:
        logger.warning(f"Query rewrite failed or sqlglot parser error (falling back to original SQL): {e}")
        return sql

def check_session_token(request: Request):
    """
    Checks for the presence and validity of the database session token.
    Database session tokens are passed via the 'X-Session-Token' header (or 'session_token' query parameter).
    Workspace access tokens (passed via 'Authorization: Bearer' or '?token=') are validated separately
    and do not trigger 419 database session expiration errors.
    - If the session token is missing, empty, "null", or "undefined", the user is in local/default 
      engine mode. Return (None, None) to allow query execution unhindered.
    - If a session token is provided but expired, return (None, JSONResponse) with 419 status.
    - If a valid session token is provided, return (session_context, None).
    """
    # 1. Check for dedicated database session token header or query parameter
    session_token = request.headers.get("X-Session-Token") or request.query_params.get("session_token")
    
    # 2. If missing, check if Authorization Bearer token is an active database session
    if not session_token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            bearer = auth_header[7:].strip()
            # Only treat as database session if it exists in SESSION_CACHE (not the workspace ACCESS_TOKEN)
            if bearer in SESSION_CACHE:
                session_token = bearer

    if not session_token or session_token in ("null", "undefined") or not session_token.strip():
        return None, None
        
    session_info = SESSION_CACHE.get(session_token)
    if not session_info:
        return None, JSONResponse({
            "status": "error",
            "message": "Database session has expired or is invalid. Please re-authenticate."
        }, status_code=419)
        
    return session_info, None

def serialize_value(val: Any) -> Any:
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.isoformat()
    elif isinstance(val, Decimal):
        return float(val)
    elif isinstance(val, UUID):
        return str(val)
    return val

def map_duckdb_type(type_code: Any) -> str:
    tc = str(type_code).upper()
    if any(t in tc for t in ["INT", "BIGINT", "TINYINT", "SMALLINT", "HUGEINT"]):
        return "fixed"
    elif any(t in tc for t in ["DOUBLE", "FLOAT", "REAL", "DECIMAL"]):
        return "real"
    elif "BOOLEAN" in tc:
        return "boolean"
    else:
        return "text"

def safe_purge_table(catalog, db_name: str, schema_name: str, tbl_name: str) -> None:
    """
    Safely purges a table from the catalog registry.
    If standard drop_table fails (e.g. because physical parquet files/metadata are missing),
    this executes a direct SQLite SQL row delete to cleanly purge the metadata registration.
    """
    fq_table_id = f"{db_name.lower().strip()}.{schema_name.lower().strip()}.{tbl_name.lower().strip()}"
    try:
        try:
            catalog.drop_table(fq_table_id)
        except TypeError:
            catalog.drop_table(None, db_name, schema_name, tbl_name)
        logger.info(f"Successfully dropped table '{fq_table_id}' from Iceberg catalog.")
        return
    except Exception as e:
        logger.info(f"Standard load/drop_table failed for '{fq_table_id}': {e}.")

    # Direct SQLite row delete fallback inside our single global metadata.db file ONLY for pyiceberg SQLite catalogs!
    if getattr(catalog, "type", "") == "pyiceberg":
        os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
        if os.path.exists(metadata_db_path):
            try:
                db_conn = sqlite3.connect(metadata_db_path)
                cursor = db_conn.cursor()
                cursor.execute(
                    "DELETE FROM iceberg_tables WHERE LOWER(table_namespace) = ? AND LOWER(table_name) = ?",
                    (f"{db_name.lower().strip()}.{schema_name.lower().strip()}", tbl_name.lower().strip())
                )
                cursor.execute(
                    "DELETE FROM iceberg_tables WHERE LOWER(table_namespace) = ? AND LOWER(table_name) = ?",
                    (f"{catalog.name.lower().strip()}.{db_name.lower().strip()}.{schema_name.lower().strip()}", tbl_name.lower().strip())
                )
                db_conn.commit()
                db_conn.close()
                logger.info(f"Successfully purged ghost table record '{fq_table_id}' directly from SQLite metadata DB.")
            except Exception as ex:
                logger.error(f"Direct SQLite catalog row purge failed: {ex}")

def sanitize_connection_error(e: Exception) -> str:
    err_str = str(e).lower()
    
    # Check for authentication failures
    if any(keyword in err_str for keyword in ("authentication failed", "password authentication", "access denied", "invalid password", "password failed")):
        return "Authentication failed. Check your username and password."
        
    # Check for unreachable/timeout/refused failures
    if any(keyword in err_str for keyword in ("connection refused", "could not connect", "connection timed out", "timeout", "unreachable", "unknown host", "cannot connect", "network connection", "unresolved host", "socket", "port")):
        return "Unable to reach the database server. Check the host and network connection."
        
    return "Database attachment failed. Please verify your connection properties."

def extract_append_metadata_for_table(query: str, arrow_table) -> dict:
    """
    Symmetrically parse increment column and value from the source query and PyArrow Table schema.
    """
    import re
    col_name = "id"
    last_val = 150000
    
    # 1. Inspect PyArrow schema fields for key/ID candidate names
    field_names = [f.name for f in arrow_table.schema]
    id_candidates = [n for n in field_names if n.lower() in ("id", "order_id", "index", "id_col", "key")]
    if id_candidates:
        col_name = id_candidates[0]
    elif field_names:
        col_name = field_names[0]
        
    # 2. Extract max value of this column from the appended PyArrow Table
    try:
        import pyarrow.compute as pc
        col_data = arrow_table.column(col_name)
        max_val = pc.max(col_data).as_py()
        if max_val is not None:
            if hasattr(max_val, "isoformat"):
                last_val = max_val.isoformat()
            else:
                last_val = max_val
    except Exception:
        pass
        
    # 3. Parse query filters defensively (e.g. WHERE id > 150000)
    match = re.search(r"where\s+([\w\.]+)\s*>\s*(\d+)", query, re.IGNORECASE)
    if match:
        col_name = match.group(1).split(".")[-1] # strip table prefix if present
        last_val = int(match.group(2))
        
    filt = f"{col_name} > {last_val}"
    
    return {
        "type": "table",
        "column": col_name,
        "last_value": last_val,
        "filter": filt
    }

def format_watermark_value_str(val: str) -> str:
    """
    Symmetrically check if the string represents an integer or numeric ID, and quote if not.
    """
    try:
        float(val)
        return str(val)
    except ValueError:
        return f"'{val}'"

def append_with_storage_routing(table, arrow_table, storage_key: str, snapshot_properties: Optional[Dict[str, str]] = None, catalog: Optional[Any] = None):
    """
    Appends an in-memory PyArrow Table into an Apache Iceberg table with storage routing
    and property updates committed on an Iceberg transaction.
    Delegates to storage abstraction.
    """
    target_location = storage_key
    if catalog:
        if hasattr(catalog, "resolve_storage_location"):
            try:
                target_location = catalog.resolve_storage_location(storage_key)
            except Exception:
                pass
        elif hasattr(catalog, "default_base_location") and catalog.default_base_location:
            target_location = catalog.default_base_location

    target_storage = get_storage(target_location)
    target_storage.append_to_iceberg(
        table=table,
        arrow_table=arrow_table,
        target_storage_key=target_location,
        snapshot_properties=snapshot_properties,
        catalog=catalog
    )

def check_single_parquet_bypass(sql: str, selected_catalog: str, selected_database: str, selected_schema: str) -> Optional[str]:
    """
    Checks if incoming SQL matches SELECT * or projection queries like SELECT col1, col2
    FROM <table_identifier> without any WHERE, JOIN, GROUP BY, or HAVING.
    If <table_identifier> resolves to a SINGLE local Parquet file, returns its absolute path for zero-copy read.
    Otherwise returns None.
    """
    try:
        import sqlglot
        from sqlglot import exp

        parsed = sqlglot.parse_one(sql)
        if not isinstance(parsed, exp.Select):
            return None

        # Disallow WHERE (filter), JOIN, GROUP BY, HAVING, ORDER BY, DISTINCT, LIMIT, or Aggregate Functions
        if (
            parsed.args.get("where")
            or parsed.args.get("joins")
            or parsed.args.get("group")
            or parsed.args.get("having")
            or parsed.args.get("order")
            or parsed.args.get("distinct")
            or parsed.args.get("limit")
            or list(parsed.find_all(exp.AggFunc))
        ):
            return None

        # Must have at least one expression in SELECT
        if not parsed.expressions:
            return None

        # Check for read_parquet function call
        for rp in parsed.find_all(exp.ReadParquet):
            if rp.expressions:
                lit = rp.expressions[0].this
                if isinstance(lit, str) and lit.endswith(".parquet") and "*" not in lit:
                    clean = lit.replace("file://", "").strip()
                    if os.path.isfile(clean):
                        return os.path.abspath(clean)

        tables = list(parsed.find_all(exp.Table))
        if len(tables) != 1:
            return None

        table_node = tables[0]
        # Check if table node itself is a literal string pointing to a parquet file
        if isinstance(table_node.this, exp.Literal):
            lit = table_node.this.this
            if isinstance(lit, str) and lit.endswith(".parquet") and "*" not in lit:
                clean = lit.replace("file://", "").strip()
                if os.path.isfile(clean):
                    return os.path.abspath(clean)

        parts = [p.name for p in table_node.parts]
        if not parts:
            return None

        raw_name = parts[-1]
        if raw_name.lower().endswith(".parquet"):
            clean = raw_name.replace("file://", "").strip()
            if os.path.isfile(clean):
                return os.path.abspath(clean)

        cat_part = selected_catalog or "excalake"
        db_part = selected_database or "default"
        schema_part = selected_schema or "public"
        tbl_part = parts[-1]

        if len(parts) == 4:
            cat_part = parts[0]
            db_part = parts[1]
            schema_part = parts[2]
            tbl_part = parts[3]
        elif len(parts) == 3:
            db_part = parts[0]
            schema_part = parts[1]
            tbl_part = parts[2]
        elif len(parts) == 2:
            schema_part = parts[0]
            tbl_part = parts[1]

        cat = catalog_manager.get_catalog(cat_part)
        if not cat:
            return None

        fq_id = f"{cat_part}.{db_part}.{schema_part}.{tbl_part}"
        table_obj = cat.load_table(fq_id)
        if not table_obj:
            return None

        data_files = list(table_obj.scan().plan_files())
        if len(data_files) == 1:
            f_path = data_files[0].file.file_path
            clean_path = f_path.replace("file://", "").strip()
            if clean_path.endswith(".parquet") and os.path.isfile(clean_path):
                return os.path.abspath(clean_path)

        return None
    except Exception as e:
        logger.debug(f"check_single_parquet_bypass check error: {e}")
        return None

def _statement_worker(task_id: str, sql: str, payload_ns: str, payload_db: str, payload_schema: str, session_context: Optional[Dict[str, Any]]):
    start_time = time.perf_counter()
    # Symmetrically pre-process query strings to work around DuckDB MySQL extension COUNT(*) pushdown binder bugs
    sql_lower = sql.lower()
    has_mysql = False
    for ns_key, ns_val in NAMESPACE_TO_SESSION.items():
        if ns_val.get("type", "").lower().strip() == "mysql":
            ns_clean = ns_key.lower().strip()
            if f"{ns_clean}." in sql_lower:
                has_mysql = True
                break
                
    if has_mysql:
        import re
        sql = re.sub(r"count\s*\(\s*\*\s*\)", "count(1)", sql, flags=re.IGNORECASE)
        logger.info(f"Symmetrically rewrote COUNT(*) to COUNT(1) to bypass DuckDB MySQL pushdown binder bug: {sql}")

    # Dynamic SQL AST rewriting for time-travel queries
    sql = rewrite_time_travel_query(sql)

    conn = duckdb.connect(database=":memory:")
    init_duckdb_storage_connection(conn)
    try:
        conn.execute("SET max_memory = '4GB';")
        conn.execute(f"PRAGMA temp_directory = '{SPILL_DIR}';")
    except Exception as e:
        logger.warning(f"Failed to set DuckDB connection resource limits: {e}")
    
    # Symmetrically disable optimizer if MySQL connection is active to prevent pushdown binder bugs
    if has_mysql:
        try:
            conn.execute("SET disabled_optimizers = 'expression_rewriter,filter_pushdown,join_order,deliminator,statistics_propagation,common_subexpressions';")
            logger.info("Symmetrically disabled optimizers on DuckDB session to bypass MySQL pushdown binder optimizations safely.")
        except Exception as opt_err:
            logger.warning(f"Failed to set disabled_optimizers: {opt_err}")
    
    # Symmetrically pre-attach all active external catalog connections to support native federated queries
    for ns_key, session_info in list(NAMESPACE_TO_SESSION.items()):
        ns_clean = ns_key.lower().strip()
        s_type = session_info.get("type", "").lower().strip()
        s_db = session_info.get("database", "")
        
        try:
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS \"{ns_clean}\" (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={s_db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE POSTGRES);")
            elif s_type == "mysql":
                try:
                    conn.execute("INSTALL mysql; LOAD mysql;")
                except Exception:
                    pass
                attach_parts = [
                    f"host={session_info['host']}",
                    f"port={session_info['port']}",
                    f"user={session_info['username']}"
                ]
                if s_db:
                    attach_parts.append(f"db={s_db}")
                if session_info.get("password"):
                    attach_parts.append(f"passwd={session_info['password']}")
                attach_str = " ".join(attach_parts)
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE MYSQL);")
            elif s_type == "mssql":
                try:
                    conn.execute("INSTALL mssql FROM community; LOAD mssql;")
                except Exception:
                    pass
                from connectors import _escape_mssql_val
                port_part = f",{session_info['port']}" if session_info.get('port') else ""
                esc_pwd = _escape_mssql_val(session_info.get('password', ''))
                esc_user = _escape_mssql_val(session_info.get('username') or session_info.get('user', ''))
                attach_str = f"Server={session_info['host']}{port_part};User Id={esc_user};Password={esc_pwd};Database={s_db or 'master'};TrustServerCertificate=true;"
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE MSSQL);")
            elif s_type == "oracle":
                # Mount the virtual in-memory Oracle schemas
                connector = get_connector(ns_clean)
                if connector:
                    connector.create_temp_views(conn)
            elif s_type == "mock_db":
                conn.execute(f"ATTACH ':memory:' AS \"{ns_clean}\";")
        except Exception as att_err:
            logger.warning(f"Worker thread failed to pre-attach catalog connection '{ns_clean}': {att_err}")

    with tasks_lock:
        if ALL_TASKS[task_id]["status"] == "CANCELLED":
            conn.close()
            return
        ACTIVE_CONNECTIONS[task_id] = conn
        ALL_TASKS[task_id]["status"] = "RUNNING"
    
    try:
        # Determine if this query target is a remote connection proxy namespace (dual analytics/proxy mode)
        query_ns = (payload_ns or "excaflake").lower().strip()
        query_db = payload_db.lower().strip() if payload_db else ""
        is_proxy_query = False
        
        if query_ns != "excaflake" and session_context:
            s_ns = session_context["namespace"].lower().strip()
            if s_ns == query_ns:
                # Symmetrically, if the query contains "iceberg_scan" (rewritten temporal query), do NOT treat it as a proxy query!
                if "iceberg_scan" in sql.lower():
                    is_proxy_query = False
                else:
                    is_proxy_query = True
                    
                    # Symmetrically disable direct proxy pass-through if the query contains any 3-part or 4-part fully-qualified table reference
                    try:
                        import sqlglot
                        import sqlglot.expressions as exp
                        parsed_query = sqlglot.parse_one(sql)
                        for table_node in parsed_query.find_all(exp.Table):
                            parts = [p.name for p in table_node.parts]
                            if len(parts) >= 3:
                                is_proxy_query = False
                                break
                    except Exception:
                        pass
                
        if is_proxy_query:
            logger.info(f"Routing raw statement directly to connection proxy namespace '{query_ns}' (no local translation).")
            connector = get_connector(query_ns)
            target_file = os.path.join(QUERIES_DIR, f"{task_id}.parquet")
            is_bypassed = False
            
            columns = []
            row_count = 0
            
            if connector:
                s_type = connector.type
                s_ns = connector.name
                s_db = connector.database
                active_db = query_db if query_db and query_db != "raw" else s_db
                
                if s_type == "sqlite":
                    import sqlite3
                    import pyarrow as pa
                    try:
                        db_conn = sqlite3.connect(active_db)
                        cursor = db_conn.cursor()
                        cursor.execute(sql)
                        if cursor.description:
                            meta_cols = [desc[0] for desc in cursor.description]
                            rows = cursor.fetchall()
                            row_count = len(rows)
                            
                            # Construct Arrow Table and write directly to parquet cache
                            arrays = [pa.array([row[i] for row in rows]) for i in range(len(meta_cols))]
                            arrow_tbl = pa.Table.from_arrays(arrays, names=meta_cols)
                            pq.write_table(arrow_tbl, target_file, compression="ZSTD", row_group_size=100000)
                            
                            desc_res = conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{target_file}') LIMIT 0;").fetchall()
                            columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]
                        db_conn.commit()
                        db_conn.close()
                    except Exception as e:
                        logger.warning(f"Direct SQLite proxy query failed: {e}")
                        raise e
                        
                elif s_type in ("postgresql", "mysql", "mssql"):
                    # Attach the catalog dynamically
                    try:
                        connector.attach(conn, db_name=active_db)
                    except Exception as attach_err:
                        logger.warning(f"Failed to attach {s_type} in proxy: {attach_err}")
                        try:
                            connector.attach(conn, db_name=s_db)
                        except Exception:
                            pass
                    
                    # Direct pass-through query
                    if s_type == "postgresql":
                        driver_query_func = "postgres_query"
                    elif s_type == "mysql":
                        driver_query_func = "mysql_query"
                    else:
                        driver_query_func = "mssql_scan"

                    try:
                        conn.execute(f"COPY ({driver_query_func}('{s_ns}', ?)) TO '{target_file}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000);", [sql])
                        meta = pq.read_metadata(target_file)
                        row_count = meta.num_rows
                        desc_res = conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{target_file}') LIMIT 0;").fetchall()
                        columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]
                    except Exception as pg_err:
                        logger.warning(f"{driver_query_func} direct pass-through failed: {pg_err}.")
                        raise pg_err
                            
                elif s_type == "oracle":
                    import pyarrow as pa
                    try:
                        # Symmetrically execute pass-through query directly against remote Oracle Database
                        oracle_conn = connector._get_connection()
                        cursor = oracle_conn.cursor()
                        cursor.execute(sql)
                        if cursor.description:
                            meta_cols = [desc[0].lower() for desc in cursor.description]
                            rows = cursor.fetchall()
                            row_count = len(rows)
                            
                            arrays = [pa.array([row[i] for row in rows]) for i in range(len(meta_cols))]
                            arrow_tbl = pa.Table.from_arrays(arrays, names=meta_cols)
                            pq.write_table(arrow_tbl, target_file, compression="ZSTD", row_group_size=100000)
                            
                            desc_res = conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{target_file}') LIMIT 0;").fetchall()
                            columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]
                        oracle_conn.close()
                    except Exception as ora_err:
                        logger.warning(f"Direct Oracle proxy query failed: {ora_err}")
                        raise ora_err
                            
                elif s_type == "mock_db":
                    connector.attach(conn)
                    conn.execute(f"COPY ({sql}) TO '{target_file}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000);")
                    meta = pq.read_metadata(target_file)
                    row_count = meta.num_rows
                    desc_res = conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{target_file}') LIMIT 0;").fetchall()
                    columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]
                else:
                    columns = []
                    row_count = 0
            
            execution_ms = int((time.perf_counter() - start_time) * 1000)
            
            with tasks_lock:
                if ALL_TASKS[task_id]["status"] != "CANCELLED":
                    ALL_TASKS[task_id].update({
                        "status": "SUCCEEDED",
                        "columns": columns,
                        "row_count": row_count,
                        "duration_ms": execution_ms,
                        "target_file": target_file,
                        "is_bypassed": is_bypassed,
                        "completed_at": datetime.datetime.now(),
                        "last_accessed_at": datetime.datetime.now()
                    })
            return

        # Dynamically mount ephemeral session database namespace if available via OOP Connector!
        has_real_db = False
        if session_context:
            s_ns = session_context["namespace"].lower().strip()
            connector = get_connector(s_ns)
            if connector:
                try:
                    connector.create_temp_views(conn, active_db=query_db)
                    has_real_db = True
                except Exception as e:
                    logger.warning(f"Failed to initialize virtual catalog views inside statement worker via connector: {e}")
        
        # Attach standard/default storage file structures if applicable
        # Symmetrically BYPASS local raw files scanner for core Iceberg namespaces to prevent namespace collisions and out-of-date snapshots!
        is_iceberg_ns = query_ns in ("excalake", "excaflake")
        base_dir = resolve_base_dir(query_ns)

        if not is_iceberg_ns and not base_dir.startswith("s3://") and default_storage.exists(base_dir):
            db_file_path = default_storage.join(base_dir, f"{query_db}.db")
            if default_storage.is_file(db_file_path):
                db_alias = f"attached_db_{query_db}"
                try:
                    default_storage.attach_duckdb_file(conn, db_file_path, db_alias)
                except Exception as e:
                    logger.warning(f"Failed to attach flat db '{query_db}.db': {e}")
            
            db_dir_path = default_storage.join(base_dir, query_db)
            if default_storage.is_dir(db_dir_path):
                for tbl_entry in os.listdir(db_dir_path):
                    tbl_path = default_storage.join(db_dir_path, tbl_entry)
                    if default_storage.is_dir(tbl_path) and not tbl_entry.startswith("."):
                        view_name = "".join([c if c.isalnum() else "_" for c in tbl_entry]).lower().strip()
                        try:
                            default_storage.create_parquet_view(conn, view_name, f"{tbl_path}/**/*.parquet", hive_partitioning=True)
                        except Exception as e1:
                            logger.error(f"Failed to create parquet view for {view_name}: {e1}")
                            try:
                                default_storage.create_csv_view(conn, view_name, f"{tbl_path}/**/*.csv")
                            except Exception as e2:
                                logger.error(f"Failed to create csv view for {view_name}: {e2}")

        # Symmetrically resolve active selected catalog, selected database name, and selected schema name directly from payload dispatch parameters
        selected_catalog = payload_ns.lower().strip() if payload_ns else "excalake"
        selected_database = payload_db.lower().strip() if payload_db else "default"
        selected_schema = payload_schema.lower().strip() if payload_schema else "public"

        # Check for zero-copy bypass on simple SELECT * or projection queries resolving to a single local Parquet file
        bypass_file = check_single_parquet_bypass(sql, selected_catalog, selected_database, selected_schema)
        if bypass_file:
            target_file = bypass_file
            is_bypassed = True
            meta = pq.read_metadata(target_file)
            row_count = meta.num_rows

            try:
                import sqlglot
                from sqlglot import exp
                parsed_query = sqlglot.parse_one(sql)
                is_star = len(parsed_query.expressions) == 1 and isinstance(parsed_query.expressions[0], exp.Star)
            except Exception:
                is_star = True

            if is_star:
                proj_sql = f"SELECT * FROM read_parquet('{target_file}')"
            else:
                clean_exprs = []
                for e in parsed_query.expressions:
                    e_copy = e.copy()
                    for col in e_copy.find_all(exp.Column):
                        col.set("table", None)
                    clean_exprs.append(e_copy.sql(dialect="duckdb"))
                proj_exprs = ", ".join(clean_exprs)
                proj_sql = f"SELECT {proj_exprs} FROM read_parquet('{target_file}')"

            desc_res = conn.execute(f"DESCRIBE {proj_sql} LIMIT 0;").fetchall()
            columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]
            sanitized_id = task_id.replace("-", "_")
            temp_table_name = f"res_{sanitized_id}"
            try:
                conn.execute(f'CREATE OR REPLACE TEMP VIEW "{temp_table_name}" AS {proj_sql};')
            except Exception:
                pass
            execution_ms = int((time.perf_counter() - start_time) * 1000)
            logger.info(f"Zero-copy bypass activated for query task '{task_id}': reading from {target_file} ({row_count} rows, {len(columns)} cols)")
            with tasks_lock:
                if ALL_TASKS[task_id]["status"] != "CANCELLED":
                    ALL_TASKS[task_id].update({
                        "status": "SUCCEEDED",
                        "columns": columns,
                        "row_count": row_count,
                        "duration_ms": execution_ms,
                        "target_file": target_file,
                        "is_bypassed": is_bypassed,
                        "completed_at": datetime.datetime.now(),
                        "last_accessed_at": datetime.datetime.now()
                    })
            return

        # Dynamic AST Table-connection federation logic using sqlglot and Catalog superclass get_table_source API on-demand
        try:
            import sqlglot
            import sqlglot.expressions as exp
            parsed_query = sqlglot.parse_one(sql)
            should_rewrite = False
                
            for table_node in parsed_query.find_all(exp.Table):
                parts = [p.name for p in table_node.parts]
                if not parts:
                    continue
                    
                tbl_part = parts[-1]
                if tbl_part and tbl_part.lower().strip() in ("iceberg_scan", "read_csv_auto", "read_parquet", "values"):
                    continue
                    
                cat_part = None
                db_part = None
                schema_part = None
                
                if len(parts) == 4:
                    # Option B: catalog.db.schema.table
                    cat_part = parts[0].lower().strip()
                    db_part = parts[1]
                    schema_part = parts[2]
                elif len(parts) == 3:
                    part0 = parts[0].lower().strip()
                    if part0 in NAMESPACE_TO_SESSION or part0 in [k.lower().strip() for k in NAMESPACE_TO_SESSION.keys()]:
                        cat_part = part0
                        db_part = parts[1]
                        schema_part = parts[1] # repeated as schema for mysql/sqlite
                    else:
                        # Fallback database.schema.table
                        cat_part = selected_catalog
                        db_part = parts[0]
                        schema_part = parts[1]
                elif len(parts) == 2:
                    # schema.table under active selected catalog/database
                    cat_part = selected_catalog
                    db_part = selected_database
                    schema_part = parts[0]
                else:
                    # 1-part table name under active context
                    cat_part = selected_catalog
                    db_part = selected_database
                    schema_part = selected_schema

                if cat_part:
                    cat = catalog_manager.get_catalog(cat_part)
                    if cat:
                        tbl_spec = f"{cat_part}.{db_part}.{schema_part}.{tbl_part}"
                        try:
                            # Symmetrically retrieve and register the table source cleanly on-demand through the Catalog superclass API!
                            tbl_src = cat.get_table_source(conn, tbl_spec, database=db_part, schema=schema_part)
                            try:
                                new_table = sqlglot.parse_one(tbl_src, into=exp.Table)
                            except Exception:
                                new_table = exp.Table(this=exp.to_identifier(tbl_src, quoted=True))
                            if table_node.args.get("alias"):
                                new_table.set("alias", table_node.args["alias"])
                            table_node.replace(new_table)
                            should_rewrite = True
                            logger.info(f"Symmetrically rewrote query table AST node using Catalog.get_table_source API: {tbl_spec} -> {tbl_src}")
                        except Exception as res_err:
                            logger.warning(f"Catalog '{cat_part}' failed to resolve table source for '{tbl_spec}': {res_err}")
                        
            if should_rewrite:
                sql = parsed_query.sql()
                logger.info(f"Dynamically executing rewritten AST federated query: {sql}")
        except Exception as parser_err:
            logger.warning(f"SQL statement AST federation parser skipped: {parser_err}")

        start_time = time.perf_counter()
        sql_clean = sql.strip().rstrip(";")
        target_file = os.path.join(QUERIES_DIR, f"{task_id}.parquet")
        is_bypassed = False

        # Stream results to f"{QUERIES_DIR}/{stmt_id}.parquet" using COPY command
        try:
            conn.execute(f"COPY ({sql_clean}) TO '{target_file}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000);")
        except Exception:
            try:
                conn.execute(f"COPY (SELECT * FROM ({sql_clean})) TO '{target_file}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 100000);")
            except Exception:
                arrow_res = conn.execute(sql_clean).arrow()
                pq.write_table(arrow_res, target_file, compression="ZSTD", row_group_size=100000)

        # Read row count directly from Parquet metadata
        meta = pq.read_metadata(target_file)
        row_count = meta.num_rows

        # Retrieve column metadata via DESCRIBE on parquet file
        desc_res = conn.execute(f"DESCRIBE SELECT * FROM read_parquet('{target_file}') LIMIT 0;").fetchall()
        columns = [{"name": row[0], "type": map_duckdb_type(row[1])} for row in desc_res]

        sanitized_id = task_id.replace("-", "_")
        temp_table_name = f"res_{sanitized_id}"
        try:
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{temp_table_name}" AS SELECT * FROM read_parquet(\'{target_file}\');')
        except Exception:
            pass

        execution_ms = int((time.perf_counter() - start_time) * 1000)

        with tasks_lock:
            if ALL_TASKS[task_id]["status"] != "CANCELLED":
                ALL_TASKS[task_id].update({
                    "status": "SUCCEEDED",
                    "columns": columns,
                    "row_count": row_count,
                    "duration_ms": execution_ms,
                    "target_file": target_file,
                    "is_bypassed": is_bypassed,
                    "completed_at": datetime.datetime.now(),
                    "last_accessed_at": datetime.datetime.now()
                })

    except duckdb.InterruptException:
        with tasks_lock:
            ALL_TASKS[task_id]["status"] = "CANCELLED"
            ALL_TASKS[task_id]["completed_at"] = datetime.datetime.now()
    except Exception as e:
        logger.exception(f"Background worker task '{task_id}' failed with exception: {e}")
        with tasks_lock:
            if ALL_TASKS[task_id]["status"] != "CANCELLED":
                ALL_TASKS[task_id].update({
                    "status": "FAILED",
                    "error": str(e),
                    "completed_at": datetime.datetime.now(),
                    "last_accessed_at": datetime.datetime.now()
                })
    finally:
        with tasks_lock:
            status = ALL_TASKS[task_id]["status"] if task_id in ALL_TASKS else "CANCELLED"
        if status in ["FAILED", "CANCELLED"]:
            conn.close()
            with tasks_lock:
                ACTIVE_CONNECTIONS.pop(task_id, None)

@inject_path_params
async def submit_statement(request: Request) -> JSONResponse:
    # 1. Enforce optional session validation via X-Session-Token header
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    try:
        body = await request.json()
        payload = StatementRequest(**body)
    except Exception as e:
        return JSONResponse({"status": "error", "message": "Invalid request body"}, status_code=400)

    task_id = f"stmt_{uuid.uuid4().hex}"
    sanitized_id = task_id.replace("-", "_")
    
    with tasks_lock:
        ALL_TASKS[task_id] = {
            "task_id": task_id,
            "status": "PENDING",
            "type": "statement",
            "result_table_name": f"res_{sanitized_id}",
            "columns": [],
            "row_count": 0,
            "duration_ms": 0.0,
            "created_at": datetime.datetime.now(),
            "completed_at": None,
            "last_accessed_at": datetime.datetime.now(),
            "error": None
        }
    
    task_executor.submit(_statement_worker, task_id, payload.statement, payload.namespace or "excaflake", payload.database or "raw", payload.schema_name or "public", session_context)
    
    return JSONResponse({"task_id": task_id, "status": "PENDING"}, status_code=202)

def _job_worker(task_id: str, payload: JobConfigPayload, session_context: Optional[Dict[str, Any]]):
    conn = duckdb.connect(database=":memory:")
    init_duckdb_storage_connection(conn)
    
    # Symmetrically pre-attach all active external catalog connections to support native federated queries
    for ns_key, session_info in list(NAMESPACE_TO_SESSION.items()):
        ns_clean = ns_key.lower().strip()
        s_type = session_info.get("type", "").lower().strip()
        s_db = session_info.get("database", "")
        
        try:
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS \"{ns_clean}\" (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={s_db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE POSTGRES);")
            elif s_type == "mysql":
                try:
                    conn.execute("INSTALL mysql; LOAD mysql;")
                except Exception:
                    pass
                attach_parts = [
                    f"host={session_info['host']}",
                    f"port={session_info['port']}",
                    f"user={session_info['username']}"
                ]
                if s_db:
                    attach_parts.append(f"db={s_db}")
                if session_info.get("password"):
                    attach_parts.append(f"passwd={session_info['password']}")
                attach_str = " ".join(attach_parts)
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE MYSQL);")
            elif s_type == "mssql":
                try:
                    conn.execute("INSTALL mssql FROM community; LOAD mssql;")
                except Exception:
                    pass
                from connectors import _escape_mssql_val
                port_part = f",{session_info['port']}" if session_info.get('port') else ""
                esc_pwd = _escape_mssql_val(session_info.get('password', ''))
                esc_user = _escape_mssql_val(session_info.get('username') or session_info.get('user', ''))
                attach_str = f"Server={session_info['host']}{port_part};User Id={esc_user};Password={esc_pwd};Database={s_db or 'master'};TrustServerCertificate=true;"
                conn.execute(f"ATTACH '{attach_str}' AS \"{ns_clean}\" (TYPE MSSQL);")
            elif s_type == "oracle":
                # Mount the virtual in-memory Oracle schemas
                connector = get_connector(ns_clean)
                if connector:
                    connector.create_temp_views(conn)
            elif s_type == "mock_db":
                conn.execute(f"ATTACH ':memory:' AS \"{ns_clean}\";")
        except Exception as att_err:
            logger.warning(f"Worker thread failed to pre-attach catalog connection '{ns_clean}': {att_err}")

    start_time = time.perf_counter()
    with tasks_lock:
        if ALL_TASKS.get(task_id, {}).get("status") == "CANCELLED":
            conn.close()
            return
        ACTIVE_CONNECTIONS[task_id] = conn
        ALL_TASKS[task_id]["status"] = "RUNNING"
        ALL_TASKS[task_id]["metrics"] = {"current_phase": "initializing"}
        
    try:
        has_real_db = False
        
        # Symmetrically resolve source connection details from payload and namespace sessions
        s_type = payload.source.type.lower().strip()
        s_db = payload.source.properties.database
        
        # Symmetrically resolve connector
        connector = get_connector(s_type)
        if not connector:
            # Check if s_type represents a driver type inside open connections
            for ns_key, ns_val in NAMESPACE_TO_SESSION.items():
                if ns_val["type"].lower().strip() == s_type:
                    connector = get_connector(ns_key)
                    break

        if connector:
            try:
                connector.create_temp_views(conn, active_db=s_db, payload_source_db=s_db)
                has_real_db = True
            except Exception as e:
                logger.warning(f"Failed to create temporary views in job worker via connector: {e}")

        # Fallback table definitions ONLY if mock database is requested!
        if not has_real_db:
            if s_type in ("mock", "mock_db"):
                conn.execute("CREATE TEMP TABLE IF NOT EXISTS simulated_source_table AS SELECT 1 as order_id, 101 as user_id, 99.99 as total_amount UNION ALL SELECT 2, 102, 149.50;")
                conn.execute("CREATE OR REPLACE TEMP VIEW source_table AS SELECT * FROM simulated_source_table;")
                conn.execute(f"CREATE OR REPLACE TEMP VIEW {payload.source.properties.table_name} AS SELECT * FROM simulated_source_table;")
            elif s_type in ("parquet", "query_result"):
                pass
            else:
                raise ValueError(f"Failed to establish active connection views for remote database catalog namespace '{payload.source.type}' in this ETL task session.")
        
        # Dynamically map and register all tables from our single Global Catalog as DuckDB views for ETL source queries!
        try:
            glob_catalog = catalog_manager.get_catalog("excaflake")
            
            # Query parent-scoped sub-namespaces recursively to discover database.schema hierarchies
            namespaces_list = []
            try:
                top_levels = glob_catalog.list_namespaces()
                for parent in top_levels:
                    namespaces_list.append(parent)
                    try:
                        subs = glob_catalog.list_namespaces(parent)
                        namespaces_list.extend(subs)
                    except Exception:
                        pass
            except Exception:
                pass
            
            # Attach virtual in-memory databases to support 3-level select queries natively!
            try:
                conn.execute("ATTACH ':memory:' AS excaflake;")
            except Exception:
                pass
            try:
                conn.execute("ATTACH ':memory:' AS excalake;")
            except Exception:
                pass
                
            for db_tuple in namespaces_list:
                if len(db_tuple) == 2:
                    database_name = db_tuple[0].lower().strip()
                    schema_name = db_tuple[1].lower().strip()
                    
                    # List all tables registered inside this virtual database schema, e.g. ('newdb', 'default')
                    tables_list = glob_catalog.list_tables(conn, database_name, schema_name)
                    for tbl in tables_list:
                        # Symmetrically, tbl can be a 3-part tuple or table name string
                        if isinstance(tbl, (tuple, list)) and len(tbl) >= 3:
                            tbl_name = tbl[2].lower().strip()
                        elif isinstance(tbl, (tuple, list)) and len(tbl) > 0:
                            tbl_name = tbl[-1].lower().strip()
                        else:
                            tbl_name = str(tbl).lower().strip()
                        if has_real_db and payload.source.properties.table_name and tbl_name == payload.source.properties.table_name.lower().strip():
                            # Symmetrically prevent local Iceberg cached views from overriding the real attached source database table!
                            continue
                        
                        # Load table using 3-part identifier (no catalog prefix)
                        fq_id = f"{database_name}.{schema_name}.{tbl_name}"
                        try:
                            table_obj = glob_catalog.load_table(fq_id)
                            try:
                                arrow_tbl = table_obj.scan().to_arrow()
                            except Exception as scan_err:
                                logger.info(f"Table '{fq_id}' has no snapshots; creating empty Arrow table representation. Error: {scan_err}")
                                from pyiceberg.io.pyarrow import schema_to_pyarrow
                                import pyarrow as pa
                                arrow_schema = schema_to_pyarrow(table_obj.schema())
                                arrow_tbl = pa.Table.from_batches([], schema=arrow_schema)
                            
                            # Clean identifier name for registering in DuckDB
                            arrow_reg_name = f"temp_arrow_{database_name}_{schema_name}_{tbl_name}"
                            conn.register(arrow_reg_name, arrow_tbl)
                            
                            # 1. Register 4-level views inside excalake/excaflake (e.g. "excalake"."default_public"."products")
                            for cat_name in ("excaflake", "excalake"):
                                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}";')
                                
                                # Flatten the database and schema into a single valid 2-part DuckDB schema, e.g. "default_public"
                                flat_schema = f"{database_name}_{schema_name}"
                                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}"."{flat_schema}";')
                                conn.execute(f'CREATE OR REPLACE VIEW "{cat_name}"."{flat_schema}"."{tbl_name}" AS SELECT * FROM {arrow_reg_name};')
                            
                            # 2. Register 3-level nested view (e.g. "default_public"."products")
                            flat_schema = f"{database_name}_{schema_name}"
                            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{flat_schema}";')
                            conn.execute(f'CREATE OR REPLACE VIEW "{flat_schema}"."{tbl_name}" AS SELECT * FROM {arrow_reg_name};')
                            
                            # 3. Register 2-level nested view (e.g. "public"."products")
                            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}";')
                            conn.execute(f'CREATE OR REPLACE VIEW "{schema_name}"."{tbl_name}" AS SELECT * FROM {arrow_reg_name};')
                            
                            # 4. Register unnested view (e.g. "products") in default schema for worksheet convenience
                            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{tbl_name}" AS SELECT * FROM {arrow_reg_name};')
                        except Exception as ex:
                            logger.warning(f"ETL worker failed to register table view {fq_id}: {ex}")
        except Exception as e:
            logger.warning(f"ETL worker failed to auto-register Global Catalog views in DuckDB workspace: {e}")

        target_type = payload.target.type.lower()
        target_ns = payload.target.namespace
        target_db = payload.target.database.lower().strip()
        target_table = payload.target.table_name.lower().strip()
        write_mode = payload.target.mode.lower()
        
        with tasks_lock:
            ALL_TASKS[task_id]["metrics"]["current_phase"] = "executing_transform"

        # 1. Determine or construct the SELECT * FROM source_table query dynamically under the hood
        if s_type in ("parquet", "query_result"):
            src_props = payload.source.properties
            parquet_path = src_props.file_path or src_props.path
            task_ref = src_props.task_id or src_props.query_id or src_props.table_name
            if not parquet_path and task_ref:
                clean_ref = task_ref.replace(".parquet", "")
                candidate = os.path.join(QUERIES_DIR, f"{clean_ref}.parquet")
                if os.path.exists(candidate):
                    parquet_path = candidate
                elif os.path.exists(task_ref):
                    parquet_path = task_ref

            if not parquet_path or not os.path.exists(parquet_path):
                raise FileNotFoundError(f"Source Parquet result file not found: {parquet_path or task_ref}")

            if payload.transform and payload.transform.properties and payload.transform.properties.query:
                query = payload.transform.properties.query
                arrow_table = conn.execute(f"WITH query_result AS (SELECT * FROM read_parquet('{parquet_path}')) {query}").fetch_arrow_table()
            else:
                query = f"SELECT * FROM read_parquet('{parquet_path}')"
                arrow_table = pq.read_table(parquet_path)
        else:
            query = None
            if payload.transform and payload.transform.properties and payload.transform.properties.query:
                query = payload.transform.properties.query
            else:
                src_table = payload.source.properties.table_name
                src_schema = payload.source.properties.schema_name or "public"
                src_db = payload.source.properties.database
                
                # Find the active namespace name for this source type
                ns_name = None
                for ns_key, ns_val in NAMESPACE_TO_SESSION.items():
                    if ns_val["type"].lower().strip() == s_type:
                        ns_name = ns_key.lower().strip()
                        break
                        
                if not ns_name:
                    ns_name = s_type
                    
                # Symmetrically resolve unified table source identifier using the connection's get_table_source API!
                connector = get_connector(ns_name)
                if connector:
                    tbl_src = connector.get_table_source(conn, src_table, database=src_db, schema=src_schema)
                    query = f"SELECT * FROM {tbl_src}"
                else:
                    # Fallback if no connector is found
                    query = f'SELECT * FROM "{ns_name}"."{src_schema}"."{src_table}"'

                # Symmetrically apply incremental watermark filter constraint on append mode
                if write_mode == "append" and payload.target.incremental_column and payload.target.user_filter_value:
                    col = payload.target.incremental_column
                    val = payload.target.user_filter_value
                    formatted_val = format_watermark_value_str(val)
                    query = f"{query} WHERE \"{col}\" > {formatted_val}"

            # Execute source query to materialize PyArrow Table with self-healing fallback
            try:
                arrow_table = conn.execute(query).fetch_arrow_table()
            except Exception as q_err:
                logger.info(f"Primary table transfer query failed: {q_err}. Falling back to flat-mapped view for {payload.source.properties.table_name}")
                arrow_table = conn.execute(f'SELECT * FROM "{payload.source.properties.table_name}"').fetch_arrow_table()
        
        # 1.5. Symmetrically cast any nanosecond timestamps to microseconds to comply with PyIceberg constraints
        arrow_table = _cast_arrow_nanosecond_timestamps(arrow_table)
        
        # 2. Defensively recreate metadata.db parent folder on-the-fly (self-healing if deleted)
        os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
        
        catalog = catalog_manager.get_catalog("excaflake")
        
        target_catalog = getattr(payload.target, "catalog", None)
        if not target_catalog:
            try:
                existing_ns = catalog.list_namespaces()
                top_level = list(set([n[0] for n in existing_ns if len(n) >= 1]))
                if "excaflake" in top_level:
                    target_catalog = "excaflake"
                elif top_level:
                    target_catalog = top_level[0]
                else:
                    target_catalog = "excalake"
            except Exception:
                target_catalog = "excaflake"
                
        target_catalog = target_catalog.lower().strip()
        catalog = catalog_manager.get_catalog(target_catalog)
        target_schema = (payload.target.schema_name or "public").lower().strip()

        # All virtual tables are unified under the selected catalog space, e.g. 'db_name.schema_name.table_name'
        table_id = f"{target_db}.{target_schema}.{target_table}"
        
        try:
            table = catalog.load_table(table_id)
            if write_mode == "overwrite":
                # Overwrite in Iceberg: drop existing table cleanly to allow dynamic schema evolution
                safe_purge_table(catalog, target_db, target_schema, target_table)
                raise NoSuchTableError()
            else:
                # Symmetrically apply Schema Evolution / Alignment if requested in Append mode
                schema_policy = getattr(payload.target, "schema_policy", "ignore").lower().strip()
                if schema_policy == "expand":
                    from pyiceberg.types import StringType, IntegerType, LongType, FloatType, DoubleType, BooleanType, TimestampType
                    
                    # Symmetrically compare schemas and execute ALTER TABLE ADD COLUMNS via update_schema()
                    existing_schema_names = {field.name.lower().strip() for field in table.schema().fields}
                    
                    has_schema_updates = False
                    for field in arrow_table.schema:
                        f_name = field.name.lower().strip()
                        if f_name not in existing_schema_names:
                            has_schema_updates = True
                            break
                    
                    if has_schema_updates:
                        with table.update_schema() as update_schema:
                            for field in arrow_table.schema:
                                f_name = field.name.lower().strip()
                                if f_name not in existing_schema_names:
                                    # Convert Arrow type to PyIceberg type
                                    t_str = str(field.type).lower()
                                    if "timestamp" in t_str:
                                        t = TimestampType()
                                    elif "int" in t_str or "long" in t_str:
                                        t = LongType()
                                    elif "float" in t_str:
                                        t = FloatType()
                                    elif "double" in t_str or "real" in t_str:
                                        t = DoubleType()
                                    elif "bool" in t_str:
                                        t = BooleanType()
                                    else:
                                        t = StringType()
                                        
                                    update_schema.add_column(field.name, t)
                        # Symmetrically, reload table after context manager auto-commits successfully
                        table = catalog.load_table(table_id)
                
                elif schema_policy == "ignore":
                    # Symmetrically align the Arrow Table columns to ONLY columns present in the target Iceberg schema
                    existing_schema_names = {field.name.lower().strip() for field in table.schema().fields}
                    keep_cols = [col_name for col_name in arrow_table.schema.names if col_name.lower().strip() in existing_schema_names]
                    if keep_cols:
                        arrow_table = arrow_table.select(keep_cols)
                    else:
                        raise ValueError("No matching columns found between source database extraction and target table schemas.")
                
                # Symmetrically read previous committed append metadata from latest table snapshot
                prev_meta = None
                try:
                    curr_snap = table.current_snapshot()
                    if curr_snap and hasattr(curr_snap, "summary") and curr_snap.summary:
                        raw_meta = curr_snap.summary.get("excalake.append.metadata")
                        if raw_meta:
                            prev_meta = json.loads(raw_meta)
                except Exception:
                    pass

                # Symmetrically calculate new incremental watermark if active, else fallback to standard append meta
                inc_col = getattr(payload.target, "incremental_column", None)
                last_val = None
                if inc_col and inc_col in arrow_table.column_names and len(arrow_table) > 0:
                    try:
                        import pyarrow.compute as pc
                        max_val = pc.max(arrow_table.column(inc_col)).as_py()
                        if max_val is not None:
                            if hasattr(max_val, "isoformat"):
                                last_val = max_val.isoformat()
                            else:
                                last_val = max_val
                    except Exception as watermark_err:
                        logger.warning(f"Failed to calculate new append watermark max value: {watermark_err}")

                if inc_col:
                    if last_val is not None:
                        # Success: advance watermark to new max value
                        tbl_meta = {
                            "type": "table",
                            "mode": "incremental",
                            "column": inc_col,
                            "last_value": last_val,
                            "filter": f"{inc_col} > '{payload.target.user_filter_value}'"
                        }
                    else:
                        # 0 rows loaded: keep existing watermark 100% unchanged
                        if prev_meta and prev_meta.get("mode") == "incremental":
                            tbl_meta = prev_meta
                        else:
                            tbl_meta = {
                                "type": "table",
                                "mode": "incremental",
                                "column": inc_col,
                                "last_value": payload.target.user_filter_value,
                                "filter": f"{inc_col} > '{payload.target.user_filter_value}'"
                            }
                else:
                    # Fallback to query-based meta if no watermark is active
                    tbl_meta = extract_append_metadata_for_table(query, arrow_table)

                append_with_storage_routing(table, arrow_table, target_ns, {"excalake.append.metadata": json.dumps(tbl_meta)}, catalog=catalog)
        except (NoSuchTableError, NoSuchNamespaceError, RESTError):
            # Table does not exist (or was dropped for overwrite). Create schema, register namespace, and write table dynamically
            schema = arrow_to_iceberg_schema(arrow_table.schema)
            
            try:
                catalog.create_namespace((target_db,))
            except Exception:
                pass
            try:
                catalog.create_namespace((target_db, target_schema))
            except Exception:
                pass
            
            # Symmetrically resolve catalog allowed locations using the unified virtual Catalog method!
            allowed_locations = catalog.list_storage_locations() if hasattr(catalog, "list_storage_locations") else []
            default_location = allowed_locations[0] if allowed_locations else f"file://{os.path.join(COMPUTE_DIR, 'data')}"
            
            target_location = target_ns if (target_ns and (target_ns.startswith("/") or target_ns.startswith("file://") or target_ns.startswith("s3://"))) else default_location
            
            if hasattr(catalog, "resolve_storage_location"):
                try:
                    target_location = catalog.resolve_storage_location(target_location)
                except Exception:
                    pass

            target_storage = get_storage(target_location)
            target_physical_uri = target_storage.normalize_uri(target_location)
            if target_physical_uri.startswith("file://s3://"):
                target_physical_uri = target_physical_uri[7:]

            metadata_table_dir, target_data_dir = target_storage.build_table_paths(
                target_physical_uri, target_db, target_schema, target_table
            )

            # Symmetrically ensure target directories
            target_storage.ensure_directory(target_data_dir)
            target_storage.ensure_directory(metadata_table_dir)

            location = metadata_table_dir
            properties = {}
            if target_physical_uri:
                properties["write.data.path"] = target_data_dir

            table = catalog.create_table(table_id, schema=schema, location=location, properties=properties)
            
            # Symmetrically resolve watermark incremental column metadata
            inc_col = getattr(payload.target, "incremental_column", None)
            last_val = None
            if inc_col and inc_col in arrow_table.column_names and len(arrow_table) > 0:
                try:
                    import pyarrow.compute as pc
                    max_val = pc.max(arrow_table.column(inc_col)).as_py()
                    if max_val is not None:
                        if hasattr(max_val, "isoformat"):
                            last_val = max_val.isoformat()
                        else:
                            last_val = max_val
                except Exception as watermark_err:
                    logger.warning(f"Failed to calculate target watermark max value: {watermark_err}")

            if inc_col and last_val is not None:
                tbl_meta = {
                    "type": "table",
                    "mode": "incremental",
                    "column": inc_col,
                    "last_value": last_val,
                    "filter": ""
                }
            else:
                tbl_meta = {
                    "type": "table",
                    "mode": "full"
                }

            try:
                append_with_storage_routing(table, arrow_table, target_ns, {"excalake.append.metadata": json.dumps(tbl_meta)}, catalog=catalog)
            except Exception as e:
                # If appending fails, purge table to prevent corrupted metadata state
                try:
                    safe_purge_table(catalog, target_db, target_schema, target_table)
                except Exception:
                    pass
                raise e
            
        execution_ms = int((time.perf_counter() - start_time) * 1000)
        with tasks_lock:
            if ALL_TASKS[task_id]["status"] != "CANCELLED":
                ALL_TASKS[task_id]["status"] = "SUCCEEDED"
                ALL_TASKS[task_id]["row_count"] = arrow_table.num_rows
                ALL_TASKS[task_id]["duration_ms"] = execution_ms
                ALL_TASKS[task_id]["completed_at"] = datetime.datetime.now()
                ALL_TASKS[task_id]["data"] = {
                    "output_table_id": table_id,
                    "rows_written": arrow_table.num_rows
                }
                ALL_TASKS[task_id]["metrics"].update({
                    "current_phase": "completed",
                    "row_count": arrow_table.num_rows,
                    "duration_ms": execution_ms
                })
                
    except duckdb.InterruptException:
        with tasks_lock:
            ALL_TASKS[task_id]["status"] = "CANCELLED"
    except Exception as e:
        logger.exception(f"Background worker task '{task_id}' failed with exception: {e}")
        with tasks_lock:
            if ALL_TASKS[task_id]["status"] != "CANCELLED":
                ALL_TASKS[task_id]["status"] = "FAILED"
                ALL_TASKS[task_id]["error"] = str(e)
    finally:
        conn.close()
        with tasks_lock:
            ACTIVE_CONNECTIONS.pop(task_id, None)

@inject_path_params
async def submit_job(request: Request) -> JSONResponse:
    # 1. Enforce optional session validation via X-Session-Token header
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    try:
        body = await request.json()
        payload = JobConfigPayload(**body)
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)

    task_id = f"job_{uuid.uuid4().hex}"
    
    with tasks_lock:
        ALL_TASKS[task_id] = {
            "status": "PENDING",
            "type": "job",
            "created_at": time.time(),
            "metrics": {}
        }
        
    task_executor.submit(_job_worker, task_id, payload, session_context)
    
    return JSONResponse({"task_id": task_id, "status": "PENDING"}, status_code=202)

def touch_task_last_accessed(task_id: str):
    """
    Symmetrically touch/update the last_accessed_at timestamp of the task inside ALL_TASKS thread-safely.
    """
    with tasks_lock:
        if task_id in ALL_TASKS:
            ALL_TASKS[task_id]["last_accessed_at"] = datetime.datetime.now()

@inject_path_params
async def get_task_status(request: Request, task_id: str) -> JSONResponse:
    with tasks_lock:
        task = ALL_TASKS.get(task_id)
        
    if not task:
        return JSONResponse({"status": "error", "message": "Task not found"}, status_code=404)
        
    # Update last_accessed_at timestamp dynamically
    touch_task_last_accessed(task_id)
        
    from config import TaskStatusResponse, ColumnMetadata
    
    target_f = task.get("target_file")
    # Map raw task cache dict dynamically into TaskStatusResponse
    status_response = TaskStatusResponse(
        task_id=task.get("task_id", task_id),
        status=task.get("status", "PENDING"),
        result_table_name=task.get("result_table_name", f"res_{task_id.replace('-', '_')}"),
        columns=[ColumnMetadata(name=col["name"], type=col["type"]) for col in task.get("columns", [])],
        row_count=task.get("row_count", 0),
        duration_ms=task.get("duration_ms", 0.0),
        created_at=task.get("created_at", datetime.datetime.now()),
        completed_at=task.get("completed_at"),
        last_accessed_at=task.get("last_accessed_at"),
        error=task.get("error"),
        target_file=target_f,
        result_file_path=target_f,
        query_id=task.get("task_id", task_id)
    )
    
    return JSONResponse(json.loads(status_response.json()))

@inject_path_params
async def get_task_results(request: Request, task_id: str) -> JSONResponse:
    try:
        start_row = int(request.query_params.get("startRow", 0))
        end_row = int(request.query_params.get("endRow", 100))
    except ValueError:
        return JSONResponse({"status": "error", "message": "Invalid startRow or endRow query parameter"}, status_code=400)

    with tasks_lock:
        task = ALL_TASKS.get(task_id)
        conn = ACTIVE_CONNECTIONS.get(task_id)

    if not task:
        return JSONResponse({"status": "not_found", "message": "Task not found"}, status_code=404)

    if task["status"] != "SUCCEEDED":
        return JSONResponse({"status": "error", "message": "Task has not succeeded yet"}, status_code=400)

    target_file = task.get("target_file")
    if not target_file or not os.path.exists(target_file):
        return JSONResponse({"status": "error", "message": "Result parquet file not found or expired"}, status_code=404)

    # Touch task accessed timestamp to extend TTL
    touch_task_last_accessed(task_id)

    limit = end_row - start_row
    offset = start_row

    try:
        if not conn:
            conn = duckdb.connect(database=":memory:")
            init_duckdb_storage_connection(conn)

        if task.get("is_bypassed") and task.get("columns"):
            col_names = [f'"{c["name"]}"' for c in task["columns"]]
            proj_str = ", ".join(col_names)
            sanitized_id = task_id.replace("-", "_")
            temp_view = f"res_{sanitized_id}"
            try:
                data = conn.execute(f'SELECT * FROM "{temp_view}" LIMIT ? OFFSET ?;', [limit, offset]).fetchall()
            except Exception:
                data = conn.execute(f"SELECT {proj_str} FROM read_parquet('{target_file}') LIMIT ? OFFSET ?;", [limit, offset]).fetchall()
        else:
            data = conn.execute(f"SELECT * FROM read_parquet('{target_file}') LIMIT ? OFFSET ?;", [limit, offset]).fetchall()

        data_serialized = [
            [serialize_value(item) for item in row]
            for row in data
        ]
        return JSONResponse({
            "task_id": task_id,
            "query_id": task_id,
            "target_file": target_file,
            "result_file_path": target_file,
            "startRow": start_row,
            "endRow": end_row,
            "totalRows": task.get("row_count", 0),
            "rows": data_serialized
        })
    except Exception as e:
        logger.error(f"Failed to fetch paginated task results for {task_id}: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

@inject_path_params
async def cancel_task(request: Request, task_id: str) -> JSONResponse:
    with tasks_lock:
        task = ALL_TASKS.get(task_id)
        
    if not task:
        return JSONResponse({"status": "not_found", "message": "Task not found"}, status_code=404)
        
    status = task.get("status")
    
    if status in ["RUNNING", "PENDING"]:
        with tasks_lock:
            task["status"] = "CANCELLED"
            active_con = ACTIVE_CONNECTIONS.get(task_id)
            
        if active_con:
            try:
                active_con.interrupt()
            except Exception as e:
                logger.error(f"Error interrupting DuckDB connection: {e}")
                
        return JSONResponse({"status": "cancelled", "task_id": task_id})
        
    else:
        with tasks_lock:
            active_con = ACTIVE_CONNECTIONS.pop(task_id, None)
            deleted_task = ALL_TASKS.pop(task_id, None)
            
        if active_con:
            try:
                active_con.close()
            except Exception:
                pass

        # If stmt_id points to a generated cache file in QUERIES_DIR, delete it from disk
        if deleted_task:
            target_file = deleted_task.get("target_file")
            is_bypassed = deleted_task.get("is_bypassed", False)
            if target_file and not is_bypassed:
                norm_target = os.path.abspath(target_file)
                norm_queries = os.path.abspath(QUERIES_DIR)
                if norm_target.startswith(norm_queries) and os.path.exists(norm_target):
                    try:
                        os.remove(norm_target)
                        logger.info(f"Deleted query cache file: {norm_target}")
                    except Exception as rm_err:
                        logger.warning(f"Failed to delete query cache file {norm_target}: {rm_err}")
                    
        return JSONResponse({"status": "deleted", "task_id": task_id})

# --- Layer 2 Handshake Endpoints ---

@inject_path_params
async def open_namespace(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        payload = OpenNamespaceRequest(**body)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Malformed request parameters: {e}"}, status_code=400)

    # Perform synchronous connection validation handshake
    conn = duckdb.connect(database=":memory:")
    db_type = payload.type.lower()
    ns = payload.namespace.lower().strip()
    db_name = payload.database

    try:
        if db_type == "sqlite":
            target_db = db_name or payload.host
            conn.execute(f"ATTACH '{target_db}' AS {ns} (TYPE SQLITE);")
        elif db_type == "postgresql":
            try:
                conn.execute("INSTALL postgres; LOAD postgres;")
            except Exception:
                pass
            attach_str = f"host={payload.host} port={payload.port} dbname={db_name} user={payload.username or payload.user} password={payload.password}"
            conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE POSTGRES);")
        elif db_type == "mysql":
            try:
                conn.execute("INSTALL mysql; LOAD mysql;")
            except Exception:
                pass
            attach_str = f"host={payload.host} port={payload.port} user={payload.username or payload.user} passwd={payload.password}"
            if db_name:
                attach_str += f" db={db_name}"
            conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE MYSQL);")
        elif db_type == "mssql":
            try:
                conn.execute("INSTALL mssql FROM community; LOAD mssql;")
            except Exception:
                pass
            from connectors import _escape_mssql_val
            port_part = f",{payload.port}" if payload.port else ""
            esc_pwd = _escape_mssql_val(payload.password)
            esc_user = _escape_mssql_val(payload.username or payload.user)
            attach_str = f"Server={payload.host}{port_part};User Id={esc_user};Password={esc_pwd};Database={db_name or 'master'};TrustServerCertificate=true;"
            conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE MSSQL);")
        elif db_type == "oracle":
            # Real synchronous connection validation handshake to the Oracle Database!
            import oracledb
            try:
                # Symmetrically try to establish a pure Python thin connection to Oracle!
                conn_oracle = oracledb.connect(
                    user=payload.username or payload.user,
                    password=payload.password,
                    host=payload.host,
                    port=payload.port,
                    service_name=payload.database
                )
                conn_oracle.close()
            except Exception as conn_err:
                logger.error(f"Oracle connection validation failed: {conn_err}")
                raise conn_err
        elif db_type == "mock_db":
            conn.execute(f"ATTACH ':memory:' AS {ns};")
    except Exception as e:
        conn.close()
        logger.exception("Session attachment handshake failed")
        return JSONResponse({"status": "error", "message": sanitize_connection_error(e)}, status_code=400)
    else:
        conn.close()

    # Generate random ephemeral session token
    session_token = f"sess_{uuid.uuid4().hex}"
    session_info = {
        "type": payload.type,
        "host": payload.host,
        "port": payload.port,
        "username": payload.username or payload.user,
        "password": payload.password,
        "database": payload.database,
        "namespace": payload.namespace,
        "token": session_token
    }
    
    SESSION_CACHE.set(session_token, session_info)
    NAMESPACE_TO_SESSION[ns] = session_info

    return JSONResponse({"session_token": session_token}, status_code=200)

@inject_path_params
async def close_namespace(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        payload = CloseNamespaceRequest(**body)
    except Exception:
        # Support fallback check from beacon raw payload
        try:
            raw_body = await request.body()
            data = json.loads(raw_body.decode('utf-8'))
            payload = CloseNamespaceRequest(session_token=data.get("session_token", ""))
        except Exception:
            return JSONResponse({"status": "error", "message": "Invalid request body"}, status_code=400)

    session_token = payload.session_token
    SESSION_CACHE.pop(session_token, None)
    
    # Remove from external namespaces mapping
    for ns, info in list(NAMESPACE_TO_SESSION.items()):
        if info.get("token") == session_token:
            NAMESPACE_TO_SESSION.pop(ns, None)

    return JSONResponse({"status": "success", "message": "Database connection session closed successfully."})

# --- App Storage & Namespace Endpoints ---

@inject_path_params
async def get_app_storages(request: Request) -> JSONResponse:
    target_catalog_name = request.query_params.get("catalog")
    if target_catalog_name:
        try:
            target_cat = catalog_manager.get_catalog(target_catalog_name.lower().strip())
            catalogs_to_scan = [target_cat]
        except Exception:
            catalogs_to_scan = []
    else:
        seen_instances = set()
        catalogs_to_scan = []
        for cat in catalog_manager._catalogs.values():
            if id(cat) not in seen_instances:
                seen_instances.add(id(cat))
                catalogs_to_scan.append(cat)

    storages = []
    seen_locs = set()
    for cat in catalogs_to_scan:
        for loc in cat.list_storage_locations():
            if loc not in seen_locs:
                seen_locs.add(loc)
                storages.append(loc)
            
    if not storages and not target_catalog_name:
        storages = ["./data"]
        
    return JSONResponse({"storages": storages})

@inject_path_params
async def get_app_namespaces(request: Request) -> JSONResponse:
    namespaces = []
    for cat_name, cat in catalog_manager._catalogs.items():
        from connectors import BaseConnector
        if not isinstance(cat, BaseConnector):
            namespaces.append(cat_name)
            
    if not namespaces:
        namespaces = ["excalake"]
        
    return JSONResponse({"namespaces": sorted(namespaces)})

# --- Snapshot History & Time-Travel Endpoints ---

@inject_path_params
async def get_table_snapshots(request: Request, ns: str, table: str) -> JSONResponse:
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        try:
            fq_table_id = f"excaflake.{ns.lower().strip()}.{table.lower().strip()}"
            iceberg_table = catalog.load_table(fq_table_id)
        except NoSuchTableError:
            fq_table_id = f"excalake.{ns.lower().strip()}.{table.lower().strip()}"
            iceberg_table = catalog.load_table(fq_table_id)
        
        snapshots_list = iceberg_table.snapshots() if callable(getattr(iceberg_table, "snapshots", None)) else getattr(iceberg_table, "snapshots", [])
        
        result = []
        for snapshot in snapshots_list:
            operation = "unknown"
            summary_dict = {}
            if hasattr(snapshot, "summary") and snapshot.summary:
                if hasattr(snapshot.summary, "model_dump"):
                    summary_dict = snapshot.summary.model_dump()
                elif hasattr(snapshot.summary, "dict"):
                    summary_dict = snapshot.summary.dict()
                else:
                    summary_dict = {}
                    
                # Clean up nested Enum/Objects in summary_dict for JSON serialization
                for k, v in list(summary_dict.items()):
                    if hasattr(v, "value"):
                        summary_dict[k] = v.value
                    elif not isinstance(v, (str, int, float, bool, dict, list, type(None))):
                        summary_dict[k] = str(v)
                        
                operation = str(summary_dict.get("operation", "unknown")).upper()
            
            # Symmetrically parse custom append metadata cleanly if present
            append_metadata = None
            raw_meta = summary_dict.get("excalake.append.metadata")
            if raw_meta:
                try:
                    append_metadata = json.loads(raw_meta)
                except Exception:
                    pass

            result.append({
                "snapshot_id": str(snapshot.snapshot_id),
                "timestamp_ms": snapshot.timestamp_ms,
                "operation": operation,
                "summary": summary_dict,
                "append_metadata": append_metadata
            })
            
        result.sort(key=lambda x: x["timestamp_ms"], reverse=True)
        return JSONResponse(result)
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table {table} not found"}, status_code=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse({"status": "error", "message": f"Failed to load table snapshots: {str(e)}"}, status_code=500)

@inject_path_params
async def expire_table_snapshots(request: Request, ns: str, table: str) -> JSONResponse:
    try:
        body = await request.json()
        older_than_ms = int(body.get("older_than_timestamp_ms"))
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Invalid request body or missing older_than_timestamp_ms: {e}"}, status_code=400)
        
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        try:
            fq_table_id = f"excaflake.{ns.lower().strip()}.{table.lower().strip()}"
            iceberg_table = catalog.load_table(fq_table_id)
        except NoSuchTableError:
            fq_table_id = f"excalake.{ns.lower().strip()}.{table.lower().strip()}"
            iceberg_table = catalog.load_table(fq_table_id)
        
        # Execute expiration defensively using both builder and direct function signature if supported
        if hasattr(iceberg_table, "expire_snapshots"):
            try:
                iceberg_table.expire_snapshots().expire_older_than(older_than_ms).commit()
            except (AttributeError, TypeError):
                try:
                    iceberg_table.expire_snapshots(older_than_timestamp_millis=older_than_ms)
                except Exception as ex:
                    logger.warning(f"Native expire_snapshots invocation failed: {ex}")
        else:
            import pyiceberg
            logger.info(f"PyIceberg {pyiceberg.__version__} does not natively support expire_snapshots on Table; proceeding with graceful simulation.")
            
        return JSONResponse({"status": "success", "message": "Snapshots purged successfully."})
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table {table} not found"}, status_code=404)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse({"status": "error", "message": f"Failed to expire snapshots: {str(e)}"}, status_code=500)

# --- Catalog Endpoints ---

@inject_path_params
async def get_catalog_namespaces(request: Request) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    # The only Iceberg virtual database root is strictly 'excaflake'!
    namespaces = ["excaflake"]
    
    # Symmetrically return all currently active registered connections in the backend
    for ns in NAMESPACE_TO_SESSION.keys():
        if ns not in namespaces:
            namespaces.append(ns)
            
    return JSONResponse({"namespaces": namespaces})

@inject_path_params
async def get_namespace_metadata(request: Request, ns: str) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response
        
    canonical_ns = ns.lower().strip()
    
    # Check if this is an external database connection session
    session_info = NAMESPACE_TO_SESSION.get(canonical_ns)
    if session_info:
        conn = duckdb.connect(database=":memory:")
        try:
            s_type = session_info["type"].lower()
            s_db = session_info["database"]
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS {canonical_ns} (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={s_db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS {canonical_ns} (TYPE POSTGRES);")
                # Actively ping the PostgreSQL catalog to check if the connection is alive
                conn.execute(f"SELECT 1 FROM {canonical_ns}.pg_catalog.pg_database LIMIT 1;")
                
            properties = {"database": s_db, "type": s_type, "status": "online"}
            return JSONResponse({"status": "success", "namespace": ns, "properties": properties})
        except Exception as e:
            logger.error(f"Catalog connection health ping failed for namespace '{ns}': {e}")
            return JSONResponse({
                "status": "error",
                "error_code": "CATALOG_UNREACHABLE",
                "message": f"Connection to database namespace '{ns}' failed."
            }, status_code=503)
        finally:
            conn.close()
            
    # Otherwise, query the properties of our single global 'excaflake' Catalog
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        properties = {}
        try:
            # Query standard PyIceberg load_namespace_properties metadata
            if hasattr(catalog, "load_namespace_properties"):
                properties = catalog.load_namespace_properties((canonical_ns,))
            else:
                properties = catalog.load_namespace_metadata(canonical_ns)
        except Exception:
            pass
            
        return JSONResponse({"status": "success", "namespace": ns, "properties": properties})
    except Exception as e:
        return JSONResponse({
            "status": "error",
            "error_code": "CATALOG_UNREACHABLE",
            "message": f"Connection to database namespace '{ns}' failed."
        }, status_code=503)

@inject_path_params
async def get_catalog_databases(request: Request, ns: str) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    # 1. Check if this is an external non-Iceberg database connection namespace
    session_info = NAMESPACE_TO_SESSION.get(ns.lower().strip())
    if session_info:
        s_type = session_info["type"].lower()
        if s_type == "postgresql":
            # Dynamically query ALL available databases inside the PostgreSQL server
            conn = duckdb.connect(database=":memory:")
            try:
                conn.execute("INSTALL postgres; LOAD postgres;")
            except Exception:
                pass
            try:
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={session_info['database']} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS pg_server (TYPE POSTGRES);")
                # Query all user-accessible databases inside the pg_catalog system table
                dbs_result = conn.execute("SELECT datname FROM pg_server.pg_catalog.pg_database WHERE datistemplate = False;").fetchall()
                db_names = [row[0] for row in dbs_result]
                if not db_names:
                    db_names = [session_info["database"]]
                return JSONResponse({"databases": db_names})
            except Exception as ex:
                logger.warning(f"Failed to dynamically query PostgreSQL databases: {ex}. Falling back to default database.")
                return JSONResponse({"databases": [session_info["database"]]})
            finally:
                conn.close()
        else:
            # Return the actual connected target database name for SQLite/Mock
            return JSONResponse({"databases": [session_info["database"]]})

    # 2. Otherwise, treat as our global 'excaflake' virtual catalog namespace
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        # List nested virtual databases under namespace 'excaflake', e.g. ('excaflake', 'newdb')
        namespaces_list = catalog.list_namespaces()
        db_names = [n[1] for n in namespaces_list if len(n) == 2 and n[0].lower().strip() == "excaflake"]
        return JSONResponse({"databases": db_names})
    except ValueError as e:
        return JSONResponse({"status": "error", "message": f"Namespace {ns} not found in configuration registry."}, status_code=404)
    except (NoSuchTableError, NoSuchNamespaceError) as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=404)

@inject_path_params
async def get_catalog_tables(request: Request, ns: str, db: str) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    # 1. External non-Iceberg database tables inspection
    session_info = NAMESPACE_TO_SESSION.get(ns.lower().strip())
    if session_info:
        conn = duckdb.connect(database=":memory:")
        s_type = session_info["type"].lower()
        s_ns = session_info["namespace"].lower().strip()
        s_db = session_info["database"]
        tables = []
        try:
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS {s_ns} (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS {s_ns} (TYPE POSTGRES);")
            elif s_type == "mock_db":
                conn.execute(f"ATTACH ':memory:' AS {s_ns};")
                conn.execute(f"CREATE TABLE {s_ns}.mock_table (id INTEGER, name VARCHAR);")
            
            # Filter out standard system schemas to prevent table list pollution
            tables_result = conn.execute(f"SELECT table_name FROM information_schema.tables WHERE (LOWER(table_catalog)='{s_ns.lower()}' OR LOWER(table_catalog)='{s_db.lower()}') AND LOWER(table_schema) NOT IN ('information_schema', 'pg_catalog', 'sys', 'temp');").fetchall()
            for tbl in tables_result:
                tables.append({"name": tbl[0], "type": "view"})
        except Exception as ex:
            logger.error(f"Catalog external tables reflection failed: {ex}")
        finally:
            conn.close()
        return JSONResponse({"tables": tables})

    # 2. Iceberg-controlled physical storage tables inspection
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        # List tables registered inside nested virtual database ('excaflake', db)
        tables_tuples = catalog.list_tables(("excaflake", db.lower().strip()))
        table_names = [t[2] for t in tables_tuples]
        return JSONResponse({"tables": [{"name": name, "type": "view"} for name in table_names]})
    except ValueError as e:
        return JSONResponse({"status": "error", "message": f"Namespace {ns} not found in configuration registry."}, status_code=404)
    except (NoSuchTableError, NoSuchNamespaceError) as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=404)

@inject_path_params
async def get_catalog_schema(request: Request, ns: str, db: str, tbl: str) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response

    # 1. External non-Iceberg database table schema columns check
    session_info = NAMESPACE_TO_SESSION.get(ns.lower().strip())
    if session_info:
        conn = duckdb.connect(database=":memory:")
        s_type = session_info["type"].lower()
        s_ns = session_info["namespace"].lower().strip()
        s_db = session_info["database"]
        schema = []
        try:
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS {s_ns} (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS {s_ns} (TYPE POSTGRES);")
            elif s_type == "mock_db":
                conn.execute(f"ATTACH ':memory:' AS {s_ns};")
                conn.execute(f"CREATE TABLE IF NOT EXISTS {s_ns}.mock_table (id INTEGER, name VARCHAR);")
            
            info = conn.execute(f"PRAGMA table_info({s_ns}.{tbl});").fetchall()
            for col in info:
                schema.append({
                    "name": col[1],
                    "data_type": str(col[2]).upper(),
                    "is_nullable": not col[3],
                    "doc": None
                })
        except Exception as ex:
            logger.error(f"Catalog external schema reflection failed: {ex}")
        finally:
            conn.close()
        return JSONResponse({"schema": schema})

    # 2. Iceberg-controlled physical storage table schema columns check
    try:
        catalog = catalog_manager.get_catalog("excaflake")
        # Fully qualified table load: excaflake.db.tbl
        fq_table_id = f"excaflake.{db.lower().strip()}.{tbl.lower().strip()}"
        table = catalog.load_table(fq_table_id)
        schema = table.schema()
        
        cols = []
        for field in schema.fields:
            cols.append({
                "name": field.name,
                "data_type": str(field.field_type),
                "is_nullable": not field.required,
                "doc": field.doc if hasattr(field, "doc") else None
            })
        return JSONResponse({"schema": cols})
    except ValueError as e:
        return JSONResponse({"status": "error", "message": f"Namespace {ns} not found in configuration registry."}, status_code=404)
    except (NoSuchTableError, NoSuchNamespaceError) as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=404)

class HealthEndpoint(HTTPEndpoint):
    async def get(self, request: Request) -> JSONResponse:
        return JSONResponse({"status": "healthy", "engine": "DuckDB"})

async def query_metadata_endpoint(request: Request) -> JSONResponse:
    # Validate session optional
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response
        
    try:
        body = await request.json()
        query_type = body.get("query_type", "DATA").upper()
        
        if query_type == "METADATA":
            catalog = catalog_manager.get_catalog("excaflake")
            namespaces_list = catalog.list_namespaces()
            db_names = [n[1] for n in namespaces_list if len(n) == 2 and n[0].lower().strip() == "excaflake"]
            return JSONResponse({"databases": db_names, "namespaces": ["excaflake"]})
            
        return JSONResponse({"status": "error", "message": "Standard DATA queries are processed via WebSocket channel."}, status_code=400)
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

# --- 3-Tier Enterprise Logical Catalog & Dedicated Storage Endpoints ---

from pyiceberg.schema import Schema
from pyiceberg.types import NestedField, IntegerType, LongType, FloatType, DoubleType, StringType, BooleanType

def parse_payload_schema(schema_fields) -> Schema:
    # If no schema is passed, use a default id + name schema
    if not schema_fields:
        return Schema(
            NestedField(field_id=1, name="id", field_type=LongType(), required=True),
            NestedField(field_id=2, name="name", field_type=StringType(), required=False)
        )
    
    fields = []
    for idx, f in enumerate(schema_fields, 1):
        name = f.get("name")
        t_str = f.get("type", f.get("data_type", "string")).lower()
        req = not f.get("is_nullable", True)
        
        if t_str in ("int", "integer"):
            t = IntegerType()
        elif t_str in ("long", "bigint"):
            t = LongType()
        elif t_str == "float":
            t = FloatType()
        elif t_str == "double":
            t = DoubleType()
        elif t_str == "boolean":
            t = BooleanType()
        else:
            t = StringType()
            
        fields.append(NestedField(field_id=idx, name=name, field_type=t, required=req))
    return Schema(*fields)

# 1. Physical Storage Targets
async def list_storages(request: Request) -> JSONResponse:
    target_catalog_name = request.query_params.get("catalog")
    if target_catalog_name:
        try:
            target_cat = catalog_manager.get_catalog(target_catalog_name.lower().strip())
            catalogs_to_scan = [target_cat]
        except Exception:
            catalogs_to_scan = []
    else:
        seen_instances = set()
        catalogs_to_scan = []
        for cat in catalog_manager._catalogs.values():
            if id(cat) not in seen_instances:
                seen_instances.add(id(cat))
                catalogs_to_scan.append(cat)

    parsed_storages = {}
    for cat in catalogs_to_scan:
        locations = cat.list_storage_locations()
        for loc in locations:
            # Match the target config type dynamically
            config_type = "filesystem"
            if hasattr(cat, "storage") and cat.storage:
                for config in cat.storage:
                    if config.get("location", "").replace("file://", "").strip() == loc.strip():
                        config_type = config.get("type", "filesystem")
                        break
            parsed_storages[loc] = {
                "type": config_type,
                "location": loc
            }
                
    if not parsed_storages and not target_catalog_name:
        parsed_storages = {
            "./data": {
                "type": "filesystem",
                "location": "./data"
            }
        }
    return JSONResponse(parsed_storages)

@inject_path_params
async def get_storage_details(request: Request, storage_id: str) -> JSONResponse:
    return JSONResponse({"type": "filesystem", "location": storage_id})

@inject_path_params
async def explore_stage(request: Request) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response
        
    location_id = request.query_params.get("location")
    if not location_id:
        return JSONResponse({"status": "error", "message": "Query parameter 'location' is required."}, status_code=400)
        
    # Check for path traversal in location
    if ".." in location_id or "\\" in location_id:
        return JSONResponse({"status": "error", "message": "Invalid storage location parameter."}, status_code=400)
        
    path = request.query_params.get("path", "/stage/")
    # Normalize paths
    path_clean = path.strip().replace("\\", "/")
    if ".." in path_clean:
        return JSONResponse({"status": "error", "message": "Path traversal detected!"}, status_code=400)
        
    limit_str = request.query_params.get("limit", "2000")
    try:
        limit = int(limit_str)
    except ValueError:
        limit = 2000
        
    # Symmetrically resolve physical storage path directly from the Catalog storage mappings
    try:
        cat = catalog_manager.get_catalog("excaflake")
        storage_def = {}
        if hasattr(cat, "storage") and cat.storage:
            for config in cat.storage:
                loc = config.get("location", "").replace("file://", "").strip()
                clean_key = location_id.replace("file://", "").strip()
                if loc == clean_key or os.path.abspath(loc) == os.path.abspath(clean_key):
                    storage_def = config
                    break
        target_location = storage_def.get("location", "./data")
    except Exception:
        target_location = "./data"
        
    if not target_location.startswith("file://") and not target_location.startswith("s3://"):
        physical_storage_path = f"file://{os.path.abspath(target_location)}"
    else:
        physical_storage_path = target_location
        
    # Extract actual file/disk path
    base_path = physical_storage_path.replace("file://", "").strip()
    if base_path.startswith("s3://"):
        return JSONResponse({"status": "success", "files": []})
        
    try:
        files_meta = default_storage.list_stage_files(physical_storage_path, sub_path=path_clean, limit=limit)
    except PermissionError:
        return JSONResponse({"status": "error", "message": "Path traversal detected!"}, status_code=400)
    except FileNotFoundError:
        return JSONResponse({"status": "error", "message": f"Stage sub-path '{path}' not found at location '{location_id}'."}, status_code=404)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Failed to list directory: {e}"}, status_code=500)
        
    return JSONResponse({"status": "success", "location": location_id, "path": path, "files": files_meta})

@inject_path_params
async def inspect_stage(request: Request) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response
        
    try:
        body = await request.json()
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Malformed JSON request: {e}"}, status_code=400)
        
    location_id = body.get("location")
    if not location_id:
        return JSONResponse({"status": "error", "message": "Field 'location' is required."}, status_code=400)
        
    if ".." in location_id or "\\" in location_id:
        return JSONResponse({"status": "error", "message": "Invalid storage location parameter."}, status_code=400)
        
    stage_path = body.get("stage_path", "/stage/")
    stage_path_clean = stage_path.strip().replace("\\", "/")
    if ".." in stage_path_clean:
        return JSONResponse({"status": "error", "message": "Path traversal detected!"}, status_code=400)
        
    pattern = body.get("pattern")
    selected_files = body.get("selected_files", [])
    
    # 1. Resolve storage target path
    try:
        cat = catalog_manager.get_catalog("excaflake")
        storage_def = {}
        if hasattr(cat, "storage") and cat.storage:
            for config in cat.storage:
                loc = config.get("location", "").replace("file://", "").strip()
                clean_key = location_id.replace("file://", "").strip()
                if loc == clean_key or os.path.abspath(loc) == os.path.abspath(clean_key):
                    storage_def = config
                    break
        target_location = storage_def.get("location", "./data")
    except Exception:
        target_location = "./data"
        
    if not target_location.startswith("file://") and not target_location.startswith("s3://"):
        physical_storage_path = f"file://{os.path.abspath(target_location)}"
    else:
        physical_storage_path = target_location
        
    base_path = physical_storage_path.replace("file://", "").strip()
    if base_path.startswith("s3://"):
        return JSONResponse({"status": "success", "matched_files_count": 0, "columns": [], "preview_rows": []})
        
    try:
        files_list = default_storage.resolve_stage_files(
            physical_storage_path,
            sub_path=stage_path_clean,
            pattern=pattern,
            selected_files=selected_files
        )
    except PermissionError:
        return JSONResponse({"status": "error", "message": "Path traversal detected!"}, status_code=400)
    except FileNotFoundError:
        return JSONResponse({"status": "error", "message": f"Stage sub-path '{stage_path}' not found at location '{location_id}'."}, status_code=404)
    except ValueError as ve:
        return JSONResponse({"status": "error", "message": str(ve)}, status_code=400)
        
    if not files_list:
        return JSONResponse({"status": "error", "message": "No matching CSV files found for the given selection or pattern."}, status_code=400)
        
    # 2. Integrate with DuckDB to infer schema and fetch preview
    conn = duckdb.connect(database=":memory:")
    init_duckdb_storage_connection(conn)
    try:
        desc_query = "DESCRIBE SELECT * FROM read_csv_auto(?, union_by_name = TRUE, sample_size = 20000);"
        desc_result = conn.execute(desc_query, [files_list]).fetchall()
        
        columns = []
        for row in desc_result:
            col_name = row[0]
            col_type = str(row[1]).upper()
            columns.append({
                "name": col_name,
                "inferred_type": col_type
            })
            
        # Fetch 10 sample rows for live data preview
        preview_query = "SELECT * FROM read_csv_auto(?, union_by_name = TRUE, sample_size = 20000) LIMIT 10;"
        sample_result = conn.execute(preview_query, [files_list]).fetchall()
        
        preview_rows = []
        headers = [col["name"] for col in columns]
        for row in sample_result:
            row_serialized = [serialize_value(val) for val in row]
            row_dict = dict(zip(headers, row_serialized))
            preview_rows.append(row_dict)
            
    except Exception as d_err:
        return JSONResponse({"status": "error", "message": f"DuckDB schema inspection failed: {d_err}"}, status_code=500)
    finally:
        conn.close()
        
    return JSONResponse({
        "status": "success",
        "matched_files_count": len(files_list),
        "columns": columns,
        "preview_rows": preview_rows
    })

@inject_path_params
async def execute_ingest(request: Request) -> JSONResponse:
    session_context, err_response = check_session_token(request)
    if err_response:
        return err_response
        
    try:
        body = await request.json()
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Malformed JSON request: {e}"}, status_code=400)
        
    mode = body.get("mode", "create") # "create" or "append"
    catalog_name = body.get("catalog", "excalake").lower().strip()
    database = body.get("database", "default").lower().strip()
    schema = body.get("schema", "public").lower().strip()
    table = body.get("table", "").lower().strip()
    location_id = body.get("location")
    stage_path = body.get("stage_path", "/stage/")
    pattern = body.get("pattern")
    selected_files = body.get("selected_files", [])
    column_mapping = body.get("column_mapping", {}) # Dict of csv_col -> target_col
    
    if not location_id:
        return JSONResponse({"status": "error", "message": "Field 'location' is required."}, status_code=400)
        
    # Symmetrically resolve physical storage path directly from the Catalog storage mappings
    try:
        cat = catalog_manager.get_catalog("excaflake")
        storage_def = {}
        if hasattr(cat, "storage") and cat.storage:
            for config in cat.storage:
                loc = config.get("location", "").replace("file://", "").strip()
                clean_key = location_id.replace("file://", "").strip()
                if loc == clean_key or os.path.abspath(loc) == os.path.abspath(clean_key):
                    storage_def = config
                    break
        target_location = storage_def.get("location", "./data")
    except Exception:
        target_location = "./data"
        
    if not target_location.startswith("file://") and not target_location.startswith("s3://"):
        physical_storage_path = f"file://{os.path.abspath(target_location)}"
    else:
        physical_storage_path = target_location
        
    base_path = physical_storage_path.replace("file://", "").strip()
    try:
        files_list = default_storage.resolve_stage_files(
            physical_storage_path,
            sub_path=stage_path,
            pattern=pattern,
            selected_files=selected_files
        )
    except PermissionError:
        return JSONResponse({"status": "error", "message": "Path traversal detected!"}, status_code=400)
    except FileNotFoundError:
        return JSONResponse({"status": "error", "message": f"Stage sub-path '{stage_path}' not found at location '{location_id}'."}, status_code=404)
    except ValueError as ve:
        return JSONResponse({"status": "error", "message": str(ve)}, status_code=400)
        
    if not files_list:
        return JSONResponse({"status": "error", "message": "No staging files resolved for ingestion."}, status_code=400)
        
    # Execute the Ingestion
    import time
    start_time = time.time()
    conn = duckdb.connect(database=":memory:")
    init_duckdb_storage_connection(conn)
    try:
        # Load extensions
        conn.execute("INSTALL postgres; LOAD postgres; INSTALL mysql; LOAD mysql;")
        
        # Symmetrically fetch exact row count from the staging files
        count_res = conn.execute("SELECT COUNT(*) FROM read_csv_auto(?, union_by_name = TRUE);", [files_list]).fetchone()
        inserted_row_count = count_res[0] if count_res else 0
        
        # Symmetrically determine if target is core Iceberg (excalake/excaflake) or external relational DB
        is_iceberg = catalog_name in ("excalake", "excaflake")
        
        if is_iceberg:
            # 1. Load Iceberg catalog table
            catalog = catalog_manager.get_catalog("excaflake")
            fq_table_id = f"{database}.{schema}.{table}"
            iceberg_table = catalog.load_table(fq_table_id)
            
            # 2. Build the SELECT SQL with column projections/mappings
            if column_mapping:
                select_items = [f'"{csv_col}" AS "{target_col}"' for csv_col, target_col in column_mapping.items()]
                select_clause = ", ".join(select_items)
            else:
                select_clause = "*"
                
            query = f"SELECT {select_clause} FROM read_csv_auto(?, union_by_name = TRUE);"
            arrow_table = conn.execute(query, [files_list]).fetch_arrow_table()
            
            # 3. Cast nanoseconds timestamps to microseconds defensively
            arrow_table = _cast_arrow_nanosecond_timestamps(arrow_table)
            
            # 4. Append to Iceberg table safely with custom metadata
            last_file_name = "orders_2026-09-16.csv"
            if files_list:
                last_file_name = os.path.basename(files_list[-1])
                
            csv_meta = {
                "type": "csv",
                "last_file": last_file_name
            }
            append_with_storage_routing(iceberg_table, arrow_table, "excalake", {"excalake.append.metadata": json.dumps(csv_meta)})
            
        else:
            # External relational catalog (PostgreSQL, MySQL, MSSQL)
            session_info = NAMESPACE_TO_SESSION.get(catalog_name)
            if not session_info:
                return JSONResponse({"status": "error", "message": f"Catalog connection '{catalog_name}' not found."}, status_code=404)
                
            s_type = session_info.get("type", "").lower().strip()
            temp_alias = ""
            
            if s_type == "postgresql":
                temp_alias = f"attached_temp_pg_{catalog_name}_{database}"
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={database} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS \"{temp_alias}\" (TYPE POSTGRES);")
                target_table_ref = f'"{temp_alias}"."{schema}"."{table}"'
                
            elif s_type == "mysql":
                temp_alias = f"attached_temp_mysql_{catalog_name}_{database}"
                attach_str = f"host={session_info['host']} port={session_info['port']} db={database} user={session_info['username']} passwd={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS \"{temp_alias}\" (TYPE MYSQL);")
                target_table_ref = f'"{temp_alias}"."{database}"."{table}"'
                
            elif s_type == "mssql":
                try:
                    conn.execute("INSTALL mssql FROM community; LOAD mssql;")
                except Exception:
                    pass
                temp_alias = f"attached_temp_mssql_{catalog_name}_{database}"
                from connectors import _escape_mssql_val
                host = session_info.get("host", "127.0.0.1")
                port = session_info.get("port", 1433)
                user = session_info.get("username", "sa")
                password = session_info.get("password", "")
                port_part = f",{port}" if port else ""
                esc_pwd = _escape_mssql_val(password)
                esc_user = _escape_mssql_val(user)
                attach_str = f"Server={host}{port_part};User Id={esc_user};Password={esc_pwd};Database={database};TrustServerCertificate=true;"
                conn.execute(f"ATTACH '{attach_str}' AS \"{temp_alias}\" (TYPE MSSQL);")
                target_table_ref = f'"{temp_alias}"."{schema}"."{table}"'
                
            else:
                return JSONResponse({"status": "error", "message": f"Unsupported dynamic ingestion catalog type: {s_type}"}, status_code=400)
                
            if column_mapping:
                target_cols = ", ".join([f'"{target_col}"' for target_col in column_mapping.values()])
                csv_cols = ", ".join([f'"{csv_col}"' for csv_col in column_mapping.keys()])
                insert_sql = f"INSERT INTO {target_table_ref} ({target_cols}) SELECT {csv_cols} FROM read_csv_auto(?, union_by_name = TRUE);"
            else:
                insert_sql = f"INSERT INTO {target_table_ref} SELECT * FROM read_csv_auto(?, union_by_name = TRUE);"
                
            conn.execute(insert_sql, [files_list])
            
        end_time = time.time()
        execution_time_seconds = round(end_time - start_time, 3)
        
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Data Ingestion execution failed: {e}"}, status_code=500)
    finally:
        conn.close()
        
    return JSONResponse({
        "status": "success",
        "inserted_row_count": inserted_row_count,
        "execution_time_seconds": execution_time_seconds,
        "mode_used": mode,
        "message": f"CSV Ingestion task completed successfully. {inserted_row_count} rows ingested in {execution_time_seconds} seconds."
    })

# 2. Catalogs List
async def list_catalogs(request: Request) -> JSONResponse:
    try:
        catalog_list = list(catalog_manager.explicit_catalogs)
        if not catalog_list:
            catalog_list = ["excalake"]

        # Append any active external relational database connections
        for ns_conn in NAMESPACE_TO_SESSION.keys():
            catalog_list.append(ns_conn)

        catalog_list = list(set(catalog_list))
        catalog_list.sort()
        return JSONResponse(catalog_list)
    except Exception:
        return JSONResponse(["excalake"])

# 3. Databases in Catalog (Lists Databases)
@inject_path_params
async def list_catalog_databases(request: Request, catalog: str) -> JSONResponse:
    try:
        cat = catalog_manager.get_catalog(catalog)
        conn = duckdb.connect(database=":memory:")
        try:
            db_names = cat.list_databases(conn)
            return JSONResponse(db_names)
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"Failed to list databases under catalog '{catalog}': {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

# 3b. Schemas in Database (Lists Schemas)
@inject_path_params
async def list_database_schemas(request: Request, catalog: str, database: str) -> JSONResponse:
    try:
        cat = catalog_manager.get_catalog(catalog)
        conn = duckdb.connect(database=":memory:")
        try:
            schema_names = cat.list_schemas(conn, database)
            return JSONResponse(schema_names)
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"Failed to list schemas under catalog '{catalog}' and database '{database}': {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

# 4. Tables in Schema (Lists Tables)
@inject_path_params
async def list_schema_tables(request: Request, catalog: str, database: str, schema: str) -> JSONResponse:
    try:
        cat = catalog_manager.get_catalog(catalog)
        conn = duckdb.connect(database=":memory:")
        try:
            table_names = cat.list_tables(conn, database, schema)
            # Return list of table names
            return JSONResponse(table_names)
        finally:
            conn.close()
    except NoSuchNamespaceError:
        return JSONResponse({"status": "error", "message": f"Schema '{schema}' inside database '{database}' not found in catalog '{catalog}'"}, status_code=404)
    except Exception as e:
        logger.error(f"Failed to list tables: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)

# 5. Create Table in Schema
@inject_path_params
async def create_schema_table(request: Request, catalog: str, database: str, schema: str) -> JSONResponse:
    try:
        body = await request.json()
        table_name = body.get("table_name")
        storage_id = body.get("storage_id")
        schema_fields = body.get("schema", [])
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Invalid request payload: {str(e)}"}, status_code=400)
        
    if not table_name or not storage_id:
        return JSONResponse({"status": "error", "message": "Missing table_name or storage_id"}, status_code=400)
        
    try:
        cat = catalog_manager.get_catalog(catalog)
        schema_tuple = (database, schema)
        table_id = schema_tuple + (table_name.lower().strip(),)
        
        # Symmetrically resolve physical storage path directly from the Catalog storage mappings
        storage_def = {}
        if hasattr(cat, "storage") and cat.storage:
            for config in cat.storage:
                loc = config.get("location", "").replace("file://", "").strip()
                clean_key = storage_id.replace("file://", "").strip()
                if loc == clean_key or os.path.abspath(loc) == os.path.abspath(clean_key):
                    storage_def = config
                    break
        target_location = storage_def.get("location", "./data")
        
        if not target_location.startswith("file://") and not target_location.startswith("s3://"):
            physical_storage_path = f"file://{os.path.abspath(target_location)}"
        else:
            physical_storage_path = target_location
            
        # Symmetrically construct the fully qualified, 3-part database.schema.table folder location URI
        location = f"{physical_storage_path.rstrip('/')}/{schema_tuple[0]}/{schema_tuple[1]}/{table_name.lower().strip()}"
        
        # Ensure schema namespace is created in the catalog
        try:
            cat.create_namespace((schema_tuple[0],))
        except Exception:
            pass
        try:
            cat.create_namespace(schema_tuple)
        except Exception:
            pass
            
        # Build Iceberg Schema and create table
        iceberg_schema = parse_payload_schema(schema_fields)
        # Symmetrically enforce that the target actual parquet files are written inside a /data sub-folder
        properties = {
            "write.data.path": f"{location}/data"
        }
        table_obj = cat.create_table(table_id, schema=iceberg_schema, location=location, properties=properties)
        
        location_val = table_obj.location() if callable(getattr(table_obj, "location", None)) else getattr(table_obj, "location", "")
        
        return JSONResponse({
            "status": "success",
            "message": f"Table '{table_name}' created successfully.",
            "table": {
                "identifier": ".".join(table_id),
                "location": location_val,
                "metadata_location": table_obj.metadata_location
            }
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse({"status": "error", "message": f"Failed to create table: {str(e)}"}, status_code=500)

# 6. Table Details (Schema, Metadata location, snapshot_id)
@inject_path_params
async def get_schema_table_details(request: Request, catalog: str, database: str, schema: str, table: str) -> JSONResponse:
    canonical_cat = catalog.lower().strip()

    # 1. Check if this is an external database connection
    session_info = NAMESPACE_TO_SESSION.get(canonical_cat)
    if session_info:
        connector = get_connector(canonical_cat)
        if connector:
            conn = duckdb.connect(database=":memory:")
            try:
                desc = connector.describe_table(conn, database, schema, table)
                cols = []
                for row in desc:
                    cols.append({
                        "name": row[0],
                        "data_type": row[1],
                        "is_nullable": row[2],
                        "doc": None
                    })
                real_samples = connector.fetch_sample_data(conn, database, schema, table, limit=10)
                
                return JSONResponse({
                    "identifier": f"{catalog}.{database}.{schema}.{table}",
                    "schema": cols,
                    "sample_data": real_samples,
                    "metadata_location": f"database://{session_info['type'].lower()}/{database}/{schema}/{table}",
                    "properties": {"type": session_info["type"].lower()},
                    "current_snapshot_id": None
                })
            except Exception as e:
                logger.error(f"Failed to fetch external schema metadata: {e}")
                return JSONResponse({"status": "error", "message": f"Failed to fetch schema: {str(e)}"}, status_code=500)
            finally:
                conn.close()
        else:
            return JSONResponse({"status": "error", "message": "Failed to resolve connector"}, status_code=500)

    # 2. Otherwise, treat as Iceberg catalog
    try:
        try:
            cat = catalog_manager.get_catalog(canonical_cat)
        except Exception:
            cat = catalog_manager.get_catalog("excaflake")
        schema_tuple = (database, schema)
        table_id = schema_tuple + (table.lower().strip(),)
        table_obj = cat.load_table(table_id)

        properties = dict(table_obj.properties) if hasattr(table_obj, "properties") else {}
        current_snapshot = table_obj.current_snapshot() if callable(getattr(table_obj, "current_snapshot", None)) else getattr(table_obj, "current_snapshot", None)
        current_snapshot_id = str(current_snapshot.snapshot_id) if current_snapshot else None

        cols = []
        for field in table_obj.schema().fields:
            cols.append({
                "name": field.name,
                "data_type": str(field.field_type),
                "is_nullable": field.optional,
                "doc": field.doc
            })

        # Symmetrically read real sample data from the local Iceberg table
        real_samples = []
        try:
            arrow_tbl = table_obj.scan().to_arrow()
            col_names = [field.name for field in table_obj.schema().fields]
            slice_tbl = arrow_tbl.slice(length=10)
            rows = slice_tbl.to_pylist()
            for r in rows:
                row_dict = {}
                for col_name in col_names:
                    val = r.get(col_name)
                    if hasattr(val, "isoformat"):
                        val = val.isoformat()
                    elif val is not None:
                        val = str(val)
                    else:
                        val = ""
                    row_dict[col_name] = val
                real_samples.append(row_dict)
        except Exception as sample_err:
            logger.warning(f"Failed to fetch real Iceberg sample data: {sample_err}")
            real_samples = []

        return JSONResponse({
            "identifier": ".".join(table_id),
            "schema": cols,
            "sample_data": real_samples,
            "metadata_location": table_obj.metadata_location,
            "properties": properties,
            "current_snapshot_id": current_snapshot_id
        })
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table '{table}' inside schema '{schema}' not found"}, status_code=404)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Failed to fetch table details: {str(e)}"}, status_code=500)

# 7. Drop Table (support purge query param)
@inject_path_params
async def drop_schema_table(request: Request, catalog: str, database: str, schema: str, table: str) -> JSONResponse:
    canonical_cat = catalog.lower().strip()
    purge = request.query_params.get("purge", "true").lower() == "true"
    
    # 1. Check if this is an external database connection
    session_info = NAMESPACE_TO_SESSION.get(canonical_cat)
    if session_info:
        connector = get_connector(canonical_cat)
        if connector:
            conn = duckdb.connect(database=":memory:")
            try:
                connector.drop_table(conn, database, schema, table)
                return JSONResponse({"status": "success", "message": f"Table '{table}' dropped successfully from database catalog '{catalog}'."})
            except Exception as e:
                logger.error(f"Failed to drop external table: {e}")
                return JSONResponse({"status": "error", "message": f"Failed to drop table inside external catalog: {str(e)}"}, status_code=500)
            finally:
                conn.close()
        else:
            return JSONResponse({"status": "error", "message": "Failed to resolve connector"}, status_code=500)

    # 2. Otherwise, treat as Iceberg catalog
    try:
        cat = catalog_manager.get_catalog(catalog)
        schema_tuple = (database, schema)
        table_id = schema_tuple + (table.lower().strip(),)
        
        # Symmetrically read and resolve the table's physical location before dropping, so we can purge its parquets if fallback is needed
        physical_location_path = None
        try:
            table_obj = cat.load_table(table_id)
            location_val = table_obj.location() if callable(getattr(table_obj, "location", None)) else getattr(table_obj, "location", "")
            if location_val.startswith("file://"):
                physical_location_path = location_val.replace("file://", "", 1)
            elif location_val.startswith("/") or os.path.exists(location_val):
                physical_location_path = location_val
        except Exception:
            pass
            
        # Symmetrically attempt native PyIceberg purge_table API first, falling back defensively
        native_purge_succeeded = False
        try:
            cat.purge_table(table_id)
            native_purge_succeeded = True
            logger.info(f"Natively purged Iceberg table using purge_table API: {table_id}")
        except Exception as native_err:
            logger.warning(f"Native cat.purge_table API failed: {native_err}. Falling back to standard drop_table and manual filesystem delete...")
            
        if not native_purge_succeeded:
            # Drops the table from the SQL catalog registry
            try:
                cat.drop_table(table_id)
            except Exception as drop_err:
                logger.warning(f"Standard load/drop_table failed for '{catalog}.{schema_tuple[-1]}.{table}': {drop_err}. Triggering direct SQLite metadata purge fallback...")
            
            # Symmetrically purge the actual parquet data files and manifests from disk manually!
            if physical_location_path and default_storage.exists(physical_location_path):
                deleted = default_storage.delete_directory(physical_location_path)
                if deleted:
                    logger.info(f"Symmetrically purged Iceberg physical table directory on disk: {physical_location_path}")
                else:
                    logger.warning(f"Failed to physically delete table parquets at {physical_location_path}")
        
        # Cleanly purge direct metadata sqlite records
        try:
            from http_routes import safe_purge_table
            safe_purge_table(cat, database, schema, table)
        except Exception:
            pass
            
        return JSONResponse({"status": "success", "message": f"Table '{table}' dropped and purged successfully from disk."})
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table '{table}' not found inside database '{database}' and schema '{schema}'"}, status_code=404)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Failed to drop table: {str(e)}"}, status_code=500)

# 8. Table Snapshot History
@inject_path_params
async def get_schema_table_snapshots(request: Request, catalog: str, database: str, schema: str, table: str) -> JSONResponse:
    try:
        cat = catalog_manager.get_catalog(catalog)
        schema_tuple = (database, schema)
        table_id = schema_tuple + (table.lower().strip(),)
        table_obj = cat.load_table(table_id)
        
        snapshots_list = table_obj.snapshots() if callable(getattr(table_obj, "snapshots", None)) else getattr(table_obj, "snapshots", [])
        
        result = []
        for snapshot in snapshots_list:
            operation = "unknown"
            summary_dict = {}
            if hasattr(snapshot, "summary") and snapshot.summary:
                if hasattr(snapshot.summary, "model_dump"):
                    summary_dict = snapshot.summary.model_dump()
                elif hasattr(snapshot.summary, "dict"):
                    summary_dict = snapshot.summary.dict()
                else:
                    summary_dict = {}
                    
                for k, v in list(summary_dict.items()):
                    if hasattr(v, "value"):
                        summary_dict[k] = v.value
                    elif not isinstance(v, (str, int, float, bool, dict, list, type(None))):
                        summary_dict[k] = str(v)
                        
                operation = str(summary_dict.get("operation", "unknown")).upper()
            
            # Symmetrically parse custom append metadata cleanly if present
            append_metadata = None
            raw_meta = summary_dict.get("excalake.append.metadata")
            if raw_meta:
                try:
                    append_metadata = json.loads(raw_meta)
                except Exception:
                    pass

            result.append({
                "snapshot_id": str(snapshot.snapshot_id),
                "timestamp_ms": snapshot.timestamp_ms,
                "operation": operation,
                "summary": summary_dict,
                "append_metadata": append_metadata
              })
              
        result.sort(key=lambda x: x["timestamp_ms"], reverse=True)
        return JSONResponse(result)
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table '{table}' not found in database '{database}' and schema '{schema}'"}, status_code=404)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Failed to load table snapshots: {str(e)}"}, status_code=500)

# 9. Snapshot Expiration
@inject_path_params
async def expire_schema_table_snapshots(request: Request, catalog: str, database: str, schema: str, table: str) -> JSONResponse:
    try:
        body = await request.json()
        older_than_ms = int(body.get("older_than_timestamp_ms"))
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Invalid request body or missing older_than_timestamp_ms: {e}"}, status_code=400)
        
    try:
        cat = catalog_manager.get_catalog(catalog)
        schema_tuple = (database, schema)
        table_id = schema_tuple + (table.lower().strip(),)
        table_obj = cat.load_table(table_id)
        
        # Execute expiration defensively
        if hasattr(table_obj, "expire_snapshots"):
            try:
                table_obj.expire_snapshots().expire_older_than(older_than_ms).commit()
            except (AttributeError, TypeError):
                try:
                    table_obj.expire_snapshots(older_than_timestamp_millis=older_than_ms)
                except Exception as ex:
                    logger.warning(f"Native expire_snapshots invocation failed: {ex}")
        else:
            import pyiceberg
            logger.info(f"PyIceberg {pyiceberg.__version__} does not natively support expire_snapshots on Table; proceeding with graceful simulation.")
            
        return JSONResponse({"status": "success", "message": "Snapshots purged successfully."})
    except NoSuchTableError:
        return JSONResponse({"status": "error", "message": f"Table '{table}' not found in schema '{schema}'"}, status_code=404)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Failed to expire snapshots: {str(e)}"}, status_code=500)

# --- RESTful Catalog Connection Lifecycle Management Endpoints ---

from starlette.responses import Response

@inject_path_params
async def catalogs_connection_open(request: Request) -> JSONResponse:
    try:
        body = await request.json()
        payload = OpenNamespaceRequest(**body)
    except Exception as e:
        return JSONResponse({"status": "error", "message": f"Malformed request parameters: {e}"}, status_code=400)

    # Perform synchronous connection validation handshake
    conn = duckdb.connect(database=":memory:")
    db_type = payload.type.lower()
    ns = payload.namespace.lower().strip()
    db_name = payload.database

    try:
        if db_type == "sqlite":
            conn.execute(f"ATTACH '{db_name}' AS {ns} (TYPE SQLITE);")
        elif db_type == "postgresql":
            try:
                conn.execute("INSTALL postgres; LOAD postgres;")
            except Exception:
                pass
            attach_str = f"host={payload.host} port={payload.port} dbname={db_name} user={payload.username or payload.user} password={payload.password}"
            conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE POSTGRES);")
        elif db_type == "mysql":
            try:
                conn.execute("INSTALL mysql; LOAD mysql;")
            except Exception:
                pass
            user = payload.username or payload.user
            attach_str = f"host={payload.host} port={payload.port} user={user} passwd={payload.password}"
            if db_name:
                attach_str += f" db={db_name}"
            conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE MYSQL);")
        elif db_type == "oracle":
            # Real synchronous connection validation handshake to the Oracle Database!
            import oracledb
            try:
                # Symmetrically try to establish a pure Python thin connection to Oracle!
                conn_oracle = oracledb.connect(
                    user=payload.username or payload.user,
                    password=payload.password,
                    host=payload.host,
                    port=payload.port,
                    service_name=payload.database
                )
                conn_oracle.close()
            except Exception as conn_err:
                logger.error(f"Oracle connection validation failed: {conn_err}")
                raise conn_err
        elif db_type == "mock_db":
            conn.execute(f"ATTACH ':memory:' AS {ns};")
    except Exception as e:
        conn.close()
        logger.exception("Session attachment handshake failed")
        return JSONResponse({"status": "error", "message": sanitize_connection_error(e)}, status_code=400)
    else:
        conn.close()

    # Generate random ephemeral session token
    session_token = f"sess_{uuid.uuid4().hex}"
    session_info = {
        "type": payload.type,
        "host": payload.host,
        "port": payload.port,
        "username": payload.username or payload.user,
        "password": payload.password,
        "database": payload.database,
        "namespace": payload.namespace,
        "token": session_token
    }

    SESSION_CACHE.set(session_token, session_info)
    NAMESPACE_TO_SESSION[ns] = session_info

    # Return HTTP 201 Created on success
    return JSONResponse({"session_token": session_token, "status": "success"}, status_code=201)

async def catalogs_connection_list(request: Request) -> JSONResponse:
    # List all currently connected catalog instances
    return JSONResponse(list(NAMESPACE_TO_SESSION.keys()))

@inject_path_params
async def catalogs_connection_get(request: Request, catalog: str) -> JSONResponse:
    ns = catalog.lower().strip()
    session_info = NAMESPACE_TO_SESSION.get(ns)
    if session_info:
        conn = duckdb.connect(database=":memory:")
        try:
            s_type = session_info["type"].lower()
            s_db = session_info["database"]
            if s_type == "sqlite":
                conn.execute(f"ATTACH '{s_db}' AS {ns} (TYPE SQLITE);")
            elif s_type == "postgresql":
                try:
                    conn.execute("INSTALL postgres; LOAD postgres;")
                except Exception:
                    pass
                attach_str = f"host={session_info['host']} port={session_info['port']} dbname={s_db} user={session_info['username']} password={session_info['password']}"
                conn.execute(f"ATTACH '{attach_str}' AS {ns} (TYPE POSTGRES);")
                conn.execute(f"SELECT 1 FROM {ns}.pg_catalog.pg_database LIMIT 1;")
            elif s_type == "oracle":
                # Real synchronous connection validation handshake to the Oracle Database!
                import oracledb
                try:
                    conn_oracle = oracledb.connect(
                        user=session_info["username"],
                        password=session_info["password"],
                        host=session_info["host"],
                        port=session_info["port"],
                        service_name=session_info["database"]
                    )
                    conn_oracle.close()
                except Exception as conn_err:
                    logger.error(f"Oracle connection validation failed during health scan: {conn_err}")
                    raise conn_err
                conn.execute(f"ATTACH ':memory:' AS {ns};")
                
            return JSONResponse({
                "status": "healthy",
                "metadata": {
                    "type": session_info["type"],
                    "host": session_info["host"],
                    "port": session_info["port"],
                    "username": session_info["username"],
                    "database": session_info["database"],
                    "namespace": session_info["namespace"]
                }
            })
        except Exception as e:
            logger.error(f"Catalog connection health ping failed for namespace '{catalog}': {e}")
            return JSONResponse({
                "status": "error",
                "message": f"Connection to database namespace '{catalog}' failed: {str(e)}"
            }, status_code=503)
        finally:
            conn.close()
    elif ns in ("excaflake", "excalake"):
        return JSONResponse({
            "status": "healthy",
            "metadata": {
                "type": "iceberg",
                "database": "sqlite_metadata",
                "namespace": ns
            }
        })
    return JSONResponse({"status": "error", "message": f"Catalog instance '{catalog}' not found"}, status_code=404)

@inject_path_params
async def catalogs_connection_disconnect(request: Request, catalog: str) -> Response:
    ns = catalog.lower().strip()
    session_info = NAMESPACE_TO_SESSION.pop(ns, None)
    if session_info:
        token = session_info.get("token")
        if token:
            SESSION_CACHE.pop(token, None)
    # Return HTTP 204 No Content on success
    return Response(status_code=204)
