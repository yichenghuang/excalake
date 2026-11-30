import os
import json
import tempfile

# Ensure 100% test isolation and predictability by creating a temporary config file for EXCALAKE_CATALOG_CONFIG
_test_cfg_data = [{"name": "excalake", "type": "pyiceberg", "config": {"storage": {"lake1": {"type": "filesystem", "location": "./data/tests"}, "lake2": {"type": "filesystem", "location": "./data2/tests"}}}}]
_test_cfg_file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
json.dump(_test_cfg_data, _test_cfg_file)
_test_cfg_file.close()
os.environ["EXCALAKE_CATALOG_CONFIG"] = _test_cfg_file.name

import json
import time
import pytest
from starlette.testclient import TestClient
from main import app
from state import ALL_TASKS

@pytest.fixture(autouse=True)
def clean_test_db():
    # Symmetrically clean up test sandbox folders on start/teardown
    import shutil
    for path in ["data/tests", "data2/tests"]:
        if os.path.exists(path):
            try:
                shutil.rmtree(path)
            except Exception:
                pass

    db_path = ".excalake/metadata_tests.db"
    if os.path.exists(db_path):
        import sqlite3
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            # Transactionally clear catalog tables to guarantee perfect isolation
            cursor.execute("DELETE FROM iceberg_tables")
            try:
                cursor.execute("DELETE FROM iceberg_namespace_properties")
            except Exception:
                pass
            conn.commit()
            conn.close()
        except Exception:
            pass
    yield

def test_health():
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "healthy", "engine": "DuckDB"}

def test_statement_async_flow():
    with TestClient(app) as client:
        # 1. Submit Statement asynchronously
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT 100 as answer, 'abc' as label UNION ALL SELECT 200, 'xyz'",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        payload = response.json()
        assert "task_id" in payload
        task_id = payload["task_id"]
        assert payload["status"] == "PENDING"

        # 2. Poll Task status until complete
        finished = False
        task_data = None
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            assert status_res.status_code == 200
            task_status = status_res.json()
            if task_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                task_data = task_status
                break
        
        assert finished, "Task polling timed out"
        assert task_data["status"] == "SUCCEEDED"
        assert "columns" in task_data
        assert task_data["row_count"] == 2
        assert task_data["columns"] == [
            {"name": "answer", "type": "fixed"},
            {"name": "label", "type": "text"}
        ]

def test_statement_compilation_error():
    with TestClient(app) as client:
        # Submit syntactically invalid statement
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT FROM FROM INVALID SYNTAX",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Poll status
        finished = False
        task_data = None
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            task_status = status_res.json()
            if task_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                task_data = task_status
                break
        
        assert finished
        assert task_data["status"] == "FAILED"
        assert "error" in task_data

def test_statement_cancellation():
    with TestClient(app) as client:
        # Submit a long-running statement
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT range, sleep_ms(50) FROM range(500)",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Cancel the active task statement
        cancel_res = client.delete(f"/api/v1/tasks/{task_id}")
        assert cancel_res.status_code == 200
        assert cancel_res.json() == {"status": "cancelled", "task_id": task_id}

        # Verify task state is cancelled
        status_res = client.get(f"/api/v1/tasks/{task_id}")
        assert status_res.json()["status"] == "CANCELLED"

def test_catalog_namespaces():
    with TestClient(app) as client:
        response = client.get("/api/v1/catalog/namespaces")
        assert response.status_code == 200
        data = response.json()
        assert "namespaces" in data
        assert "excaflake" in data["namespaces"]

def test_catalog_databases_not_found():
    with TestClient(app) as client:
        # Attempt to fetch databases for a fake connection namespace
        response = client.get("/api/v1/catalog/namespaces/fake_ns/databases")
        assert response.status_code == 200
        assert response.json() == {"databases": []}

