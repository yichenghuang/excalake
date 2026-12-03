import json
import pytest
from starlette.testclient import TestClient

import main
from state import db_instance
from mcp import mcp, tools


@pytest.fixture(autouse=True)
def setup_test_tables():
    """Sets up standard test tables in DuckDB for MCP tool verification."""
    conn = db_instance.cursor()
    conn.execute("CREATE OR REPLACE TABLE mcp_test_users (id INTEGER, name VARCHAR, score DOUBLE);")
    conn.execute("""
        INSERT INTO mcp_test_users VALUES
        (1, 'Alice', 95.5),
        (2, 'Bob', 88.0),
        (3, 'Charlie', 72.3),
        (4, 'Diana', 99.1);
    """)
    yield
    try:
        conn.execute("DROP TABLE IF EXISTS mcp_test_users;")
    except Exception:
        pass
    finally:
        conn.close()


def test_mcp_list_tables():
    """Verifies list_tables MCP tool returns registered DuckDB and Iceberg tables."""
    raw_res = tools.list_tables()
    data = json.loads(raw_res)
    assert isinstance(data, list)
    table_names = [t.get("table_name") for t in data]
    assert "mcp_test_users" in table_names


def test_mcp_get_table_schema_success():
    """Verifies get_table_schema returns column definitions and sample rows."""
    raw_res = tools.get_table_schema("mcp_test_users")
    data = json.loads(raw_res)
    assert data["table"] == "mcp_test_users"
    col_names = [c["name"] for c in data["columns"]]
    assert col_names == ["id", "name", "score"]
    assert len(data["sample_rows"]) == 3  # capped at 3 sample rows
    assert data["sample_rows"][0] == [1, "Alice", 95.5]


def test_mcp_get_table_schema_missing_and_invalid():
    """Verifies get_table_schema returns descriptive error for non-existent or invalid tables."""
    res_missing = json.loads(tools.get_table_schema("non_existent_table_xyz"))
    assert "error" in res_missing
    assert "not found or cannot be described" in res_missing["error"]

    res_empty = json.loads(tools.get_table_schema("   "))
    assert "error" in res_empty


def test_mcp_query_data_select():
    """Verifies query_data executes read-only SELECT and returns columns and rows."""
    raw_res = tools.query_data("SELECT id, name FROM mcp_test_users WHERE score > 80 ORDER BY score DESC")
    data = json.loads(raw_res)
    assert "error" not in data
    assert data["columns"] == ["id", "name"]
    assert data["row_count"] == 3
    assert data["rows"][0] == [4, "Diana"]
    assert data["rows"][1] == [1, "Alice"]


def test_mcp_query_data_with_cte():
    """Verifies query_data executes read-only WITH queries."""
    raw_res = tools.query_data("WITH top_users AS (SELECT * FROM mcp_test_users WHERE score >= 90) SELECT name FROM top_users")
    data = json.loads(raw_res)
    assert "error" not in data
    assert data["columns"] == ["name"]
    names = [r[0] for r in data["rows"]]
    assert set(names) == {"Alice", "Diana"}


def test_mcp_query_data_blocks_mutations():
    """Verifies query_data strictly blocks DDL, DML, and administrative statements."""
    # INSERT
    res_insert = json.loads(tools.query_data("INSERT INTO mcp_test_users VALUES (5, 'Eve', 85.0)"))
    assert "Permission denied" in res_insert.get("error", "")

    # DROP
    res_drop = json.loads(tools.query_data("DROP TABLE mcp_test_users"))
    assert "Permission denied" in res_drop.get("error", "")

    # UPDATE
    res_update = json.loads(tools.query_data("UPDATE mcp_test_users SET score = 100 WHERE id = 1"))
    assert "Permission denied" in res_update.get("error", "")

    # DELETE
    res_delete = json.loads(tools.query_data("DELETE FROM mcp_test_users WHERE id = 1"))
    assert "Permission denied" in res_delete.get("error", "")

    # ATTACH / PRAGMA
    res_attach = json.loads(tools.query_data("ATTACH ':memory:' AS hack_db"))
    assert "Permission denied" in res_attach.get("error", "")


def test_mcp_query_data_syntax_error():
    """Verifies query_data returns descriptive DuckDB syntax error strings for agent self-correction."""
    res = json.loads(tools.query_data("SELECT col_unknown FROM mcp_test_users"))
    assert "error" in res
    assert "DuckDB execution error" in res["error"] or "col_unknown" in res["error"]


def test_mcp_http_endpoint_auth(monkeypatch):
    """Verifies Bearer token authentication and query param token on /mcp Starlette endpoint."""
    monkeypatch.setattr(main, "ACCESS_TOKEN", "test_secure_mcp_token_xyz")

    with TestClient(main.app) as client:
        init_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-ai-agent", "version": "1.0.0"}
            }
        }
        headers_sse = {"Accept": "application/json, text/event-stream"}

        # 1. No token -> 401 Unauthorized
        res_no_auth = client.post("/mcp", json=init_body, headers=headers_sse)
        assert res_no_auth.status_code == 401
        assert "WWW-Authenticate" in res_no_auth.headers

        # 2. Bad token -> 401 Unauthorized
        res_bad_auth = client.post("/mcp", json=init_body, headers={
            **headers_sse,
            "Authorization": "Bearer wrong_token_abc"
        })
        assert res_bad_auth.status_code == 401

        # 3. Valid Bearer token -> 200 OK
        res_ok = client.post("/mcp", json=init_body, headers={
            **headers_sse,
            "Authorization": "Bearer test_secure_mcp_token_xyz"
        })
        assert res_ok.status_code == 200

        # 4. Valid query param token (?token=...) -> 200 OK
        res_query_param = client.post("/mcp?token=test_secure_mcp_token_xyz", json=init_body, headers=headers_sse)
        assert res_query_param.status_code == 200


def test_mcp_streamable_delete_session(monkeypatch):
    """Verifies DELETE /mcp terminates the session cleanly with 200 OK (Grok custom connector lifecycle)."""
    monkeypatch.setattr(main, "ACCESS_TOKEN", "test_secure_mcp_token_xyz")

    with TestClient(main.app) as client:
        init_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "grok", "version": "1.0.0"}
            }
        }
        headers = {
            "Authorization": "Bearer test_secure_mcp_token_xyz",
            "Accept": "application/json, text/event-stream"
        }
        res_init = client.post("/mcp", json=init_body, headers=headers)
        assert res_init.status_code == 200
        session_id = res_init.headers.get("mcp-session-id")

        del_headers = dict(headers)
        if session_id:
            del_headers["mcp-session-id"] = session_id
        res_del = client.delete("/mcp", headers=del_headers)
        assert res_del.status_code in (200, 204)

