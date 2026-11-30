import os
import sys
import time
import pytest
import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
from starlette.testclient import TestClient

sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from main import app
from state import CACHE_BASE, QUERIES_DIR, SPILL_DIR, ALL_TASKS, ACTIVE_CONNECTIONS, tasks_lock
from cleanup_worker import cleanup_old_cache_files
from http_routes import check_single_parquet_bypass


def test_cache_and_spill_directory_setup():
    """Requirement 1: Verify CACHE_BASE, QUERIES_DIR, SPILL_DIR exist and temp_directory pragma works."""
    assert os.path.exists(CACHE_BASE)
    assert os.path.exists(QUERIES_DIR)
    assert os.path.exists(SPILL_DIR)

    conn = duckdb.connect()
    conn.execute(f"PRAGMA temp_directory = '{SPILL_DIR}';")
    # Verify DuckDB executes pragma without error
    conn.close()


def test_zero_copy_bypass_single_parquet(tmp_path):
    """Requirement 2: Verify zero-copy bypass for simple SELECT * query on a single local Parquet file."""
    # Create a single raw parquet file
    raw_file = tmp_path / "raw_test_data.parquet"
    tbl = pa.Table.from_pydict({"id": list(range(500)), "val": [f"item_{i}" for i in range(500)]})
    pq.write_table(tbl, str(raw_file), compression="ZSTD")

    # Verify check_single_parquet_bypass detects this single file
    resolved = check_single_parquet_bypass(f"SELECT * FROM read_parquet('{raw_file}')", "excalake", "default", "public")
    assert resolved == str(raw_file)

    with TestClient(app) as client:
        # Submit query via API
        response = client.post("/api/v1/statements", json={
            "statement": f"SELECT * FROM read_parquet('{raw_file}')",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        # Wait for task completion
        for _ in range(100):
            time.sleep(0.05)
            st_res = client.get(f"/api/v1/tasks/{task_id}")
            if st_res.json()["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                break

        task_meta = client.get(f"/api/v1/tasks/{task_id}").json()
        assert task_meta["status"] == "SUCCEEDED"
        assert task_meta["row_count"] == 500

        with tasks_lock:
            task_internal = ALL_TASKS[task_id]
            # Zero-copy verification:
            assert task_internal["is_bypassed"] is True
            assert task_internal["target_file"] == str(raw_file)

        # Ensure no generated cache file was written to QUERIES_DIR
        cache_candidate = os.path.join(QUERIES_DIR, f"{task_id}.parquet")
        assert not os.path.exists(cache_candidate)

        # Requirement 3: Paging API on bypassed file
        results_res = client.get(f"/api/v1/tasks/{task_id}/results?startRow=0&endRow=10")
        assert results_res.status_code == 200
        res_payload = results_res.json()
        assert res_payload["totalRows"] == 500
        assert res_payload["startRow"] == 0
        assert res_payload["endRow"] == 10
        assert len(res_payload["rows"]) == 10
        assert res_payload["rows"][0][0] == 0

        # Requirement 4: Delete API does NOT delete the raw file
        del_res = client.delete(f"/api/v1/tasks/{task_id}")
        assert del_res.status_code == 200
        assert os.path.exists(str(raw_file))  # Raw file intact!


def test_zero_copy_bypass_projection_query(tmp_path):
    """Verify zero-copy bypass for column projection query (SELECT col1, col2) without WHERE or GROUP BY."""
    raw_file = tmp_path / "raw_projection_data.parquet"
    tbl = pa.Table.from_pydict({
        "id": list(range(100)),
        "name": [f"user_{i}" for i in range(100)],
        "score": [i * 1.5 for i in range(100)]
    })
    pq.write_table(tbl, str(raw_file), compression="ZSTD")

    # Verify check_single_parquet_bypass detects projection
    resolved = check_single_parquet_bypass(f"SELECT id, name FROM read_parquet('{raw_file}')", "excalake", "default", "public")
    assert resolved == str(raw_file)

    with TestClient(app) as client:
        response = client.post("/api/v1/statements", json={
            "statement": f"SELECT id, name FROM read_parquet('{raw_file}')",
            "namespace": "excalake",
            "database": "default",
            "schema": "public"
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        for _ in range(100):
            time.sleep(0.05)
            st_res = client.get(f"/api/v1/tasks/{task_id}")
            if st_res.json()["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                break

        task_meta = client.get(f"/api/v1/tasks/{task_id}").json()
        assert task_meta["status"] == "SUCCEEDED"
        assert task_meta["row_count"] == 100
        assert [c["name"] for c in task_meta["columns"]] == ["id", "name"]

        with tasks_lock:
            task_internal = ALL_TASKS[task_id]
            assert task_internal["is_bypassed"] is True
            assert task_internal["target_file"] == str(raw_file)

        # Ensure no generated cache file was written to QUERIES_DIR
        cache_candidate = os.path.join(QUERIES_DIR, f"{task_id}.parquet")
        assert not os.path.exists(cache_candidate)

        # Verify paginated range query on projected columns
        results_res = client.get(f"/api/v1/tasks/{task_id}/results?startRow=5&endRow=10")
        assert results_res.status_code == 200
        rows = results_res.json()["rows"]
        assert len(rows) == 5
        assert rows[0] == [5, "user_5"]
        assert rows[-1] == [9, "user_9"]


def test_complex_query_caching_and_cleanup():
    """Requirement 2 & 4: Complex query streams to QUERIES_DIR parquet and Delete API deletes cache."""
    with TestClient(app) as client:
        # Query with WHERE / complex transform
        response = client.post("/api/v1/statements", json={
            "statement": "SELECT range AS id, 'val_' || range AS name FROM range(200) WHERE range > 50",
            "namespace": "excaflake",
            "database": "raw"
        })
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        for _ in range(100):
            time.sleep(0.05)
            st_res = client.get(f"/api/v1/tasks/{task_id}")
            if st_res.json()["status"] in ["SUCCEEDED", "FAILED", "CANCELLED"]:
                break

        task_meta = client.get(f"/api/v1/tasks/{task_id}").json()
        assert task_meta["status"] == "SUCCEEDED"
        assert task_meta["row_count"] == 149  # 51 to 199

        expected_cache_file = os.path.join(QUERIES_DIR, f"{task_id}.parquet")
        assert os.path.exists(expected_cache_file)

        # Verify row count directly from Parquet metadata
        meta = pq.read_metadata(expected_cache_file)
        assert meta.num_rows == 149

        # Requirement 3: Paging API on cached file
        results_res = client.get(f"/api/v1/tasks/{task_id}/results?startRow=10&endRow=25")
        assert results_res.status_code == 200
        paged = results_res.json()
        assert paged["totalRows"] == 149
        assert paged["startRow"] == 10
        assert paged["endRow"] == 25
        assert len(paged["rows"]) == 15

        # Requirement 4: Delete API removes the cache file from QUERIES_DIR
        del_res = client.delete(f"/api/v1/tasks/{task_id}")
        assert del_res.status_code == 200
        assert not os.path.exists(expected_cache_file)  # Cache file successfully removed!


def test_background_cache_cleanup_24h(tmp_path):
    """Requirement 4: Background cleanup removes files in QUERIES_DIR with mtime older than 24h."""
    test_dir = tmp_path / "queries_test"
    test_dir.mkdir()

    # Create fresh file (mtime = now)
    fresh_file = test_dir / "fresh.parquet"
    fresh_file.write_text("fresh")

    # Create stale file (mtime = 25 hours ago)
    stale_file = test_dir / "stale.parquet"
    stale_file.write_text("stale")
    past_mtime = time.time() - (25 * 3600)
    os.utime(str(stale_file), (past_mtime, past_mtime))

    # Run cleanup
    cleanup_old_cache_files(str(test_dir), max_age_hours=24)

    # Fresh file remains, stale file deleted
    assert os.path.exists(str(fresh_file))
    assert not os.path.exists(str(stale_file))


def test_query_result_response_includes_parquet_identifier():
    """Verify that task status and results responses return query_id and result_file_path."""
    with TestClient(app) as client:
        stmt_res = client.post("/api/v1/statements", json={
            "statement": "SELECT 1 as num, 'apple' as fruit",
            "namespace": "excaflake",
            "database": "default",
            "schema": "public"
        })
        assert stmt_res.status_code == 202
        task_id = stmt_res.json()["task_id"]

        for _ in range(50):
            time.sleep(0.05)
            status_res = client.get(f"/api/v1/tasks/{task_id}")
            if status_res.json().get("status") == "SUCCEEDED":
                break

        status_data = status_res.json()
        assert status_data["query_id"] == task_id
        assert status_data["result_file_path"] is not None
        assert status_data["target_file"] is not None
        assert os.path.exists(status_data["target_file"])

        results_res = client.get(f"/api/v1/tasks/{task_id}/results?startRow=0&endRow=1")
        assert results_res.status_code == 200
        results_data = results_res.json()
        assert results_data["query_id"] == task_id
        assert results_data["result_file_path"] == status_data["target_file"]
        assert len(results_data["rows"]) == 1


def test_save_query_result_as_iceberg_table_overwrite_and_append():
    """Verify saving a cached query result Parquet file into an Iceberg table via POST /api/v1/jobs."""
    from iceberg import catalog_manager

    with TestClient(app) as client:
        # Step 1: Execute query to generate cached result Parquet
        stmt_res = client.post("/api/v1/statements", json={
            "statement": "SELECT 101 as product_id, 'laptop' as product_name UNION ALL SELECT 102, 'mouse'",
            "namespace": "excalake",
            "database": "default",
            "schema": "public"
        })
        task_id = stmt_res.json()["task_id"]

        for _ in range(50):
            time.sleep(0.05)
            st = client.get(f"/api/v1/tasks/{task_id}").json()
            if st.get("status") == "SUCCEEDED":
                break

        assert st.get("status") == "SUCCEEDED"

        # Step 2: Save as Iceberg table with mode = overwrite
        table_name = "test_saved_products_tbl"
        job_res = client.post("/api/v1/jobs", json={
            "name": "save_products_job",
            "source": {
                "type": "parquet",
                "properties": {
                    "task_id": task_id
                }
            },
            "target": {
                "type": "iceberg",
                "catalog": "excalake",
                "namespace": "./data",
                "database": "default",
                "schema": "public",
                "table_name": table_name,
                "mode": "overwrite"
            }
        })
        assert job_res.status_code == 202
        job_task_id = job_res.json()["task_id"]

        for _ in range(50):
            time.sleep(0.05)
            jst = client.get(f"/api/v1/tasks/{job_task_id}").json()
            if jst.get("status") in ["SUCCEEDED", "FAILED"]:
                break

        assert jst.get("status") == "SUCCEEDED"
        assert jst.get("row_count") == 2
        assert jst.get("duration_ms") > 0

        # Step 3: Verify table data in Iceberg catalog
        cat = catalog_manager.get_catalog("excalake")
        tbl = cat.load_table(f"default.public.{table_name}")
        df = tbl.scan().to_arrow()
        assert len(df) == 2
        assert set(df.column("product_name").to_pylist()) == {"laptop", "mouse"}

        # Step 4: Execute second query and append to the same Iceberg table
        stmt_res2 = client.post("/api/v1/statements", json={
            "statement": "SELECT 103 as product_id, 'keyboard' as product_name",
            "namespace": "excalake",
            "database": "default",
            "schema": "public"
        })
        task_id2 = stmt_res2.json()["task_id"]

        for _ in range(50):
            time.sleep(0.05)
            st2 = client.get(f"/api/v1/tasks/{task_id2}").json()
            if st2.get("status") == "SUCCEEDED":
                break

        job_res2 = client.post("/api/v1/jobs", json={
            "name": "append_products_job",
            "source": {
                "type": "parquet",
                "properties": {
                    "task_id": task_id2
                }
            },
            "target": {
                "type": "iceberg",
                "catalog": "excalake",
                "namespace": "./data",
                "database": "default",
                "schema": "public",
                "table_name": table_name,
                "mode": "append"
            }
        })
        assert job_res2.status_code == 202
        job_task_id2 = job_res2.json()["task_id"]

        for _ in range(50):
            time.sleep(0.05)
            jst2 = client.get(f"/api/v1/tasks/{job_task_id2}").json()
            if jst2.get("status") in ["SUCCEEDED", "FAILED"]:
                break

        assert jst2.get("status") == "SUCCEEDED"
        assert jst2.get("row_count") == 1

        # Verify final row count is 3
        tbl.refresh()
        df2 = tbl.scan().to_arrow()
        assert len(df2) == 3
        assert "keyboard" in df2.column("product_name").to_pylist()

        # Clean up test table
        cat.drop_table(f"default.public.{table_name}")