def test_app_storages_and_namespaces():
    with TestClient(app) as client:
        # Test app storages endpoint
        res1 = client.get("/api/v1/app/storages")
        assert res1.status_code == 200
        assert "storages" in res1.json()
        assert any("data/tests" in p for p in res1.json()["storages"])

        res2 = client.get("/v1/app/storages")
        assert res2.status_code == 200
        assert any("data/tests" in p for p in res2.json()["storages"])

        # Test app namespaces endpoint
        res3 = client.get("/api/v1/app/namespaces")
        assert res3.status_code == 200
        assert "excalake" in res3.json()["namespaces"]

        res4 = client.get("/v1/app/namespaces")
        assert res4.status_code == 200
        assert "excalake" in res4.json()["namespaces"]

def test_etl_job_storage_routing():
    # Clean any stale cached table registrations from both Sqlite DB and PyIceberg cache on start
    from lakehouse import catalog_manager
    from http_routes import safe_purge_table
    catalog = catalog_manager.get_catalog("excaflake")
    try:
        safe_purge_table(catalog, "excalake", "routing_db", "default", "routing_table")
    except Exception:
        pass
    try:
        safe_purge_table(catalog, "excaflake", "routing_db", "default", "routing_table")
    except Exception:
        pass

    with TestClient(app) as client:
        # Submit an ETL job targeting "lake1" storage
        response = client.post("/api/v1/jobs", json={
            "name": "routing_test_job",
            "schedule": "manual",
            "source": {
                "type": "mock",
                "properties": {
                    "database": "mock_db",
                    "table_name": "source_table"
                }
            },
            "transform": {
                "type": "sql",
                "properties": {
                    "query": "SELECT 1 as id, 'alice' as name UNION ALL SELECT 2, 'bob'"
                }
            },
            "target": {
                "type": "parquet",
                "namespace": "lake1",
                "database": "routing_db",
                "schema": "default",
                "table_name": "routing_table",
                "mode": "overwrite"
            }
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Poll status
        finished = False
        task_data = None
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            task_status = status_res.json()
            if task_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                task_data = task_status
                break
        
        assert finished
        assert task_data["status"] == "SUCCEEDED"

        # Now, append data using mode "append" and verify it succeeds!
        response_append = client.post("/api/v1/jobs", json={
            "name": "routing_test_job_append",
            "schedule": "manual",
            "source": {
                "type": "mock",
                "properties": {
                    "database": "mock_db",
                    "table_name": "source_table"
                }
            },
            "transform": {
                "type": "sql",
                "properties": {
                    "query": "SELECT 3 as id, 'charlie' as name"
                }
            },
            "target": {
                "type": "parquet",
                "namespace": "lake1",
                "database": "routing_db",
                "schema": "default",
                "table_name": "routing_table",
                "mode": "append"
            }
        })
        assert response_append.status_code == 202
        task_id_append = response_append.json()["task_id"]

        # Poll status
        finished = False
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id_append}")
            task_status = status_res.json()
            if task_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                task_data = task_status
                break
        
        assert finished
        assert task_data["status"] == "SUCCEEDED"

        # Clean up the test table and database namespace to maintain clean test state
        from lakehouse import catalog_manager
        from http_routes import safe_purge_table
        catalog = catalog_manager.get_catalog("excaflake")
        try:
            safe_purge_table(catalog, "excaflake", "routing_db", "default", "routing_table")
        except Exception:
            pass
        try:
            catalog.drop_namespace(("excaflake", "routing_db", "default"))
        except Exception:
            pass

def test_table_snapshots_and_expire():
    with TestClient(app) as client:
        # Create a table by running an ETL job
        response = client.post("/api/v1/jobs", json={
            "name": "snapshots_test_job",
            "schedule": "manual",
            "source": {
                "type": "mock",
                "properties": {
                    "database": "mock_db",
                    "table_name": "source_table"
                }
            },
            "transform": {
                "type": "sql",
                "properties": {
                    "query": "SELECT 1 as id, 'alice' as name UNION ALL SELECT 2, 'bob'"
                }
            },
            "target": {
                "type": "parquet",
                "namespace": "excalake",
                "database": "snapshot_db",
                "schema": "default",
                "table_name": "snapshot_table",
                "mode": "overwrite"
            }
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Poll status
        finished = False
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            if status_res.json()["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                break
        assert finished

        # Fetch snapshots
        res_snaps = client.get("/api/v1/catalog/excalake/databases/snapshot_db/schemas/default/tables/snapshot_table/snapshots")
        assert res_snaps.status_code == 200
        snaps = res_snaps.json()
        assert len(snaps) > 0
        assert "snapshot_id" in snaps[0]
        assert "timestamp_ms" in snaps[0]
        assert "operation" in snaps[0]
        assert "summary" in snaps[0]

        # Fetch snapshots using v1 directly (fallback/robust route)
        res_snaps_v1 = client.get("/app/v1/catalogs/excalake/databases/snapshot_db/schemas/default/tables/snapshot_table/snapshots")
        assert res_snaps_v1.status_code == 200

        # Try to expire snapshots with a cutoff timestamp
        expire_payload = {"older_than_timestamp_ms": snaps[0]["timestamp_ms"] + 1000}
        res_expire = client.post("/api/v1/catalog/excalake/databases/snapshot_db/schemas/default/tables/snapshot_table/snapshots/expire", json=expire_payload)
        assert res_expire.status_code == 200
        assert res_expire.json() == {"status": "success", "message": "Snapshots purged successfully."}

        # Clean up
        from lakehouse import catalog_manager
        from http_routes import safe_purge_table
        catalog = catalog_manager.get_catalog("excaflake")
        try:
            safe_purge_table(catalog, "excaflake", "snapshot_db", "default", "snapshot_table")
        except Exception:
            pass
        try:
            catalog.drop_namespace(("excaflake", "snapshot_db", "default"))
        except Exception:
            pass

def test_time_travel_query_rewriting():
    import datetime
    with TestClient(app) as client:
        # 1. Create a table and append data by running an ETL job
        response = client.post("/api/v1/jobs", json={
            "name": "timetravel_test_job",
            "schedule": "manual",
            "source": {
                "type": "mock",
                "properties": {
                    "database": "mock_db",
                    "table_name": "source_table"
                }
            },
            "transform": {
                "type": "sql",
                "properties": {
                    "query": "SELECT 1 as id, 'alice' as name UNION ALL SELECT 2, 'bob'"
                }
            },
            "target": {
                "type": "parquet",
                "namespace": "excalake",
                "database": "timetravel_db",
                "schema": "default",
                "table_name": "products",
                "mode": "overwrite"
            }
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Poll status
        finished = False
        for _ in range(100):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            if status_res.json()["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                break
        assert finished

        # Fetch snapshots to get a valid snapshot time / ID
        res_snaps = client.get("/api/v1/catalog/excalake/databases/timetravel_db/schemas/default/tables/products/snapshots")
        assert res_snaps.status_code == 200
        snaps = res_snaps.json()
        assert len(snaps) > 0
        timestamp_ms = snaps[0]["timestamp_ms"]
        timestamp_str = datetime.datetime.fromtimestamp(timestamp_ms / 1000.0, tz=datetime.timezone.utc).isoformat().replace("+00:00", "Z")

        # Submit time-travel SQL statement
        query_sql = f"SELECT * FROM excalake.timetravel_db.default.products FOR SYSTEM_TIME AS OF '{timestamp_str}'"
        res_stmt = client.post("/api/v1/statements", json={
            "statement": query_sql,
            "namespace": "excalake",
            "database": "timetravel_db"
        })
        assert res_stmt.status_code == 202
        stmt_task_id = res_stmt.json()["task_id"]

        # Poll statement status
        finished = False
        stmt_data = None
        for _ in range(200):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{stmt_task_id}")
            stmt_status = status_res.json()
            if stmt_status["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                finished = True
                stmt_data = stmt_status
                break
        
        if not finished:
            print("POLL TIMEOUT! Statement task state:", stmt_status)
        
        print("STATEMENT DATA:", stmt_data)
        assert finished
        assert stmt_data["status"] == "SUCCEEDED"
        assert stmt_data["row_count"] == 2 # 2 rows written in the overwrite step

        # Clean up
        from lakehouse import catalog_manager
        from http_routes import safe_purge_table
        catalog = catalog_manager.get_catalog("excaflake")
        try:
            safe_purge_table(catalog, "excalake", "timetravel_db", "default", "products")
        except Exception:
            pass
        try:
            catalog.drop_namespace(("excalake", "timetravel_db", "default"))
        except Exception:
            pass

def test_3_tier_metadata_and_storages():
    with TestClient(app) as client:
        # 1. GET /api/v1/storages and legacy /app/v1/storages
        res_storages_api = client.get("/api/v1/storages")
        assert res_storages_api.status_code == 200
        res_storages = client.get("/app/v1/storages")
        assert res_storages.status_code == 200
        storage_keys = list(res_storages.json().keys())
        assert any("data/tests" in k for k in storage_keys)
        storage_id = storage_keys[0]

        # 2. GET /api/v1/storages/{storage_id} and legacy /app/v1/storages/{storage_id}
        res_storage = client.get(f"/api/v1/storages/{storage_id}")
        assert res_storage.status_code == 200
        assert "location" in res_storage.json()

        # 3. GET /app/v1/catalogs
        res_catalogs = client.get("/app/v1/catalogs")
        assert res_catalogs.status_code == 200
        assert "excalake" in res_catalogs.json()

        # 4. POST /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables
        res_create = client.post("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables", json={
            "table_name": "test_table",
            "storage_id": storage_id,
            "schema": [
                {"name": "id", "type": "long", "is_nullable": False},
                {"name": "name", "type": "string", "is_nullable": True}
            ]
        })
        assert res_create.status_code == 200
        assert "created successfully" in res_create.json()["message"]

        # 5. GET /app/v1/catalogs/excaflake/databases
        res_schemas = client.get("/app/v1/catalogs/excaflake/databases")
        assert res_schemas.status_code == 200
        assert "test_db" in res_schemas.json()

        # 6. GET /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables
        res_tables = client.get("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables")
        assert res_tables.status_code == 200
        assert "test_table" in res_tables.json()

        # 7. GET /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table
        res_details = client.get("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table")
        assert res_details.status_code == 200
        assert "metadata_location" in res_details.json()
        assert len(res_details.json()["schema"]) == 2

        # 8. GET /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table/snapshots
        res_snaps = client.get("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table/snapshots")
        assert res_snaps.status_code == 200
        assert isinstance(res_snaps.json(), list)

        # 9. POST /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table/snapshots/expire
        res_expire = client.post("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table/snapshots/expire", json={
            "older_than_timestamp_ms": int(time.time() * 1000)
        })
        assert res_expire.status_code == 200
        assert res_expire.json()["status"] == "success"

        # 10. DELETE /app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table
        res_drop = client.delete("/app/v1/catalogs/excaflake/databases/test_db/schemas/test_schema/tables/test_table?purge=true")
        assert res_drop.status_code == 200

def test_restful_catalog_connections():
    with TestClient(app) as client:
        # 1. POST /api/v1/catalogs -> Register database connection
        res_open = client.post("/api/v1/catalogs", json={
            "type": "mock_db",
            "database": "mock_test_db",
            "namespace": "test_rest_conn"
        })
        assert res_open.status_code == 201
        token = res_open.json()["session_token"]
        assert token.startswith("sess_")

        # 2. GET /api/v1/catalogs -> List currently registered databases
        res_list = client.get("/api/v1/catalogs")
        assert res_list.status_code == 200
        assert "test_rest_conn" in res_list.json()

        # 3. GET /api/v1/catalogs/{catalog} -> Get details & status
        res_info = client.get("/api/v1/catalogs/test_rest_conn")
        assert res_info.status_code == 200
        assert res_info.json()["status"] == "healthy"
        assert res_info.json()["metadata"]["type"] == "mock_db"

        # 4. DELETE /api/v1/catalogs/{catalog} -> Unregister
        res_close = client.delete("/api/v1/catalogs/test_rest_conn")
        assert res_close.status_code == 204

        # Verify it has been successfully closed
        res_list_after = client.get("/api/v1/catalogs")
        assert "test_rest_conn" not in res_list_after.json()
