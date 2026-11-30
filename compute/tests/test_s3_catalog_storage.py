import os
import json
import pytest
import duckdb

from storage import (
    Storage,
    S3Storage,
    LocalStorage,
    default_storage,
    get_storage,
    generate_duckdb_s3_secret_sql,
    register_s3_storage,
    init_duckdb_storage_connection
)
from iceberg import CatalogRegistry


def test_generate_duckdb_s3_secret_sql_seaweedfs():
    storage_cfg = {
        "type": "s3",
        "endpoint": "http://127.0.0.1:8333",
        "access_key_id": "A7F39C2E8B1D40FA",
        "secret_access_key": "mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG",
        "scope": "s3://sw-warehouse",
        "url_style": "path",
        "use_ssl": False,
        "region": "us-east-1"
    }

    sql = generate_duckdb_s3_secret_sql(storage_cfg, secret_name="s3_sw_test")
    assert sql is not None
    assert "CREATE OR REPLACE TEMPORARY SECRET s3_sw_test" in sql
    assert "TYPE S3" in sql
    assert "KEY_ID 'A7F39C2E8B1D40FA'" in sql
    assert "SECRET 'mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG'" in sql
    # Protocol stripped
    assert "ENDPOINT '127.0.0.1:8333'" in sql
    assert "http://" not in sql
    assert "URL_STYLE 'path'" in sql
    assert "USE_SSL false" in sql
    assert "SCOPE 's3://sw-warehouse'" in sql
    assert "REGION 'us-east-1'" in sql

    # Verify execution in DuckDB
    conn = duckdb.connect()
    conn.execute(sql)
    secrets = conn.execute("SELECT name, type, scope FROM duckdb_secrets() WHERE name='s3_sw_test';").fetchall()
    assert len(secrets) == 1
    assert secrets[0][0] == "s3_sw_test"
    assert secrets[0][1] == "s3"
    assert "s3://sw-warehouse" in secrets[0][2]
    conn.close()


def test_generate_duckdb_s3_secret_sql_aws_endpoint_omitted():
    # Standard AWS S3 endpoint should omit ENDPOINT
    aws_storage_cfg = {
        "type": "s3",
        "endpoint": "https://s3.us-east-1.amazonaws.com",
        "access_key_id": "AKIAIOSFODNN7EXAMPLE",
        "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        "scope": "s3://aws-lake-bucket",
        "region": "us-east-1"
    }

    sql = generate_duckdb_s3_secret_sql(aws_storage_cfg, secret_name="s3_aws_test")
    assert sql is not None
    assert "ENDPOINT" not in sql
    assert "USE_SSL true" in sql
    assert "SCOPE 's3://aws-lake-bucket'" in sql

    conn = duckdb.connect()
    conn.execute(sql)
    secrets = conn.execute("SELECT name, type FROM duckdb_secrets() WHERE name='s3_aws_test';").fetchall()
    assert len(secrets) == 1
    conn.close()


def test_generate_duckdb_s3_secret_sql_sts_returns_none():
    # STS endpoint without static secret should not generate static SECRET
    sts_storage_cfg = {
        "type": "s3",
        "endpoint": "https://sts.amazonaws.com",
        "access_key_id": "ASIAIOSFODNN7EXAMPLE",
        "region": "us-east-1"
    }

    sql = generate_duckdb_s3_secret_sql(sts_storage_cfg)
    assert sql is None


def test_s3_storage_apis():
    storage_cfg = {
        "type": "s3",
        "endpoint": "http://127.0.0.1:8333",
        "access_key_id": "A7F39C2E8B1D40FA",
        "secret_access_key": "mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG",
        "scope": "s3://sw-warehouse",
        "url_style": "path",
        "use_ssl": False,
        "region": "us-east-1"
    }

    s3 = S3Storage.from_config(storage_cfg, catalog_name="excalake")
    assert s3.storage_type == "s3"
    assert s3.bucket == "sw-warehouse"
    assert s3.use_ssl is False

    # URI and path resolution
    assert s3.normalize_uri("sales/orders") == "s3://sw-warehouse/sales/orders"
    assert s3.normalize_uri("s3://other-bucket/raw") == "s3://other-bucket/raw"
    assert s3.to_path("s3://sw-warehouse/sales/orders") == "sw-warehouse/sales/orders"

    meta_uri, data_uri = s3.build_table_paths("s3://sw-warehouse", "default", "public", "products")
    assert meta_uri == "s3://sw-warehouse/default/public/products"
    assert data_uri == "s3://sw-warehouse/default/public/products/data"

    assert s3.join("s3://sw-warehouse/db", "schema", "table") == "s3://sw-warehouse/db/schema/table"

    # DuckDB configuration
    conn = duckdb.connect()
    s3.configure_duckdb(conn)
    sec_names = [s[0] for s in conn.execute("SELECT name FROM duckdb_secrets();").fetchall()]
    assert any("s3" in name for name in sec_names)
    conn.close()


