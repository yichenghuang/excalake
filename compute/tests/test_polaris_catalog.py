import os
import sys
import json
import pytest
from unittest.mock import patch, MagicMock

# Adjust Python path to load compute/src modules
sys.path.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from catalog import Catalog
from iceberg import IcebergCatalog, PyIcebergCatalog, PolarisCatalog, CatalogRegistry


def test_polaris_catalog_class_hierarchy():
    """
    Verifies that PolarisCatalog properly inherits from IcebergCatalog and PyIcebergCatalog.
    """
    assert issubclass(PolarisCatalog, IcebergCatalog)
    assert issubclass(PolarisCatalog, PyIcebergCatalog)
    assert issubclass(PolarisCatalog, Catalog)

    mock_raw_catalog = MagicMock()
    polaris = PolarisCatalog(raw_catalog=mock_raw_catalog, name="polaris_test")
    assert isinstance(polaris, IcebergCatalog)
    assert isinstance(polaris, PyIcebergCatalog)
    assert isinstance(polaris, Catalog)
    assert polaris.type == "polaris"
    assert polaris.name == "polaris_test"


def test_polaris_bearer_token_authentication():
    """
    Tests OAuth2 Bearer Token authentication tailored specifically for Apache Polaris.
    Verifies token exchange using username and password.
    """
    fake_token_response = json.dumps({
        "access_token": "polaris_bearer_token_xyz_123",
        "token_type": "Bearer",
        "expires_in": 3600,
        "scope": "PRINCIPAL_ROLE:ALL"
    }).encode("utf-8")

    mock_response = MagicMock()
    mock_response.read.return_value = fake_token_response
    mock_response.__enter__.return_value = mock_response
    mock_response.__exit__.return_value = None

    polaris_config = {
        "uri": "http://polaris-server:8181/api/catalog",
        "username": "polaris_admin",
        "password": "secret_polaris_password",
        "warehouse": "prod_warehouse",
        "scope": "PRINCIPAL_ROLE:ALL"
    }

    with patch("urllib.request.urlopen", return_value=mock_response) as mock_urlopen:
        catalog = PolarisCatalog(name="polaris_prod", config=polaris_config)

        # Verify authentication occurred
        assert mock_urlopen.called
        oauth_req = mock_urlopen.call_args_list[0][0][0]
        assert oauth_req.get_full_url() == "http://polaris-server:8181/api/catalog/v1/oauth/tokens"
        assert oauth_req.get_method() == "POST"
        assert oauth_req.get_header("Content-type") == "application/x-www-form-urlencoded"

        # Verify token property and auth headers
        assert catalog.token == "polaris_bearer_token_xyz_123"
        assert catalog.get_auth_headers() == {
            "Authorization": "Bearer polaris_bearer_token_xyz_123"
        }
        assert catalog.warehouse == "prod_warehouse"
        assert catalog.uri == "http://polaris-server:8181/api/catalog"


def test_polaris_preconfigured_bearer_token():
    """
    Verifies that a pre-configured Bearer token bypasses the OAuth2 network request.
    """
    polaris_config = {
        "uri": "http://polaris-server:8181/api/catalog",
        "token": "preconfigured_static_bearer_token",
        "warehouse": "warehouse_static",
        "storage": {
            "default": {"type": "filesystem", "location": "./data"}
        }
    }

    with patch("urllib.request.urlopen") as mock_urlopen:
        catalog = PolarisCatalog(name="polaris_static", config=polaris_config)
        oauth_calls = [c for c in mock_urlopen.call_args_list if "oauth/tokens" in str(c[0][0].get_full_url())]
        assert len(oauth_calls) == 0
        assert catalog.token == "preconfigured_static_bearer_token"
        assert catalog.get_auth_headers() == {
            "Authorization": "Bearer preconfigured_static_bearer_token"
        }


def test_polaris_client_id_secret_aliases():
    """
    Verifies that client_id / client_secret work as aliases for username / password.
    """
    fake_token_response = json.dumps({
        "access_token": "token_from_client_id",
        "token_type": "Bearer",
        "expires_in": 1800
    }).encode("utf-8")

    mock_response = MagicMock()
    mock_response.read.return_value = fake_token_response
    mock_response.__enter__.return_value = mock_response
    mock_response.__exit__.return_value = None

    polaris_config = {
        "uri": "http://polaris-host:8181/api/catalog",
        "client_id": "service_principal_id",
        "client_secret": "service_principal_secret",
        "warehouse": "warehouse_sp"
    }

    with patch("urllib.request.urlopen", return_value=mock_response):
        catalog = PolarisCatalog(name="polaris_sp", config=polaris_config)
        assert catalog.token == "token_from_client_id"


def test_polaris_auth_missing_credentials_validation():
    """
    Verifies validation errors when credentials or URI are missing for auth.
    """
    catalog = PolarisCatalog(name="empty_polaris")
    with pytest.raises(ValueError, match="requires username and password"):
        catalog._authenticate()


