import os
import json
import time
import logging
import threading
import urllib.request
import urllib.parse
import urllib.error
import requests
import duckdb
from typing import Optional, Dict, Any, List, Tuple, Union
from abc import ABC, abstractmethod

from pyiceberg.catalog import load_catalog
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.exceptions import NoSuchTableError, NoSuchNamespaceError, NamespaceAlreadyExistsError, RESTError
from pyiceberg.schema import Schema

from state import metadata_db_path, default_warehouse_location, NAMESPACE_TO_SESSION
from catalog import Catalog
from storage import default_storage, get_storage

logger = logging.getLogger("excalake.iceberg")


class IcebergTable(ABC):
    """
    Abstract Base Class representing the capability contract of a single Iceberg/Polaris Table.
    """
    @abstractmethod
    def name(self) -> Tuple[str, ...]:
        """Returns the full hierarchical tuple name of the Table."""
        ...

    @abstractmethod
    def location(self) -> str:
        """Returns the physical URI location of the Table metadata directory."""
        ...

    @abstractmethod
    def schema(self):
        """Returns the active PyIceberg schema of the Table."""
        ...

    @abstractmethod
    def current_snapshot(self):
        """Returns the current snapshot metadata of the Table."""
        ...

    @abstractmethod
    def snapshots(self) -> List[Any]:
        """Lists all commit snapshots for this Table."""
        ...

    @abstractmethod
    def append(self, arrow_table, snapshot_properties: Optional[Dict[str, str]] = None) -> None:
        """Appends a PyArrow Table into this Iceberg Table securely."""
        ...

    @abstractmethod
    def transaction(self):
        """Opens and returns a new PyIceberg Transaction for this Table."""
        ...


class IcebergCatalog(Catalog, ABC):
    """
    Abstract Base Class representing the unified Iceberg Catalog layer.
    """
    @abstractmethod
    def list_namespaces(self, parent: Optional[Tuple[str, ...]] = None) -> List[Tuple[str, ...]]:
        ...

    @abstractmethod
    def create_namespace(self, namespace: Tuple[str, ...]) -> None:
        ...

    @abstractmethod
    def list_tables_by_namespace(self, namespace: Tuple[str, ...]) -> List[Tuple[str, ...]]:
        ...

    @abstractmethod
    def load_table(self, identifier: str) -> IcebergTable:
        ...

    @abstractmethod
    def create_table(self, identifier: str, schema, location: str, properties: Dict[str, str] = {}) -> IcebergTable:
        ...

    @abstractmethod
    def purge_table(self, identifier: str) -> None:
        ...


class PyIcebergTable(IcebergTable):
    """
    Concrete implementation of IcebergTable forwarding all transactions and metadata
    operations transparently to the underlying PyIceberg Table instance.
    """
    def __init__(self, raw_table):
        self._table = raw_table

    def name(self) -> Tuple[str, ...]:
        return self._table.name()

    def location(self) -> str:
        return self._table.location()

    def schema(self):
        return self._table.schema()

    def current_snapshot(self):
        return self._table.current_snapshot()

    def snapshots(self) -> List[Any]:
        return self._table.snapshots()

    def append(self, arrow_table, snapshot_properties: Optional[Dict[str, str]] = None) -> None:
        if snapshot_properties:
            self._table.append(arrow_table, snapshot_properties=snapshot_properties)
        else:
            self._table.append(arrow_table)

    def transaction(self):
        return self._table.transaction()

    def __getattr__(self, name: str):
        # Symmetrically fallback to raw_table attribute lookups to prevent any property leaks or method crashes
        return getattr(self._table, name)