def test_excalake_catalog_parsing_with_s3_storage(tmp_path, monkeypatch):
    catalog_config = {
        "name": "excalake_s3_test",
        "type": "polaris",
        "config": {
            "uri": "http://localhost:8181/api/catalog",
            "warehouse": "excalake",
            "client_id": "root",
            "client_secret": "polaris",
            "storage": {
                "type": "s3",
                "endpoint": "http://127.0.0.1:8333",
                "access_key_id": "A7F39C2E8B1D40FA",
                "secret_access_key": "mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG",
                "scope": "s3://sw-warehouse",
                "url_style": "path",
                "use_ssl": False,
                "region": "us-east-1"
            }
        }
    }

    cfg_file = tmp_path / "s3_catalog.json"
    cfg_file.write_text(json.dumps(catalog_config), encoding="utf-8")
    monkeypatch.setenv("EXCALAKE_CATALOG_CONFIG", str(cfg_file))

    registry = CatalogRegistry()
    assert "excalake_s3_test" in registry.explicit_catalogs

    # Verify that get_storage resolves the S3 storage for s3://sw-warehouse URIs
    resolved_storage = get_storage("s3://sw-warehouse/default/public/products")
    assert isinstance(resolved_storage, S3Storage)
    assert resolved_storage.bucket == "sw-warehouse"

    # Verify that new DuckDB connections get the S3 secret
    conn = duckdb.connect()
    init_duckdb_storage_connection(conn)
    secrets = conn.execute("SELECT name, type, scope FROM duckdb_secrets();").fetchall()
    assert len(secrets) > 0
    scopes = [str(s[2]) for s in secrets]
    assert any("s3://sw-warehouse" in sc for sc in scopes)
    conn.close()


def test_excalake_catalog_multi_catalog_parsing(tmp_path, monkeypatch):
    catalog_str = """[{"name":"local","type":"pyiceberg","config":{"storage":{"type":"filesystem","locations":["./data/iceberg/hdd","./data/iceberg/ssd"]}}},{"name":"local-polaris","type":"polaris","config":{"uri":"http://localhost:8181/api/catalog","warehouse":"local-polaris","client_id":"root","client_secret":"polaris","storage":{"type":"filesystem","default_base_location":"file:///data/iceberg/hdd","locations":["file:///data/iceberg/hdd","file:///data/iceberg/ssd"]}}},{"name":"polaris","type":"polaris","config":{"uri":"http://localhost:8181/api/catalog","warehouse":"polaris","client_id":"root","client_secret":"polaris","storage":{"type":"s3","endpoint":"http://192.168.1.79:8333","access_key_id":"A7F39C2E8B1D40FA","secret_access_key":"mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG","scope":"s3://sw-warehouse","url_style":"path","use_ssl":false,"region":"us-east-1"}}}]"""

    cfg_file = tmp_path / "multi_catalog.json"
    cfg_file.write_text(catalog_str, encoding="utf-8")
    monkeypatch.setenv("EXCALAKE_CATALOG_CONFIG", str(cfg_file))

    registry = CatalogRegistry()
    assert "local" in registry.explicit_catalogs
    assert "local-polaris" in registry.explicit_catalogs
    assert "polaris" in registry.explicit_catalogs

    # Verify local (pyiceberg)
    cat_local = registry.get_catalog("local")
    assert cat_local.type == "pyiceberg"
    assert len(cat_local.storage) == 2

    # Verify local-polaris (polaris with filesystem)
    cat_local_polaris = registry.get_catalog("local-polaris")
    assert cat_local_polaris.type == "polaris"
    assert "file:///data/iceberg/hdd" in cat_local_polaris.allowed_locations
    assert "file:///data/iceberg/ssd" in cat_local_polaris.allowed_locations
    assert cat_local_polaris.default_base_location == "file:///data/iceberg/hdd"

    # Verify polaris (polaris with S3 SeaweedFS)
    cat_polaris = registry.get_catalog("polaris")
    assert cat_polaris.type == "polaris"
    assert "s3://sw-warehouse" in cat_polaris.allowed_locations
    assert cat_polaris.default_base_location == "s3://sw-warehouse"

    # Verify DuckDB secret creation for polaris S3
    conn = duckdb.connect()
    init_duckdb_storage_connection(conn)
    secrets = conn.execute("SELECT name, type, scope FROM duckdb_secrets() WHERE name='s3_polaris';").fetchall()
    assert len(secrets) == 1
    assert "s3://sw-warehouse" in secrets[0][2]
    conn.close()