def test_polaris_multi_location_support():
    """
    Tests multi-location storage configuration across HDD, SSD, and S3 paths in PolarisCatalog.
    """
    polaris_config = {
        "token": "test_token",
        "warehouse": "multi_loc_wh",
        "storage": {
            "hdd": {
                "type": "filesystem",
                "location": "/mnt/hdd/lakehouse"
            },
            "ssd": {
                "type": "filesystem",
                "location": "/mnt/ssd/lakehouse"
            },
            "s3": {
                "type": "s3",
                "location": "s3://analytics-bucket/lakehouse"
            }
        },
        "allowed_locations": [
            "/mnt/hdd/lakehouse",
            "/mnt/ssd/lakehouse",
            "s3://analytics-bucket/lakehouse"
        ],
        "default_base_location": "/mnt/ssd/lakehouse"
    }

    catalog = PolarisCatalog(name="polaris_multi", config=polaris_config)

    # 1. Verify storage property
    storage_list = catalog.storage
    assert len(storage_list) >= 3
    storage_names = {s["name"] for s in storage_list}
    assert "hdd" in storage_names
    assert "ssd" in storage_names
    assert "s3" in storage_names

    # 2. Verify list_storage_locations
    locs = catalog.list_storage_locations()
    assert any("/mnt/hdd/lakehouse" in loc for loc in locs)
    assert any("/mnt/ssd/lakehouse" in loc for loc in locs)
    assert any("s3://analytics-bucket/lakehouse" in loc for loc in locs)

    # 3. Verify resolve_storage_location with aliases
    hdd_uri = catalog.resolve_storage_location("hdd")
    assert hdd_uri.startswith("file://") and "/mnt/hdd/lakehouse" in hdd_uri

    ssd_uri = catalog.resolve_storage_location("ssd")
    assert ssd_uri.startswith("file://") and "/mnt/ssd/lakehouse" in ssd_uri

    s3_uri = catalog.resolve_storage_location("s3")
    assert s3_uri == "s3://analytics-bucket/lakehouse"

    # Default location without alias should resolve to default_base_location (ssd)
    default_uri = catalog.resolve_storage_location()
    assert "/mnt/ssd/lakehouse" in default_uri

    # 4. Verify is_location_allowed
    assert catalog.is_location_allowed("/mnt/hdd/lakehouse/db/schema/table")
    assert catalog.is_location_allowed("/mnt/ssd/lakehouse/db/schema/table")
    assert catalog.is_location_allowed("s3://analytics-bucket/lakehouse/db/schema/table")
    assert not catalog.is_location_allowed("/unauthorized/rogue/path")
    assert not catalog.is_location_allowed("s3://unauthorized-bucket/data")

    # 5. Resolving an un-allowed location must raise ValueError
    with pytest.raises(ValueError, match="not permitted under Polaris allowed locations"):
        catalog.resolve_storage_location("/unauthorized/rogue/path")


def test_polaris_table_creation_multi_location_routing():
    """
    Tests that create_table properly routes table metadata and write.data.path
    across different storage tiers (HDD, SSD, S3).
    """
    mock_raw_catalog = MagicMock()
    mock_table = MagicMock()
    mock_raw_catalog.create_table.return_value = mock_table

    polaris_config = {
        "token": "mock_token",
        "storage": {
            "hdd": {"type": "filesystem", "location": "/mnt/hdd/data"},
            "ssd": {"type": "filesystem", "location": "/mnt/ssd/data"},
            "s3": {"type": "s3", "location": "s3://polaris-bucket/warehouse"}
        },
        "default_base_location": "/mnt/ssd/data"
    }

    catalog = PolarisCatalog(raw_catalog=mock_raw_catalog, name="polaris_test", config=polaris_config)

    # Create table on SSD (fast tier)
    mock_schema = MagicMock()
    catalog.create_table("analytics.sales.orders_fast", schema=mock_schema, storage_alias="ssd")
    
    assert mock_raw_catalog.create_table.called
    call_kwargs = mock_raw_catalog.create_table.call_args[1]
    assert "/mnt/ssd/data/analytics/sales/orders_fast" in call_kwargs["location"]
    assert "/mnt/ssd/data/analytics/sales/orders_fast/data" in call_kwargs["properties"]["write.data.path"]

    # Create table on S3 (cloud tier)
    catalog.create_table("analytics.sales.orders_cloud", schema=mock_schema, storage_alias="s3")
    call_kwargs_s3 = mock_raw_catalog.create_table.call_args[1]
    assert call_kwargs_s3["location"] == "s3://polaris-bucket/warehouse/analytics/sales/orders_cloud"
    assert call_kwargs_s3["properties"]["write.data.path"] == "s3://polaris-bucket/warehouse/analytics/sales/orders_cloud/data"

    # Create table on HDD (cold archive tier)
    catalog.create_table("archive.sales.orders_old", schema=mock_schema, storage_alias="hdd")
    call_kwargs_hdd = mock_raw_catalog.create_table.call_args[1]
    assert "/mnt/hdd/data/archive/sales/orders_old" in call_kwargs_hdd["location"]
    assert "/mnt/hdd/data/archive/sales/orders_old/data" in call_kwargs_hdd["properties"]["write.data.path"]


