import os
import re
import threading
import duckdb
import pyarrow as pa
from typing import Optional, Dict, Any, List, Tuple
from abc import ABC, abstractmethod
from pyiceberg.schema import Schema
from pyiceberg.types import NestedField, LongType, DoubleType, StringType, BooleanType, DecimalType, TimestampType, DateType
from catalog import Catalog
from iceberg import catalog_manager, global_catalog, create_iceberg_catalog, IcebergTable
from storage import default_storage

# --- Existing excaflakeLakehouse Ingestion & Reading Logic ---

# Import dynamic path configurations from state.py
from state import COMPUTE_DIR, metadata_db_path, warehouse_dir_path, default_warehouse_location, NAMESPACE_TO_SESSION

def arrow_to_iceberg_schema(arrow_schema: pa.Schema) -> Schema:
    """
    Programmatically converts a PyArrow schema to a PyIceberg Schema,
    assigning sequential, process-safe field IDs starting from 1.
    Includes robust decimal precision and scale regex extraction.
    """
    fields = []
    for i, field in enumerate(arrow_schema):
        field_id = i + 1
        pa_type = str(field.type).lower()

        # Map PyArrow types to standard Iceberg Types
        if "int" in pa_type:
            iceberg_type = LongType()
        elif "decimal" in pa_type:
            m = re.search(r"decimal\d*\((\d+),\s*(\d+)\)", pa_type)
            if m:
                precision = m.group(1)
                scale = m.group(2)
                iceberg_type = DecimalType(int(precision), int(scale))
            else:
                iceberg_type = DoubleType()
        elif "float" in pa_type or "double" in pa_type or "real" in pa_type:
            iceberg_type = DoubleType()
        elif "bool" in pa_type:
            iceberg_type = BooleanType()
        elif "timestamp" in pa_type:
            iceberg_type = TimestampType()
        elif "date" in pa_type:
            iceberg_type = DateType()
        else:
            iceberg_type = StringType()
            
        fields.append(NestedField(
            field_id=field_id,
            name=field.name,
            field_type=iceberg_type,
            required=not field.nullable
        ))
    return Schema(*fields)