def test_excalake_catalog_config_missing_file_fallback(monkeypatch):
    """
    Verifies that a non-existent file path in EXCALAKE_CATALOG_CONFIG
    logs an error and safely falls back to default 'excalake' SQLite catalog.
    """
    monkeypatch.setenv("EXCALAKE_CATALOG_CONFIG", "/nonexistent/test/path/catalogs.json")
    registry = CatalogRegistry()
    assert "excalake" in registry.explicit_catalogs
    cat = registry.get_catalog("excalake")
    assert cat.type == "pyiceberg"


def test_excalake_catalog_config_invalid_json_fallback(tmp_path, monkeypatch):
    """
    Verifies that invalid JSON syntax in EXCALAKE_CATALOG_CONFIG file
    logs an error and safely falls back to default 'excalake' SQLite catalog.
    """
    bad_file = tmp_path / "corrupted_catalogs.json"
    bad_file.write_text("{this is not valid json!}", encoding="utf-8")
    monkeypatch.setenv("EXCALAKE_CATALOG_CONFIG", str(bad_file))
    registry = CatalogRegistry()
    assert "excalake" in registry.explicit_catalogs
    cat = registry.get_catalog("excalake")
    assert cat.type == "pyiceberg"


def test_new_catalog_cfg_schema_with_storages_and_warehouses(tmp_path, monkeypatch):
    """
    Verifies the new catalog.cfg schema format with top-level 'storages' and 'catalogs',
    environment variable expansion (${VAR}), and 'warehouses' array in Polaris config.
    """
    monkeypatch.setenv("S3_SW_ACCESS_KEY", "A7F39C2E8B1D40FA")
    monkeypatch.setenv("S3_SW_SECRET_KEY", "mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG")
    monkeypatch.setenv("POLARIS_CLIENT_ID", "root")
    monkeypatch.setenv("POLARIS_CLIENT_SECRET", "polaris")

    cfg_content = """{
  "storages": [
    {
      "type": "s3",
      "endpoint": "http://192.168.1.79:8333",
      "prefixes": ["s3://sw-warehouse"],
      "access_key_id": "${S3_SW_ACCESS_KEY}",
      "secret_access_key": "${S3_SW_SECRET_KEY}",
      "use_ssl": false
    }
  ],
  "catalogs": [
    {
      "name": "local",
      "type": "pyiceberg",
      "config": {
        "storage": {
          "type": "filesystem",
          "locations": ["./data/iceberg/hdd", "./data/iceberg/ssd"]
        }
      }
    },
    {
      "type": "polaris",
      "config": {
        "uri": "http://localhost:8181/api/catalog",
        "client_id": "${POLARIS_CLIENT_ID}",
        "client_secret": "${POLARIS_CLIENT_SECRET}",
        "warehouses": ["local-polaris", "polaris"]
      }
    }
  ]
}"""

    cfg_file = tmp_path / "catalog.cfg"
    cfg_file.write_text(cfg_content, encoding="utf-8")
    monkeypatch.setenv("EXCALAKE_CATALOG", str(cfg_file))

    registry = CatalogRegistry()
    assert "local" in registry.explicit_catalogs
    assert "local-polaris" in registry.explicit_catalogs
    assert "polaris" in registry.explicit_catalogs

    # Verify DuckDB secret registered for the prefix
    conn = duckdb.connect()
    init_duckdb_storage_connection(conn)
    secrets = conn.execute("SELECT name, type, scope FROM duckdb_secrets();").fetchall()
    scopes = [str(s[2]) for s in secrets]
    assert any("s3://sw-warehouse" in sc for sc in scopes)
    conn.close()

    # Verify S3Storage resolved for the prefix with expanded env vars
    store = get_storage("s3://sw-warehouse/default/public/products")
    assert isinstance(store, S3Storage)
    assert store.endpoint_url == "http://192.168.1.79:8333"
    assert store.access_key_id == "A7F39C2E8B1D40FA"
    assert store.secret_access_key == "mK8yvT4N9wP2xL5qR8sU1vW4zB7eA0dG"