def test_polaris_append_data_storage_routing():
    """
    Tests append_data routing across allowed storage paths.
    """
    mock_raw_catalog = MagicMock()
    mock_table = MagicMock()
    mock_tx = MagicMock()
    mock_table.transaction.return_value = mock_tx
    mock_tx.commit_transaction.return_value = mock_table
    mock_table.name.return_value = ("analytics", "public", "events")

    polaris_config = {
        "token": "mock_token",
        "storage": {
            "hdd": {"type": "filesystem", "location": "/mnt/hdd/data"},
            "ssd": {"type": "filesystem", "location": "/mnt/ssd/data"}
        }
    }

    catalog = PolarisCatalog(raw_catalog=mock_raw_catalog, name="polaris_test", config=polaris_config)

    mock_arrow = MagicMock()
    # Append with storage routing to "hdd"
    catalog.append_data(mock_table, mock_arrow, storage_location="hdd")

    assert mock_table.transaction.called
    assert mock_tx.set_properties.called
    set_props = mock_tx.set_properties.call_args[0][0]
    assert "/mnt/hdd/data/analytics/public/events/data" in set_props["write.data.path"]
    assert mock_tx.commit_transaction.called
    assert mock_table.append.called


def test_catalog_registry_with_polaris_env(tmp_path):
    """
    Verifies that CatalogRegistry parses and registers a Polaris catalog from EXCALAKE_CATALOG_CONFIG.
    """
    polaris_data = [
        {
            "name": "excalake",
            "type": "pyiceberg",
            "config": {}
        },
        {
            "name": "polaris_warehouse",
            "type": "polaris",
            "config": {
                "uri": "http://polaris:8181/api/catalog",
                "token": "env_test_token_456",
                "warehouse": "polaris_warehouse",
                "storage": {
                    "ssd": {"type": "filesystem", "location": "./data/ssd"},
                    "s3": {"type": "s3", "location": "s3://test-bucket/lake"}
                }
            }
        }
    ]
    cfg_file = tmp_path / "polaris_catalog.json"
    cfg_file.write_text(json.dumps(polaris_data), encoding="utf-8")

    with patch.dict(os.environ, {"EXCALAKE_CATALOG_CONFIG": str(cfg_file)}):
        registry = CatalogRegistry()
        assert "polaris_warehouse" in registry.explicit_catalogs
        cat = registry.get_catalog("polaris_warehouse")
        assert isinstance(cat, PolarisCatalog)
        assert isinstance(cat, IcebergCatalog)
        assert cat.type == "polaris"
        assert cat.token == "env_test_token_456"
        assert len(cat.storage) >= 2


def test_multi_catalog_schema_table_details_resolution():
    """
    Verifies that get_schema_table_details uses the specified catalog parameter
    (e.g. 'local') rather than hardcoding 'excaflake' when multiple catalogs are configured.
    """
    from starlette.requests import Request
    from http_routes import get_schema_table_details
    import asyncio

    mock_table = MagicMock()
    mock_field = MagicMock()
    mock_field.name = "id"
    mock_field.field_type = "int"
    mock_field.optional = False
    mock_field.doc = None
    mock_table.schema().fields = [mock_field]
    mock_table.metadata_location = "file:///data/local/metadata.json"
    mock_table.properties = {}
    mock_table.current_snapshot.return_value = None
    mock_table.scan().to_arrow.return_value.slice.return_value.to_pylist.return_value = []

    mock_local_cat = MagicMock()
    mock_local_cat.load_table.return_value = mock_table

    mock_polaris_cat = MagicMock()
    # Polaris does not have the local table
    from pyiceberg.exceptions import NoSuchTableError
    mock_polaris_cat.load_table.side_effect = NoSuchTableError("Not in polaris")

    with patch("http_routes.catalog_manager") as mock_cm:
        def get_cat(name):
            if name == "local":
                return mock_local_cat
            return mock_polaris_cat

        mock_cm.get_catalog.side_effect = get_cat

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/catalog/local/databases/default/schemas/public/tables/products",
            "headers": []
        }
        request = Request(scope)

        response = asyncio.run(get_schema_table_details(
            request,
            catalog="local",
            database="default",
            schema="public",
            table="products"
        ))

        assert response.status_code == 200
        data = json.loads(response.body.decode("utf-8"))
        assert data["identifier"] == "default.public.products"
        assert len(data["schema"]) == 1
        assert data["schema"][0]["name"] == "id"
        # Verify that mock_local_cat was loaded, NOT mock_polaris_cat
        assert mock_local_cat.load_table.called
        assert not mock_polaris_cat.load_table.called


