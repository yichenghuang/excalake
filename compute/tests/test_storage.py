import os
import tempfile
import pytest
import duckdb
import pyarrow as pa

from storage import Storage, LocalStorage, S3Storage, default_storage, get_storage


def test_storage_singleton_and_factory():
    assert isinstance(default_storage, LocalStorage)
    assert default_storage.storage_type == "filesystem"

    local = get_storage("./data")
    assert isinstance(local, LocalStorage)

    s3 = get_storage("s3://my-bucket/data")
    assert isinstance(s3, S3Storage)
    assert s3.storage_type == "s3"

    s3_explicit = get_storage(
        endpoint_url="http://minio:9000",
        access_key_id="minioadmin",
        secret_access_key="minioadmin",
        bucket="test-bucket"
    )
    assert isinstance(s3_explicit, S3Storage)
    assert s3_explicit.bucket == "test-bucket"


def test_local_storage_uri_and_path_resolution():
    storage = LocalStorage()

    # normalize_uri
    assert storage.normalize_uri("s3://bucket/path") == "s3://bucket/path"
    assert storage.normalize_uri("file:///tmp/test") == "file:///tmp/test"
    norm = storage.normalize_uri("/tmp/my_test_path")
    assert norm.startswith("file://")
    assert "/tmp/my_test_path" in norm

    # to_path
    assert storage.to_path("file:///tmp/test/path") == "/tmp/test/path"
    assert storage.to_path("/tmp/test/path") == "/tmp/test/path"

    # build_table_paths
    meta_uri, data_uri = storage.build_table_paths("/data/iceberg", "default", "public", "products")
    assert meta_uri.startswith("file://")
    assert meta_uri.endswith("/default/public/products")
    assert data_uri == f"{meta_uri}/data"

    # join
    joined = storage.join("/tmp/base", "sub1", "sub2")
    assert joined == os.path.join("/tmp/base", "sub1", "sub2")


def test_local_storage_directory_and_permissions(tmp_path):
    storage = LocalStorage()
    target_dir = str(tmp_path / "test_dir" / "nested")

    assert not storage.exists(target_dir)
    storage.ensure_directory(target_dir)
    assert storage.exists(target_dir)
    assert storage.is_dir(target_dir)
    assert not storage.is_file(target_dir)

    # Permission check (should not raise)
    storage.ensure_permissions(target_dir)

    # Delete directory
    deleted = storage.delete_directory(target_dir)
    assert deleted
    assert not storage.exists(target_dir)


def test_local_storage_parquet_and_duckdb_io(tmp_path):
    storage = LocalStorage()
    parquet_path = str(tmp_path / "test.parquet")

    # 1. Write Parquet via storage
    table = pa.Table.from_arrays([
        pa.array([1, 2, 3]),
        pa.array(["apple", "banana", "cherry"])
    ], names=["id", "name"])

    written_path = storage.write_parquet(table, parquet_path)
    assert storage.exists(written_path)
    assert storage.is_file(written_path)

    # 2. Query Parquet view via DuckDB
    conn = duckdb.connect()
    storage.create_parquet_view(conn, "view_test_pq", written_path)
    res = conn.execute("SELECT count(*), max(id) FROM view_test_pq;").fetchone()
    assert res == (3, 3)

    # 3. Copy query to parquet
    spill_path = str(tmp_path / "spill" / "spilled.parquet")
    spilled = storage.copy_query_to_parquet(conn, "SELECT * FROM view_test_pq WHERE id > 1", spill_path)
    assert storage.exists(spilled)

    storage.create_parquet_view(conn, "view_spilled", spilled)
    spilled_rows = conn.execute("SELECT id, name FROM view_spilled ORDER BY id;").fetchall()
    assert spilled_rows == [(2, "banana"), (3, "cherry")]

    conn.close()


def test_local_storage_stage_files(tmp_path):
    storage = LocalStorage()
    base_loc = str(tmp_path)
    stage_dir = tmp_path / "stage" / "csv_imports"
    stage_dir.mkdir(parents=True)

    file1 = stage_dir / "data1.csv"
    file1.write_text("id,val\n1,10\n2,20\n")
    file2 = stage_dir / "data2.csv"
    file2.write_text("id,val\n3,30\n4,40\n")

    # List files
    meta = storage.list_stage_files(base_loc, sub_path="csv_imports")
    assert len(meta) == 2
    names = [m["name"] for m in meta]
    assert "data1.csv" in names and "data2.csv" in names

    # Path traversal protection
    with pytest.raises(PermissionError):
        storage.list_stage_files(base_loc, sub_path="../../etc")

    # Resolve stage files by pattern
    resolved_pattern = storage.resolve_stage_files(base_loc, sub_path="csv_imports", pattern="*.csv")
    assert len(resolved_pattern) == 2

    # Resolve stage files by selection
    resolved_selection = storage.resolve_stage_files(base_loc, sub_path="csv_imports", selected_files=["data1.csv"])
    assert len(resolved_selection) == 1
    assert resolved_selection[0].endswith("data1.csv")

    with pytest.raises(PermissionError):
        storage.resolve_stage_files(base_loc, sub_path="csv_imports", pattern="../secret.txt")

    with pytest.raises(ValueError):
        storage.resolve_stage_files(base_loc, sub_path="csv_imports", selected_files=["../secret.txt"])


def test_s3_storage_stubs_and_duckdb_config():
    s3 = S3Storage(
        endpoint_url="http://s3.localhost:9000",
        access_key_id="test_key",
        secret_access_key="test_secret",
        region="us-west-2",
        bucket="my-lake-bucket"
    )

    assert s3.storage_type == "s3"
    assert s3.normalize_uri("data/table") == "s3://my-lake-bucket/data/table"
    assert s3.normalize_uri("s3://custom-bucket/data") == "s3://custom-bucket/data"
    assert s3.to_path("s3://my-lake-bucket/data/table") == "my-lake-bucket/data/table"

    meta_uri, data_uri = s3.build_table_paths("s3://my-lake-bucket/tables", "sales", "public", "orders")
    assert meta_uri == "s3://my-lake-bucket/tables/sales/public/orders"
    assert data_uri == "s3://my-lake-bucket/tables/sales/public/orders/data"

    assert s3.join("s3://bucket/dir", "sub1", "sub2") == "s3://bucket/dir/sub1/sub2"

    # Test configure_duckdb on DuckDB connection
    conn = duckdb.connect()
    # Should execute SET statements without error
    s3.configure_duckdb(conn)
    conn.close()