class excaflakeLakehouse:
    """
    Object-oriented query and execution provider that decouples logical queries
    from physical storage layouts. Queries are run against dynamically attached
    Iceberg schemas and catalogs.
    """

    def __init__(self):
        # Initialize internal DuckDB connection
        self.duckdb_conn = duckdb.connect(database=":memory:")

    def insert(self, table_id: str, source_sql_query: str, namespace_alias: str = "local") -> None:
        """
        Executes a standard DuckDB SQL query, fetches the results directly into memory
        as a PyArrow Table, and appends or inserts it into the Apache Iceberg table of
        the requested namespace catalog.
        """
        # STREAMING_CHUNK:Executing DuckDB source query to materialize PyArrow Table...
        arrow_table = self.duckdb_conn.execute(source_sql_query).fetch_arrow_table()
        
        # Symmetrically support both 2-part and 3-part (database.schema.table) table_id format
        parts = table_id.split(".")
        if len(parts) == 3:
            db_name = parts[0].lower().strip()
            schema_name = parts[1].lower().strip()
            table_name = parts[2].lower().strip()
        elif len(parts) == 2:
            db_name = parts[0].lower().strip()
            schema_name = "public"
            table_name = parts[1].lower().strip()
        else:
            raise ValueError(f"Invalid table_id format: '{table_id}'. Must be formatted as 'database.schema.table_name' or 'database.table_name'")
        
        # Use our single global catalog instance
        catalog = global_catalog
        
        # All virtual tables are unified under the root namespace 'excaflake'
        fq_table_id = f"excaflake.{db_name}.{schema_name}.{table_name}"
        
        # STREAMING_CHUNK:Loading or dynamically creating Iceberg table schema...
        try:
            table = catalog.load_table(fq_table_id)
        except NoSuchTableError:
            # Table does not exist. Infer schema from PyArrow Table schema and create table dynamically
            schema = arrow_to_iceberg_schema(arrow_table.schema)
            
            # Defensively ensure parent directory of metadata_db_path exists (self-healing if deleted)
            os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
            
            # Create nested namespaces first if missing
            try:
                catalog.create_namespace(("excaflake",))
            except Exception:
                pass
            try:
                catalog.create_namespace(("excaflake", db_name))
            except Exception:
                pass
            try:
                catalog.create_namespace(("excaflake", db_name, schema_name))
            except Exception:
                pass
            
            # Symmetrically resolve catalog allowed locations or default fallback path
            allowed_locations = [loc.get("location") for loc in catalog.storage] if hasattr(catalog, "storage") else []
            default_location = allowed_locations[0] if allowed_locations else f"file://{os.path.join(COMPUTE_DIR, 'data')}"
            
            target_location = namespace_alias if (namespace_alias and (namespace_alias.startswith("/") or namespace_alias.startswith("file://") or namespace_alias.startswith("s3://"))) else default_location
            
            # Ensure locations are standardized URIs
            if not target_location.startswith("file://") and not target_location.startswith("s3://"):
                target_physical_uri = f"file://{os.path.abspath(target_location)}"
            else:
                target_physical_uri = target_location
                
            metadata_storage_path = target_location
            if not metadata_storage_path.startswith("file://") and not metadata_storage_path.startswith("s3://"):
                metadata_storage_path = f"file://{os.path.abspath(metadata_storage_path)}"
            
            # Resolve physical paths cleanly
            meta_path_clean = metadata_storage_path.replace("file://", "")
            target_path_clean = target_physical_uri.replace("file://", "")
            
            metadata_table_dir = default_storage.join(meta_path_clean, db_name, schema_name, table_name)
            target_table_dir = default_storage.join(target_path_clean, db_name, schema_name, table_name)
            
            # Symmetrically create target folders
            default_storage.ensure_directory(target_table_dir)
            default_storage.ensure_directory(metadata_table_dir)
            
            location = f"file://{metadata_table_dir}"
            properties = {}
            if target_physical_uri:
                properties["write.data.path"] = f"file://{target_table_dir}/data"
            
            table = catalog.create_table(fq_table_id, schema=schema, location=location, properties=properties)
            
        # STREAMING_CHUNK:Appending data stream to the Iceberg target table via storage abstraction...
        default_storage.append_to_iceberg(table, arrow_table, namespace_alias, catalog=catalog)

    def read(self, table_id: str, sql_filter: Optional[str] = None, namespace_alias: str = "local") -> duckdb.DuckDBPyRelation:
        """
        Loads the Apache Iceberg table, scans partitions into an in-memory PyArrow Table,
        registers it in DuckDB, applies filters, and returns a high-performance DuckDB relation.
        """
        catalog = global_catalog
        
        parts = table_id.split(".")
        if len(parts) == 3:
            db_name = parts[0].lower().strip()
            schema_name = parts[1].lower().strip()
            table_name = parts[2].lower().strip()
        elif len(parts) == 2:
            db_name = parts[0].lower().strip()
            schema_name = "public"
            table_name = parts[1].lower().strip()
        else:
            raise ValueError(f"Invalid table_id format: '{table_id}'. Must be formatted as 'database.schema.table_name' or 'database.table_name'")
            
        fq_table_id = f"excaflake.{db_name}.{schema_name}.{table_name}"
        
        # STREAMING_CHUNK:Reading Apache Iceberg metadata and pruning partitions...
        table = catalog.load_table(fq_table_id)
        arrow_table = table.scan().to_arrow()
        
        # STREAMING_CHUNK:Registering in-memory PyArrow Table as virtual DuckDB target...
        self.duckdb_conn.register("iceberg_mem_table", arrow_table)
        
        # STREAMING_CHUNK:Applying dynamic SQL filter clauses...
        if sql_filter and sql_filter.strip():
            relation = self.duckdb_conn.sql(f"SELECT * FROM iceberg_mem_table WHERE {sql_filter}")
        else:
            relation = self.duckdb_conn.sql("SELECT * FROM iceberg_mem_table")
            
        return relation

# Instantiate singleton backward-compat wrappers
global_lakehouse = excaflakeLakehouse()