def test_polaris_startup_connection_success_and_token_reuse(capsys):
    """
    Verifies that PolarisCatalog connects on startup, acquires the access token,
    prints concise success status, and reuses the token for subsequent calls.
    """
    fake_token_response = json.dumps({
        "access_token": "reusable_polaris_token_789",
        "token_type": "Bearer",
        "expires_in": 7200
    }).encode("utf-8")

    mock_resp = MagicMock()
    mock_resp.read.return_value = fake_token_response
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    polaris_config = {
        "uri": "http://polaris-prod:8181/api/catalog",
        "username": "polaris_user",
        "password": "polaris_pass",
        "warehouse": "wh_main",
        "storage": {
            "default": {"type": "filesystem", "location": "./data"}
        }
    }

    with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
        catalog = PolarisCatalog(name="polaris_prod", config=polaris_config)

        # 1. Verify token was acquired on startup
        assert catalog.is_connected
        assert catalog.token == "reusable_polaris_token_789"
        oauth_calls_init = [c for c in mock_urlopen.call_args_list if "oauth/tokens" in str(c[0][0].get_full_url())]
        assert len(oauth_calls_init) == 1

        # 2. Verify concise success print
        captured = capsys.readouterr()
        assert "[Polaris] Connected to 'http://polaris-prod:8181/api/catalog' successfully" in captured.out
        assert "token acquired" in captured.out
        assert "catalog: 'polaris_prod'" in captured.out

        # 3. Verify token is KEPT and REUSED on subsequent calls without new network auth calls
        header1 = catalog.get_auth_headers()
        header2 = catalog.get_auth_headers()
        tok = catalog.token
        assert header1 == {"Authorization": "Bearer reusable_polaris_token_789"}
        assert header2 == {"Authorization": "Bearer reusable_polaris_token_789"}
        assert tok == "reusable_polaris_token_789"
        # OAuth endpoint should still only have been called once (token was reused, not re-requested!)
        oauth_calls_after = [c for c in mock_urlopen.call_args_list if "oauth/tokens" in str(c[0][0].get_full_url())]
        assert len(oauth_calls_after) == 1


def test_polaris_startup_connection_failure(capsys):
    """
    Verifies that when Polaris server connection fails on startup, it prints
    concise failure status without crashing the application.
    """
    import urllib.error

    polaris_config = {
        "uri": "http://offline-polaris:8181/api/catalog",
        "username": "polaris_user",
        "password": "wrong_password",
        "warehouse": "wh_offline"
    }

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):
        catalog = PolarisCatalog(name="polaris_offline", config=polaris_config)

        # Verify failed state
        assert not catalog.is_connected
        assert "Connection refused" in (catalog.connection_error or "")

        # Verify concise failure print
        captured = capsys.readouterr()
        assert "[Polaris] Connection to 'http://offline-polaris:8181/api/catalog' failed:" in captured.out
        assert "catalog: 'polaris_offline'" in captured.out


def test_polaris_management_discovery_allowed_locations(capsys):
    """
    Verifies that PolarisCatalog queries Polaris Management API on startup
    to discover allowedLocations and default-base-location directly from the server.
    """
    fake_token_response = json.dumps({
        "access_token": "mgmt_token_123",
        "token_type": "Bearer",
        "expires_in": 3600
    }).encode("utf-8")

    fake_mgmt_response = json.dumps({
        "type": "INTERNAL",
        "name": "excalake",
        "properties": {
            "default-base-location": "/data/iceberg/hdd"
        },
        "storageConfigInfo": {
            "storageType": "FILE",
            "allowedLocations": [
                "/data/iceberg/hdd",
                "/data/iceberg/ssd"
            ]
        }
    }).encode("utf-8")

    def mock_urlopen(req, *args, **kwargs):
        url = req.get_full_url() if hasattr(req, "get_full_url") else str(req)
        m = MagicMock()
        m.__enter__.return_value = m
        m.__exit__.return_value = None
        if "oauth/tokens" in url:
            m.read.return_value = fake_token_response
        elif "management" in url:
            m.read.return_value = fake_mgmt_response
        else:
            m.read.return_value = b"{}"
        return m

    polaris_config = {
        "uri": "http://localhost:8181/api/catalog",
        "warehouse": "excalake",
        "username": "root",
        "password": "secret_password"
    }

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        catalog = PolarisCatalog(name="excalake", config=polaris_config)

        # Verify discovered locations
        locs = catalog.list_storage_locations()
        assert locs == ["/data/iceberg/hdd", "/data/iceberg/ssd"]
        assert not any("compute/data" in l for l in locs)

        # Verify default base location
        assert catalog.default_base_location == "file:///data/iceberg/hdd"

        # Verify console output
        captured = capsys.readouterr()
        assert "[Polaris] Connected to 'http://localhost:8181/api/catalog' successfully" in captured.out
        assert "['/data/iceberg/hdd', '/data/iceberg/ssd']" in captured.out


