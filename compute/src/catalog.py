import logging
from abc import ABC, abstractmethod
from typing import List, Dict, Tuple, Any, Optional

logger = logging.getLogger("excalake.catalog")

class Catalog(ABC):
    """
    Unified abstract superclass representing any datastore Catalog (Relational or Iceberg).
    Defines universal Data Explorer metadata directories, attachment, and querying methods.
    """
    @property
    @abstractmethod
    def name(self) -> str:
        """Returns the unique identifier name of the Catalog."""
        ...

    @property
    @abstractmethod
    def type(self) -> str:
        """Returns the technology type of the Catalog (e.g., 'postgresql', 'pyiceberg')."""
        ...

    @property
    @abstractmethod
    def storage(self) -> List[Dict[str, Any]]:
        """Returns the list of allowed storage configuration dictionaries owned by this Catalog."""
        ...

    @abstractmethod
    def list_storage_locations(self) -> List[str]:
        """Lists all allowed storage location path strings owned by this Catalog."""
        ...

    @abstractmethod
    def get_table_source(self, conn, table_spec: str, database: Optional[str] = None, schema: Optional[str] = None) -> str:
        """
        Symmetrically resolves the requested table identifier (supporting unnested or multi-part names),
        registers or loads the table representation inside the DuckDB session, and returns
        the registered table/view reference name that can be queried natively in SQL.
        """
        ...

    @abstractmethod
    def attach(self, conn, db_name: Optional[str] = None) -> str:
        """
        Attaches the database or catalog to the active DuckDB connection.
        Returns the attached alias name under which it was registered.
        """
        ...

    @abstractmethod
    def list_databases(self, conn) -> List[str]:
        """Lists all databases available under this Catalog."""
        ...

    @abstractmethod
    def list_schemas(self, conn, database: str) -> List[str]:
        """Lists all schemas available under the given database inside this Catalog."""
        ...

    @abstractmethod
    def list_tables(self, conn, database: str, schema: str) -> List[str]:
        """Lists all table names available under the given database and schema inside this Catalog."""
        ...

    @abstractmethod
    def describe_table(self, conn, database: str, schema: str, table: str) -> List[Tuple[str, str, bool]]:
        """Describes column names, types, and nullabilities for the target table."""
        ...

    @abstractmethod
    def fetch_sample_data(self, conn, database: str, schema: str, table: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Streams preview sample rows for the target table, serialized cleanly."""
        ...

    @abstractmethod
    def drop_table(self, conn, database: str, schema: str, table: str) -> None:
        """Drops/deletes the target table from this Catalog."""
        ...
