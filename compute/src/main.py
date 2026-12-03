import os
import uuid
import secrets
from contextlib import asynccontextmanager
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.routing import Route, WebSocketRoute, Mount
from starlette.staticfiles import StaticFiles
from starlette.responses import HTMLResponse, JSONResponse

from state import load_env_file, load_bashrc_env, COMPUTE_DIR
from mcp import mcp, mcp_http_app, mcp_sse_app

# MCP SSE & Streamable HTTP handlers
sse_endpoint = mcp_sse_app.routes[0].endpoint
messages_app = mcp_sse_app.routes[1].app
streamable_http_asgi = mcp_http_app.routes[0].endpoint

class MCPDualASGIApp:
    """
    Seamlessly dispatches between SSE transport and Streamable HTTP transport:
    - If client connects with GET / HEAD (standard SSE for Grok, Claude, Cursor), delegates to sse_endpoint.
    - If client connects with POST, delegates to streamable_http_asgi.
    """
    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            if scope["method"] in ("GET", "HEAD"):
                request = Request(scope, receive, send)
                response = await sse_endpoint(request)
                await response(scope, receive, send)
                return
        await streamable_http_asgi(scope, receive, send)

mcp_dual_app = MCPDualASGIApp()

# Load environment configuration from compute/.env and ~/.bashrc
load_env_file(os.path.join(COMPUTE_DIR, ".env"))
load_bashrc_env()

# Read the workspace ACCESS_TOKEN from environment (EXCALAKE_TOKEN or WORKSPACE_TOKEN)
ACCESS_TOKEN = os.environ.get("EXCALAKE_TOKEN", "").strip() or os.environ.get("WORKSPACE_TOKEN", "").strip()

# Symmetrically read EXCALAKE_UI flag
excalake_ui = os.environ.get("EXCALAKE_UI", "false").lower().strip() == "true"

@asynccontextmanager
async def lifespan(app: Starlette):
    global ACCESS_TOKEN
    is_auto_generated = False
    if not ACCESS_TOKEN:
        ACCESS_TOKEN = secrets.token_urlsafe(32)
        is_auto_generated = True

    import sys
    p = 8000
    # Dynamically scan sys.argv for `--port` command line overrides from uvicorn
    for i, arg in enumerate(sys.argv):
        if arg == "--port" and i + 1 < len(sys.argv):
            if sys.argv[i + 1].isdigit():
                p = int(sys.argv[i + 1])
                break
        elif arg.startswith("--port="):
            val = arg.split("=", 1)[1]
            if val.isdigit():
                p = int(val)
                break
    else:
        # Symmetrically fall back to PORT environment variable
        p_env = os.environ.get("PORT", "").strip()
        if p_env.isdigit():
            p = int(p_env)

    print("\n" + "=" * 54)
    print("✦ EXCALAKE ACTIVE ACCESS TOKEN (MCP & WORKSPACE): ✦")
    print(f"  {ACCESS_TOKEN}")
    if is_auto_generated:
        print("  (Auto-generated local token; set EXCALAKE_TOKEN to configure)")
    if excalake_ui:
        print("\n✦ QUICK CONNECT LINK (CLICK TO AUTO-UNLOCK WORKSPACE): ✦")
        print(f"  http://localhost:{p}/?token={ACCESS_TOKEN}")
    print(f"\n✦ MCP SERVER ENDPOINTS: ✦")
    print(f"  Streamable HTTP: http://localhost:{p}/mcp")
    print(f"  Server-Sent Events (SSE): http://localhost:{p}/sse  (or /mcp/sse)")
    print("=" * 54 + "\n")
        
    import asyncio
    from cleanup_worker import start_ttl_cleanup_worker
    
    # Symmetrically spawn the background TTL cleanup task in Starlette's event loop
    cleanup_task = asyncio.create_task(start_ttl_cleanup_worker(default_ttl_minutes=30, check_interval_seconds=60))
    
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass
        if hasattr(mcp, "session_manager") and hasattr(mcp.session_manager, "_has_started"):
            mcp.session_manager._has_started = False