def test_catalog_scoped_storage_api_endpoint():
    """
    Verifies that /app/v1/storages?catalog=<name> only returns storage locations
    configured for that specific catalog and does not include ./data when custom locations exist.
    """
    from starlette.requests import Request
    from http_routes import list_storages, get_app_storages
    import asyncio

    mock_local = MagicMock()
    mock_local.name = "local"
    mock_local.list_storage_locations.return_value = [
        "/workspace/compute/data/hdd",
        "/workspace/compute/data/ssd"
    ]
    mock_local.storage = [
        {"name": "hdd", "type": "filesystem", "location": "/workspace/compute/data/hdd"},
        {"name": "ssd", "type": "filesystem", "location": "/workspace/compute/data/ssd"}
    ]

    mock_polaris = MagicMock()
    mock_polaris.name = "excalake"
    mock_polaris.list_storage_locations.return_value = [
        "/data/iceberg/hdd",
        "/data/iceberg/ssd"
    ]
    mock_polaris.storage = [
        {"name": "hdd", "type": "filesystem", "location": "/data/iceberg/hdd"},
        {"name": "ssd", "type": "filesystem", "location": "/data/iceberg/ssd"}
    ]

    with patch("http_routes.catalog_manager") as mock_cm:
        def get_cat(name):
            if name == "local":
                return mock_local
            return mock_polaris

        mock_cm.get_catalog.side_effect = get_cat
        mock_cm._catalogs = {"local": mock_local, "excalake": mock_polaris}

        # 1. Query for 'local' catalog
        req_local = Request({
            "type": "http",
            "method": "GET",
            "path": "/app/v1/storages",
            "query_string": b"catalog=local",
            "headers": []
        })
        resp_local = asyncio.run(list_storages(req_local))
        data_local = json.loads(resp_local.body.decode("utf-8"))
        assert list(data_local.keys()) == [
            "/workspace/compute/data/hdd",
            "/workspace/compute/data/ssd"
        ]

        # 2. Query for 'excalake' (Polaris) catalog
        req_polaris = Request({
            "type": "http",
            "method": "GET",
            "path": "/app/v1/storages",
            "query_string": b"catalog=excalake",
            "headers": []
        })
        resp_polaris = asyncio.run(list_storages(req_polaris))
        data_polaris = json.loads(resp_polaris.body.decode("utf-8"))
        assert list(data_polaris.keys()) == [
            "/data/iceberg/hdd",
            "/data/iceberg/ssd"
        ]


def test_polaris_4tier_naming_and_rest_error_handling():
    """
    Verifies that PolarisCatalog properly maps 4-tier naming (excalake.default.public.products)
    to Polaris REST hierarchy by stripping the catalog prefix, translating RESTError/404/NoSuchNamespace
    to NoSuchTableError, and auto-creating hierarchical parent namespaces in Polaris.
    """
    from pyiceberg.exceptions import RESTError, NoSuchTableError
    from requests.exceptions import HTTPError
    from requests import Response
    import pyarrow as pa
    from lakehouse import arrow_to_iceberg_schema

    mock_raw_catalog = MagicMock()

    # Simulate Polaris REST catalog 404 response
    resp = Response()
    resp.status_code = 404
    resp._content = b'{"error": {"message": "Namespace does not exist: default.public", "type": "NoSuchNamespaceException", "code": 404}}'
    http_err = HTTPError(response=resp)
    rest_error = RESTError("NoSuchNamespaceException: Namespace does not exist: default.public")
    rest_error.__cause__ = http_err

    mock_raw_catalog.load_table.side_effect = rest_error

    polaris_cat = PolarisCatalog(
        name="excalake",
        raw_catalog=mock_raw_catalog,
        config={
            "uri": "http://localhost:8181/api/catalog",
            "warehouse": "excalake",
            "allowed_locations": ["/data/iceberg/hdd", "/data/iceberg/ssd"]
        }
    )

    # 1. load_table must translate RESTError/NoSuchNamespace to NoSuchTableError without crashing
    with pytest.raises(NoSuchTableError):
        polaris_cat.load_table("excalake.default.public.products")

    # Verify catalog prefix was stripped and NOT passed to raw REST catalog
    called_id = mock_raw_catalog.load_table.call_args[0][0]
    assert "excalake" not in called_id

    # 2. create_namespace must create parent namespaces hierarchically
    mock_raw_catalog.reset_mock()
    polaris_cat.create_namespace(("excalake", "default", "public"))
    created_namespaces = [call[0][0] for call in mock_raw_catalog.create_namespace.call_args_list]
    assert created_namespaces == [("default",), ("default", "public")]

    # 3. create_table must strip catalog prefix and call raw catalog with default.public.products
    mock_raw_catalog.reset_mock()
    mock_created_table = MagicMock()
    mock_raw_catalog.create_table.return_value = mock_created_table

    schema = arrow_to_iceberg_schema(pa.schema([pa.field("id", pa.int64())]))
    table = polaris_cat.create_table("excalake.default.public.products", schema=schema, location="/data/iceberg/hdd")
    create_call_id = mock_raw_catalog.create_table.call_args[0][0]
    assert create_call_id == "default.public.products"


