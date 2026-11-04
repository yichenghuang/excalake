import os
import sys
import time
import json
import duckdb
import datetime
from starlette.testclient import TestClient

# Adjust Python path to load compute/src modules
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from main import app
from state import ACTIVE_CONNECTIONS, ALL_TASKS, tasks_lock
from cleanup_worker import run_ttl_cleanup_cycle

def test_phase3():
    with TestClient(app) as client:
        # ==============================================================================
        # 1. Test Explicit DELETE
        # ==============================================================================
        task_id_explicit = "stmt_cf15fa8b0a994ef0bc08e331bc0de3f1"
        sanitized_explicit = task_id_explicit.replace("-", "_")
        temp_table_explicit = f"res_{sanitized_explicit}"
        
        # Initialize a mock connection and insert table
        conn_explicit = duckdb.connect(database=":memory:")
        conn_explicit.execute(f'CREATE TABLE {temp_table_explicit} (id INTEGER);')
        conn_explicit.execute(f'INSERT INTO {temp_table_explicit} VALUES (42);')
        
        # Register in cache
        with tasks_lock:
            ALL_TASKS[task_id_explicit] = {
                "task_id": task_id_explicit,
                "status": "SUCCEEDED",
                "type": "statement",
                "result_table_name": temp_table_explicit,
                "columns": [{"name": "id", "type": "INTEGER"}],
                "row_count": 1,
                "duration_ms": 10.0,
                "created_at": datetime.datetime.now(),
                "completed_at": datetime.datetime.now(),
                "last_accessed_at": datetime.datetime.now(),
                "error": None
            }
            ACTIVE_CONNECTIONS[task_id_explicit] = conn_explicit
            
        # Verify table exists in active connection
        assert conn_explicit.execute(f'SELECT * FROM {temp_table_explicit}').fetchone()[0] == 42
        
        # Call explicit DELETE task endpoint
        res_delete = client.delete(f"/api/v1/tasks/{task_id_explicit}")
        assert res_delete.status_code == 200
        assert res_delete.json()["status"] == "deleted"
        
        # Verify table has been dropped and popped from cache
        assert task_id_explicit not in ALL_TASKS
        assert task_id_explicit not in ACTIVE_CONNECTIONS
        
        # Try to execute a query on dropped connection (should fail or raise as connection is closed)
        try:
            conn_explicit.execute(f'SELECT * FROM {temp_table_explicit}')
            assert False, "Connection was not closed or table was not dropped!"
        except duckdb.ConnectionException:
            # Expected as connection is closed
            pass
        except duckdb.CatalogException:
            # Symmetrically, if connection stayed open but table dropped
            pass
            
        print("\n" + "="*80)
        print("[Phase 3 Test] Explicit DELETE successfully dropped table and purged metadata.")
        print("="*80)
        
        # ==============================================================================
        # 2. Test TTL Cleanup
        # ==============================================================================
        task_id_ttl = "stmt_cf15fa8b0a994ef0bc08e331bc0de3f2"
        sanitized_ttl = task_id_ttl.replace("-", "_")
        temp_table_ttl = f"res_{sanitized_ttl}"
        
        # Initialize an expired connection and insert table
        conn_ttl = duckdb.connect(database=":memory:")
        conn_ttl.execute(f'CREATE TABLE {temp_table_ttl} (id INTEGER);')
        conn_ttl.execute(f'INSERT INTO {temp_table_ttl} VALUES (84);')
        
        # Symmetrically simulate expired task with last_accessed_at 40 minutes ago
        expired_time = datetime.datetime.now() - datetime.timedelta(minutes=40)
        with tasks_lock:
            ALL_TASKS[task_id_ttl] = {
                "task_id": task_id_ttl,
                "status": "SUCCEEDED",
                "type": "statement",
                "result_table_name": temp_table_ttl,
                "columns": [{"name": "id", "type": "INTEGER"}],
                "row_count": 1,
                "duration_ms": 15.0,
                "created_at": expired_time,
                "completed_at": expired_time,
                "last_accessed_at": expired_time,
                "error": None
            }
            ACTIVE_CONNECTIONS[task_id_ttl] = conn_ttl
            
        # Verify table exists before cleanup
        assert conn_ttl.execute(f'SELECT * FROM {temp_table_ttl}').fetchone()[0] == 84
        
        # Invoke one cycle of the TTL cleanup worker logic (30 minutes TTL threshold)
        run_ttl_cleanup_cycle(ttl_minutes=30)
        
        # Verify expired task's table was dropped and purged
        assert task_id_ttl not in ALL_TASKS
        assert task_id_ttl not in ACTIVE_CONNECTIONS
        
        try:
            conn_ttl.execute(f'SELECT * FROM {temp_table_ttl}')
            assert False, "Expired connection was not closed or table was not dropped!"
        except duckdb.ConnectionException:
            # Expected as connection is closed
            pass
        except duckdb.CatalogException:
            # Symmetrically, if connection stayed open but table dropped
            pass
            
        print("\n" + "="*80)
        print("[Phase 3 Test] TTL Cleanup Worker successfully purged expired task.")
        print("="*80)

if __name__ == "__main__":
    test_phase3()