class MCPAuthMiddleware:
    """
    Validates Bearer token authentication on all incoming requests to MCP endpoints (/mcp, /sse, /messages).
    Accepts Bearer token in 'Authorization: Bearer <token>' header or '?token=<token>' query parameter.
    Implements pure ASGI interface to prevent BaseHTTPMiddleware TaskGroup cancellation crashes on streaming/disconnect.
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if (
                path in ("/mcp", "/sse", "/messages")
                or path.startswith(("/mcp/", "/messages/", "/sse/"))
            ):
                # Allow CORS preflight requests without auth
                if scope.get("method") == "OPTIONS":
                    await self.app(scope, receive, send)
                    return

                # Extract Authorization header
                headers = dict(scope.get("headers", []))
                auth_header = headers.get(b"authorization", b"").decode("latin-1")
                token = None
                if auth_header.startswith("Bearer "):
                    token = auth_header[7:].strip()
                elif not token:
                    query_string = scope.get("query_string", b"").decode("latin-1")
                    import urllib.parse
                    params = urllib.parse.parse_qs(query_string)
                    token = params.get("token", [None])[0]

                import main
                active_token = getattr(main, "ACCESS_TOKEN", ACCESS_TOKEN)
                if not token or token != active_token:
                    response = JSONResponse(
                        {
                            "status": "unauthorized",
                            "message": "Invalid or missing Bearer access token for MCP endpoint."
                        },
                        status_code=401,
                        headers={"WWW-Authenticate": 'Bearer realm="Excalake-MCP"'}
                    )
                    await response(scope, receive, send)
                    return

        await self.app(scope, receive, send)

async def verify_token_endpoint(request):
    """
    Validates the workspace access token from Authorization bearer header or query parameters.
    Returns HTTP 200 on success, or 401 on failure.
    """
    auth_header = request.headers.get("Authorization")
    token = auth_header[7:].strip() if auth_header and auth_header.startswith("Bearer ") else None
    if not token:
        token = request.query_params.get("token")

    if token == ACCESS_TOKEN:
        return JSONResponse({"status": "success", "message": "Token verified"}, status_code=200)
    return JSONResponse({"status": "unauthorized", "message": "Invalid access token"}, status_code=401)

from http_routes import (
    HealthEndpoint, submit_statement, submit_job,
    get_task_status, get_task_results, cancel_task,
    get_catalog_namespaces, get_catalog_databases,
    get_catalog_tables, get_catalog_schema,
    open_namespace, close_namespace, query_metadata_endpoint,
    get_namespace_metadata, get_app_storages, get_app_namespaces,
    get_table_snapshots, expire_table_snapshots,
    list_storages, get_storage_details, list_catalogs,
    list_catalog_databases, list_database_schemas, list_schema_tables, create_schema_table,
    get_schema_table_details, drop_schema_table,
    get_schema_table_snapshots, expire_schema_table_snapshots,
    catalogs_connection_open, catalogs_connection_list,
    catalogs_connection_get, catalogs_connection_disconnect,
    explore_stage, inspect_stage, execute_ingest
)
from ws_routes import QueryWebSocketEndpoint

routes = [
    Route("/api/v1/health", HealthEndpoint),
    Route("/app/v1/auth/verify", verify_token_endpoint, methods=["GET", "POST"]),
    Route("/api/v1/namespaces/open", open_namespace, methods=["POST"]),
    Route("/api/v1/namespaces/close", close_namespace, methods=["POST"]),
    Route("/api/v1/statements", submit_statement, methods=["POST"]),
    Route("/api/v1/jobs", submit_job, methods=["POST"]),
    Route("/api/v1/tasks/{task_id}", get_task_status, methods=["GET"]),
    Route("/api/v1/tasks/{task_id}/results", get_task_results, methods=["GET"]),
    Route("/api/v1/tasks/{task_id}", cancel_task, methods=["DELETE"]),
    Route("/api/v1/query", query_metadata_endpoint, methods=["POST"]),
    Route("/api/v1/stage/explore", explore_stage, methods=["GET"]),
    Route("/api/v1/stage/inspect", inspect_stage, methods=["POST"]),
    Route("/api/v1/ingest/execute", execute_ingest, methods=["POST"]),
    
    # RESTful Catalog Connection Lifecycle Management Endpoints
    Route("/api/v1/catalogs", catalogs_connection_list, methods=["GET"]),
    Route("/api/v1/catalogs", catalogs_connection_open, methods=["POST"]),
    Route("/api/v1/catalogs/{catalog}", catalogs_connection_get, methods=["GET"]),
    Route("/api/v1/catalogs/{catalog}", catalogs_connection_disconnect, methods=["DELETE"]),
    
    # Legacy Storage & Snapshots Fallbacks
    Route("/api/v1/app/storages", get_app_storages, methods=["GET"]),
    Route("/v1/app/storages", get_app_storages, methods=["GET"]),
    Route("/api/v1/app/namespaces", get_app_namespaces, methods=["GET"]),
    Route("/v1/app/namespaces", get_app_namespaces, methods=["GET"]),
    Route("/api/v1/app/namespaces/{ns}/tables/{table}/snapshots", get_table_snapshots, methods=["GET"]),
    Route("/v1/app/namespaces/{ns}/tables/{table}/snapshots", get_table_snapshots, methods=["GET"]),
    Route("/api/v1/app/namespaces/{ns}/tables/{table}/snapshots/expire", expire_table_snapshots, methods=["POST"]),
    Route("/v1/app/namespaces/{ns}/tables/{table}/snapshots/expire", expire_table_snapshots, methods=["POST"]),
    
    # 3-Tier Enterprise Storage & Catalog REST Paths
    Route("/api/v1/storages", list_storages, methods=["GET"]),
    Route("/api/v1/storages/{storage_id:path}", get_storage_details, methods=["GET"]),
    Route("/app/v1/storages", list_storages, methods=["GET"]),
    Route("/app/v1/storages/{storage_id:path}", get_storage_details, methods=["GET"]),
    Route("/app/v1/catalogs", list_catalogs, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases", list_catalog_databases, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas", list_database_schemas, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables", list_schema_tables, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables", create_schema_table, methods=["POST"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables/{table}", get_schema_table_details, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables/{table}", drop_schema_table, methods=["DELETE"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables/{table}/snapshots", get_schema_table_snapshots, methods=["GET"]),
    Route("/app/v1/catalogs/{catalog}/databases/{database}/schemas/{schema}/tables/{table}/snapshots/expire", expire_schema_table_snapshots, methods=["POST"]),
    
    Route("/api/v1/catalog/{catalog}/databases", list_catalog_databases, methods=["GET"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas", list_database_schemas, methods=["GET"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables", list_schema_tables, methods=["GET"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables", create_schema_table, methods=["POST"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables/{table}", get_schema_table_details, methods=["GET"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables/{table}", drop_schema_table, methods=["DELETE"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables/{table}/snapshots", get_schema_table_snapshots, methods=["GET"]),
    Route("/api/v1/catalog/{catalog}/databases/{database}/schemas/{schema}/tables/{table}/snapshots/expire", expire_schema_table_snapshots, methods=["POST"]),
    
    Route("/api/v1/catalog/namespaces", get_catalog_namespaces, methods=["GET"]),
    Route("/api/v1/catalog/namespaces/{ns}", get_namespace_metadata, methods=["GET"]),
    Route("/api/v1/catalog/namespaces/{ns}/databases", get_catalog_databases, methods=["GET"]),
    Route("/api/v1/catalog/namespaces/{ns}/databases/{db}/tables", get_catalog_tables, methods=["GET"]),
    Route("/api/v1/catalog/namespaces/{ns}/databases/{db}/tables/{tbl}/schema", get_catalog_schema, methods=["GET"]),
    
    # Model Context Protocol (MCP) Dual-Transport (SSE + StreamableHTTP) Endpoints
    Route("/mcp", endpoint=mcp_dual_app, methods=["GET", "POST", "HEAD", "DELETE"]),
    Route("/mcp/sse", sse_endpoint, methods=["GET", "HEAD"]),
    Mount("/mcp/messages", app=messages_app),
    Mount("/mcp", app=mcp_dual_app),
    Route("/sse", sse_endpoint, methods=["GET", "HEAD"]),
    Mount("/messages", app=messages_app),
    
    WebSocketRoute("/api/v1/query", QueryWebSocketEndpoint)
]

# --- Static Web UI Serving Configuration (EXCALAKE_UI) ---
current_dir = os.path.dirname(os.path.abspath(__file__))
dist_dir = os.path.join(current_dir, "dist")

if excalake_ui and os.path.exists(dist_dir) and os.path.isdir(dist_dir):
    # Mount "/assets" directory for static compiled assets
    assets_dir = os.path.join(dist_dir, "assets")
    if os.path.exists(assets_dir) and os.path.isdir(assets_dir):
        routes.append(Mount("/assets", StaticFiles(directory=assets_dir), name="assets"))
    
    # Custom fallback handler for SPA Router support
    async def serve_index(request):
        full_path = request.path_params.get("full_path", "")
        # Protect against internet scanners probing for sensitive dotfiles or scripts
        lower_path = full_path.lower()
        blocked_extensions = (".env", ".git", ".sql", ".php", ".key", ".tar", ".gz", ".zip", ".json", ".xml", ".txt", ".tfstate", ".action")
        blocked_prefixes = ("wp-admin", "telescope", "trace.axd", "actuator", ".ssh", "server", "ecp", "___proxy", ".vscode", "debug")
        if (
            any(lower_path.startswith(p) for p in blocked_prefixes)
            or any(lower_path.endswith(ext) for ext in blocked_extensions)
            or "/." in f"/{lower_path}"
        ):
            return JSONResponse({"status": "not_found", "message": "Resource not found"}, status_code=404)

        index_path = os.path.join(dist_dir, "index.html")
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                html_content = f.read()
            return HTMLResponse(html_content)
        except Exception as e:
            return HTMLResponse(f"<h3>Workstation static index loading error: {e}</h3>", status_code=500)
            
    # Wildcard SPA fallback router - MUST be appended AFTER all API routes!
    routes.append(Route("/{full_path:path}", serve_index, methods=["GET"]))

middleware = [
    Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]),
    Middleware(MCPAuthMiddleware)
]

app = Starlette(
    debug=True,
    routes=routes,
    middleware=middleware,
    lifespan=lifespan
)

if __name__ == "__main__":
    import uvicorn
    import argparse

    # 1. Parse and prioritize command-line arguments dynamically
    parser = argparse.ArgumentParser(description="Run the Excalake Starlette application.")
    parser.add_argument("--host", type=str, help="Bind socket to this host.")
    parser.add_argument("--port", type=int, help="Bind socket to this port.")
    
    # Use parse_known_args to prevent crashes from uvicorn-specific reload/app-dir flags
    args, _ = parser.parse_known_args()

    # 2. Symmetrically resolve host (CLI > Env > ultimate default 0.0.0.0)
    host = args.host
    if not host:
        host = os.environ.get("HOST", "").strip()
    if not host:
        host = "0.0.0.0"

    # 3. Symmetrically resolve port (CLI > Env > ultimate default 8000)
    port = args.port
    if not port:
        port_env = os.environ.get("PORT", "").strip()
        if port_env.isdigit():
            port = int(port_env)
    if not port:
        port = 8000
        
    # Launch uvicorn programmatically, passing the app instance directly!
    uvicorn.run(app, host=host, port=port)
