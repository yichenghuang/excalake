import os
import io
import glob
import shutil
import logging
import subprocess
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List, Tuple, Union

import duckdb
import boto3
from botocore.client import Config as BotoConfig

logger = logging.getLogger("excalake.storage")


class Storage(ABC):
    """
    Abstract Base Class defining the storage abstraction interface for Excalake.
    Decouples storage mechanics (URI resolution, directory lifecycle, permission management,
    DuckDB view attachments, and Arrow/Parquet serialization) from query execution and catalog layers.
    Supports local filesystem and generic S3 object storage (SeaweedFS, MinIO, Ceph, AWS S3).
    """

    @property
    @abstractmethod
    def storage_type(self) -> str:
        """Returns the storage type identifier (e.g. 'filesystem', 's3')."""
        pass

    # --- URI and Path Resolution ---

    @abstractmethod
    def normalize_uri(self, location: str) -> str:
        """Converts a local path or raw string into a standardized URI (e.g., file://... or s3://...)."""
        pass

    @abstractmethod
    def to_path(self, uri_or_path: str) -> str:
        """Extracts the underlying filesystem path or object key by stripping URI scheme prefixes."""
        pass

    @abstractmethod
    def build_table_paths(self, base_location: str, database: str, schema: str, table: str) -> Tuple[str, str]:
        """
        Computes table metadata location URI and data write path URI for a table
        under the specified storage tier.
        Returns: (metadata_location_uri, data_write_uri)
        """
        pass

    @abstractmethod
    def join(self, base: str, *parts: str) -> str:
        """Joins storage path segments appropriately for this storage backend."""
        pass

    # --- Directory & Permission Operations ---

    @abstractmethod
    def exists(self, path_or_uri: str) -> bool:
        """Checks if a path or object exists."""
        pass

    @abstractmethod
    def is_dir(self, path_or_uri: str) -> bool:
        """Checks if the path or prefix represents a directory / container."""
        pass

    @abstractmethod
    def is_file(self, path_or_uri: str) -> bool:
        """Checks if the path represents a single file / object."""
        pass

    @abstractmethod
    def ensure_directory(self, path_or_uri: str, mode: int = 0o777) -> str:
        """Ensures that the directory / container prefix exists and has necessary access mode."""
        pass

    @abstractmethod
    def ensure_permissions(self, path_or_uri: str) -> None:
        """Ensures read/write permissions for both host processes and containerized services."""
        pass

    @abstractmethod
    def delete_directory(self, path_or_uri: str, recursive: bool = True) -> bool:
        """Recursively removes a directory or object prefix from storage."""
        pass

    @abstractmethod
    def list_stage_files(self, base_location: str, sub_path: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        """Lists files inside a stage sub-path, returning metadata dicts (name, path, size, last_modified)."""
        pass

    @abstractmethod
    def resolve_stage_files(
        self,
        base_location: str,
        sub_path: str = "",
        pattern: Optional[str] = None,
        selected_files: Optional[List[str]] = None
    ) -> List[str]:
        """Resolves concrete file paths/URIs for staging data ingest or preview."""
        pass

    # --- Parquet and Arrow I/O Operations ---

    @abstractmethod
    def write_parquet(
        self,
        data: Any,
        destination_path_or_uri: str,
        format_options: Optional[Dict[str, Any]] = None
    ) -> str:
        """Writes PyArrow Table or RecordBatches to a Parquet file at the given destination."""
        pass

    @abstractmethod
    def append_to_iceberg(
        self,
        table: Any,
        arrow_table: Any,
        target_storage_key: str,
        snapshot_properties: Optional[Dict[str, str]] = None,
        catalog: Any = None
    ) -> None:
        """
        Appends an in-memory PyArrow Table into an Apache Iceberg table with storage routing
        and property updates committed on an Iceberg transaction.
        """
        pass

    # --- DuckDB Integration ---

    @abstractmethod
    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Configures connection-specific storage settings, credentials, or extensions on a DuckDB connection."""
        pass

    @abstractmethod
    def create_parquet_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str,
        hive_partitioning: bool = True
    ) -> None:
        """Registers a DuckDB temporary view backed by Parquet file(s)."""
        pass

    @abstractmethod
    def create_csv_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str
    ) -> None:
        """Registers a DuckDB temporary view backed by CSV file(s)."""
        pass

    @abstractmethod
    def attach_duckdb_file(
        self,
        conn: duckdb.DuckDBPyConnection,
        db_file_path: str,
        db_alias: str
    ) -> List[str]:
        """Attaches a local DuckDB file and creates temporary views for its tables."""
        pass

    @abstractmethod
    def copy_query_to_parquet(
        self,
        conn: duckdb.DuckDBPyConnection,
        sql: str,
        destination_path_or_uri: str,
        codec: str = "ZSTD"
    ) -> str:
        """Executes a DuckDB query and writes/spills the result directly to Parquet."""
        pass


class LocalStorage(Storage):
    """
    POSIX local filesystem implementation of Storage.
    Preserves exact local file path resolution, directory permissions (including Docker uid 10000 harmonizing),
    DuckDB Parquet/CSV view attachments, and Iceberg storage routing appends.
    """

    @property
    def storage_type(self) -> str:
        return "filesystem"

    def normalize_uri(self, location: str) -> str:
        if not location:
            return f"file://{os.path.abspath('./data')}"
        loc_str = str(location).strip()
        if loc_str.startswith("s3://") or loc_str.startswith("file://"):
            return loc_str
        return f"file://{os.path.abspath(loc_str)}"

    def to_path(self, uri_or_path: str) -> str:
        if not uri_or_path:
            return os.path.abspath("./data")
        clean = str(uri_or_path).strip()
        if clean.startswith("file://"):
            return clean.replace("file://", "", 1)
        return clean

    def build_table_paths(self, base_location: str, database: str, schema: str, table: str) -> Tuple[str, str]:
        norm_base = self.normalize_uri(base_location)
        clean_base = norm_base.rstrip("/")
        db_clean = database.lower().strip()
        sch_clean = schema.lower().strip()
        tbl_clean = table.lower().strip()
        table_meta_uri = f"{clean_base}/{db_clean}/{sch_clean}/{tbl_clean}"
        data_write_uri = f"{table_meta_uri}/data"
        return table_meta_uri, data_write_uri

    def join(self, base: str, *parts: str) -> str:
        clean_base = self.to_path(base)
        return os.path.join(clean_base, *parts)

    def exists(self, path_or_uri: str) -> bool:
        clean_path = self.to_path(path_or_uri)
        return os.path.exists(clean_path)

    def is_dir(self, path_or_uri: str) -> bool:
        clean_path = self.to_path(path_or_uri)
        return os.path.isdir(clean_path)

    def is_file(self, path_or_uri: str) -> bool:
        clean_path = self.to_path(path_or_uri)
        return os.path.isfile(clean_path)

    def ensure_directory(self, path_or_uri: str, mode: int = 0o777) -> str:
        clean_path = self.to_path(path_or_uri)
        os.makedirs(clean_path, exist_ok=True)
        try:
            os.chmod(clean_path, mode)
        except Exception:
            pass
        return clean_path

    def ensure_permissions(self, path_or_uri: str) -> None:
        clean_path = self.to_path(path_or_uri)
        if clean_path.startswith("s3://") or not os.path.exists(clean_path):
            return

        # 1. Try local chmod first
        try:
            os.chmod(clean_path, 0o777)
            for root, dirs, files in os.walk(clean_path):
                for d in dirs:
                    try:
                        os.chmod(os.path.join(root, d), 0o777)
                    except Exception:
                        pass
                for f in files:
                    try:
                        os.chmod(os.path.join(root, f), 0o777)
                    except Exception:
                        pass
        except Exception:
            pass

        # 2. If container-owned (e.g. Polaris UID 10000), execute chmod via docker container
        try:
            subprocess.run(
                ["docker", "exec", "-u", "0", "ychuang-polaris-1", "chmod", "-R", "a+rwX", clean_path],
                check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except Exception:
            pass

    def delete_directory(self, path_or_uri: str, recursive: bool = True) -> bool:
        clean_path = self.to_path(path_or_uri)
        if not os.path.exists(clean_path):
            return True

        # 1. Standard recursive remove
        try:
            if os.path.isfile(clean_path):
                os.remove(clean_path)
            else:
                shutil.rmtree(clean_path, ignore_errors=True)
        except Exception:
            pass

        if not os.path.exists(clean_path):
            return True

        # 2. Attempt rm -rf via local subprocess
        try:
            subprocess.run(["rm", "-rf", clean_path], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

        if not os.path.exists(clean_path):
            return True

        # 3. If files are owned by container daemon (e.g. Polaris UID 10000), clean via docker
        try:
            res = subprocess.run(
                ["docker", "ps", "--format", "{{.Names}}"],
                capture_output=True, text=True, check=False
            )
            container_names = [n.strip() for n in res.stdout.splitlines() if "polaris" in n.lower()]
            for c_name in container_names:
                subprocess.run(
                    ["docker", "exec", "-u", "0", c_name, "rm", "-rf", clean_path],
                    check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                )
                if not os.path.exists(clean_path):
                    return True
        except Exception:
            pass

        return not os.path.exists(clean_path)

    def list_stage_files(self, base_location: str, sub_path: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        base_path = self.to_path(base_location)
        if base_path.startswith("s3://"):
            return []

        stage_base = os.path.join(base_path, "stage")

        path_clean = sub_path.strip().replace("\\", "/")
        if path_clean.startswith("stage/"):
            path_clean = path_clean[6:]
        elif path_clean.startswith("/stage/"):
            path_clean = path_clean[7:]
        elif path_clean.startswith("/"):
            path_clean = path_clean[1:]

        target_dir = os.path.normpath(os.path.join(stage_base, path_clean))

        # Path traversal guard
        if not target_dir.startswith(stage_base):
            raise PermissionError("Path traversal detected!")

        if not os.path.exists(target_dir) or not os.path.isdir(target_dir):
            raise FileNotFoundError(f"Stage sub-path '{sub_path}' not found at location '{base_location}'.")

        files_meta = []
        for entry in os.scandir(target_dir):
            if entry.is_file():
                stat = entry.stat()
                rel_path = os.path.relpath(entry.path, stage_base)
                files_meta.append({
                    "name": entry.name,
                    "path": rel_path,
                    "size": stat.st_size,
                    "last_modified": stat.st_mtime
                })
                if len(files_meta) >= limit:
                    break
        return files_meta

    def resolve_stage_files(
        self,
        base_location: str,
        sub_path: str = "",
        pattern: Optional[str] = None,
        selected_files: Optional[List[str]] = None
    ) -> List[str]:
        base_path = self.to_path(base_location)
        if base_path.startswith("s3://"):
            return []

        stage_base = os.path.join(base_path, "stage")

        sub_path_norm = sub_path.strip().replace("\\", "/")
        if sub_path_norm.startswith("stage/"):
            sub_path_norm = sub_path_norm[6:]
        elif sub_path_norm.startswith("/stage/"):
            sub_path_norm = sub_path_norm[7:]
        elif sub_path_norm.startswith("/"):
            sub_path_norm = sub_path_norm[1:]

        target_dir = os.path.normpath(os.path.join(stage_base, sub_path_norm))
        if not target_dir.startswith(stage_base):
            raise PermissionError("Path traversal detected!")

        if not os.path.exists(target_dir) or not os.path.isdir(target_dir):
            raise FileNotFoundError(f"Stage sub-path '{sub_path}' not found at location '{base_location}'.")

        files_list = []
        if selected_files:
            for f in selected_files:
                f_clean = f.strip().replace("\\", "/")
                if ".." in f_clean or "/" in f_clean or "\\" in f_clean:
                    raise ValueError(f"Invalid file name parameter: '{f}'.")
                full_file_path = os.path.join(target_dir, f_clean)
                if os.path.exists(full_file_path) and os.path.isfile(full_file_path):
                    files_list.append(full_file_path)
        elif pattern:
            if ".." in pattern or "/" in pattern or "\\" in pattern:
                raise PermissionError("Path traversal detected in pattern!")
            pattern_clean = os.path.basename(pattern.strip())
            matching_pattern = os.path.join(target_dir, pattern_clean)
            files_list = [f for f in glob.glob(matching_pattern) if os.path.isfile(f)]

        return files_list

    def write_parquet(
        self,
        data: Any,
        destination_path_or_uri: str,
        format_options: Optional[Dict[str, Any]] = None
    ) -> str:
        clean_path = self.to_path(destination_path_or_uri)
        self.ensure_directory(os.path.dirname(clean_path))
        import pyarrow.parquet as pq
        pq.write_table(data, clean_path, **(format_options or {}))
        self.ensure_permissions(clean_path)
        return clean_path

    def append_to_iceberg(
        self,
        table: Any,
        arrow_table: Any,
        target_storage_key: str,
        snapshot_properties: Optional[Dict[str, str]] = None,
        catalog: Any = None
    ) -> None:
        try:
            cat = catalog
            if cat is None:
                from lakehouse import catalog_manager
                cat = catalog_manager.get_catalog("excaflake")
            if hasattr(cat, "resolve_storage_location"):
                try:
                    target_location = cat.resolve_storage_location(target_storage_key)
                except Exception:
                    target_location = "./data"
            elif hasattr(cat, "storage") and cat.storage:
                storage_def = {}
                clean_key = target_storage_key.replace("file://", "").strip() if target_storage_key else ""
                for config in cat.storage:
                    loc = config.get("location", "").replace("file://", "").strip()
                    cfg_name = str(config.get("name", "")).lower().strip()
                    if (cfg_name and cfg_name == clean_key.lower()) or loc == clean_key or (clean_key and os.path.abspath(loc) == os.path.abspath(clean_key)):
                        storage_def = config
                        break
                target_location = storage_def.get("location", "./data")
            else:
                target_location = "./data"
        except Exception:
            target_location = "./data"

        if target_location.startswith("s3://") or target_location.startswith("file://s3://"):
            s3_store = get_storage(target_location)
            return s3_store.append_to_iceberg(table, arrow_table, target_location, snapshot_properties, catalog)

        resolved_physical_uri = self.normalize_uri(target_location)

        # Symmetrically extract db, schema, and table name using robust negative-indexing relative to end of tuple
        target_table = table.name()[-1]
        target_schema = table.name()[-2] if len(table.name()) >= 2 else "public"
        target_db = table.name()[-3] if len(table.name()) >= 3 else "default"

        _, target_data_path = self.build_table_paths(resolved_physical_uri, target_db, target_schema, target_table)

        # Ensure write permissions
        clean_target_dir = self.to_path(resolved_physical_uri)
        table_dir = f"{clean_target_dir.rstrip('/')}/{target_db}/{target_schema}/{target_table}"
        if not table_dir.startswith("s3://") and os.path.exists(table_dir):
            self.ensure_permissions(table_dir)

        # 1. Open an Iceberg transaction
        transaction = table.transaction()
        # 2. Set target write data property
        transaction.set_properties({"write.data.path": target_data_path})
        # 3. Commit property update
        table = transaction.commit_transaction()

        # 4. Perform append with lightweight snapshot metadata
        if snapshot_properties:
            table.append(arrow_table, snapshot_properties=snapshot_properties)
        else:
            table.append(arrow_table)

    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        # LocalStorage relies on native local filesystem access; no remote auth tokens needed
        pass

    def create_parquet_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str,
        hive_partitioning: bool = True
    ) -> None:
        clean_path = self.to_path(path_or_glob)
        hive_flag = 1 if hive_partitioning else 0
        conn.execute(f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM read_parquet('{clean_path}', hive_partitioning={hive_flag});")

    def create_csv_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str
    ) -> None:
        clean_path = self.to_path(path_or_glob)
        conn.execute(f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM read_csv_auto('{clean_path}');")

    def attach_duckdb_file(
        self,
        conn: duckdb.DuckDBPyConnection,
        db_file_path: str,
        db_alias: str
    ) -> List[str]:
        clean_path = self.to_path(db_file_path)
        conn.execute(f"ATTACH '{clean_path}' AS {db_alias};")
        tables_result = conn.execute(
            f"SELECT table_name FROM information_schema.tables WHERE table_schema='{db_alias}';"
        ).fetchall()
        created_views = []
        for tbl in tables_result:
            t_name = tbl[0].lower().strip()
            conn.execute(f"CREATE OR REPLACE TEMP VIEW {t_name} AS SELECT * FROM {db_alias}.{tbl[0]};")
            created_views.append(t_name)
        return created_views

    def copy_query_to_parquet(
        self,
        conn: duckdb.DuckDBPyConnection,
        sql: str,
        destination_path_or_uri: str,
        codec: str = "ZSTD"
    ) -> str:
        clean_path = self.to_path(destination_path_or_uri)
        parent_dir = os.path.dirname(clean_path)
        if parent_dir:
            self.ensure_directory(parent_dir)
        conn.execute(f"COPY ({sql}) TO '{clean_path}' (FORMAT PARQUET, CODEC '{codec}');")
        self.ensure_permissions(clean_path)
        return clean_path


def generate_duckdb_s3_secret_sql(
    storage: Dict[str, Any],
    secret_name: Optional[str] = None
) -> Optional[str]:
    """
    Generates a DuckDB CREATE TEMPORARY SECRET SQL statement from an S3 storage config block.
    Maps:
      - TYPE S3
      - KEY_ID from storage.access_key_id
      - SECRET from storage.secret_access_key
      - ENDPOINT from storage.endpoint (strip protocol or keep host:port as expected by duckdb httpfs; omit if AWS standard S3)
      - URL_STYLE from storage.url_style (default 'path' for self-hosted stores like SeaweedFS)
      - USE_SSL boolean from storage.use_ssl (false for local http)
      - SCOPE from storage.scope (bind secret strictly to the bucket/prefix)
      - REGION from storage.region (default 'us-east-1')
    For an endpoint with STS, it won't have SECRET and uses the normal S3 protocol with STS to access it (returns None).
    """
    if not isinstance(storage, dict):
        return None
    s_type = str(storage.get("type", "")).lower().strip()
    if s_type != "s3":
        return None

    # Secret / access key check:
    secret = storage.get("secret_access_key") or storage.get("secret")
    # For an endpoint with STS, it won't have SECRET and uses normal s3 protocol with STS
    if not secret:
        return None

    key_id = storage.get("access_key_id") or storage.get("key_id")
    endpoint_raw = str(storage.get("endpoint") or storage.get("endpoint_url") or "").strip()
    url_style = storage.get("url_style") or "path"
    region = storage.get("region") or "us-east-1"
    scope = storage.get("scope")

    # Determine USE_SSL
    if "use_ssl" in storage:
        use_ssl = bool(storage["use_ssl"])
    elif endpoint_raw.lower().startswith("http://"):
        use_ssl = False
    elif endpoint_raw.lower().startswith("https://"):
        use_ssl = True
    else:
        use_ssl = False if ("127.0.0.1" in endpoint_raw or "localhost" in endpoint_raw) else True

    # Determine secret name
    name = secret_name or storage.get("secret_name")
    if not name:
        if scope:
            clean_scope = str(scope).replace("s3://", "").replace("/", "_").replace("-", "_").strip("_")
            name = f"s3_secret_{clean_scope}"
        else:
            name = "s3_secret"

    clauses = ["TYPE S3"]
    if key_id:
        clauses.append(f"KEY_ID '{key_id}'")
    clauses.append(f"SECRET '{secret}'")

    if endpoint_raw:
        clean_endpoint = endpoint_raw.replace("http://", "").replace("https://", "").rstrip("/")
        # Omit if AWS standard S3
        if clean_endpoint and "amazonaws.com" not in clean_endpoint.lower():
            clauses.append(f"ENDPOINT '{clean_endpoint}'")

    if url_style:
        clauses.append(f"URL_STYLE '{url_style}'")

    clauses.append(f"USE_SSL {'true' if use_ssl else 'false'}")

    if scope:
        clauses.append(f"SCOPE '{scope}'")

    if region:
        clauses.append(f"REGION '{region}'")

    sql = f"CREATE OR REPLACE TEMPORARY SECRET {name} (\n    " + ",\n    ".join(clauses) + "\n);"
    return sql


class S3Storage(Storage):
    """
    Generic S3 object storage implementation of Storage.
    Supports SeaweedFS, MinIO, Ceph, RustFS, and AWS S3.
    Decoupled from POSIX filesystem assumptions.
    """

    def __init__(
        self,
        endpoint_url: Optional[str] = None,
        access_key_id: Optional[str] = None,
        secret_access_key: Optional[str] = None,
        region: Optional[str] = "us-east-1",
        bucket: Optional[str] = None,
        scope: Optional[str] = None,
        url_style: Optional[str] = "path",
        use_ssl: Optional[bool] = None,
        secret_name: Optional[str] = None,
        prefix: Optional[str] = None,
        **kwargs: Any
    ):
        self.endpoint_url = endpoint_url
        self.access_key_id = access_key_id
        self.secret_access_key = secret_access_key
        self.region = region or "us-east-1"
        self.scope = scope
        self.url_style = url_style or "path"
        self.secret_name = secret_name
        self.prefix = prefix.strip("/") if prefix else ""

        if use_ssl is not None:
            self.use_ssl = bool(use_ssl)
        elif self.endpoint_url and self.endpoint_url.lower().startswith("http://"):
            self.use_ssl = False
        elif self.endpoint_url and self.endpoint_url.lower().startswith("https://"):
            self.use_ssl = True
        else:
            self.use_ssl = False if (self.endpoint_url and ("127.0.0.1" in self.endpoint_url or "localhost" in self.endpoint_url)) else True

        if bucket:
            self.bucket = bucket
        elif self.scope:
            clean_scope = self.scope.replace("s3://", "").strip("/")
            self.bucket = clean_scope.split("/")[0] if clean_scope else "warehouse"
        else:
            self.bucket = "warehouse"

    @classmethod
    def from_config(cls, config: Dict[str, Any], catalog_name: Optional[str] = None) -> "S3Storage":
        endpoint = config.get("endpoint") or config.get("endpoint_url")
        key_id = config.get("access_key_id") or config.get("key_id")
        secret = config.get("secret_access_key") or config.get("secret")
        scope = config.get("scope")
        url_style = config.get("url_style") or "path"
        region = config.get("region") or "us-east-1"
        use_ssl = config.get("use_ssl")
        sec_name = config.get("secret_name") or (f"s3_{catalog_name}" if catalog_name else None)
        bucket = config.get("bucket")
        if not bucket and scope:
            clean_scope = scope.replace("s3://", "").strip("/")
            bucket = clean_scope.split("/")[0] if clean_scope else None
        return cls(
            endpoint_url=endpoint,
            access_key_id=key_id,
            secret_access_key=secret,
            region=region,
            bucket=bucket,
            scope=scope,
            url_style=url_style,
            use_ssl=use_ssl,
            secret_name=sec_name
        )

    def to_config_dict(self) -> Dict[str, Any]:
        return {
            "type": "s3",
            "endpoint": self.endpoint_url,
            "access_key_id": self.access_key_id,
            "secret_access_key": self.secret_access_key,
            "scope": self.scope,
            "url_style": self.url_style,
            "use_ssl": self.use_ssl,
            "region": self.region,
            "bucket": self.bucket,
        }

    @property
    def storage_type(self) -> str:
        return "s3"

    def normalize_uri(self, location: str) -> str:
        loc_str = str(location).strip()
        if loc_str.startswith("s3://"):
            return loc_str
        clean = loc_str.lstrip("/")
        if self.bucket:
            if clean.startswith(self.bucket + "/"):
                return f"s3://{clean}"
            return f"s3://{self.bucket}/{clean}"
        return f"s3://{clean}"

    def to_path(self, uri_or_path: str) -> str:
        clean = str(uri_or_path).strip()
        if clean.startswith("s3://"):
            return clean.replace("s3://", "", 1)
        return clean

    def _parse_bucket_and_key(self, path_or_uri: str) -> Tuple[str, str]:
        norm = self.normalize_uri(path_or_uri)
        clean = norm[5:]  # strip 's3://'
        if "/" in clean:
            bucket, key = clean.split("/", 1)
        else:
            bucket, key = clean, ""
        return bucket, key

    def _get_boto_client(self):
        config = BotoConfig(
            s3={"addressing_style": self.url_style or "path"},
            signature_version="s3v4"
        )
        params: Dict[str, Any] = {
            "service_name": "s3",
            "region_name": self.region or "us-east-1",
            "config": config,
        }
        if self.endpoint_url:
            params["endpoint_url"] = self.endpoint_url
        if self.access_key_id:
            params["aws_access_key_id"] = self.access_key_id
        if self.secret_access_key:
            params["aws_secret_access_key"] = self.secret_access_key
        if self.use_ssl is not None:
            params["use_ssl"] = self.use_ssl
        return boto3.client(**params)

    def build_table_paths(self, base_location: str, database: str, schema: str, table: str) -> Tuple[str, str]:
        norm_base = self.normalize_uri(base_location).rstrip("/")
        db_clean = database.lower().strip()
        sch_clean = schema.lower().strip()
        tbl_clean = table.lower().strip()
        table_meta_uri = f"{norm_base}/{db_clean}/{sch_clean}/{tbl_clean}"
        data_write_uri = f"{table_meta_uri}/data"
        return table_meta_uri, data_write_uri

    def join(self, base: str, *parts: str) -> str:
        clean_base = base.rstrip("/")
        joined_parts = "/".join(p.strip("/") for p in parts if p.strip("/"))
        return f"{clean_base}/{joined_parts}" if joined_parts else clean_base

    def exists(self, path_or_uri: str) -> bool:
        bucket, key = self._parse_bucket_and_key(path_or_uri)
        if not bucket:
            return False
        try:
            s3 = self._get_boto_client()
            if not key:
                s3.head_bucket(Bucket=bucket)
                return True
            try:
                s3.head_object(Bucket=bucket, Key=key)
                return True
            except Exception:
                res = s3.list_objects_v2(Bucket=bucket, Prefix=key.rstrip("/") + "/", MaxKeys=1)
                return res.get("KeyCount", 0) > 0 or len(res.get("Contents", [])) > 0
        except Exception:
            return False

    def is_dir(self, path_or_uri: str) -> bool:
        bucket, key = self._parse_bucket_and_key(path_or_uri)
        if not key or key.endswith("/"):
            return True
        try:
            s3 = self._get_boto_client()
            res = s3.list_objects_v2(Bucket=bucket, Prefix=key.rstrip("/") + "/", MaxKeys=1)
            return res.get("KeyCount", 0) > 0 or len(res.get("Contents", [])) > 0
        except Exception:
            return False

    def is_file(self, path_or_uri: str) -> bool:
        bucket, key = self._parse_bucket_and_key(path_or_uri)
        if not key or key.endswith("/"):
            return False
        try:
            s3 = self._get_boto_client()
            s3.head_object(Bucket=bucket, Key=key)
            return True
        except Exception:
            return False

    def ensure_directory(self, path_or_uri: str, mode: int = 0o777) -> str:
        bucket, _ = self._parse_bucket_and_key(path_or_uri)
        try:
            s3 = self._get_boto_client()
            try:
                s3.head_bucket(Bucket=bucket)
            except Exception:
                try:
                    s3.create_bucket(Bucket=bucket)
                except Exception:
                    pass
        except Exception:
            pass
        return self.normalize_uri(path_or_uri)

    def ensure_permissions(self, path_or_uri: str) -> None:
        # S3 permissions are governed by IAM/bucket policies; no POSIX chmod
        pass

    def delete_directory(self, path_or_uri: str, recursive: bool = True) -> bool:
        bucket, key = self._parse_bucket_and_key(path_or_uri)
        if not bucket:
            return True
        try:
            s3 = self._get_boto_client()
            prefix = key.rstrip("/") + "/" if key else ""
            paginator = s3.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                objects = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
                if objects:
                    s3.delete_objects(Bucket=bucket, Delete={"Objects": objects})
            return True
        except Exception as e:
            logger.warning(f"[S3Storage] delete_directory failed for {path_or_uri}: {e}")
            return False

    def list_stage_files(self, base_location: str, sub_path: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        norm_base = self.normalize_uri(base_location).rstrip("/")
        sub_clean = sub_path.strip().replace("\\", "/").strip("/")
        if sub_clean.startswith("stage/"):
            sub_clean = sub_clean[6:]
        stage_path = f"{norm_base}/stage/{sub_clean}".rstrip("/")
        bucket, key_prefix = self._parse_bucket_and_key(stage_path)
        prefix = key_prefix.rstrip("/") + "/" if key_prefix else ""

        try:
            s3 = self._get_boto_client()
            res = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=limit)
            files_meta = []
            for item in res.get("Contents", []):
                obj_key = item["Key"]
                if obj_key.endswith("/"):
                    continue
                file_name = obj_key.split("/")[-1]
                rel_path = obj_key[len(prefix):] if obj_key.startswith(prefix) else obj_key
                files_meta.append({
                    "name": file_name,
                    "path": rel_path,
                    "size": item["Size"],
                    "last_modified": item["LastModified"].timestamp()
                })
                if len(files_meta) >= limit:
                    break
            return files_meta
        except Exception as e:
            logger.error(f"[S3Storage] list_stage_files error for {stage_path}: {e}")
            return []

    def resolve_stage_files(
        self,
        base_location: str,
        sub_path: str = "",
        pattern: Optional[str] = None,
        selected_files: Optional[List[str]] = None
    ) -> List[str]:
        norm_base = self.normalize_uri(base_location).rstrip("/")
        sub_clean = sub_path.strip().replace("\\", "/").strip("/")
        if sub_clean.startswith("stage/"):
            sub_clean = sub_clean[6:]
        stage_path = f"{norm_base}/stage/{sub_clean}".rstrip("/")
        bucket, key_prefix = self._parse_bucket_and_key(stage_path)
        prefix = key_prefix.rstrip("/") + "/" if key_prefix else ""

        files_list = []
        try:
            s3 = self._get_boto_client()
            if selected_files:
                for f in selected_files:
                    f_clean = f.strip().replace("\\", "/").lstrip("/")
                    if ".." in f_clean:
                        raise ValueError(f"Invalid file name parameter: '{f}'.")
                    full_key = f"{prefix}{f_clean}"
                    files_list.append(f"s3://{bucket}/{full_key}")
            else:
                paginator = s3.get_paginator("list_objects_v2")
                import fnmatch
                for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                    for obj in page.get("Contents", []):
                        obj_key = obj["Key"]
                        if obj_key.endswith("/"):
                            continue
                        rel_name = obj_key.split("/")[-1]
                        if pattern:
                            if fnmatch.fnmatch(rel_name, pattern):
                                files_list.append(f"s3://{bucket}/{obj_key}")
                        else:
                            files_list.append(f"s3://{bucket}/{obj_key}")
        except Exception as e:
            logger.error(f"[S3Storage] resolve_stage_files error for {stage_path}: {e}")
            raise e

        return files_list

    def write_parquet(
        self,
        data: Any,
        destination_path_or_uri: str,
        format_options: Optional[Dict[str, Any]] = None
    ) -> str:
        norm_uri = self.normalize_uri(destination_path_or_uri)
        bucket, key = self._parse_bucket_and_key(norm_uri)
        import pyarrow.parquet as pq
        buf = io.BytesIO()
        pq.write_table(data, buf, **(format_options or {}))
        buf.seek(0)
        s3 = self._get_boto_client()
        s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue())
        return norm_uri

    def append_to_iceberg(
        self,
        table: Any,
        arrow_table: Any,
        target_storage_key: str,
        snapshot_properties: Optional[Dict[str, str]] = None,
        catalog: Any = None
    ) -> None:
        target_uri = self.normalize_uri(target_storage_key)
        target_table = table.name()[-1]
        target_schema = table.name()[-2] if len(table.name()) >= 2 else "public"
        target_db = table.name()[-3] if len(table.name()) >= 3 else "default"

        _, target_data_path = self.build_table_paths(target_uri, target_db, target_schema, target_table)

        transaction = table.transaction()
        transaction.set_properties({"write.data.path": target_data_path})
        table = transaction.commit_transaction()

        if snapshot_properties:
            table.append(arrow_table, snapshot_properties=snapshot_properties)
        else:
            table.append(arrow_table)

    def configure_duckdb(self, conn: duckdb.DuckDBPyConnection) -> None:
        """Configures DuckDB connection with CREATE TEMPORARY SECRET dynamically."""
        secret_sql = generate_duckdb_s3_secret_sql(self.to_config_dict(), secret_name=self.secret_name)
        if secret_sql:
            try:
                conn.execute(secret_sql)
                logger.info(f"[S3Storage] Executed DuckDB CREATE TEMPORARY SECRET successfully for scope {self.scope or self.bucket}")
            except Exception as e:
                logger.warning(f"[S3Storage] Failed to execute DuckDB CREATE SECRET: {e}")

    def create_parquet_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str,
        hive_partitioning: bool = True
    ) -> None:
        self.configure_duckdb(conn)
        norm_uri = self.normalize_uri(path_or_glob)
        hive_flag = 1 if hive_partitioning else 0
        conn.execute(f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM read_parquet('{norm_uri}', hive_partitioning={hive_flag});")

    def create_csv_view(
        self,
        conn: duckdb.DuckDBPyConnection,
        view_name: str,
        path_or_glob: str
    ) -> None:
        self.configure_duckdb(conn)
        norm_uri = self.normalize_uri(path_or_glob)
        conn.execute(f"CREATE OR REPLACE TEMP VIEW {view_name} AS SELECT * FROM read_csv_auto('{norm_uri}');")

    def attach_duckdb_file(
        self,
        conn: duckdb.DuckDBPyConnection,
        db_file_path: str,
        db_alias: str
    ) -> List[str]:
        raise NotImplementedError("Direct DuckDB database file attachment is not supported on remote S3 storage.")

    def copy_query_to_parquet(
        self,
        conn: duckdb.DuckDBPyConnection,
        sql: str,
        destination_path_or_uri: str,
        codec: str = "ZSTD"
    ) -> str:
        self.configure_duckdb(conn)
        norm_uri = self.normalize_uri(destination_path_or_uri)
        conn.execute(f"COPY ({sql}) TO '{norm_uri}' (FORMAT PARQUET, CODEC '{codec}');")
        return norm_uri


# Global registry of S3 storage instances and active secret statements
_REGISTERED_S3_STORAGES: Dict[str, S3Storage] = {}
_ACTIVE_S3_SECRET_STATEMENTS: List[str] = []

# Global default storage singleton for local disk operations
default_storage: Storage = LocalStorage()


def register_s3_storage(storage_def: Dict[str, Any], catalog_name: Optional[str] = None) -> S3Storage:
    """
    Registers an S3Storage instance and generates its DuckDB secret SQL.
    """
    s3_store = S3Storage.from_config(storage_def, catalog_name=catalog_name)
    key = s3_store.scope or (f"s3://{s3_store.bucket}" if s3_store.bucket else (catalog_name or "default"))
    _REGISTERED_S3_STORAGES[key] = s3_store
    if catalog_name:
        _REGISTERED_S3_STORAGES[catalog_name.lower().strip()] = s3_store

    secret_sql = generate_duckdb_s3_secret_sql(storage_def, secret_name=f"s3_{catalog_name or 'storage'}")
    if secret_sql and secret_sql not in _ACTIVE_S3_SECRET_STATEMENTS:
        _ACTIVE_S3_SECRET_STATEMENTS.append(secret_sql)

    return s3_store


def init_duckdb_storage_connection(conn: duckdb.DuckDBPyConnection) -> None:
    """
    Configures spill directory and applies all active S3 TEMPORARY SECRET statements to a newly created DuckDB connection.
    """
    try:
        from state import SPILL_DIR
        conn.execute(f"PRAGMA temp_directory = '{SPILL_DIR}';")
    except Exception:
        pass

    for sql in _ACTIVE_S3_SECRET_STATEMENTS:
        try:
            conn.execute(sql)
        except Exception as e:
            logger.warning(f"Failed to apply S3 secret to DuckDB connection: {e}")


def get_storage(location_or_uri: Optional[str] = None, **kwargs) -> Storage:
    """
    Factory function returning the appropriate Storage instance.
    If location starts with 's3://', returns the matching registered S3Storage or a new S3Storage.
    If location is a registered S3 catalog alias, returns that S3Storage.
    If S3 parameters are passed in kwargs, returns S3Storage.
    Otherwise returns default_storage (LocalStorage).
    """
    loc_str = str(location_or_uri).strip() if location_or_uri else ""
    if loc_str.startswith("file://s3://"):
        loc_str = loc_str[7:]

    if loc_str:
        if loc_str.lower() in _REGISTERED_S3_STORAGES:
            return _REGISTERED_S3_STORAGES[loc_str.lower()]

    if loc_str.startswith("s3://"):
        for scope_prefix, s3_store in _REGISTERED_S3_STORAGES.items():
            if loc_str.startswith(scope_prefix) or (s3_store.bucket and loc_str.startswith(f"s3://{s3_store.bucket}")):
                return s3_store
        bucket = loc_str[5:].split("/")[0] if "/" in loc_str[5:] else loc_str[5:]
        return S3Storage(bucket=bucket, **kwargs)
    elif kwargs.get("endpoint_url") or kwargs.get("access_key_id") or kwargs.get("endpoint"):
        return S3Storage(**kwargs)
    return default_storage
