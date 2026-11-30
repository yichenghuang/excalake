import os
import json
import threading
import anyio
import duckdb
import pyarrow as pa
from typing import Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor
from cachetools import TTLCache

tasks_lock = threading.Lock()
ALL_TASKS: Dict[str, Dict[str, Any]] = {}
ACTIVE_CONNECTIONS: Dict[str, Any] = {}

class ThreadSafeSessionCache:
    def __init__(self, maxsize=100, ttl=900):
        # Use a standard python dictionary to eliminate any TTL/timer-based automatic connection expirations
        self.cache = {}
        self.lock = threading.Lock()

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            return self.cache.get(key)

    def set(self, key: str, value: Dict[str, Any]) -> None:
        with self.lock:
            self.cache[key] = value

    def pop(self, key: str, default: Any = None) -> Any:
        with self.lock:
            return self.cache.pop(key, default)

    def __contains__(self, key: str) -> bool:
        with self.lock:
            return key in self.cache

# Initialize global Layer 2 database credentials session repository with 15 minutes TTL
SESSION_CACHE = ThreadSafeSessionCache(maxsize=100, ttl=900)

# Thread-safe mapping of external non-Iceberg namespace names (like 'pg') to session credentials
NAMESPACE_TO_SESSION: Dict[str, Dict[str, Any]] = {}

# Aliases/back-compat for ws_routes.py
active_queries = ACTIVE_CONNECTIONS
session_lock = tasks_lock

# Programmatically compute the absolute path of the compute module directory
COMPUTE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def load_env_file(path: str):
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        
        current_key = None
        current_value_lines = []
        in_multiline = False
        
        for line in lines:
            line_str = line.strip()
            # Skip comments and empty lines if not in multiline
            if not in_multiline and (line_str.startswith("#") or not line_str):
                continue
                
            if not in_multiline:
                # Look for KEY=VALUE pattern
                if "=" in line:
                    parts = line.split("=", 1)
                    key = parts[0].strip()
                    val = parts[1].strip()
                    
                    # Check if val is starting a multiline/braced value (e.g. JSON starting with {)
                    if val.startswith("{") and not val.endswith("}"):
                        in_multiline = True
                        current_key = key
                        current_value_lines = [parts[1]]  # keep original whitespace of value part
                    else:
                        # Single line value, unquote if necessary
                        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                            val = val[1:-1]
                        if key not in os.environ:
                            os.environ[key] = val
                else:
                    # Not a valid key-value line
                    continue
            else:
                # In multiline mode, append line until we close the brace/quotes
                current_value_lines.append(line)
                # Check if this line ends the multiline JSON (e.g. ends with })
                if line_str == "}":
                    in_multiline = False
                    full_val = "".join(current_value_lines).strip()
                    if (full_val.startswith('"') and full_val.endswith('"')) or (full_val.startswith("'") and full_val.endswith("'")):
                        full_val = full_val[1:-1]
                    if current_key not in os.environ:
                        os.environ[current_key] = full_val
                    current_key = None
                    current_value_lines = []
                    
    except Exception as e:
        print(f"Warning: Failed to load .env file manually: {e}")

def load_bashrc_env():
    """
    Symmetrically loads environment variables exported in ~/.bashrc
    (e.g. S3_SW_ACCESS_KEY, S3_SW_SECRET_KEY, POLARIS_CLIENT_ID, POLARIS_CLIENT_SECRET)
    if not already present in os.environ.
    """
    bashrc_path = os.path.expanduser("~/.bashrc")
    if os.path.exists(bashrc_path):
        import re
        try:
            with open(bashrc_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("export "):
                        m = re.match(r"^export\s+([A-Za-z0-9_]+)=(?:[\"']?(.*?)[\"']?)$", line)
                        if m:
                            k, v = m.group(1), m.group(2)
                            if k not in os.environ:
                                os.environ[k] = v
        except Exception:
            pass

# Load environment files and user bashrc exports
load_env_file(os.path.join(COMPUTE_DIR, ".env"))
load_bashrc_env()

# Persistent global DuckDB database connector
db_instance = duckdb.connect(database=":memory:")

task_executor = ThreadPoolExecutor(max_workers=10)

# --- 1. Dynamic Path Calculation & Single Global Catalog Config ---
EXCALAKE_ROOT = os.environ.get("EXCALAKE_ROOT") or "."
EXCALAKE_ROOT_ABS = os.path.abspath(EXCALAKE_ROOT)

if COMPUTE_DIR != EXCALAKE_ROOT_ABS:
    load_env_file(os.path.join(EXCALAKE_ROOT_ABS, ".env"))

import sys
is_testing = "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST") is not None

if is_testing:
    metadata_db_path = os.path.join(EXCALAKE_ROOT_ABS, ".excalake", "metadata_tests.db")
    # Redirect default warehouse directory to tests sandbox
    warehouse_dir_path = os.path.join(EXCALAKE_ROOT_ABS, "data", "tests")
else:
    metadata_db_path = os.path.join(EXCALAKE_ROOT_ABS, ".excalake", "metadata.db")
    warehouse_dir_path = os.path.join(EXCALAKE_ROOT_ABS, "data")

# Create parent folder for metadata database cleanly on startup
os.makedirs(os.path.dirname(metadata_db_path), exist_ok=True)
os.makedirs(warehouse_dir_path, exist_ok=True)

# --- Cache Directory & DuckDB Spill Setup ---
cache_env = os.environ.get("EXCALAKE_CACHE")
if cache_env:
    CACHE_BASE = os.path.abspath(cache_env)
else:
    default_cache = "/data/.cache"
    try:
        os.makedirs(default_cache, exist_ok=True)
        CACHE_BASE = default_cache
    except Exception:
        CACHE_BASE = os.path.join(EXCALAKE_ROOT_ABS, "data", ".cache")

QUERIES_DIR = os.path.join(CACHE_BASE, "queries")
SPILL_DIR = os.path.join(CACHE_BASE, "spill")

os.makedirs(QUERIES_DIR, exist_ok=True)
os.makedirs(SPILL_DIR, exist_ok=True)

try:
    db_instance.execute(f"PRAGMA temp_directory = '{SPILL_DIR}';")
except Exception as e:
    print(f"Warning: Failed to set DuckDB temp_directory pragma: {e}")

# --- 2. Fall back to previous parsing of EXCALASK_STORAGE (Nested Dict with Locations & Keys) ---
# Default global excalake storage database mapping to './data'
# Default global fallback warehouse location constant
default_warehouse_location = "file://./data/"

# Symmetrically apply test path suffix if testing
if is_testing:
    default_warehouse_location = "file://./data/tests/"

async def execute_duckdb_query(
    cursor: duckdb.DuckDBPyConnection, 
    sql: str
) -> pa.Table:
    def _run():
        return cursor.execute(sql).to_arrow_table()
    
    return await anyio.to_thread.run_sync(_run)
