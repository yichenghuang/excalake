import logging
from datetime import datetime
from typing import Optional, List, Dict, Any, Union
from pydantic import BaseModel, Field

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("compute")

class StatementRequest(BaseModel):
    statement: str
    namespace: Optional[str] = "local"
    database: Optional[str] = "raw"
    schema_name: Optional[str] = Field(default="public", alias="schema")

class S3Config(BaseModel):
    bucket: str
    endpoint_url: str
    access_key_id: str
    secret_access_key: str
    region: str = "us-east-1"

class OpenNamespaceRequest(BaseModel):
    type: str  # postgresql, mysql, sqlite, mock_db
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    user: Optional[str] = None
    password: Optional[str] = None
    database: str
    namespace: str

class CloseNamespaceRequest(BaseModel):
    session_token: str

# --- ETL Job Builder Schemas ---

class SourceProperties(BaseModel):
    host: Optional[str] = None
    port: Optional[int] = None
    database: Optional[str] = None
    schema_name: Optional[str] = Field(default="public", alias="schema")
    user: Optional[str] = None
    password: Optional[str] = None
    table_name: Optional[str] = None
    path: Optional[str] = None
    file_path: Optional[str] = None
    task_id: Optional[str] = None
    query_id: Optional[str] = None

class JobSource(BaseModel):
    type: str
    properties: SourceProperties

class TransformProperties(BaseModel):
    query: str

class JobTransform(BaseModel):
    type: str
    properties: TransformProperties

class JobTarget(BaseModel):
    type: str          # "parquet", "duckdb", or "csv"
    namespace: str     # e.g. "local", "s3"
    catalog: Optional[str] = "excalake" # Target catalog (defaults to excalake)
    database: str      # target database
    schema_name: Optional[str] = Field(default="public", alias="schema")  # target schema
    table_name: str    # e.g. "product"
    mode: str = "overwrite" # "overwrite" or "append"
    schema_policy: Optional[str] = "ignore" # "ignore" or "expand"
    incremental_column: Optional[str] = None
    user_filter_value: Optional[str] = None

class JobConfigPayload(BaseModel):
    name: str
    schedule: str = "manual"
    source: JobSource
    transform: Optional[JobTransform] = None
    target: JobTarget

class ColumnMetadata(BaseModel):
    name: str
    type: str

class TaskStatusResponse(BaseModel):
    task_id: str
    status: str
    result_table_name: str
    columns: List[ColumnMetadata] = []
    row_count: int = 0
    duration_ms: float = 0.0
    created_at: datetime
    completed_at: Optional[datetime] = None
    last_accessed_at: Optional[datetime] = None
    error: Optional[str] = None
    target_file: Optional[str] = None
    result_file_path: Optional[str] = None
    query_id: Optional[str] = None