class PyIcebergCatalog(IcebergCatalog):
    """
    Concrete PyIceberg-driven implementation of IcebergCatalog.
    """
    def __init__(self, raw_catalog, name: str = "excalake", storage: List[Dict[str, Any]] = None):
        self._catalog = raw_catalog
        self._name = name.lower().strip()
        self._storage = storage or [
            {
                "type": "filesystem",
                "location": "./data"
            }
        ]

    @property
    def name(self) -> str:
        return self._name

    @property
    def type(self) -> str:
        return "pyiceberg"

    @property
    def storage(self) -> List[Dict[str, Any]]:
        # Ensure all locations inside storage dictionaries are normalized as clean URIs
        standardized_storage = []
        for config in self._storage:
            if isinstance(config, str):
                loc = config
                config_type = "filesystem"
            elif isinstance(config, dict):
                loc = config.get("location", "./data")
                config_type = config.get("type", "filesystem")
            else:
                loc = "./data"
                config_type = "filesystem"
                
            if not loc.startswith("s3://") and not loc.startswith("file://"):
                standardized_loc = f"file://{os.path.abspath(loc)}"
            else:
                standardized_loc = loc
                
            standardized_storage.append({
                "type": config_type,
                "location": standardized_loc
            })
        return standardized_storage

    def list_storage_locations(self) -> List[str]:
        # Return a list of all configured physical path locations (without file:// prefixes)
        standardized_locations = []
        for config in self.storage:
            loc = config.get("location", "./data").replace("file://", "").strip()
            standardized_locations.append(loc)
        return sorted(list(set(standardized_locations)))

    def list_databases(self, conn) -> List[str]:
        namespaces = self.list_namespaces()
        dbs = set()
        for ns in namespaces:
            if not ns:
                continue
            first_part = ns[0].lower().strip()
            if first_part in ("excalake", "excaflake"):
                if len(ns) >= 2:
                    dbs.add(ns[1])
            else:
                dbs.add(ns[0])
        return sorted(list(dbs))

    def list_schemas(self, conn, database: str) -> List[str]:
        db_clean = database.lower().strip()
        schs = set()
        
        # Symmetrically query database-level namespaces directly to retrieve nested sub-namespaces!
        try:
            nested_namespaces = self._catalog.list_namespaces((db_clean,))
            for ns in nested_namespaces:
                if len(ns) >= 1:
                    schs.add(ns[-1])
        except Exception:
            pass
            
        # Fallback check from global namespaces listing if the catalog has a custom root prefix
        try:
            global_namespaces = self._catalog.list_namespaces()
            for ns in global_namespaces:
                if len(ns) >= 3 and ns[0].lower().strip() == self.name and ns[1].lower().strip() == db_clean:
                    schs.add(ns[2])
                elif len(ns) >= 2 and ns[0].lower().strip() == db_clean:
                    schs.add(ns[1])
        except Exception:
            pass
            
        # Symmetrically return exact schemas list cleanly, with NO hardcoded public fallback!
        return sorted(list(schs))

    def list_tables(self, *args, **kwargs) -> List[str]:
        """
        Flexible table listing supporting:
          - list_tables(conn, database, schema)
          - list_tables(database, schema)
          - list_tables(namespace_tuple)
        """
        if len(args) == 1:
            ns = args[0]
            if isinstance(ns, tuple):
                parts = ns
            elif isinstance(ns, str):
                parts = tuple(ns.split("."))
            else:
                parts = ()
            if len(parts) >= 2:
                database, schema = parts[-2], parts[-1]
            elif len(parts) == 1:
                database, schema = parts[0], "public"
            else:
                database, schema = "default", "public"
        elif len(args) == 2:
            database, schema = args[0], args[1]
        elif len(args) >= 3:
            database, schema = args[1], args[2]
        else:
            database = kwargs.get("database", "default")
            schema = kwargs.get("schema", "public")

        db_clean = str(database).lower().strip()
        sch_clean = str(schema).lower().strip()
        
        try:
            tbls = self.list_tables_by_namespace((self.name, db_clean, sch_clean))
        except Exception:
            try:
                tbls = self.list_tables_by_namespace((db_clean, sch_clean))
            except Exception:
                return []
                
        return sorted([t[-1] for t in tbls])

    def get_table_source(self, conn, table_spec: str, database: Optional[str] = None, schema: Optional[str] = None) -> str:
        """
        Symmetrically resolves, scans, and registers an Iceberg table dynamically inside DuckDB,
        returning the temporary arrow table view name.
        """
        parts = [p.replace('"', '').replace('`', '').replace('[', '').replace(']', '').strip() for p in table_spec.split('.')]
        
        # Default fallback values
        resolved_catalog = self.name
        resolved_database = database or "default"
        resolved_schema = schema or "public"
        resolved_table = table_spec
        
        if len(parts) >= 4:
            resolved_catalog = parts[0].lower().strip()
            resolved_database = parts[1].lower().strip()
            resolved_schema = parts[2].lower().strip()
            resolved_table = parts[3].lower().strip()
        elif len(parts) == 3:
            resolved_database = parts[0].lower().strip()
            resolved_schema = parts[1].lower().strip()
            resolved_table = parts[2].lower().strip()
        elif len(parts) == 2:
            resolved_schema = parts[0].lower().strip()
            resolved_table = parts[1].lower().strip()
            
        fq_table_id = f"{resolved_catalog}.{resolved_database}.{resolved_schema}.{resolved_table}"
        
        # Load the physical table from this catalog!
        table_obj = self.load_table(fq_table_id)
        arrow_tbl = table_obj.scan().to_arrow()
        
        # Symmetrically register the Arrow Table in DuckDB with a process-safe unique reference
        clean_cat = resolved_catalog.replace("-", "_").replace(".", "_")
        clean_db = resolved_database.replace("-", "_").replace(".", "_")
        clean_schema = resolved_schema.replace("-", "_").replace(".", "_")
        clean_tbl = resolved_table.replace("-", "_").replace(".", "_")
        arrow_reg_name = f"temp_arrow_{clean_cat}_{clean_db}_{clean_schema}_{clean_tbl}"
        conn.register(arrow_reg_name, arrow_tbl)

        # Also register a temporary view with the table name directly for robust un-rewritten fallback
        try:
            conn.execute(f'CREATE OR REPLACE TEMP VIEW "{resolved_table}" AS SELECT * FROM {arrow_reg_name};')
            if clean_tbl != resolved_table:
                conn.execute(f'CREATE OR REPLACE TEMP VIEW "{clean_tbl}" AS SELECT * FROM {arrow_reg_name};')
        except Exception:
            pass

        return arrow_reg_name

    def describe_table(self, conn, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        fq_table_id = f"{self.name}.{database.lower().strip()}.{schema.lower().strip()}.{table.lower().strip()}"
        tbl = self.load_table(fq_table_id)
        return [(f.name, str(f.field_type), f.required == False) for f in tbl.schema().fields]

    def fetch_sample_data(self, conn, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        try:
            fq_table_id = f"{self.name}.{database.lower().strip()}.{schema.lower().strip()}.{table.lower().strip()}"
            tbl = self.load_table(fq_table_id)
            arrow_tbl = tbl.scan().to_arrow()
            conn.register("temp_preview_arrow_table", arrow_tbl)
            sample_rows = conn.execute(f"SELECT * FROM temp_preview_arrow_table LIMIT {limit};").fetchall()
            col_names = [f.name for f in tbl.schema().fields]
            from connectors import _serialize_rows
            return _serialize_rows(col_names, sample_rows)
        except Exception as e:
            logger.warning(f"Iceberg sample fetch failed: {e}")
            return []

    def drop_table(self, *args, **kwargs) -> None:
        """
        Drops an Iceberg table supporting:
        - drop_table(identifier)
        - drop_table(database, schema, table)
        - drop_table(conn, database, schema, table)
        """
        if len(args) == 1:
            raw_id = args[0]
            if isinstance(raw_id, (tuple, list)):
                parts = [str(p).strip() for p in raw_id]
            else:
                parts = [p.strip() for p in str(raw_id).split(".") if p.strip()]
            if len(parts) >= 3 and parts[0].lower() in (self.name, "excalake", "excaflake"):
                parts = parts[1:]
            if len(parts) >= 3:
                database, schema, table = parts[-3], parts[-2], parts[-1]
            elif len(parts) == 2:
                database, schema, table = parts[0], "public", parts[1]
            else:
                database, schema, table = "default", "public", parts[0]
        elif len(args) == 3:
            database, schema, table = args[0], args[1], args[2]
        elif len(args) >= 4:
            database, schema, table = args[1], args[2], args[3]
        else:
            database = kwargs.get("database", "default")
            schema = kwargs.get("schema", "public")
            table = kwargs.get("table", "")

        fq_table_id = f"{self.name}.{str(database).lower().strip()}.{str(schema).lower().strip()}.{str(table).lower().strip()}"
        try:
            self._catalog.drop_table(fq_table_id)
        except Exception:
            try:
                self._catalog.drop_table(f"{str(database).lower().strip()}.{str(schema).lower().strip()}.{str(table).lower().strip()}")
            except Exception as e:
                logger.warning(f"Failed to drop table '{fq_table_id}': {e}")

    def attach(self, conn, db_name: Optional[str] = None) -> str:
        # Symmetrically attach virtual in-memory database namespaces for Iceberg
        for cat_name in ("excaflake", "excalake"):
            try:
                conn.execute(f"ATTACH ':memory:' AS {cat_name};")
            except Exception:
                pass
        return self.name

    def list_namespaces(self, parent: Optional[Tuple[str, ...]] = None) -> List[Tuple[str, ...]]:
        return self._catalog.list_namespaces(parent) if parent else self._catalog.list_namespaces()

    def create_namespace(self, namespace: Tuple[str, ...]) -> None:
        self._catalog.create_namespace(namespace)

    def list_tables_by_namespace(self, namespace: Tuple[str, ...]) -> List[Tuple[str, ...]]:
        return self._catalog.list_tables(namespace)

    def load_table(self, identifier: Union[str, Tuple[str, ...], List[str]]) -> IcebergTable:
        # Symmetrically support loading with or without the custom catalog name prefix!
        if isinstance(identifier, (tuple, list)):
            identifier_str = ".".join(identifier)
        else:
            identifier_str = identifier

        parts = identifier_str.split(".")
        if len(parts) >= 4 and parts[0].lower().strip() == self.name:
            clean_id = ".".join(parts[1:])
        elif len(parts) >= 4 and parts[0].lower().strip() in ("excalake", "excaflake"):
            clean_id = ".".join(parts[1:])
        else:
            clean_id = identifier_str

        candidates = [clean_id, identifier_str]
        clean_parts = clean_id.split(".")
        if len(clean_parts) == 3:
            candidates.extend([
                f"{self.name}.{clean_id}",
                f"excaflake.{clean_id}",
                f"excalake.{clean_id}",
                tuple(clean_parts),
                (self.name,) + tuple(clean_parts)
            ])
        elif len(clean_parts) >= 4:
            candidates.append(tuple(clean_parts))

        last_err = None
        for cand in candidates:
            try:
                raw_table = self._catalog.load_table(cand)
                return PyIcebergTable(raw_table)
            except (NoSuchTableError, NoSuchNamespaceError) as err:
                last_err = NoSuchTableError(str(err))
            except RESTError as rest_err:
                err_str = f"{rest_err} {repr(rest_err)}"
                cause = getattr(rest_err, "__cause__", None)
                status_code = getattr(getattr(cause, "response", None), "status_code", None)
                if status_code == 404 or any(k in err_str for k in ("NoSuchNamespace", "NoSuchTable", "404", "Not Found")):
                    last_err = NoSuchTableError(err_str)
                else:
                    raise rest_err
            except Exception as err:
                err_str = f"{err} {repr(err)}"
                cause = getattr(err, "__cause__", None)
                status_code = getattr(getattr(cause, "response", None), "status_code", None)
                if status_code == 404 or any(k in err_str for k in ("NoSuchNamespace", "NoSuchTable", "404", "Not Found")):
                    last_err = NoSuchTableError(err_str)
                else:
                    last_err = err

        if last_err:
            raise last_err
        raise NoSuchTableError(f"Table '{identifier_str}' not found")

    def create_table(self, identifier: str, schema, location: str, properties: Dict[str, str] = {}) -> IcebergTable:
        raw_table = self._catalog.create_table(identifier, schema=schema, location=location, properties=properties)
        return PyIcebergTable(raw_table)

    def purge_table(self, identifier: str) -> None:
        self._catalog.purge_table(identifier)


class PolarisHttpClient:
    """
    Robust HTTP client wrapper for Apache Polaris REST catalog communications.
    Provides:
    - Centralized OAuth2 Bearer token management with client_credentials grant.
    - Thread-safe mutex lock with double-checked locking preventing concurrent duplicate refreshes.
    - Automatic interceptor that catches 401 Unauthorized responses, refreshes the token,
      and retries the original request exactly once.
    - Safeguard against infinite retry loops if the retried request still returns 401.
    """
    def __init__(
        self,
        token_endpoint: str,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        scope: str = "PRINCIPAL_ROLE:ALL",
        initial_token: Optional[str] = None,
        timeout: int = 15
    ):
        self.token_endpoint = token_endpoint
        self.client_id = client_id
        self.client_secret = client_secret
        self.scope = scope
        self.timeout = timeout

        self._token: Optional[str] = initial_token
        self._token_expires_at: Optional[float] = None
        self._last_refreshed_at: float = 0.0
        self._refresh_lock = threading.Lock()

        # Internal session configured with 401 auto-retry interceptor
        self._session = requests.Session()
        self.attach_to_session(self._session)

    @property
    def token(self) -> Optional[str]:
        return self._token

    @property
    def token_expires_at(self) -> Optional[float]:
        return self._token_expires_at

    def refresh_token(self, failed_token: Optional[str] = None, force: bool = False) -> str:
        """
        Thread-safe token refresh using client_credentials grant.
        Uses double-checked locking to avoid redundant network calls if another
        thread just refreshed the token.
        """
        if not self.client_id or not self.client_secret:
            raise ValueError("Cannot refresh Polaris token: client_id/username and client_secret/password are required.")
        if not self.token_endpoint:
            raise ValueError("Cannot refresh Polaris token: token_endpoint is not configured.")

        with self._refresh_lock:
            # Double-checked locking: if another thread refreshed recently and token changed, reuse it
            if not force and failed_token and self._token != failed_token and (time.time() - self._last_refreshed_at < 10.0):
                logger.info("Polaris token was already refreshed by another concurrent thread; reusing.")
                return self._token

            token_data = self.fetch_bearer_token(
                token_endpoint=self.token_endpoint,
                client_id=self.client_id,
                client_secret=self.client_secret,
                scope=self.scope,
                timeout=self.timeout
            )
            new_token = token_data.get("access_token")
            if not new_token:
                raise ConnectionError("Polaris OAuth2 response did not contain 'access_token'.")

            self._token = new_token
            self._last_refreshed_at = time.time()
            exp = token_data.get("expires_in")
            if exp:
                try:
                    self._token_expires_at = time.time() + float(exp) - 30.0
                except (ValueError, TypeError):
                    self._token_expires_at = None

            logger.info("Successfully acquired / refreshed Polaris Bearer token.")
            return self._token

    @classmethod
    def fetch_bearer_token(
        cls,
        token_endpoint: str,
        client_id: str,
        client_secret: str,
        scope: str = "PRINCIPAL_ROLE:ALL",
        timeout: int = 15
    ) -> Dict[str, Any]:
        """
        Calls the Apache Polaris OAuth2 token endpoint with client credentials.
        Returns parsed token response dictionary.
        """
        payload = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope
        }).encode("utf-8")

        req = urllib.request.Request(
            token_endpoint,
            data=payload,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json"
            },
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                resp_bytes = resp.read()
                return json.loads(resp_bytes.decode("utf-8"))
        except urllib.error.HTTPError as http_err:
            body = http_err.read().decode("utf-8", errors="replace")
            raise ConnectionError(f"Polaris OAuth2 authentication failed (HTTP {http_err.code}): {body}") from http_err
        except Exception as conn_err:
            raise ConnectionError(f"Failed to connect to Polaris OAuth2 endpoint '{token_endpoint}': {conn_err}") from conn_err

    def attach_to_session(self, session: requests.Session) -> None:
        """
        Attaches the dynamic Bearer auth adapter and the 401 auto-retry interceptor
        to a requests.Session (used for both internal requests and PyIceberg RestCatalog).
        """
        client = self

        class PolarisAuthAdapter(requests.auth.AuthBase):
            def __call__(self, r: requests.PreparedRequest) -> requests.PreparedRequest:
                tok = client.token
                if tok:
                    r.headers["Authorization"] = f"Bearer {tok}"
                return r

        session.auth = PolarisAuthAdapter()
        original_send = session.send

        def intercepting_send(request: requests.PreparedRequest, **kwargs) -> requests.Response:
            tok = client.token
            if tok and not request.headers.get("Authorization"):
                request.headers["Authorization"] = f"Bearer {tok}"

            resp = original_send(request, **kwargs)

            # Auto-retry on 401 Unauthorized exactly once
            if resp.status_code == 401:
                # Prevent infinite retry loops
                if getattr(request, "_polaris_retried", False):
                    logger.warning("Polaris request failed with 401 on retried request; aborting retry loop.")
                    return resp

                logger.info("Polaris request returned 401 Unauthorized; triggering token refresh and single retry...")
                request._polaris_retried = True
                failed_tok = client.token
                try:
                    new_token = client.refresh_token(failed_token=failed_tok)
                    request.headers["Authorization"] = f"Bearer {new_token}"
                    session.headers["Authorization"] = f"Bearer {new_token}"
                    return original_send(request, **kwargs)
                except Exception as refresh_err:
                    logger.error(f"Failed to refresh Polaris token after 401: {refresh_err}")
                    return resp

            return resp

        session.send = intercepting_send

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        return self._session.request(method, url, timeout=kwargs.pop("timeout", self.timeout), **kwargs)

    def get(self, url: str, **kwargs) -> requests.Response:
        return self._session.get(url, timeout=kwargs.pop("timeout", self.timeout), **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self._session.post(url, timeout=kwargs.pop("timeout", self.timeout), **kwargs)

    def put(self, url: str, **kwargs) -> requests.Response:
        return self._session.put(url, timeout=kwargs.pop("timeout", self.timeout), **kwargs)

    def delete(self, url: str, **kwargs) -> requests.Response:
        return self._session.delete(url, timeout=kwargs.pop("timeout", self.timeout), **kwargs)


class PolarisRestCatalog(RestCatalog):
    """
    Subclass of PyIceberg RestCatalog that integrates PolarisHttpClient
    for 401 auto-retry and thread-safe Bearer token refreshing.
    """
    def __init__(self, name: str, http_client: PolarisHttpClient, **properties: Any):
        self._http_client = http_client
        super().__init__(name, **properties)

    def _create_session(self) -> requests.Session:
        session = super()._create_session()
        self._http_client.attach_to_session(session)
        return session

    def _config_headers(self, session: requests.Session) -> None:
        super()._config_headers(session)
        # S3 storage with direct credentials (e.g. SeaweedFS or custom S3) does not use AWS STS credential vending
        if "s3.endpoint" in self.properties or "s3.access-key-id" in self.properties:
            session.headers.pop("X-Iceberg-Access-Delegation", None)


def ensure_directory_permissions(target_dir: str) -> None:
    """
    Ensures read/write permissions for both host processes and containerized services.
    Delegates to storage abstraction.
    """
    default_storage.ensure_permissions(target_dir)


class PolarisCatalog(PyIcebergCatalog):
    """
    Production-ready Apache Polaris (Iceberg REST Catalog) implementation.
    Extends our existing IcebergCatalog abstraction to interface directly with Apache Polaris.

    Features:
    - Dedicated OAuth2 Bearer Token authentication via username/password or client_id/client_secret
      configured in EXCALAKE_CATALOG_CONFIG.
    - Automatic token acquisition and token expiration tracking.
    - Multi-location support for data ingestion across allowed storage paths (e.g. HDD, SSD, S3).
    - Storage location resolution, allowed-location validation, and table creation routing.
    """
    def __init__(
        self,
        raw_catalog: Optional[Any] = None,
        name: str = "polaris",
        storage: Optional[Union[List[Dict[str, Any]], Dict[str, Any]]] = None,
        config: Optional[Dict[str, Any]] = None,
        uri: Optional[str] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        token: Optional[str] = None,
        warehouse: Optional[str] = None,
        allowed_locations: Optional[List[str]] = None,
        default_base_location: Optional[str] = None,
        scope: Optional[str] = None,
        **kwargs
    ):
        self._name = name.lower().strip()
        self._config = dict(config or {})
        self._config.update(kwargs)

        # 1. Resolve Polaris connection parameters and credentials
        self._uri = uri or self._config.get("uri", "")
        self._username = username or self._config.get("username") or client_id or self._config.get("client_id")
        self._password = password or self._config.get("password") or client_secret or self._config.get("client_secret")
        self._warehouse = warehouse or self._config.get("warehouse", name)
        self._scope = scope or self._config.get("scope", "PRINCIPAL_ROLE:ALL")
        self._token_endpoint = self._config.get("token_endpoint") or self._config.get("oauth_endpoint")

        # 2. Encapsulated HTTP client with 401 auto-retry and thread-safe token refresh
        initial_token = token or self._config.get("token") or self._config.get("bearer_token")
        token_endpoint = self._resolve_token_endpoint()
        self._http_client = PolarisHttpClient(
            token_endpoint=token_endpoint,
            client_id=self._username,
            client_secret=self._password,
            scope=self._scope,
            initial_token=initial_token
        )
        self._bearer_token = initial_token
        self._token_expires_at: Optional[float] = None

        # 3. Multi-location storage configuration & normalization
        storage_input = storage if storage is not None else self._config.get("storage")
        allowed_locs_input = allowed_locations if allowed_locations is not None else (
            self._config.get("allowed_locations") or self._config.get("allowed-locations") or self._config.get("allowed_storage_locations")
        )
        if isinstance(storage_input, dict) and not allowed_locs_input and "locations" in storage_input:
            allowed_locs_input = storage_input.get("locations")

        default_loc_input = default_base_location if default_base_location is not None else (
            self._config.get("default_base_location") or self._config.get("default-base-location")
        )
        if isinstance(storage_input, dict) and not default_loc_input:
            default_loc_input = storage_input.get("default_base_location") or storage_input.get("default-base-location")

        self._storage_map: Dict[str, Dict[str, Any]] = {}
        self._storage_list: List[Dict[str, Any]] = []
        self._allowed_locations: List[str] = []
        self._default_base_location: str = ""

        if storage_input is not None or allowed_locs_input is not None or default_loc_input is not None:
            self._normalize_multi_locations(storage_input, allowed_locs_input, default_loc_input)

        # 4. Initialize underlying PyIceberg RestCatalog & connect to Polaris on startup
        self._is_connected = False
        self._connection_error = None

        if raw_catalog is not None:
            self._is_connected = True
            if not self._storage_list:
                self._normalize_multi_locations(None, None, None)
            super().__init__(raw_catalog, name=name, storage=self._storage_list)
        else:
            # Symmetrically attempt connection to Apache Polaris server on startup
            if self._uri:
                self.connect()
                super().__init__(self._catalog if hasattr(self, "_catalog") else None, name=name, storage=self._storage_list)
            else:
                if not self._storage_list:
                    self._normalize_multi_locations(None, None, None)
                super().__init__(None, name=name, storage=self._storage_list)

    @property
    def type(self) -> str:
        return "polaris"

    @property
    def uri(self) -> str:
        return self._uri

    @property
    def warehouse(self) -> str:
        return self._warehouse

    @property
    def is_connected(self) -> bool:
        """Returns True if Polaris catalog was successfully authenticated and connected."""
        return self._is_connected

    @property
    def connection_error(self) -> Optional[str]:
        """Returns the last connection error message if connection failed."""
        return self._connection_error

    @property
    def token(self) -> Optional[str]:
        """Returns the active Bearer token from the encapsulated PolarisHttpClient."""
        tok = self._http_client.token
        if not tok and self._username and self._password and self._uri:
            try:
                tok = self._http_client.refresh_token()
            except Exception as err:
                logger.warning(f"Failed to refresh Polaris Bearer token: {err}")
        self._bearer_token = tok
        self._token_expires_at = self._http_client.token_expires_at
        return tok

    @property
    def http_client(self) -> PolarisHttpClient:
        """Returns the encapsulated PolarisHttpClient."""
        return self._http_client

    def connect(self) -> bool:
        """
        Attempts to connect to the Apache Polaris server on startup:
        Acquires an access TOKEN, keeps and reuses it for later Polaris API calls,
        discovers allowed storage locations via Polaris Management API,
        and prints concise status on whether the Polaris connection is good or not.
        """
        if not self._uri:
            self._is_connected = False
            self._connection_error = "Missing URI endpoint"
            print(f"[Polaris] Connection failed: Missing URI endpoint (catalog: '{self.name}')")
            return False

        try:
            # 1. Connect to Polaris token endpoint and acquire access TOKEN using username/password
            token_acquired = False
            if not self._http_client.token and self._username and self._password:
                self._http_client.refresh_token()
                token_acquired = True
            elif self._http_client.token:
                token_acquired = True

            self._bearer_token = self._http_client.token
            self._token_expires_at = self._http_client.token_expires_at

            # 2. Discover allowed locations and storage configuration directly from Polaris Management API
            discovered = self._discover_management_storage()
            if not discovered and not self._storage_list:
                raise ConnectionError(f"Catalog / warehouse '{self._warehouse}' does not exist in Apache Polaris.")

            # 3. Initialize PyIceberg RestCatalog reusing the acquired Bearer token
            try:
                raw_cat = self._init_rest_catalog()
                self._catalog = raw_cat
            except Exception as init_err:
                logger.warning(f"PyIceberg RestCatalog initialization for Polaris '{self.name}' deferred: {init_err}")
                self._catalog = None

            self._is_connected = True
            self._connection_error = None
            status_desc = "token acquired" if token_acquired else "connected"
            locs = self.list_storage_locations()
            locs_desc = f", allowed locations: {locs}" if locs else ""
            print(f"[Polaris] Connected to '{self._uri}' successfully ({status_desc}{locs_desc}, catalog: '{self.name}')")
            return True
        except Exception as conn_err:
            self._is_connected = False
            self._connection_error = str(conn_err)
            self._catalog = None
            logger.warning(f"Polaris connection for catalog '{self.name}' failed on startup: {conn_err}")
            print(f"[Polaris] Connection to '{self._uri}' failed: {conn_err} (catalog: '{self.name}')")
            return False

    def _discover_management_storage(self) -> bool:
        """
        Queries the Apache Polaris Management API to discover allowed storage locations
        and default-base-location for this catalog/warehouse.
        """
        active_tok = self.token
        if not self._uri or not active_tok:
            return False

        base_url = self._uri.split("/api/catalog")[0].rstrip("/")
        endpoints_to_try = [
            f"{base_url}/api/management/v1/catalogs/{self._warehouse}",
            f"{base_url}/api/management/v1/catalogs"
        ]

        for endpoint in endpoints_to_try:
            req = urllib.request.Request(
                endpoint,
                headers={
                    "Authorization": f"Bearer {self.token}",
                    "Accept": "application/json"
                },
                method="GET"
            )
            try:
                try:
                    resp_ctx = urllib.request.urlopen(req, timeout=10)
                except urllib.error.HTTPError as http_err:
                    if http_err.code == 401:
                        new_tok = self._http_client.refresh_token()
                        req.headers["Authorization"] = f"Bearer {new_tok}"
                        resp_ctx = urllib.request.urlopen(req, timeout=10)
                    else:
                        raise

                with resp_ctx as resp:
                    resp_bytes = resp.read()
                    data = json.loads(resp_bytes.decode("utf-8"))

                    catalog_obj = None
                    if isinstance(data, dict):
                        if "catalogs" in data and isinstance(data["catalogs"], list):
                            for cat in data["catalogs"]:
                                if str(cat.get("name", "")).lower().strip() == self._warehouse.lower().strip():
                                    catalog_obj = cat
                                    break
                        elif "name" in data or "storageConfigInfo" in data:
                            if not data.get("name") or str(data.get("name", "")).lower().strip() == self._warehouse.lower().strip():
                                catalog_obj = data

                    if catalog_obj:
                        storage_info = catalog_obj.get("storageConfigInfo") or {}
                        allowed_locs = storage_info.get("allowedLocations") or []
                        props = catalog_obj.get("properties") or {}
                        default_loc = props.get("default-base-location")

                        if allowed_locs or default_loc:
                            self._normalize_multi_locations(
                                storage_input=None,
                                allowed_locs_input=allowed_locs,
                                default_loc_input=default_loc
                            )
                            logger.info(f"Discovered Polaris allowedLocations for '{self.name}': {allowed_locs}")
                            return True
            except Exception as err:
                logger.debug(f"Polaris management discovery at '{endpoint}' failed: {err}")
                continue

        return False

    @property
    def allowed_locations(self) -> List[str]:
        return list(self._allowed_locations)

    @property
    def default_base_location(self) -> str:
        return self._default_base_location

    @property
    def storage(self) -> List[Dict[str, Any]]:
        return list(self._storage_list)

    def get_auth_headers(self) -> Dict[str, str]:
        """Returns the HTTP Authorization header with the Bearer token."""
        tok = self.token
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def _resolve_token_endpoint(self) -> str:
        if self._token_endpoint:
            return self._token_endpoint
        uri_clean = self._uri.rstrip("/")
        if "/api/catalog" in uri_clean:
            return f"{uri_clean}/v1/oauth/tokens"
        return f"{uri_clean}/api/catalog/v1/oauth/tokens"

    def _authenticate(self) -> str:
        """
        Executes Bearer Token authentication specifically tailored for Apache Polaris.
        Exchanges username/client_id and password/client_secret for an OAuth2 Bearer token
        via the encapsulated PolarisHttpClient.
        """
        if not self._username or not self._password:
            raise ValueError(f"PolarisCatalog '{self.name}' requires username and password for Bearer token authentication.")
        if not self._uri:
            raise ValueError(f"PolarisCatalog '{self.name}' requires a 'uri' endpoint for Bearer token authentication.")

        tok = self._http_client.refresh_token(force=True)
        self._bearer_token = tok
        self._token_expires_at = self._http_client.token_expires_at
        return tok

    @classmethod
    def fetch_bearer_token(
        cls,
        token_endpoint: str,
        client_id: str,
        client_secret: str,
        scope: str = "PRINCIPAL_ROLE:ALL",
        timeout: int = 15
    ) -> Dict[str, Any]:
        """
        Calls the Apache Polaris OAuth2 token endpoint with client credentials.
        Returns parsed token response dictionary.
        """
        return PolarisHttpClient.fetch_bearer_token(
            token_endpoint=token_endpoint,
            client_id=client_id,
            client_secret=client_secret,
            scope=scope,
            timeout=timeout
        )

    def _init_rest_catalog(self):
        """Initializes PyIceberg RestCatalog with Bearer Token, warehouse properties, and 401 auto-retry."""
        catalog_props = {
            "type": "rest",
            "uri": self._uri,
            "warehouse": self._warehouse,
            "scope": self._scope,
        }
        active_tok = self.token
        if active_tok:
            catalog_props["token"] = active_tok

        # Pass S3 object store properties to PyIceberg RestCatalog if configured or discovered
        storage_cfg = self._config.get("storage")
        s3_store = None
        if isinstance(storage_cfg, dict) and storage_cfg.get("type") == "s3":
            s3_store = get_storage(storage_cfg.get("scope") or storage_cfg.get("location") or "s3://")
        elif self._default_base_location and self._default_base_location.startswith("s3://"):
            s3_store = get_storage(self._default_base_location)
        elif self._allowed_locations:
            for al in self._allowed_locations:
                if al.startswith("s3://"):
                    s3_store = get_storage(al)
                    break

        if s3_store and s3_store.storage_type == "s3":
            if s3_store.endpoint_url:
                catalog_props["s3.endpoint"] = s3_store.endpoint_url
            if s3_store.access_key_id:
                catalog_props["s3.access-key-id"] = s3_store.access_key_id
            if s3_store.secret_access_key:
                catalog_props["s3.secret-access-key"] = s3_store.secret_access_key
            if s3_store.region:
                catalog_props["s3.region"] = s3_store.region
            if s3_store.url_style == "path":
                catalog_props["s3.path-style-access"] = "true"
            if s3_store.use_ssl is not None:
                catalog_props["s3.ssl.enabled"] = "true" if s3_store.use_ssl else "false"
        elif isinstance(storage_cfg, dict) and storage_cfg.get("type") == "s3":
            endpoint = storage_cfg.get("endpoint") or storage_cfg.get("endpoint_url")
            if endpoint:
                catalog_props["s3.endpoint"] = endpoint
            if storage_cfg.get("access_key_id"):
                catalog_props["s3.access-key-id"] = storage_cfg["access_key_id"]
            if storage_cfg.get("secret_access_key"):
                catalog_props["s3.secret-access-key"] = storage_cfg["secret_access_key"]
            if storage_cfg.get("region"):
                catalog_props["s3.region"] = storage_cfg["region"]
            url_style = storage_cfg.get("url_style", "path")
            if url_style == "path":
                catalog_props["s3.path-style-access"] = "true"
            if "use_ssl" in storage_cfg:
                catalog_props["s3.ssl.enabled"] = "true" if storage_cfg["use_ssl"] else "false"

        for k, v in self._config.items():
            if k not in (
                "type", "name", "storage", "allowed_locations", "allowed-locations",
                "allowed_storage_locations", "default_base_location", "default-base-location",
                "username", "password", "client_id", "client_secret", "uri", "warehouse", "scope"
            ):
                catalog_props[k] = v

        return PolarisRestCatalog(self._warehouse, http_client=self._http_client, **catalog_props)

    def _normalize_location_uri(self, loc: str) -> str:
        loc_clean = str(loc).strip()
        if loc_clean.startswith("s3://") or loc_clean.startswith("file://"):
            return loc_clean
        if loc_clean.startswith("/"):
            return f"file://{loc_clean}"
        return f"file://{os.path.abspath(loc_clean)}"

    def _normalize_multi_locations(
        self,
        storage_input: Optional[Union[List[Any], Dict[str, Any]]],
        allowed_locs_input: Optional[List[str]],
        default_loc_input: Optional[str]
    ) -> None:
        """
        Parses and standardizes multi-location storage definitions (HDD, SSD, S3).
        """
        self._storage_map = {}
        self._storage_list = []
        self._allowed_locations = []
        parsed_entries: List[Dict[str, Any]] = []

        if isinstance(storage_input, dict):
            s_type = storage_input.get("type", "filesystem")
            if "locations" in storage_input and isinstance(storage_input["locations"], list):
                for loc in storage_input["locations"]:
                    loc_str = str(loc)
                    clean_path = loc_str.replace("file://", "").rstrip("/")
                    alias = os.path.basename(clean_path) or "storage"
                    parsed_entries.append({"name": alias, "type": s_type, "location": loc_str, "config": storage_input})
            elif "location" in storage_input:
                loc = storage_input.get("location")
                clean_path = str(loc).replace("file://", "").rstrip("/")
                alias = storage_input.get("name") or os.path.basename(clean_path) or "storage"
                parsed_entries.append({"name": alias, "type": s_type, "location": loc, "config": storage_input})
            elif s_type == "s3":
                loc = storage_input.get("scope") or storage_input.get("location") or "s3://warehouse"
                alias = storage_input.get("name") or (str(loc).replace("s3://", "").split("/")[0] if str(loc).startswith("s3://") else "s3")
                parsed_entries.append({"name": alias, "type": s_type, "location": loc, "config": storage_input})
            elif "type" in storage_input and isinstance(storage_input["type"], str):
                loc = storage_input.get("scope") or storage_input.get("location") or "./data"
                alias = storage_input.get("name") or "storage"
                parsed_entries.append({"name": alias, "type": s_type, "location": loc, "config": storage_input})
            else:
                for key, val in storage_input.items():
                    alias = str(key).lower().strip()
                    if isinstance(val, dict):
                        loc = val.get("scope") or val.get("location", f"./data/{alias}")
                        c_type = val.get("type", "s3" if str(loc).startswith("s3://") else "filesystem")
                    elif isinstance(val, str):
                        loc = val
                        c_type = "s3" if loc.startswith("s3://") else "filesystem"
                    else:
                        continue
                    parsed_entries.append({"name": alias, "type": c_type, "location": loc})
        elif isinstance(storage_input, list):
            for idx, item in enumerate(storage_input):
                if isinstance(item, dict):
                    alias = str(item.get("name", f"loc_{idx}")).lower().strip()
                    loc = item.get("location", f"./data/{alias}")
                    c_type = item.get("type", "s3" if str(loc).startswith("s3://") else "filesystem")
                    parsed_entries.append({"name": alias, "type": c_type, "location": loc})
                elif isinstance(item, str):
                    alias = f"loc_{idx}"
                    c_type = "s3" if item.startswith("s3://") else "filesystem"
                    parsed_entries.append({"name": alias, "type": c_type, "location": item})

        # Process each entry
        allowed_set = set()
        for entry in parsed_entries:
            norm_uri = self._normalize_location_uri(entry["location"])
            std_entry = {
                "name": entry["name"],
                "type": entry["type"],
                "location": norm_uri
            }
            self._storage_list.append(std_entry)
            self._storage_map[entry["name"]] = std_entry
            clean_path = norm_uri.replace("file://", "").strip()
            self._storage_map[clean_path] = std_entry
            allowed_set.add(norm_uri)

        # Merge explicit allowed_locations if provided
        if allowed_locs_input and isinstance(allowed_locs_input, list):
            for loc in allowed_locs_input:
                if isinstance(loc, str) and loc.strip():
                    norm_loc = self._normalize_location_uri(loc)
                    allowed_set.add(norm_loc)
                    clean_loc = norm_loc.replace("file://", "").strip()
                    if norm_loc not in self._storage_map and clean_loc not in self._storage_map:
                        alias = os.path.basename(clean_loc.rstrip("/")) or "storage"
                        s_type = "s3" if norm_loc.startswith("s3://") else "filesystem"
                        extra_entry = {"name": alias, "type": s_type, "location": norm_loc}
                        self._storage_list.append(extra_entry)
                        self._storage_map[alias] = extra_entry
                        self._storage_map[clean_loc] = extra_entry

        self._allowed_locations = sorted(list(allowed_set))

        # Default fallback if empty
        if not self._storage_list:
            default_entry = {
                "name": "default",
                "type": "filesystem",
                "location": f"file://{os.path.abspath('./data')}"
            }
            self._storage_list.append(default_entry)
            self._storage_map["default"] = default_entry
            self._allowed_locations.append(default_entry["location"])

        # Determine default base location
        if default_loc_input:
            if default_loc_input.lower().strip() in self._storage_map:
                self._default_base_location = self._storage_map[default_loc_input.lower().strip()]["location"]
            else:
                self._default_base_location = self._normalize_location_uri(default_loc_input)
        else:
            self._default_base_location = self._storage_list[0]["location"]

    def list_storage_locations(self) -> List[str]:
        """Lists all allowed storage paths (stripped file:// prefix for local, s3:// retained)."""
        locs = []
        seen = set()
        for cfg in self.storage:
            loc = cfg.get("location", "")
            clean = loc.replace("file://", "").strip() if loc.startswith("file://") else loc.strip()
            if clean and clean not in seen:
                seen.add(clean)
                locs.append(clean)
        for allowed in self._allowed_locations:
            clean = allowed.replace("file://", "").strip() if allowed.startswith("file://") else allowed.strip()
            if clean and clean not in seen:
                seen.add(clean)
                locs.append(clean)
        return locs

    def is_location_allowed(self, location: str) -> bool:
        """Verifies whether a target storage path is within the Polaris allowed locations."""
        if not self._allowed_locations:
            return True
        norm_loc = self._normalize_location_uri(location)
        clean_loc = norm_loc.replace("file://", "").rstrip("/")
        for allowed in self._allowed_locations:
            norm_allowed = self._normalize_location_uri(allowed)
            clean_allowed = norm_allowed.replace("file://", "").rstrip("/")
            if norm_loc == norm_allowed or norm_loc.startswith(norm_allowed.rstrip("/") + "/"):
                return True
            if clean_loc == clean_allowed or clean_loc.startswith(clean_allowed + "/"):
                return True
        return False

    def resolve_storage_location(self, target: Optional[str] = None) -> str:
        """
        Resolves a storage alias (e.g. 'hdd', 'ssd', 's3') or URI path into
        a standardized storage location URI, validating against allowed locations.
        """
        if not target:
            return self._default_base_location

        target_clean = target.strip()
        target_lower = target_clean.lower()

        if target_lower == self.name.lower():
            return self._default_base_location

        if target_lower in self._storage_map:
            return self._storage_map[target_lower]["location"]

        norm_uri = self._normalize_location_uri(target_clean)
        if not self.is_location_allowed(norm_uri):
            raise ValueError(
                f"Storage location '{target}' is not permitted under Polaris allowed locations: {self.allowed_locations}"
            )
        return norm_uri

    def get_table_location(
        self,
        identifier: str,
        storage_alias: Optional[str] = None,
        base_location: Optional[str] = None
    ) -> Tuple[str, str]:
        """
        Computes table metadata location URI and data write path URI for a table
        under the specified storage tier (e.g. HDD, SSD, S3).
        """
        target = base_location or storage_alias
        base_uri = self.resolve_storage_location(target)

        parts = [p.strip() for p in identifier.split(".") if p.strip()]
        tbl_name = parts[-1] if parts else "table"
        sch_name = parts[-2] if len(parts) >= 2 else "public"
        db_name = parts[-3] if len(parts) >= 3 else "default"

        table_meta_uri = f"{base_uri.rstrip('/')}/{db_name}/{sch_name}/{tbl_name}"
        data_write_uri = f"{table_meta_uri}/data"
        return table_meta_uri, data_write_uri

    def create_table(
        self,
        identifier: str,
        schema,
        location: Optional[str] = None,
        storage_alias: Optional[str] = None,
        properties: Optional[Dict[str, str]] = None
    ) -> IcebergTable:
        """
        Creates an Iceberg table in Polaris, dynamically routing metadata and data
        across allowed storage paths (HDD, SSD, S3).
        Strips catalog prefix from 4-tier naming and auto-creates hierarchical parent namespaces.
        """
        if not self._catalog:
            try:
                self.connect()
            except Exception as e:
                logger.warning(f"Failed to auto-reconnect Polaris catalog '{self.name}': {e}")
        if not self._catalog:
            raise ConnectionError(
                f"Polaris catalog '{self.name}' underlying REST catalog is not connected: "
                f"{self._connection_error or 'initialization error'}"
            )

        props = dict(properties or {})

        if location and location.startswith("file://s3://"):
            location = location[7:]
        if props.get("write.data.path") and str(props["write.data.path"]).startswith("file://s3://"):
            props["write.data.path"] = str(props["write.data.path"])[7:]

        parts = [p.strip() for p in identifier.split(".") if p.strip()]
        if len(parts) >= 4 and parts[0].lower() in (self.name, "excalake", "excaflake"):
            parts = parts[1:]
        clean_identifier = ".".join(parts)

        # Symmetrically ensure parent namespaces exist in Polaris before creating table
        if len(parts) >= 2:
            ns_tuple = tuple(parts[:-1])
            self.create_namespace(ns_tuple)

        if not location or location.lower().strip() in self._storage_map:
            alias = location if (location and location.lower().strip() in self._storage_map) else storage_alias
            table_loc, data_path = self.get_table_location(clean_identifier, storage_alias=alias)
            location = table_loc
            if "write.data.path" not in props:
                props["write.data.path"] = data_path
        else:
            if not self.is_location_allowed(location):
                raise ValueError(
                    f"Table location '{location}' is not permitted under Polaris allowed locations: {self.allowed_locations}"
                )
            if not location.startswith("file://") and not location.startswith("s3://"):
                location = f"file://{location}"
            clean_loc_path = location.replace("file://", "").rstrip("/")
            if clean_loc_path in [al.replace("file://", "").rstrip("/") for al in self._allowed_locations]:
                table_loc, data_path = self.get_table_location(clean_identifier, base_location=location)
                location = table_loc
                if "write.data.path" not in props:
                    props["write.data.path"] = data_path
            else:
                if "write.data.path" not in props:
                    props["write.data.path"] = f"{location.rstrip('/')}/data"

        raw_table = self._catalog.create_table(clean_identifier, schema=schema, location=location, properties=props)
        # Symmetrically ensure directory write permissions for host processes and container
        clean_path = location.replace("file://", "")
        if not clean_path.startswith("s3://") and os.path.exists(clean_path):
            ensure_directory_permissions(clean_path)
        return PyIcebergTable(raw_table)

    def load_table(self, identifier: Union[str, Tuple[str, ...], List[str]]) -> IcebergTable:
        """
        Loads an Iceberg table from Polaris REST catalog.
        Strips catalog prefix from 4-tier naming so that only database.schema.table
        is passed to Polaris REST catalog. Translates RESTError / NoSuchNamespaceError
        to standard NoSuchTableError so callers can reliably detect missing tables.
        """
        if not self._catalog:
            try:
                self.connect()
            except Exception as e:
                logger.warning(f"Failed to auto-reconnect Polaris catalog '{self.name}': {e}")
        if not self._catalog:
            raise ConnectionError(
                f"Polaris catalog '{self.name}' underlying REST catalog is not connected: "
                f"{self._connection_error or 'initialization error'}"
            )

        if isinstance(identifier, (tuple, list)):
            identifier_str = ".".join(identifier)
        else:
            identifier_str = identifier

        parts = [p.strip() for p in identifier_str.split(".") if p.strip()]
        if len(parts) >= 4 and parts[0].lower() in (self.name, "excalake", "excaflake"):
            clean_parts = parts[1:]
        else:
            clean_parts = parts

        clean_id = ".".join(clean_parts)
        candidates = [clean_id, tuple(clean_parts)]

        for cand in candidates:
            try:
                raw_table = self._catalog.load_table(cand)
                return PyIcebergTable(raw_table)
            except (NoSuchTableError, NoSuchNamespaceError):
                pass
            except RESTError as rest_err:
                err_str = f"{rest_err} {repr(rest_err)}"
                cause = getattr(rest_err, "__cause__", None)
                status_code = getattr(getattr(cause, "response", None), "status_code", None)
                if status_code == 404 or any(k in err_str for k in ("NoSuchNamespace", "NoSuchTable", "404", "Not Found")):
                    pass
                else:
                    raise rest_err
            except Exception as e:
                err_str = f"{e} {repr(e)}"
                cause = getattr(e, "__cause__", None)
                status_code = getattr(getattr(cause, "response", None), "status_code", None)
                if status_code == 404 or any(k in err_str for k in ("NoSuchNamespace", "NoSuchTable", "404", "Not Found")):
                    pass
                else:
                    raise e

        raise NoSuchTableError(f"Table '{identifier_str}' not found in Polaris catalog '{self.name}'.")

    def create_namespace(self, namespace: Union[str, Tuple[str, ...]], properties: Optional[Dict[str, str]] = None) -> None:
        """
        Creates hierarchical namespaces in Polaris, ensuring parent namespaces exist first
        and providing explicit compliant location properties (e.g. file:///data/iceberg/hdd/default).
        """
        if not self._catalog:
            return

        if isinstance(namespace, str):
            parts = tuple(p.strip() for p in namespace.split(".") if p.strip())
        else:
            parts = tuple(namespace)

        if len(parts) >= 3 and parts[0].lower() in (self.name, "excalake", "excaflake"):
            parts = parts[1:]

        base_uri = self._default_base_location or "file:///data/iceberg/hdd"
        if not base_uri.startswith("file://") and not base_uri.startswith("s3://"):
            base_uri = f"file://{base_uri}"

        current = ()
        for part in parts:
            current = current + (part,)
            ns_path = "/".join(current)
            ns_location = f"{base_uri.rstrip('/')}/{ns_path}"
            ns_props = dict(properties or {})
            if "location" not in ns_props:
                ns_props["location"] = ns_location

            try:
                self._catalog.create_namespace(current, properties=ns_props)
            except NamespaceAlreadyExistsError:
                pass
            except RESTError as re:
                err_str = str(re)
                if "AlreadyExists" in err_str or "already exists" in err_str or "409" in err_str:
                    pass
                else:
                    logger.warning(f"Polaris create_namespace({current}) warning: {re}")
            except Exception as e:
                err_str = str(e)
                if "AlreadyExists" in err_str or "already exists" in err_str or "409" in err_str:
                    pass
                else:
                    logger.warning(f"Polaris create_namespace({current}) error: {e}")

    def drop_table(self, *args, **kwargs) -> None:
        """
        Drops a table from Polaris catalog.
        Symmetrically supports multiple signatures:
        - drop_table(identifier, purge=False)
        - drop_table(database, schema, table)
        - drop_table(conn, database, schema, table)
        Strips catalog prefix from 4-tier naming so that only database.schema.table
        is passed to Polaris REST catalog.
        """
        if not self._catalog:
            return

        purge = kwargs.get("purge_requested", kwargs.get("purge", False))

        if len(args) == 1:
            raw_id = args[0]
            if isinstance(raw_id, (list, tuple)):
                parts = [str(p).strip() for p in raw_id if str(p).strip()]
            else:
                parts = [p.strip() for p in str(raw_id).split(".") if p.strip()]
        elif len(args) == 3:
            parts = [str(args[0]).strip(), str(args[1]).strip(), str(args[2]).strip()]
        elif len(args) >= 4:
            parts = [str(args[1]).strip(), str(args[2]).strip(), str(args[3]).strip()]
        else:
            return

        # Strip catalog prefix if present (e.g. excalake.default.public.products -> default.public.products)
        if len(parts) >= 4 and parts[0].lower() in (self.name, "excalake", "excaflake"):
            parts = parts[1:]

        clean_tuple = tuple(parts)
        clean_identifier = ".".join(parts)
        candidates = [clean_tuple, clean_identifier]

        for cand in candidates:
            try:
                try:
                    self._catalog.drop_table(cand, purge_requested=purge)
                except TypeError:
                    self._catalog.drop_table(cand)
                logger.info(f"Successfully dropped table '{clean_identifier}' from Polaris catalog '{self.name}'.")
                return
            except Exception as e:
                err_str = str(e)
                # If Polaris forbids purgeRequested=true (DROP_WITH_PURGE_ENABLED disabled on server), fallback to purge_requested=False
                if purge and any(k in err_str for k in ("DROP_WITH_PURGE_ENABLED", "drop-with-purge", "Forbidden", "403")):
                    try:
                        try:
                            self._catalog.drop_table(cand, purge_requested=False)
                        except TypeError:
                            self._catalog.drop_table(cand)
                        logger.info(f"Successfully dropped table '{clean_identifier}' from Polaris catalog '{self.name}' with purge_requested=False fallback.")
                        return
                    except Exception:
                        pass

    def list_namespaces(self, parent: Optional[Tuple[str, ...]] = None) -> List[Tuple[str, ...]]:
        if not self._catalog:
            return []
        if parent:
            if len(parent) >= 1 and parent[0].lower() in (self.name, "excalake", "excaflake"):
                parent = parent[1:]
        try:
            return self._catalog.list_namespaces(parent) if parent else self._catalog.list_namespaces()
        except Exception:
            return []

    def list_tables_by_namespace(self, namespace: Tuple[str, ...]) -> List[Tuple[str, ...]]:
        if not self._catalog:
            return []
        parts = tuple(namespace)
        if len(parts) >= 3 and parts[0].lower() in (self.name, "excalake", "excaflake"):
            parts = parts[1:]
        try:
            return self._catalog.list_tables(parts)
        except Exception:
            return []

    def list_tables(self, *args, **kwargs) -> List[Any]:
        """
        Symmetrically supports both Catalog contract (conn, database, schema)
        and PyIceberg convention list_tables(namespace_tuple).
        """
        if len(args) == 1:
            ns = args[0]
            if isinstance(ns, tuple):
                return self.list_tables_by_namespace(ns)
            elif isinstance(ns, str):
                parts = tuple(ns.split("."))
                return self.list_tables_by_namespace(parts)
        elif len(args) == 2:
            database, schema = args
            db_clean = database.lower().strip()
            sch_clean = schema.lower().strip()
            try:
                tbls = self.list_tables_by_namespace((db_clean, sch_clean))
                return sorted([t[-1] for t in tbls])
            except Exception:
                return []
        elif len(args) >= 3:
            conn, database, schema = args[:3]
            db_clean = database.lower().strip()
            sch_clean = schema.lower().strip()
            try:
                tbls = self.list_tables_by_namespace((db_clean, sch_clean))
                return sorted([t[-1] for t in tbls])
            except Exception:
                return []
        return []

    def append_data(
        self,
        table: Union[str, IcebergTable],
        arrow_table,
        storage_location: Optional[str] = None,
        snapshot_properties: Optional[Dict[str, str]] = None
    ) -> None:
        """
        Appends data to an Iceberg table with multi-location storage routing support.
        Routes write.data.path to the chosen storage path (HDD, SSD, S3) before appending.
        """
        table_obj = self.load_table(table) if isinstance(table, str) else table

        if storage_location:
            resolved_loc = self.resolve_storage_location(storage_location)
            parts = table_obj.name() if hasattr(table_obj, "name") else ["default", "public", "table"]
            tbl_name = parts[-1]
            sch_name = parts[-2] if len(parts) >= 2 else "public"
            db_name = parts[-3] if len(parts) >= 3 else "default"
            target_data_path = f"{resolved_loc.rstrip('/')}/{db_name}/{sch_name}/{tbl_name}/data"

            tx = table_obj.transaction()
            tx.set_properties({"write.data.path": target_data_path})
            table_obj = tx.commit_transaction()

        table_obj.append(arrow_table, snapshot_properties=snapshot_properties)

    @classmethod
    def from_config(cls, name: str, config: Dict[str, Any]) -> "PolarisCatalog":
        """
        Convenience factory to initialize a PolarisCatalog from an EXCALAKE_CATALOG_CONFIG config block.
        """
        return cls(name=name, config=config)


def create_iceberg_catalog(name: str = "excalake") -> IcebergCatalog:
    """
    Symmetrically instantiates and returns the default SQLite PyIceberg catalog wrapper.
    """
    os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
    global_catalog_config = {
        "type": "sql",
        "uri": f"sqlite:///{metadata_db_path}?timeout=30",
        "warehouse": default_warehouse_location
    }
    raw_cat = load_catalog(name, **global_catalog_config)
    return PyIcebergCatalog(raw_cat, name=name, storage={})


class CatalogRegistry:
    """
    Symmetrically manages multiple active catalogs (PostgreSQL, MySQL, Iceberg) by name.
    Pre-loads and caches all multi-catalog definitions configured under EXCALAKE_CATALOG_CONFIG.
    """
    def __init__(self):
        self._catalogs: Dict[str, Catalog] = {}
        self.explicit_catalogs: List[str] = []
        # Symmetrically parse and register all predefined Iceberg catalogs from EXCALAKE_CATALOG_CONFIG on startup!
        self._initialize_predefined_catalogs()

    def register_catalog(self, name: str, catalog: Catalog) -> None:
        self._catalogs[name.lower().strip()] = catalog

    def _initialize_predefined_catalogs(self) -> None:
        config_env = os.environ.get("EXCALAKE_CATALOG") or os.environ.get("EXCALAKE_CATALOG_CONFIG")
        if not config_env and os.path.exists("catalog.cfg"):
            config_env = "catalog.cfg"
        elif not config_env and os.path.exists(os.path.join(COMPUTE_DIR, "catalog.cfg")):
            config_env = os.path.join(COMPUTE_DIR, "catalog.cfg")

        parsed_config = None

        if config_env and config_env.strip():
            clean_str = config_env.strip()
            # If provided as inline JSON string (e.g. in test fixtures or env):
            if clean_str.startswith("{") or clean_str.startswith("["):
                try:
                    parsed_config = json.loads(clean_str)
                except Exception as json_err:
                    logger.error(f"Failed to parse EXCALAKE_CATALOG inline JSON: {json_err}. Initializing default 'excalake' SQLite catalog instead.")
                    parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}
            else:
                # Provided as file path (e.g. catalog.cfg)
                if not os.path.exists(clean_str):
                    logger.error(
                        f"EXCALAKE_CATALOG configuration file not found: '{clean_str}'. "
                        f"Initializing default 'excalake' SQLite catalog instead."
                    )
                    parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}
                elif not os.path.isfile(clean_str):
                    logger.error(
                        f"EXCALAKE_CATALOG configuration path is not a file: '{clean_str}'. "
                        f"Initializing default 'excalake' SQLite catalog instead."
                    )
                    parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}
                else:
                    try:
                        with open(clean_str, "r", encoding="utf-8") as f:
                            parsed_config = json.load(f)
                    except json.JSONDecodeError as json_err:
                        logger.error(
                            f"Failed to parse EXCALAKE_CATALOG JSON file '{clean_str}': {json_err}. "
                            f"Initializing default 'excalake' SQLite catalog instead."
                        )
                        parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}
                    except Exception as file_err:
                        logger.error(
                            f"Error reading EXCALAKE_CATALOG file '{clean_str}': {file_err}. "
                            f"Initializing default 'excalake' SQLite catalog instead."
                        )
                        parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}
        else:
            # Symmetrically fallback to default single PyIceberg catalog configuration
            parsed_config = {"name": "excalake", "type": "pyiceberg", "config": {}}

        # Recursively expand environment variables like ${S3_SW_ACCESS_KEY} or $VAR
        def expand_env_vars(obj: Any) -> Any:
            if isinstance(obj, str):
                import re
                return re.sub(
                    r"\$\{([A-Za-z0-9_]+)\}|\$([A-Za-z0-9_]+)",
                    lambda m: os.environ.get(m.group(1) or m.group(2), m.group(0)),
                    obj
                )
            elif isinstance(obj, dict):
                return {k: expand_env_vars(v) for k, v in obj.items()}
            elif isinstance(obj, list):
                return [expand_env_vars(item) for item in obj]
            return obj

        parsed_config = expand_env_vars(parsed_config)

        # 1. Process top-level storages block (generic S3 object stores)
        raw_storages = parsed_config.get("storages", []) if isinstance(parsed_config, dict) else []
        for s_def in raw_storages:
            if not isinstance(s_def, dict):
                continue
            s_type = str(s_def.get("type", "")).lower().strip()
            if s_type == "s3":
                prefixes = s_def.get("prefixes")
                if not prefixes:
                    if s_def.get("scope"):
                        prefixes = [s_def["scope"]]
                    elif s_def.get("prefix"):
                        prefixes = [s_def["prefix"]]
                    elif s_def.get("bucket"):
                        prefixes = [f"s3://{s_def['bucket']}"]
                    else:
                        prefixes = ["s3://warehouse"]

                for pfx in prefixes:
                    single_storage_cfg = dict(s_def)
                    single_storage_cfg["scope"] = pfx
                    clean_name = pfx.replace("s3://", "").replace("/", "_").replace("-", "_").strip("_")
                    sec_name = f"s3_{clean_name}"
                    try:
                        from storage import register_s3_storage, generate_duckdb_s3_secret_sql
                        register_s3_storage(single_storage_cfg, catalog_name=clean_name)
                        secret_sql = generate_duckdb_s3_secret_sql(single_storage_cfg, secret_name=sec_name)
                        if secret_sql:
                            from state import db_instance
                            db_instance.execute(secret_sql)
                            logger.info(f"Dynamically generated and executed DuckDB CREATE TEMPORARY SECRET for S3 prefix '{pfx}'.")
                    except Exception as s3_err:
                        logger.warning(f"Failed to register storage for S3 prefix '{pfx}': {s3_err}")

        # 2. Process catalogs block
        if isinstance(parsed_config, dict) and "catalogs" in parsed_config:
            catalog_list = parsed_config["catalogs"]
        elif isinstance(parsed_config, list):
            catalog_list = parsed_config
        elif isinstance(parsed_config, dict):
            catalog_list = [parsed_config]
        else:
            logger.warning("EXCALAKE_CATALOG JSON configuration must be a dictionary or a list of dictionaries. Falling back.")
            catalog_list = [{"name": "excalake", "type": "pyiceberg", "config": {}}]
            
        for cat_def in catalog_list:
            if not isinstance(cat_def, dict):
                continue
            cat_type = cat_def.get("type", "pyiceberg").lower().strip()
            cat_config = cat_def.get("config", {})

            # Parse and register S3 storage configuration inside catalog if present (backward-compatibility)
            storage_raw = cat_config.get("storage")
            s3_configs = []
            if isinstance(storage_raw, dict):
                if str(storage_raw.get("type", "")).lower() == "s3":
                    s3_configs.append(storage_raw)
            elif isinstance(storage_raw, list):
                for item in storage_raw:
                    if isinstance(item, dict) and str(item.get("type", "")).lower() == "s3":
                        s3_configs.append(item)

            for s3_item in s3_configs:
                try:
                    from storage import register_s3_storage, generate_duckdb_s3_secret_sql
                    s_name = cat_def.get("name", "storage").lower().strip()
                    register_s3_storage(s3_item, catalog_name=s_name)
                    secret_sql = generate_duckdb_s3_secret_sql(s3_item, secret_name=f"s3_{s_name}")
                    if secret_sql:
                        from state import db_instance
                        db_instance.execute(secret_sql)
                        logger.info(f"Dynamically generated and executed DuckDB CREATE TEMPORARY SECRET for catalog '{s_name}'.")
                except Exception as s3_err:
                    logger.warning(f"Failed to configure S3 storage secret: {s3_err}")

            if cat_type == "polaris":
                # Check for warehouses list in new schema format
                warehouses = cat_config.get("warehouses")
                if isinstance(warehouses, list) and warehouses:
                    for wh in warehouses:
                        wh_clean = str(wh).lower().strip()
                        cfg_copy = dict(cat_config)
                        cfg_copy["warehouse"] = wh_clean
                        try:
                            cat_instance = PolarisCatalog.from_config(name=wh_clean, config=cfg_copy)
                            if cat_instance.is_connected:
                                self.explicit_catalogs.append(wh_clean)
                                self.register_catalog(wh_clean, cat_instance)
                                if wh_clean == "excalake":
                                    self.register_catalog("excaflake", cat_instance)
                            else:
                                logger.info(f"Skipping Polaris catalog warehouse '{wh_clean}': not found in Polaris.")
                        except Exception as init_err:
                            logger.error(f"Failed to initialize Polaris catalog warehouse '{wh_clean}': {init_err}")
                elif cat_def.get("name") and cat_def.get("name") != "polaris":
                    cat_name = cat_def.get("name").lower().strip()
                    try:
                        self.explicit_catalogs.append(cat_name)
                        cat_instance = PolarisCatalog.from_config(name=cat_name, config=cat_config)
                        self.register_catalog(cat_name, cat_instance)
                        if cat_name == "excalake":
                            self.register_catalog("excaflake", cat_instance)
                    except Exception as init_err:
                        logger.error(f"Failed to initialize Polaris catalog '{cat_name}': {init_err}")
                else:
                    # Dynamically discover all existing catalogs defined in Polaris
                    discovered_catalogs = []
                    polaris_uri = cat_config.get("uri")
                    if polaris_uri:
                        try:
                            temp_cat = PolarisCatalog.from_config(name="temp", config=cat_config)
                            if temp_cat.token:
                                base_url = polaris_uri.split("/api/catalog")[0].rstrip("/")
                                req = urllib.request.Request(
                                    f"{base_url}/api/management/v1/catalogs",
                                    headers={"Authorization": f"Bearer {temp_cat.token}", "Accept": "application/json"}
                                )
                                with urllib.request.urlopen(req, timeout=5) as resp:
                                    data = json.loads(resp.read().decode())
                                    discovered_catalogs = [c.get("name") for c in data.get("catalogs", []) if c.get("name")]
                        except Exception:
                            pass

                    if not discovered_catalogs:
                        fallback_name = cat_def.get("name") or cat_config.get("warehouse") or "polaris"
                        discovered_catalogs = [fallback_name]

                    for wh_name in discovered_catalogs:
                        wh_clean = str(wh_name).lower().strip()
                        cfg_copy = dict(cat_config)
                        cfg_copy["warehouse"] = wh_clean
                        try:
                            cat_instance = PolarisCatalog.from_config(name=wh_clean, config=cfg_copy)
                            if cat_instance.is_connected:
                                self.explicit_catalogs.append(wh_clean)
                                self.register_catalog(wh_clean, cat_instance)
                                if wh_clean == "excalake":
                                    self.register_catalog("excaflake", cat_instance)
                            else:
                                logger.info(f"Skipping Polaris catalog '{wh_clean}': not found in Polaris.")
                        except Exception as init_err:
                            logger.error(f"Failed to initialize Polaris catalog '{wh_clean}': {init_err}")

            elif cat_type == "pyiceberg":
                cat_name = cat_def.get("name", "excalake").lower().strip()
                try:
                    self.explicit_catalogs.append(cat_name)
                    os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
                    storage_raw = cat_config.get("storage", [])
                    storage_config = []
                    
                    if isinstance(storage_raw, dict):
                        if "locations" in storage_raw:
                            s_type = storage_raw.get("type", "filesystem")
                            for loc in storage_raw["locations"]:
                                storage_config.append({"type": s_type, "location": loc})
                        elif "location" in storage_raw:
                            storage_config.append(storage_raw)
                        else:
                            storage_config = list(storage_raw.values())
                    elif isinstance(storage_raw, list):
                        for item in storage_raw:
                            if isinstance(item, dict):
                                if "locations" in item:
                                    s_type = item.get("type", "filesystem")
                                    for loc in item["locations"]:
                                        storage_config.append({"type": s_type, "location": loc})
                                else:
                                    storage_config.append(item)
                            elif isinstance(item, str):
                                storage_config.append({"type": "filesystem", "location": item})
                    
                    if storage_config:
                        first_storage = storage_config[0]
                        if isinstance(first_storage, str):
                            warehouse_uri = first_storage
                        else:
                            warehouse_uri = first_storage.get("location", default_warehouse_location)
                    else:
                        warehouse_uri = default_warehouse_location
                        
                    if warehouse_uri and not warehouse_uri.startswith("file://") and not warehouse_uri.startswith("s3://"):
                        warehouse_uri = f"file://{os.path.abspath(warehouse_uri)}"
                        
                    global_catalog_config = {
                        "type": "sql",
                        "uri": f"sqlite:///{metadata_db_path}?timeout=30",
                        "warehouse": warehouse_uri
                    }
                    raw_cat = load_catalog(cat_name, **global_catalog_config)
                    cat_instance = PyIcebergCatalog(raw_cat, name=cat_name, storage=storage_config)
                    self.register_catalog(cat_name, cat_instance)
                    
                    if cat_name == "excalake":
                        self.register_catalog("excaflake", cat_instance)
                except Exception as init_err:
                    logger.error(f"Failed to initialize PyIceberg catalog '{cat_name}': {init_err}")
            else:
                cat_name = cat_def.get("name", "unknown")
                logger.warning(f"Unsupported catalog type '{cat_type}' for catalog '{cat_name}' in EXCALAKE_CATALOG.")

        # Symmetrically guarantee "excalake" and "excaflake" are always registered to prevent any cold-start errors
        # Map them directly to a local pyiceberg catalog if available, else first explicitly configured catalog
        default_target = None
        for cat_name in self.explicit_catalogs:
            c = self._catalogs.get(cat_name)
            if c and getattr(c, "type", "") == "pyiceberg":
                default_target = c
                break
        if not default_target and self.explicit_catalogs:
            default_target = self._catalogs.get(self.explicit_catalogs[0])
        
        if "excalake" not in self._catalogs:
            if default_target:
                self.register_catalog("excalake", default_target)
            else:
                fallback_cat = create_iceberg_catalog("excalake")
                self.register_catalog("excalake", fallback_cat)
            
        if "excaflake" not in self._catalogs:
            self.register_catalog("excaflake", self._catalogs["excalake"])

    def get_catalog(self, name: str) -> Catalog:
        canonical_name = name.lower().strip()
        
        # 1. If catalog is registered explicitly, return it!
        if canonical_name in self._catalogs:
            return self._catalogs[canonical_name]
            
        # 2. Symmetrically check connection metadata index to automatically instantiate relational database catalogs on-demand!
        # This keeps the workspace incredibly clean, decoupled, and transparent!
        session_info = NAMESPACE_TO_SESSION.get(canonical_name)
        if session_info:
            from connectors import get_connector
            connector = get_connector(canonical_name)
            if connector:
                self.register_catalog(canonical_name, connector)
                return connector
                
        # 3. Fallback/Default lazy-load of the global PyIceberg catalog wrapper
        if canonical_name in ("excalake", "excaflake"):
            fallback_cat = create_iceberg_catalog("excalake")
            self.register_catalog("excaflake", fallback_cat)
            self.register_catalog("excalake", fallback_cat)
            return fallback_cat
            
        raise ValueError(f"Catalog '{name}' is not registered or found inside the CatalogRegistry.")

    def list_catalogs(self) -> List[str]:
        """Returns the list of registered catalog names."""
        return list(self._catalogs.keys())


# Instantiate singleton backward-compat wrappers
catalog_manager = CatalogRegistry()
global_catalog = catalog_manager.get_catalog("excaflake")