def test_polaris_http_client_401_auto_retry_and_refresh():
    """
    Verifies that when an API request encounters HTTP 401 Unauthorized,
    PolarisHttpClient automatically refreshes the token via client_credentials
    and retries the original request exactly once with the new token.
    """
    from iceberg import PolarisHttpClient
    from requests.adapters import HTTPAdapter
    from requests import Response

    call_tokens = []

    class Mock401Adapter(HTTPAdapter):
        def send(self, request, *args, **kwargs):
            auth = request.headers.get("Authorization")
            call_tokens.append(auth)
            resp = Response()
            resp.request = request
            if auth == "Bearer refreshed_valid_token":
                resp.status_code = 200
                resp._content = b'{"status": "success"}'
            else:
                resp.status_code = 401
                resp._content = b'{"error": "Unauthorized"}'
            return resp

    client = PolarisHttpClient(
        token_endpoint="http://polaris:8181/api/catalog/v1/oauth/tokens",
        client_id="root",
        client_secret="polaris",
        initial_token="expired_token"
    )

    adapter = Mock401Adapter()
    client._session.mount("http://", adapter)
    client._session.mount("https://", adapter)

    fake_refresh_response = {
        "access_token": "refreshed_valid_token",
        "token_type": "Bearer",
        "expires_in": 3600
    }

    with patch.object(PolarisHttpClient, "fetch_bearer_token", return_value=fake_refresh_response) as mock_fetch:
        # Business logic makes a normal GET call without worrying about token expiration
        resp = client.get("http://polaris:8181/api/catalog/v1/config")

        assert resp.status_code == 200
        assert resp.json() == {"status": "success"}

        # Token was refreshed
        assert client.token == "refreshed_valid_token"
        assert mock_fetch.call_count == 1

        # The request was called with expired_token, received 401, refreshed, and retried once with new token
        assert call_tokens == [
            "Bearer expired_token",
            "Bearer refreshed_valid_token"
        ]


def test_polaris_http_client_prevents_infinite_retry_loop():
    """
    Verifies that if a retried request ALSO returns 401 Unauthorized,
    PolarisHttpClient terminates immediately and does not enter an infinite loop.
    """
    from iceberg import PolarisHttpClient
    from requests.adapters import HTTPAdapter
    from requests import Response

    call_count = 0

    class Always401Adapter(HTTPAdapter):
        def send(self, request, *args, **kwargs):
            nonlocal call_count
            call_count += 1
            resp = Response()
            resp.request = request
            resp.status_code = 401
            resp._content = b'{"error": "Permanent 401"}'
            return resp

    client = PolarisHttpClient(
        token_endpoint="http://polaris:8181/api/catalog/v1/oauth/tokens",
        client_id="root",
        client_secret="invalid_secret",
        initial_token="bad_token"
    )

    adapter = Always401Adapter()
    client._session.mount("http://", adapter)
    client._session.mount("https://", adapter)

    fake_refresh_response = {
        "access_token": "another_bad_token",
        "token_type": "Bearer",
        "expires_in": 3600
    }

    with patch.object(PolarisHttpClient, "fetch_bearer_token", return_value=fake_refresh_response) as mock_fetch:
        resp = client.get("http://polaris:8181/api/catalog/v1/config")

        # Returns the 401 response without looping infinitely
        assert resp.status_code == 401
        # Token refresh was attempted exactly once
        assert mock_fetch.call_count == 1
        # Original request + 1 retry = exactly 2 send calls
        assert call_count == 2


def test_polaris_http_client_thread_safe_concurrent_refresh():
    """
    Verifies that multiple concurrent threads encountering 401 simultaneously
    acquire the mutex and trigger only a single token refresh network call,
    while other threads reuse the refreshed token.
    """
    import threading
    import time
    from iceberg import PolarisHttpClient

    client = PolarisHttpClient(
        token_endpoint="http://polaris:8181/api/catalog/v1/oauth/tokens",
        client_id="root",
        client_secret="polaris",
        initial_token="shared_expired_token"
    )

    refresh_counter = 0

    def mock_fetch(token_endpoint, client_id, client_secret, **kwargs):
        nonlocal refresh_counter
        refresh_counter += 1
        time.sleep(0.05)  # Simulate network round-trip
        return {
            "access_token": f"token_version_{refresh_counter}",
            "expires_in": 3600
        }

    with patch.object(PolarisHttpClient, "fetch_bearer_token", side_effect=mock_fetch):
        tokens_received = []

        def worker():
            # Simulate 10 threads hitting 401 with the same expired token
            tok = client.refresh_token(failed_token="shared_expired_token")
            tokens_received.append(tok)

        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Mutex double-checked locking ensured fetch_bearer_token was called only once!
        assert refresh_counter == 1
        # All 10 threads received the exact same refreshed token
        assert len(tokens_received) == 10
        assert set(tokens_received) == {"token_version_1"}


