import os
import sys
import json
import duckdb
from datetime import datetime

# Adjust Python path to load compute/src modules
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from config import TaskStatusResponse, ColumnMetadata

def test_phase1():
    # 1. Initialize a mock task and DuckDB connection
    task_id = "stmt_cf15fa8b0a994ef0bc08e331bc0de3f3"
    sanitized_id = task_id.replace("-", "_")
    temp_table_name = f"res_{sanitized_id}"
    
    conn = duckdb.connect(database=":memory:")
    
    # Configure resource limits
    conn.execute("SET max_memory = '4GB';")
    conn.execute("SET temp_directory = './duckdb_temp';")
    
    # 2. Simulate setting task status to SUCCEEDED with mock column metadata and row count
    columns = [
        {"name": "id", "type": "INTEGER"},
        {"name": "name", "type": "VARCHAR"}
    ]
    row_count = 1000000
    
    # Symmetrically create mock table and insert data to verify description and counts
    conn.execute(f'CREATE TABLE "{temp_table_name}" (id INTEGER, name VARCHAR);')
    conn.execute(f'INSERT INTO "{temp_table_name}" SELECT range, \'alice\' FROM range({row_count});')
    
    # 3. Call the updated task status response serialization
    status_response = TaskStatusResponse(
        task_id=task_id,
        status="SUCCEEDED",
        result_table_name=temp_table_name,
        columns=[ColumnMetadata(name=col["name"], type=col["type"]) for col in columns],
        row_count=row_count,
        duration_ms=120.5,
        created_at=datetime.now(),
        completed_at=datetime.now(),
        last_accessed_at=datetime.now(),
        error=None
    )
    
    # 4. Print the output payload to stdout with clear section markers
    print("\n" + "="*80)
    print("[Phase 1 Test] Task Status Response (Slimmed Metadata Only)")
    print("="*80)
    serialized = json.loads(status_response.json())
    print(json.dumps(serialized, indent=2, default=str))
    
    print("\n" + "="*80)
    print("[Phase 1 Test] Verified no row data present in response.")
    print("="*80)
    assert "data" not in serialized
    assert "rows" not in serialized
    print("Verification Success: Response payload is slimmed and does not contain row data arrays!")
    
    # 5. Verify DuckDB resource settings
    print("\n" + "="*80)
    print("[Phase 1 Test] Verifying DuckDB Connection Resource Limits...")
    print("="*80)
    settings = conn.execute("SELECT name, value FROM duckdb_settings() WHERE name IN ('max_memory', 'temp_directory')").fetchall()
    settings_dict = {row[0]: row[1] for row in settings}
    print(json.dumps(settings_dict, indent=2))
    
    assert "3.7" in settings_dict.get("max_memory", "") or "GiB" in settings_dict.get("max_memory", "") or "4GB" in settings_dict.get("max_memory", "")
    assert "./duckdb_temp" in settings_dict.get("temp_directory", "")
    print("Verification Success: DuckDB max_memory and temp_directory settings are configured correctly!")
    
    # Symmetrically drop table to clean up
    conn.execute(f'DROP TABLE IF EXISTS "{temp_table_name}";')
    conn.close()

if __name__ == "__main__":
    test_phase1()
