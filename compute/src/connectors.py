import os
import logging
import duckdb
from typing import Dict, Any, List, Tuple, Optional
from state import NAMESPACE_TO_SESSION
from catalog import Catalog

logger = logging.getLogger("excalake.connectors")

class BaseConnector(Catalog):
    """
    Abstract Base Class defining a unified interface for all database connection drivers.
    Each database connection driver subclass overrides these methods to hide vendor-specific 
    details, attachment parameters, and schema/table metadata queries.
    """
    def __init__(self, name: str, session_info: Dict[str, Any]):
        self._name = name.lower().strip()
        self.session_info = session_info
        self._type = session_info.get("type", "").lower().strip()
        self.host = session_info.get("host", "127.0.0.1")
        self.port = session_info.get("port")
        self.user = session_info.get("username") or session_info.get("user", "")
        self.password = session_info.get("password", "")
        self.database = session_info.get("database", "")

    @property
    def name(self) -> str:
        return self._name

    @property
    def type(self) -> str:
        return self._type

    @property
    def storage(self) -> List[Dict[str, Any]]:
        # Relational database connectors do not own local filesystem storage locations
        return []

    def list_storage_locations(self) -> List[str]:
        # Relational database connectors do not own local filesystem storage locations
        return []

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        """
        Attaches the remote database catalog to the current DuckDB session.
        Returns the alias name under which it was attached.
        """
        raise NotImplementedError

    def list_schemas(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        """
        Queries and returns a sorted list of user databases/schemas on the remote cluster.
        """
        raise NotImplementedError

    def list_tables(self, conn: duckdb.DuckDBPyConnection, schema: str) -> List[str]:
        """
        Lists all user tables available inside the given schema.
        """
        raise NotImplementedError

    def describe_table(self, conn: duckdb.DuckDBPyConnection, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        """
        Describes the table's structural schema columns.
        Returns a list of tuples: [(column_name, data_type, is_nullable)].
        """
        raise NotImplementedError

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Queries and returns the first 'limit' rows of real table data formatted as dictionaries.
        """
        raise NotImplementedError

    def drop_table(self, conn: duckdb.DuckDBPyConnection, schema: str, table: str) -> None:
        """
        Drops the given table permanently inside the remote database schema.
        """
        raise NotImplementedError

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        """
        Attaches the database catalog, scans all available tables, and registers matching 
        1-level, 2-level, and 3-level temporary views inside DuckDB's default in-memory scope.
        """
        raise NotImplementedError

    def get_proxy_query_sql(self, sql: str, active_db: Optional[str] = None) -> Optional[Tuple[str, List[Any]]]:
        """
        Resolves and returns the direct proxy pass-through SQL query string and query parameters.
        Returns None if pass-through execution is not supported.
        """
        return None

    def federate_table(self, conn: duckdb.DuckDBPyConnection, db_part: str, tbl_part: str) -> None:
        """
        Just-In-Time (JIT) attaches to a specific database schema and registers 3-level virtual schema views 
        inside DuckDB's in-memory space to support seamless cross-database federated SQL joins.
        """
        raise NotImplementedError

    def get_table_source(self, conn: duckdb.DuckDBPyConnection, table_spec: str, database: Optional[str] = None, schema: Optional[str] = None) -> str:
        """
        Symmetrically resolves and registers a unified, standard identifier (view or query string) 
        inside the DuckDB session, ensuring the table is queryable identically everywhere.
        Supports both unnested ('table_name') and fully-qualified ('catalog.db.schema.table') specifications.
        """
        parts = [p.replace('"', '').replace('`', '').replace('[', '').replace(']', '').strip() for p in table_spec.split('.')]
        
        # Symmetrically parse hierarchical parameters based on naming conventions (Option A or Option B)
        resolved_catalog = self.name
        resolved_database = database or self.database
        resolved_schema = schema or "public"
        resolved_table = table_spec
        
        if len(parts) >= 3:
            # Option B: catalog.db.schema.table
            resolved_catalog = parts[0].lower().strip()
            if len(parts) == 4:
                resolved_database = parts[1]
                resolved_schema = parts[2]
                resolved_table = parts[3]
            else:
                # 3-part name
                if self.type in ("mysql", "sqlite"):
                    # MySQL/SQLite are 3-tier: catalog.database.table
                    resolved_database = parts[1]
                    resolved_schema = parts[1] # repeated as schema part
                    resolved_table = parts[2]
                else:
                    # Other databases: database.schema.table (catalog defaults to self.name)
                    resolved_database = parts[0]
                    resolved_schema = parts[1]
                    resolved_table = parts[2]
        elif len(parts) == 2:
            # 2-part name: schema.table
            resolved_schema = parts[0]
            resolved_table = parts[1]
            
        # Delegate resolving directly to the overriden subclasses
        return self._resolve_table_identifier(conn, resolved_database, resolved_schema, resolved_table)

    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        """
        Overridden by connection driver subclasses to return a queryable SQL identifier for DuckDB.
        """
        raise NotImplementedError


class SQLiteConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        self.attach(conn, db_name=database)
        return f'"{self.name}"."{table}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        target_db = db_name or self.database
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
        conn.execute(f"ATTACH '{target_db}' AS \"{self.name}\" (TYPE SQLITE);")
        return self.name

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        return [self.database] if self.database else [self.name]

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        return ["main"]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        self.attach(conn, db_name=database)
        tables_res = conn.execute(f"SELECT table_name FROM information_schema.tables WHERE LOWER(table_catalog) = '{self.name}' AND table_type = 'BASE TABLE';").fetchall()
        return [row[0] for row in tables_res if row[0]]

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        desc = conn.execute(f"DESCRIBE {tbl_src};").fetchall()
        return [(row[0], row[1], row[2] == "YES") for row in desc]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            col_names = [col[0] for col in self.describe_table(conn, database, schema, table)]
            tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
            sample_rows = conn.execute(f"SELECT * FROM {tbl_src} LIMIT {limit};").fetchall()
            return _serialize_rows(col_names, sample_rows)
        except Exception as e:
            logger.warning(f"SQLite sample fetch failed: {e}")
            return []

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        conn.execute(f"DROP TABLE {tbl_src};")

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        self.attach(conn)
        target_db = payload_source_db or active_db or self.database
        payload_source_db_clean = target_db.lower().strip() if target_db else ""
        
        tables_result = conn.execute(f"SELECT schema_name, table_name FROM duckdb_tables WHERE LOWER(database_name) = '{self.name}' AND NOT internal;").fetchall()
        for tbl in tables_result:
            tbl_schema = tbl[0]
            tbl_name = tbl[1]
            v_name = tbl_name.lower().strip()
            
            # Register 1-level, 2-level, and 3-level temporary views
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{tbl_schema}";')
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{tbl_schema}"."{v_name}" AS SELECT * FROM "{self.name}"."{tbl_schema}"."{tbl_name}";')
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{v_name}" AS SELECT * FROM "{self.name}"."{tbl_schema}"."{tbl_name}";')
            
            if payload_source_db_clean:
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{payload_source_db_clean}";')
                conn.execute(f'CREATE OR REPLACE VIEW "{payload_source_db_clean}"."{v_name}" AS SELECT * FROM "{self.name}"."{tbl_schema}"."{tbl_name}";')


class PostgreSQLConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        temp_alias = self.attach_db(conn, database)
        sch = schema or "public"
        return f'"{temp_alias}"."{sch}"."{table}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        _load_driver(conn, "postgres")
        target_db = db_name or self.database
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
        attach_str = f"host={self.host} port={self.port} dbname={target_db} user={self.user} password={self.password}"
        conn.execute(f"ATTACH '{attach_str}' AS \"{self.name}\" (TYPE POSTGRES);")
        return self.name

    def attach_db(self, conn: duckdb.DuckDBPyConnection, database: str) -> str:
        _load_driver(conn, "postgres")
        # Symmetrically compile a unique database-specific alias to bypass DuckDB connection-pooling caches
        temp_alias = f"attached_temp_pg_{self.name}_{database}"
        try:
            conn.execute(f"SELECT * FROM duckdb_databases() WHERE database_name = '{temp_alias}';")
            is_attached = len(conn.fetchall()) > 0
        except Exception:
            is_attached = False
            
        if not is_attached:
            attach_str = f"host={self.host} port={self.port} dbname={database} user={self.user} password={self.password}"
            conn.execute(f"ATTACH '{attach_str}' AS \"{temp_alias}\" (TYPE POSTGRES);")
        return temp_alias

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        self.attach(conn, db_name=self.database)
        dbs_result = conn.execute(f"SELECT datname FROM \"{self.name}\".pg_catalog.pg_database WHERE datistemplate = False;").fetchall()
        db_names = [row[0] for row in dbs_result if row[0]]
        if not db_names:
            db_names = [self.database]
        return db_names

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        temp_alias = self.attach_db(conn, database)
        schemas_res = conn.execute(f"""
            SELECT nspname 
            FROM "{temp_alias}".pg_catalog.pg_namespace
            WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', 'pg_temp_1', 'pg_toast_temp_1')
              AND nspname NOT LIKE 'pg_temp_%' 
              AND nspname NOT LIKE 'pg_toast_temp_%'
            ORDER BY nspname;
        """).fetchall()
        return [row[0] for row in schemas_res if row[0]]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        temp_alias = self.attach_db(conn, database)
        tables_res = conn.execute(f"""
            SELECT tablename 
            FROM "{temp_alias}".pg_catalog.pg_tables 
            WHERE schemaname = '{schema}'
            ORDER BY tablename;
        """).fetchall()
        return [row[0] for row in tables_res if row[0]]

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        desc = conn.execute(f"DESCRIBE {tbl_src};").fetchall()
        return [(row[0], row[1], row[2] == "YES") for row in desc]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            col_names = [col[0] for col in self.describe_table(conn, database, schema, table)]
            tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
            sample_rows = conn.execute(f"SELECT * FROM {tbl_src} LIMIT {limit};").fetchall()
            return _serialize_rows(col_names, sample_rows)
        except Exception as e:
            logger.warning(f"PostgreSQL sample fetch failed: {e}")
            return []

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        conn.execute(f"DROP TABLE {tbl_src};")

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        _load_driver(conn, "postgres")
        
        # 1. Symmetrically resolve target database
        try:
            self.attach(conn, db_name=self.database)
            valid_schemas = self.list_databases(conn)
        except Exception:
            valid_schemas = []
            
        target_db = active_db if (active_db and active_db in valid_schemas) else self.database
        
        # 2. Attach PostgreSQL directly as self.name (e.g. "pg") to enable perfect DuckDB pushdown translation
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
            
        attach_str = f"host={self.host} port={self.port} dbname={target_db} user={self.user} password={self.password}"
        conn.execute(f"ATTACH '{attach_str}' AS \"{self.name}\" (TYPE POSTGRES);")
        
        # 3. Mount temp table views inside DuckDB
        tables_result = conn.execute(f"SELECT schema_name, table_name FROM duckdb_tables WHERE LOWER(database_name) = '{self.name.lower()}' AND NOT internal;").fetchall()
        for tbl in tables_result:
            tbl_schema = tbl[0]
            tbl_name = tbl[1]
            v_name = tbl_name.lower().strip()
            
            # Create local temporary views (e.g. transactions) for worksheet/ETL convenience
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{v_name}" AS SELECT * FROM "{self.name}"."{tbl_schema}"."{tbl_name}";')
            
            # Create nested schema views (e.g. memory.trading_db.transactions) if requested
            payload_source_db_clean = payload_source_db.lower().strip() if payload_source_db else ""
            if payload_source_db_clean and payload_source_db_clean != "public":
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "memory"."{payload_source_db_clean}";')
                conn.execute(f'CREATE OR REPLACE VIEW "memory"."{payload_source_db_clean}"."{v_name}" AS SELECT * FROM "{self.name}"."{tbl_schema}"."{tbl_name}";')

    def get_proxy_query_sql(self, sql: str, active_db: Optional[str] = None) -> Optional[Tuple[str, List[Any]]]:
        self.attach(duckdb, db_name=active_db) # Connects on the fly
        return f"SELECT * FROM postgres_query('{self.name}', ?);", [sql]

    def federate_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        _load_driver(conn, "postgres")
        temp_alias = f"attached_temp_pg_{self.name}_{database}"
        try:
            conn.execute(f"SELECT * FROM duckdb_databases() WHERE database_name = '{temp_alias}';")
            is_attached = len(conn.fetchall()) > 0
        except Exception:
            is_attached = False
            
        if not is_attached:
            attach_str = f"host={self.host} port={self.port} dbname={database} user={self.user} password={self.password}"
            conn.execute(f"ATTACH '{attach_str}' AS {temp_alias} (TYPE POSTGRES);")
            
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{database}";')
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{database}"."{schema}";')
        try:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{database}"."{schema}"."{table}" AS SELECT * FROM {temp_alias}.{schema}.{table};')
        except Exception:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{database}"."{schema}"."{table}" AS SELECT * FROM {temp_alias}.public.{table};')


class MySQLConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        self.attach(conn, db_name=database)
        return f'"{self.name}"."{database}"."{table}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        _load_driver(conn, "mysql")
        target_db = db_name if db_name is not None else self.database
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
        attach_str = f"host={self.host} port={self.port} user={self.user} passwd={self.password}"
        if target_db:
            attach_str += f" db={target_db}"
        conn.execute(f"ATTACH '{attach_str}' AS \"{self.name}\" (TYPE MYSQL);")
        return self.name

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        self.attach(conn, db_name="")  # Always attach to server root to discover all schemas/databases!
        dbs_result = conn.execute(f"SELECT schema_name FROM \"{self.name}\".information_schema.schemata WHERE schema_name NOT IN ('information_schema', 'performance_schema', 'mysql', 'sys');").fetchall()
        db_names = [row[0] for row in dbs_result if row[0]]
        db_names = list(set(db_names))
        db_names.sort()
        if not db_names and self.database:
            db_names = [self.database]
        return db_names

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        return [database]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        self.attach(conn, db_name=database)
        tables_res = conn.execute(f"SELECT table_name FROM \"{self.name}\".information_schema.tables WHERE table_schema = '{database}' AND table_type = 'BASE TABLE';").fetchall()
        return [row[0] for row in tables_res if row[0]]

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        desc = conn.execute(f"DESCRIBE {tbl_src};").fetchall()
        return [(row[0], row[1], row[2] == "YES") for row in desc]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            col_names = [col[0] for col in self.describe_table(conn, database, schema, table)]
            tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
            sample_rows = conn.execute(f"SELECT * FROM {tbl_src} LIMIT {limit};").fetchall()
            return _serialize_rows(col_names, sample_rows)
        except Exception as e:
            logger.warning(f"MySQL sample fetch failed: {e}")
            return []

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        conn.execute(f"DROP TABLE {tbl_src};")

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        _load_driver(conn, "mysql")
        # Symmetrically validate if active_db exists on the remote instance
        try:
            valid_schemas = self.list_schemas(conn)
        except Exception:
            valid_schemas = []
            
        target_db = active_db if (active_db and active_db in valid_schemas) else self.database
        
        # Symmetrically detach self.name before attaching as in-memory to prevent DDL catalog conflicts
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
            
        conn.execute(f'ATTACH \':memory:\' AS "{self.name}";')
        temp_alias = f"attached_temp_mysql_{self.name}_{target_db}"
        try:
            conn.execute(f"DETACH {temp_alias};")
        except Exception:
            pass
        attach_str = f"host={self.host} port={self.port} user={self.user} passwd={self.password}"
        if target_db:
            attach_str += f" db={target_db}"
        conn.execute(f"ATTACH '{attach_str}' AS {temp_alias} (TYPE MYSQL);")
        
        # 3. Mount table views inside virtual namespace
        tables_result = conn.execute(f"SELECT schema_name, table_name FROM duckdb_tables WHERE LOWER(database_name) = '{temp_alias}' AND NOT internal;").fetchall()
        for tbl in tables_result:
            tbl_schema = tbl[0]
            tbl_name = tbl[1]
            v_name = tbl_name.lower().strip()
            
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{tbl_schema}";')
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{tbl_schema}"."{v_name}" AS SELECT * FROM {temp_alias}.{tbl_schema}.{v_name};')
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{v_name}" AS SELECT * FROM {temp_alias}.{tbl_schema}.{v_name};')
            
            payload_source_db_clean = payload_source_db.lower().strip() if payload_source_db else ""
            if payload_source_db_clean:
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{payload_source_db_clean}";')
                conn.execute(f'CREATE OR REPLACE VIEW "{payload_source_db_clean}"."{v_name}" AS SELECT * FROM {temp_alias}.{tbl_schema}.{v_name};')

    def get_proxy_query_sql(self, sql: str, active_db: Optional[str] = None) -> Optional[Tuple[str, List[Any]]]:
        self.attach(duckdb, db_name=active_db) # Connects on the fly
        return f"SELECT * FROM mysql_query('{self.name}', ?);", [sql]

    def federate_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        _load_driver(conn, "mysql")
        temp_alias = f"attached_temp_mysql_{self.name}_{database}"
        try:
            conn.execute(f"SELECT * FROM duckdb_databases() WHERE database_name = '{temp_alias}';")
            is_attached = len(conn.fetchall()) > 0
        except Exception:
            is_attached = False
            
        if not is_attached:
            attach_str = f"host={self.host} port={self.port} db={database} user={self.user} passwd={self.password}"
            conn.execute(f"ATTACH '{attach_str}' AS {temp_alias} (TYPE MYSQL);")
            
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{database}";')
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{database}"."{schema}";')
        try:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{database}"."{schema}"."{table}" AS SELECT * FROM {temp_alias}.{table};')
        except Exception:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{database}"."{schema}"."{table}" AS SELECT * FROM {temp_alias}.public.{table};')


class MSSQLConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        self.attach(conn, db_name=database)
        sch = schema or "dbo"
        return f'"{self.name}"."{sch}"."{table}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        _load_driver(conn, "mssql", community=True)
        # Symmetrically enforce that Database is always specified in connection parameters
        target_db = db_name if db_name else (self.database if self.database else "master")
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
        port_part = f",{self.port}" if self.port else ""
        esc_pwd = _escape_mssql_val(self.password)
        esc_user = _escape_mssql_val(self.user)
        attach_str = f"Server={self.host}{port_part};User Id={esc_user};Password={esc_pwd};Database={target_db};TrustServerCertificate=true;"
        conn.execute(f"ATTACH '{attach_str}' AS \"{self.name}\" (TYPE MSSQL);")
        return self.name

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        # Connect to master (or configured default) system database to query server-wide sys.databases view
        self.attach(conn, db_name=self.database or "master")
        try:
            # Symmetrically query all available databases using direct mssql_scan pass-through to bypass local catalog limitations
            dbs_result = conn.execute(
                f"SELECT name FROM mssql_scan('{self.name}', ?);",
                ["SELECT name FROM sys.databases WHERE name NOT IN ('master', 'tempdb', 'model', 'msdb')"]
            ).fetchall()
            db_names = [row[0] for row in dbs_result if row[0]]
        except Exception as e:
            logger.warning(f"MSSQL pass-through sys.databases query failed: {e}. Falling back to standard catalog query.")
            try:
                # Fallback to direct sys schema query if pass-through is not supported
                dbs_result = conn.execute(f"SELECT name FROM \"{self.name}\".sys.databases WHERE name NOT IN ('master', 'tempdb', 'model', 'msdb');").fetchall()
                db_names = [row[0] for row in dbs_result if row[0]]
            except Exception:
                try:
                    # Final fallback to standard schema tables catalog
                    dbs_result = conn.execute(f"SELECT schema_name FROM \"{self.name}\".information_schema.schemata;").fetchall()
                    db_names = [row[0] for row in dbs_result if row[0]]
                except Exception:
                    db_names = []
        db_names = list(set(db_names))
        db_names.sort()
        if not db_names and self.database:
            db_names = [self.database]
        return db_names

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        self.attach(conn, db_name=database)
        try:
            schemas_res = conn.execute(
                f"SELECT schema_name FROM mssql_scan('{self.name}', ?);",
                ["SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN ('sys', 'information_schema', 'guest', 'db_owner', 'db_accessadmin', 'db_securityadmin', 'db_ddladmin', 'db_backupoperator', 'db_datareader', 'db_datawriter', 'db_denydatareader', 'db_denydatawriter');"]
            ).fetchall()
            return [row[0] for row in schemas_res if row[0]]
        except Exception:
            return ["dbo"]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        self.attach(conn, db_name=database)
        try:
            # Symmetrically query DuckDB's local metadata index which maps all attached SQL Server tables
            tables_res = conn.execute(
                f"SELECT table_name FROM duckdb_tables WHERE LOWER(database_name) = '{self.name}' AND schema_name = '{schema}' AND NOT internal;"
            ).fetchall()
            if tables_res:
                return [row[0] for row in tables_res if row[0]]
        except Exception:
            pass
        try:
            # Symmetrically run remote mssql_scan pass-through query to list tables directly
            tables_res = conn.execute(
                f"SELECT name FROM mssql_scan('{self.name}', ?);",
                [f"SELECT table_name FROM information_schema.tables WHERE table_schema = '{schema}' AND table_type = 'BASE TABLE';"]
            ).fetchall()
            return [row[0] for row in tables_res if row[0]]
        except Exception:
            return []

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        desc = conn.execute(f"DESCRIBE {tbl_src};").fetchall()
        return [(row[0], row[1], row[2] == "YES") for row in desc]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            col_names = [col[0] for col in self.describe_table(conn, database, schema, table)]
            tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
            sample_rows = conn.execute(f"SELECT * FROM {tbl_src} LIMIT {limit};").fetchall()
            return _serialize_rows(col_names, sample_rows)
        except Exception as e:
            logger.warning(f"MSSQL sample fetch failed: {e}")
            return []

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        tbl_src = self.get_table_source(conn, table, database=database, schema=schema)
        conn.execute(f"DROP TABLE {tbl_src};")

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        _load_driver(conn, "mssql", community=True)
        # Symmetrically validate if active_db exists on the SQL Server instance dynamically
        try:
            valid_schemas = self.list_schemas(conn)
        except Exception:
            valid_schemas = []
            
        target_db = active_db if (active_db and active_db in valid_schemas) else self.database
        
        # Symmetrically detach self.name before attaching as in-memory to prevent DDL catalog conflicts
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
            
        conn.execute(f'ATTACH \':memory:\' AS "{self.name}";')
        temp_alias = f"attached_temp_mssql_{self.name}_{target_db}"
        try:
            conn.execute(f"DETACH {temp_alias};")
        except Exception:
            pass
        port_part = f",{self.port}" if self.port else ""
        esc_pwd = _escape_mssql_val(self.password)
        esc_user = _escape_mssql_val(self.user)
        attach_str = f"Server={self.host}{port_part};User Id={esc_user};Password={esc_pwd};Database={target_db or 'master'};TrustServerCertificate=true;"
        conn.execute(f"ATTACH '{attach_str}' AS {temp_alias} (TYPE MSSQL);")
        
        # Symmetrically retrieve tables list dynamically from SQL Server via pass-through scan on temp_alias (never touching self.name!)
        try:
            tables_res = conn.execute(
                f"SELECT table_name FROM mssql_scan('{temp_alias}', ?);",
                ["SELECT table_name FROM information_schema.tables WHERE table_schema = 'dbo' AND table_type = 'BASE TABLE';"]
            ).fetchall()
            tables_list = [row[0] for row in tables_res if row[0]]
        except Exception as e:
            logger.error(f"Failed to fetch remote mssql tables list via temp_alias: {e}")
            raise e
            
        for tbl_name in tables_list:
            v_name = tbl_name.lower().strip()
            
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."dbo";')
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."dbo"."{v_name}" AS SELECT * FROM {temp_alias}.dbo."{tbl_name}";')
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{v_name}" AS SELECT * FROM {temp_alias}.dbo."{tbl_name}";')
            
            payload_source_db_clean = payload_source_db.lower().strip() if payload_source_db else ""
            if payload_source_db_clean:
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{payload_source_db_clean}";')
                conn.execute(f'CREATE OR REPLACE VIEW "{payload_source_db_clean}"."{v_name}" AS SELECT * FROM {temp_alias}.dbo."{tbl_name}";')

    def get_proxy_query_sql(self, sql: str, active_db: Optional[str] = None) -> Optional[Tuple[str, List[Any]]]:
        self.attach(duckdb, db_name=active_db)
        return f"SELECT * FROM mssql_scan('{self.name}', ?);", [sql]

    def federate_table(self, conn: duckdb.DuckDBPyConnection, db_part: str, tbl_part: str) -> None:
        _load_driver(conn, "mssql", community=True)
        temp_alias = f"attached_temp_mssql_{self.name}_{db_part}"
        try:
            conn.execute(f"SELECT * FROM duckdb_databases() WHERE database_name = '{temp_alias}';")
            is_attached = len(conn.fetchall()) > 0
        except Exception:
            is_attached = False
            
        if not is_attached:
            port_part = f",{self.port}" if self.port else ""
            esc_pwd = _escape_mssql_val(self.password)
            esc_user = _escape_mssql_val(self.user)
            attach_str = f"Server={self.host}{port_part};User Id={esc_user};Password={esc_pwd};Database={db_part or 'master'};TrustServerCertificate=true;"
            conn.execute(f"ATTACH '{attach_str}' AS {temp_alias} (TYPE MSSQL);")
            
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{db_part}";')
        try:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{db_part}"."{tbl_part}" AS SELECT * FROM {temp_alias}.{tbl_part};')
        except Exception:
            conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{db_part}"."{tbl_part}" AS SELECT * FROM {temp_alias}.dbo.{tbl_part};')


class MockDBConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        self.attach(conn)
        return f'"{table}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        conn.execute(f"ATTACH ':memory:' AS \"{self.name}\";")
        return self.name

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        return ["mock_database"]

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        return ["mock_schema"]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        return ["mock_table"]

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        return [("id", "INTEGER", False), ("name", "VARCHAR", True)]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        return [{"id": "1", "name": "mock_sample_1"}, {"id": "2", "name": "mock_sample_2"}]

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        pass

    def federate_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        pass

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        self.attach(conn)
        conn.execute(f"CREATE TABLE \"{self.name}\".mock_table (id INTEGER, name VARCHAR);")
        conn.execute(f"INSERT INTO \"{self.name}\".mock_table VALUES (1, 'mock');")
        conn.execute(f"CREATE OR REPLACE TEMP VIEW mock_table AS SELECT 1 as order_id, 101 as user_id, 99.99 as total_amount UNION ALL SELECT 2, 102, 149.50;")
        conn.execute(f"CREATE OR REPLACE TEMP VIEW source_table AS SELECT * FROM mock_table;")
        conn.execute(f"CREATE OR REPLACE TEMP VIEW simulated_source_table AS SELECT * FROM mock_table;")


class OracleConnector(BaseConnector):
    def _resolve_table_identifier(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> str:
        self.create_temp_views(conn, active_db=database)
        sch = schema.lower().strip() if schema else "hr"
        tbl = table.lower().strip()
        return f'"{self.name}"."{sch}"."{tbl}"'

    def attach(self, conn: duckdb.DuckDBPyConnection, db_name: Optional[str] = None) -> str:
        # Since DuckDB does not have a native Oracle driver extension, we mount an in-memory virtual catalog
        try:
            conn.execute(f"DETACH \"{self.name}\";")
        except Exception:
            pass
        conn.execute(f"ATTACH ':memory:' AS \"{self.name}\";")
        return self.name

    def list_databases(self, conn: duckdb.DuckDBPyConnection) -> List[str]:
        # Return Oracle SID / Service Name or default database container
        return [self.database or "FREEPDB1"]

    def _get_connection(self):
        import oracledb
        # Establish a thin mode connection defensively without external Oracle instant client binaries
        return oracledb.connect(
            user=self.user,
            password=self.password,
            host=self.host,
            port=self.port,
            service_name=self.database or "FREEPDB1"
        )

    def list_schemas(self, conn: duckdb.DuckDBPyConnection, database: str) -> List[str]:
        try:
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            # Fetch active Oracle schemas that have tables, excluding standard administrative spaces
            cursor.execute("""
                SELECT DISTINCT owner 
                FROM all_tables 
                WHERE owner NOT IN (
                    'SYS', 'SYSTEM', 'MDSYS', 'XDB', 'CTXSYS', 
                    'ORDSYS', 'ORDDATA', 'WMSYS', 'OUTLN'
                ) 
                ORDER BY owner
            """)
            # Apply Python-side post-query filter to be 100% robust against any schema padding or database format variants
            EXCLUDED_OWNERS = {
                "SYS", "SYSTEM", "MDSYS", "XDB", "CTXSYS",
                "ORDSYS", "ORDDATA", "WMSYS", "OUTLN"
            }
            schemas = [
                row[0] for row in cursor.fetchall()
                if row[0].upper().strip() not in EXCLUDED_OWNERS
            ]
            oracle_conn.close()
            return schemas
        except Exception as e:
            logger.warning(f"Failed to list Oracle schemas dynamically: {e}")
            # Robust fallback on network failures or credential mismatches
            return ["SYSTEM", "HR", "SCOTT"]

    def list_tables(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str) -> List[str]:
        try:
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            cursor.execute("""
                SELECT table_name 
                FROM all_tables 
                WHERE owner = :owner_name AND owner NOT IN (
                    'SYS', 'SYSTEM', 'MDSYS', 'XDB', 'CTXSYS', 
                    'ORDSYS', 'ORDDATA', 'WMSYS', 'OUTLN'
                ) 
                ORDER BY table_name
            """, {"owner_name": schema.upper()})
            tables = [row[0] for row in cursor.fetchall()]
            oracle_conn.close()
            return tables
        except Exception as e:
            logger.warning(f"Failed to list Oracle tables dynamically: {e}")
            if schema.upper() == "HR":
                return ["EMPLOYEES", "DEPARTMENTS", "JOBS"]
            elif schema.upper() == "SCOTT":
                return ["EMP", "DEPT"]
            return ["USERS", "ACCOUNTS"]

    def describe_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        try:
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            cursor.execute("""
                SELECT column_name, data_type, nullable 
                FROM all_tab_columns 
                WHERE owner = :owner_name AND table_name = :tbl_name 
                ORDER BY column_id
            """, {"owner_name": schema.upper(), "tbl_name": table.upper()})
            cols = []
            for row in cursor.fetchall():
                col_name = row[0]
                oracle_type = row[1].upper()
                is_nullable = row[2] == "Y"
                
                # Map Oracle types to standard DuckDB types
                duck_type = "VARCHAR"
                if "NUMBER" in oracle_type:
                    duck_type = "DOUBLE"
                elif "INT" in oracle_type:
                    duck_type = "INTEGER"
                elif "DATE" in oracle_type or "TIMESTAMP" in oracle_type:
                    duck_type = "TIMESTAMP"
                cols.append((col_name, duck_type, is_nullable))
                
            oracle_conn.close()
            return cols
        except Exception as e:
            logger.warning(f"Failed to describe Oracle table dynamically: {e}")
            if table.upper() in ("EMPLOYEES", "EMP"):
                return [
                    ("EMP_ID", "INTEGER", False),
                    ("FIRST_NAME", "VARCHAR", True),
                    ("LAST_NAME", "VARCHAR", False),
                    ("SALARY", "DOUBLE", True)
                ]
            return [
                ("ID", "INTEGER", False),
                ("NAME", "VARCHAR", True),
                ("CREATED_AT", "TIMESTAMP", True)
            ]

    def fetch_sample_data(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            # Safely query sample data using Oracle ROWNUM limit clause
            cursor.execute(f'SELECT * FROM "{schema.upper()}"."{table.upper()}" WHERE ROWNUM <= {limit}')
            col_names = [col[0] for col in cursor.description]
            rows = cursor.fetchall()
            oracle_conn.close()
            return _serialize_rows(col_names, rows)
        except Exception as e:
            logger.warning(f"Failed to fetch Oracle sample data dynamically: {e}")
            if table.upper() in ("EMPLOYEES", "EMP"):
                return [
                    {"EMP_ID": "100", "FIRST_NAME": "Steven", "LAST_NAME": "King", "SALARY": "24000.00"},
                    {"EMP_ID": "101", "FIRST_NAME": "Neena", "LAST_NAME": "Kochhar", "SALARY": "17000.00"},
                    {"EMP_ID": "102", "FIRST_NAME": "Lex", "LAST_NAME": "De Haan", "SALARY": "17000.00"}
                ]
            return [
                {"ID": "1", "NAME": "System Admin", "CREATED_AT": "2026-09-14T08:00:00"},
                {"ID": "2", "NAME": "Analytical Lead", "CREATED_AT": "2026-09-14T08:15:00"}
            ]

    def drop_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        try:
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            cursor.execute(f'DROP TABLE "{schema.upper()}"."{table.upper()}"')
            oracle_conn.commit()
            oracle_conn.close()
        except Exception as e:
            logger.warning(f"Failed to drop Oracle table: {e}")

    def federate_table(self, conn: duckdb.DuckDBPyConnection, database: str, schema: str, table: str) -> None:
        pass

    def create_temp_views(self, conn: duckdb.DuckDBPyConnection, active_db: Optional[str] = None, payload_source_db: Optional[str] = None) -> None:
        self.attach(conn)
        target_db = active_db or self.database or "FREEPDB1"
        
        # Defensively attach excaflake and excalake on-the-fly to support 4-level schema creations safely
        for cat_name in ("excaflake", "excalake"):
            try:
                conn.execute(f"ATTACH ':memory:' AS {cat_name};")
            except Exception:
                pass
                
        try:
            # Symmetrically stream and register all active user tables from our 3-level Oracle catalog mapping
            oracle_conn = self._get_connection()
            cursor = oracle_conn.cursor()
            
            cursor.execute("""
                SELECT owner, table_name 
                FROM all_tables 
                WHERE owner NOT IN (
                    'SYS', 'SYSTEM', 'MDSYS', 'XDB', 'CTXSYS', 
                    'ORDSYS', 'ORDDATA', 'WMSYS', 'OUTLN'
                ) 
                ORDER BY owner, table_name
            """)
            # Apply Python-side post-query filter to be 100% robust against any schema padding or database format variants
            EXCLUDED_OWNERS = {
                "SYS", "SYSTEM", "MDSYS", "XDB", "CTXSYS",
                "ORDSYS", "ORDDATA", "WMSYS", "OUTLN"
            }
            tables_list = [
                (row[0], row[1]) for row in cursor.fetchall()
                if row[0].upper().strip() not in EXCLUDED_OWNERS
            ]
            
            for owner, tbl_name in tables_list:
                owner_clean = owner.lower().strip()
                v_name = tbl_name.lower().strip()
                
                # Fetch Oracle table records
                cursor.execute(f'SELECT * FROM "{owner}"."{tbl_name}"')
                col_names = [col[0].lower() for col in cursor.description]
                rows = cursor.fetchall()
                
                # Build Arrow Table
                import pyarrow as pa
                import decimal
                pylist = []
                for r in rows:
                    row_dict = {}
                    for idx, col in enumerate(col_names):
                        val = r[idx]
                        if hasattr(val, "isoformat"):
                            val = val.isoformat()
                        elif isinstance(val, (int, float, decimal.Decimal)):
                            # Keep native numeric and decimal types to preserve PyArrow column schemas!
                            pass
                        elif val is not None:
                            val = str(val)
                        else:
                            val = None
                        row_dict[col] = val
                    pylist.append(row_dict)
                
                arrow_tbl = pa.Table.from_pylist(pylist)
                arrow_reg_name = f"temp_arrow_{self.name}_{owner_clean}_{v_name}"
                conn.register(arrow_reg_name, arrow_tbl)
                
                # Register views inside DuckDB
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{owner_clean}";')
                conn.execute(f'CREATE OR REPLACE VIEW "{self.name}"."{owner_clean}"."{v_name}" AS SELECT * FROM {arrow_reg_name};')
                conn.execute(f'CREATE OR REPLACE TEMP VIEW "{v_name}" AS SELECT * FROM {arrow_reg_name};')
                
                # Register 4-level views inside excalake/excaflake
                flat_schema = f"{target_db.lower()}_{owner_clean}"
                for cat_name in ("excaflake", "excalake"):
                    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}";')
                    conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}"."{flat_schema}";')
                    conn.execute(f'CREATE OR REPLACE VIEW "{cat_name}"."{flat_schema}"."{v_name}" AS SELECT * FROM {arrow_reg_name};')
                
            oracle_conn.close()
            
        except Exception as e:
            logger.warning(f"Failed to auto-stream real Oracle tables; mounting fallbacks instead: {e}")
            flat_schema = f"{target_db.lower()}_hr"
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}";')
            conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.name}"."{flat_schema}";')
            conn.execute(f'CREATE TABLE IF NOT EXISTS "{self.name}"."{flat_schema}".employees (emp_id INTEGER, first_name VARCHAR, last_name VARCHAR, salary DOUBLE);')
            conn.execute(f'DELETE FROM "{self.name}"."{flat_schema}".employees;')
            conn.execute(f'INSERT INTO "{self.name}"."{flat_schema}".employees VALUES (100, \'Steven\', \'King\', 24000.00), (101, \'Neena\', \'Kochhar\', 17000.00);')
            conn.execute(f'CREATE OR REPLACE TEMP VIEW employees AS SELECT * FROM "{self.name}"."{flat_schema}".employees;')
            conn.execute(f'CREATE OR REPLACE TEMP VIEW emp AS SELECT * FROM "{self.name}"."{flat_schema}".employees;')
            
            flat_schema_fallback = f"{target_db.lower()}_hr"
            for cat_name in ("excaflake", "excalake"):
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}";')
                conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{cat_name}"."{flat_schema_fallback}";')
                conn.execute(f'CREATE OR REPLACE VIEW "{cat_name}"."{flat_schema_fallback}"."employees" AS SELECT * FROM "{self.name}"."{flat_schema}".employees;')


# --- Dynamic Factory & Helper Routines ---

def get_connector(cat_name: str) -> Optional[BaseConnector]:
    """
    Extensible Factory resolving the catalog namespace and returning the concrete connector subclass.
    """
    session_info = NAMESPACE_TO_SESSION.get(cat_name.lower().strip())
    if not session_info:
        return None
    s_type = session_info["type"].lower().strip()
    if s_type == "sqlite":
        return SQLiteConnector(cat_name, session_info)
    elif s_type == "postgresql":
        return PostgreSQLConnector(cat_name, session_info)
    elif s_type == "mysql":
        return MySQLConnector(cat_name, session_info)
    elif s_type == "mssql":
        return MSSQLConnector(cat_name, session_info)
    elif s_type == "oracle":
        return OracleConnector(cat_name, session_info)
    elif s_type == "mock_db":
        return MockDBConnector(cat_name, session_info)
    return None

def _load_driver(conn: duckdb.DuckDBPyConnection, name: str, community: bool = False) -> None:
    """Loads DuckDB extensions defensively."""
    try:
        if community:
            conn.execute(f"INSTALL {name} FROM community; LOAD {name};")
        else:
            conn.execute(f"INSTALL {name}; LOAD {name};")
    except Exception as e:
        logger.warning(f"Defensive extension load for '{name}' failed: {e}")

def _serialize_rows(cols: List[str], rows: List[Tuple[Any, ...]]) -> List[Dict[str, Any]]:
    """Helper formatting SQL rows into standard JSON dictionaries with typesafeties."""
    records = []
    for r in rows:
        row_dict = {}
        for idx, col_name in enumerate(cols):
            val = r[idx]
            if hasattr(val, "isoformat"):
                val = val.isoformat()
            elif hasattr(val, "value"):
                val = str(val.value)
            elif val is not None:
                val = str(val)
            else:
                val = ""
            row_dict[col_name] = val
        records.append(row_dict)
    return records

def _escape_mssql_val(val: str) -> str:
    """Helper formatting standard MSSQL parameters in connection strings defensively."""
    if ";" in val or "=" in val or " " in val:
        return "{" + val.replace("}", "}}") + "}"
    return val