def test_polaris_discover_catalog_storage():
    """
    Verifies that PolarisCatalog reads/discovers existing catalog storage configurations
    directly from Polaris via GET /catalogs/{warehouse} without pushing/creating catalog configs.
    """
    config_file = {
        "uri": "http://polaris-server:8181/api/catalog",
        "client_id": "root",
        "client_secret": "polaris",
        "warehouse": "local-polaris"
    }
    catalog_file = PolarisCatalog.from_config("local-polaris", config_file)
    catalog_file._http_client._token = "test_token_123"

    mock_discovery_response = {
        "name": "local-polaris",
        "type": "INTERNAL",
        "properties": {
            "default-base-location": "file:///data/iceberg/hdd"
        },
        "storageConfigInfo": {
            "storageType": "FILE",
            "allowedLocations": ["file:///data/iceberg/hdd", "file:///data/iceberg/ssd"]
        }
    }

    called_methods = []

    def mock_urlopen(req, timeout=10):
        url = req.full_url
        method = req.get_method()
        called_methods.append((method, url))
        if method == "GET" and "local-polaris" in url:
            resp = MagicMock()
            resp.status = 200
            resp.read.return_value = json.dumps(mock_discovery_response).encode("utf-8")
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = None
            return resp
        resp_default = MagicMock()
        resp_default.status = 200
        resp_default.read.return_value = b"{}"
        resp_default.__enter__.return_value = resp_default
        resp_default.__exit__.return_value = None
        return resp_default

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        success = catalog_file._discover_management_storage()
        assert success is True
        # Verify NO POST calls were made to create catalogs
        assert not any(m == "POST" and "catalogs" in u for m, u in called_methods)
        # Verify storage configuration was discovered
        assert "file:///data/iceberg/hdd" in catalog_file.allowed_locations
        assert "file:///data/iceberg/ssd" in catalog_file.allowed_locations
        assert catalog_file.default_base_location == "file:///data/iceberg/hdd"


def test_hyphenated_catalog_get_table_source():
    """
    Verifies that get_table_source cleanly sanitizes hyphenated catalog names like 'local-polaris'
    so that SQL AST rewriting via sqlglot does not fail with subtraction parse errors.
    """
    import duckdb
    import pyarrow as pa
    import sqlglot
    from sqlglot import exp

    mock_table = MagicMock()
    mock_table.scan.return_value.to_arrow.return_value = pa.Table.from_pydict({"id": [1, 2], "val": ["a", "b"]})

    catalog = PolarisCatalog.from_config("local-polaris", {
        "uri": "http://polaris-server:8181/api/catalog",
        "client_id": "root",
        "client_secret": "polaris",
        "warehouse": "local-polaris"
    })

    with patch.object(catalog, "load_table", return_value=mock_table):
        conn = duckdb.connect()
        tbl_src = catalog.get_table_source(conn, "local-polaris.default.public.products", database="default", schema="public")

        # Hyphen must be converted to underscore in registered identifier
        assert "-" not in tbl_src
        assert "local_polaris" in tbl_src

        # sqlglot must parse this into exp.Table without syntax/subtraction errors
        table_node = sqlglot.parse_one(tbl_src, into=exp.Table)
        assert isinstance(table_node, exp.Table)

        # Querying the registered view in DuckDB must succeed
        res = conn.execute(f"SELECT COUNT(*) FROM {tbl_src};").fetchone()
        assert res[0] == 2

        # Direct table name fallback view must also exist
        res_direct = conn.execute('SELECT COUNT(*) FROM "products";').fetchone()
        assert res_direct[0] == 2
        conn.close()


def test_polaris_create_table_s3_storage_no_file_prefix():
    """
    Verifies that PolarisCatalog.create_table creates tables using clean 's3://...' URIs
    without prepending 'file://', and strips any accidental 'file://s3://' prefixes.
    """
    mock_raw_catalog = MagicMock()
    mock_raw_catalog.create_table.return_value = MagicMock()

    catalog = PolarisCatalog.from_config("polaris", {
        "uri": "http://polaris-server:8181/api/catalog",
        "client_id": "root",
        "client_secret": "polaris",
        "warehouse": "polaris",
        "storage": {
            "type": "s3",
            "endpoint": "http://192.168.1.79:8333",
            "scope": "s3://sw-warehouse"
        }
    })
    catalog._catalog = mock_raw_catalog

    # 1. Test create_table with no explicit location (auto-derived from S3 storage default)
    schema = MagicMock()
    catalog.create_table("polaris.default.public.products", schema=schema)

    assert mock_raw_catalog.create_table.called
    call_args = mock_raw_catalog.create_table.call_args
    passed_loc = call_args.kwargs.get("location")
    passed_props = call_args.kwargs.get("properties")

    assert passed_loc == "s3://sw-warehouse/default/public/products"
    assert "file://" not in passed_loc
    assert passed_props["write.data.path"] == "s3://sw-warehouse/default/public/products/data"
    assert "file://" not in passed_props["write.data.path"]

    # 2. Test create_table when accidental 'file://s3://...' is passed
    mock_raw_catalog.create_table.reset_mock()
    catalog.create_table(
        "polaris.default.public.products",
        schema=schema,
        location="file://s3://sw-warehouse/default/public/products",
        properties={"write.data.path": "file://s3://sw-warehouse/default/public/products/data"}
    )
    call_args2 = mock_raw_catalog.create_table.call_args
    passed_loc2 = call_args2.kwargs.get("location")
    passed_props2 = call_args2.kwargs.get("properties")

    assert passed_loc2 == "s3://sw-warehouse/default/public/products"
    assert not passed_loc2.startswith("file://")
    assert passed_props2["write.data.path"] == "s3://sw-warehouse/default/public/products/data"
    assert not passed_props2["write.data.path"].startswith("file://")


