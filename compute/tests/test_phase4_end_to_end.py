import os
import sys
import time
import json
import datetime
from starlette.testclient import TestClient

# Adjust Python path to load compute/src modules
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from main import app
from state import ACTIVE_CONNECTIONS, ALL_TASKS

def test_phase4_e2e():
    with TestClient(app) as client:
        # 1. Submit a query generating 5,000 rows (range(5000))
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT range AS id, 'value_' || range AS text_val FROM range(5000)",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        payload = response.json()
        assert "task_id" in payload
        task_id = payload["task_id"]
        
        # 2. Poll GET /api/v1/tasks/{task_id} until SUCCEEDED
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
        assert task_status["row_count"] == 5000
        
        # Capture last accessed time before fetching results
        last_accessed_before = task_status["last_accessed_at"]
        
        # 3. Request initial slice: GET /api/v1/tasks/{task_id}/results?startRow=0&endRow=100
        res_slice1 = client.get(f"/api/v1/tasks/{task_id}/results?startRow=0&endRow=100")
        assert res_slice1.status_code == 200
        slice1_data = res_slice1.json()
        assert slice1_data["task_id"] == task_id
        assert slice1_data["startRow"] == 0
        assert slice1_data["endRow"] == 100
        assert slice1_data["totalRows"] == 5000
        assert len(slice1_data["rows"]) == 100
        assert slice1_data["rows"][0] == [0, "value_0"]
        assert slice1_data["rows"][-1] == [99, "value_99"]
        
        # Symmetrically fetch updated task status to see updated last_accessed_at
        status_res_after = client.get(f"/api/v1/tasks/{task_id}")
        last_accessed_after = status_res_after.json()["last_accessed_at"]
        assert last_accessed_after > last_accessed_before, "last_accessed_at timestamp was not updated/touched!"
        
        # 4. Request second slice: GET /api/v1/tasks/{task_id}/results?startRow=100&endRow=200
        res_slice2 = client.get(f"/api/v1/tasks/{task_id}/results?startRow=100&endRow=200")
        assert res_slice2.status_code == 200
        slice2_data = res_slice2.json()
        assert slice2_data["task_id"] == task_id
        assert slice2_data["startRow"] == 100
        assert slice2_data["endRow"] == 200
        assert slice2_data["totalRows"] == 5000
        assert len(slice2_data["rows"]) == 100
        assert slice2_data["rows"][0] == [100, "value_100"]
        assert slice2_data["rows"][-1] == [199, "value_199"]
        
        print("\n" + "="*80)
        print("[Phase 4 Test] Paginated API correctly returned slices (0-100 and 100-200).")
        print("="*80)
        print(f"Slice 1 Rows: {len(slice1_data['rows'])} (ID range: {slice1_data['rows'][0][0]} to {slice1_data['rows'][-1][0]})")
        print(f"Slice 2 Rows: {len(slice2_data['rows'])} (ID range: {slice2_data['rows'][0][0]} to {slice2_data['rows'][-1][0]})")
        
        # 5. Send DELETE /api/v1/tasks/{task_id} and verify subsequent result queries return HTTP 404
        delete_res = client.delete(f"/api/v1/tasks/{task_id}")
        assert delete_res.status_code == 200
        assert delete_res.json()["status"] == "deleted"
        
        # Subsequent status or results queries should return 404
        res_status_deleted = client.get(f"/api/v1/tasks/{task_id}")
        assert res_status_deleted.status_code == 404
        
        res_results_deleted = client.get(f"/api/v1/tasks/{task_id}/results?startRow=0&endRow=100")
        assert res_results_deleted.status_code == 404
        
        # Verify completely popped from state caches
        assert task_id not in ALL_TASKS
        assert task_id not in ACTIVE_CONNECTIONS
        
        print("\n" + "="*80)
        print("[Phase 4 Test] Explicit DELETE successfully purged table and returned 404.")
        print("="*80)

if __name__ == "__main__":
    test_phase4_e2e()
