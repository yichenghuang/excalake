import os
import sys
import time
import json
import duckdb
from datetime import datetime
from starlette.testclient import TestClient

# Adjust Python path to load compute/src modules
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from main import app
from state import ACTIVE_CONNECTIONS, ALL_TASKS

def test_phase2():
    with TestClient(app) as client:
        # 1. Submit a statement (Materializing range(1000))
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT range AS id, 'item_' || range AS val FROM range(1000)",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        payload = response.json()
        assert "task_id" in payload
        task_id = payload["task_id"]
        
        # 2. Wait for _statement_worker to transition status to SUCCEEDED
        finished = False
        task_status = None
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            assert status_res.status_code == 200
            task_status = status_res.json()
            if task_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                break
                
        assert finished, "Task polling timed out"
        assert task_status["status"] == "SUCCEEDED", f"Task failed: {task_status.get('error')}"
        
        # 3. Verify res_{task_id_sanitized} exists in DuckDB and returns 1000 rows
        sanitized_id = task_id.replace("-", "_")
        temp_table_name = f"res_{sanitized_id}"
        
        # Retrieve active connection cached in state
        conn = ACTIVE_CONNECTIONS.get(task_id)
        assert conn is not None, "Connection was not kept alive in ACTIVE_CONNECTIONS!"
        
        # Verify table existence and count directly in DuckDB
        count_res = conn.execute(f'SELECT COUNT(*) FROM "{temp_table_name}"').fetchone()
        assert count_res[0] == 1000, f"Expected 1000 rows, got {count_res[0]}"
        
        print("\n" + "="*80)
        print(f"[Phase 2 Test] Materialization Table {temp_table_name} created successfully.")
        print("="*80)
        
        # 4. Query GET /api/v1/tasks/{task_id} and assert metadata fields
        assert task_status["row_count"] == 1000
        columns_list = task_status["columns"]
        assert any(col["name"] == "id" for col in columns_list)
        assert any(col["name"] == "val" for col in columns_list)
        
        # Confirm that NO raw row data array exists in the response payload
        assert "data" not in task_status
        assert "rows" not in task_status
        
        print("\n" + "="*80)
        print(f"[Phase 2 Test] Row Count: 1000 verified without Python memory serialization.")
        print("="*80)
        print(json.dumps(task_status, indent=2, default=str))
        
        # 5. Clean up task and drop table cleanly via DELETE task endpoint
        delete_res = client.delete(f"/api/v1/tasks/{task_id}")
        assert delete_res.status_code == 200
        assert delete_res.json()["status"] == "deleted"
        
        # Confirm popped from cache
        assert task_id not in ALL_TASKS
        assert task_id not in ACTIVE_CONNECTIONS

if __name__ == "__main__":
    test_phase2()