def test_polaris_rest_catalog_disables_vended_credentials_for_direct_s3():
    """
    Verifies that PolarisRestCatalog automatically suppresses the
    'X-Iceberg-Access-Delegation: vended-credentials' header when S3 direct credentials
    are supplied (e.g. for SeaweedFS), preventing Polaris vending errors.
    """
    import requests
    from iceberg import PolarisRestCatalog, PolarisHttpClient

    http_client = MagicMock(spec=PolarisHttpClient)
    http_client.token = "test_token"

    # With S3 endpoint/keys
    with patch.object(PolarisRestCatalog, "_fetch_config", return_value=None):
        cat_s3 = PolarisRestCatalog("polaris_s3", http_client, **{
            "uri": "http://localhost:8181/api/catalog",
            "s3.endpoint": "http://192.168.1.79:8333",
            "s3.access-key-id": "KEY123",
            "s3.secret-access-key": "SECRET123"
        })
        session_s3 = requests.Session()
        cat_s3._config_headers(session_s3)
        assert "X-Iceberg-Access-Delegation" not in session_s3.headers


def test_pyiceberg_catalog_flexible_list_tables():
    """
    Verifies that IcebergCatalog.list_tables accepts:
      - 1 argument: namespace tuple e.g. ('default', 'public')
      - 2 arguments: database, schema
      - 3 arguments: conn, database, schema
    without raising TypeError: missing required positional arguments.
    """
    from iceberg import PyIcebergCatalog

    mock_raw = MagicMock()
    mock_raw.list_tables.return_value = [("default", "public", "tbl1"), ("default", "public", "tbl2")]

    cat = PyIcebergCatalog(mock_raw, name="local")

    # 1 arg (namespace tuple)
    res1 = cat.list_tables(("default", "public"))
    assert res1 == ["tbl1", "tbl2"]

    # 2 args (database, schema)
    res2 = cat.list_tables("default", "public")
    assert res2 == ["tbl1", "tbl2"]

    # 3 args (conn, database, schema)
    conn = MagicMock()
    res3 = cat.list_tables(conn, "default", "public")
    assert res3 == ["tbl1", "tbl2"]


def test_polaris_warehouses_not_registered_if_not_in_polaris(tmp_path, monkeypatch):
    """
    Verifies that if a warehouse in the 'warehouses' array does not exist in Polaris,
    it is NOT registered into Polaris or Excalake, and no creation requests are sent.
    """
    from iceberg import PolarisRestCatalog
    cfg = {
        "catalogs": [
            {
                "type": "polaris",
                "config": {
                    "uri": "http://polaris:8181/api/catalog",
                    "client_id": "root",
                    "client_secret": "polaris",
                    "warehouses": ["existing_warehouse", "missing_warehouse"]
                }
            }
        ]
    }
    cfg_file = tmp_path / "catalog.cfg"
    cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("EXCALAKE_CATALOG", str(cfg_file))

    def mock_urlopen(req, timeout=10):
        url = req.full_url
        method = req.get_method()
        # Assert NO POST requests are sent to create catalogs
        assert not (method == "POST" and "catalogs" in url)
        if "oauth/tokens" in url:
            resp = MagicMock()
            resp.read.return_value = json.dumps({"access_token": "tok_123", "token_type": "bearer", "expires_in": 3600}).encode()
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = None
            return resp
        elif "existing_warehouse" in url:
            resp = MagicMock()
            resp.read.return_value = json.dumps({
                "name": "existing_warehouse",
                "storageConfigInfo": {"storageType": "FILE", "allowedLocations": ["file:///data/iceberg/hdd"]}
            }).encode()
            resp.__enter__.return_value = resp
            resp.__exit__.return_value = None
            return resp
        else:
            import urllib.error
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    with patch("urllib.request.urlopen", side_effect=mock_urlopen):
        with patch.object(PolarisRestCatalog, "_fetch_config", return_value=None):
            registry = CatalogRegistry()
            assert "existing_warehouse" in registry.explicit_catalogs
            assert "missing_warehouse" not in registry.explicit_catalogs








