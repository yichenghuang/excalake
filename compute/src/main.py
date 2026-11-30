import os
import uuid
from contextlib import asynccontextmanager
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Route, WebSocketRoute, Mount
from starlette.staticfiles import StaticFiles
from starlette.responses import HTMLResponse, JSONResponse

# Symmetrically read the workspace ACCESS_TOKEN from the environment variable EXCALAKE_TOKEN
ACCESS_TOKEN = os.environ.get("EXCALAKE_TOKEN", "").strip()

# Symmetrically read EXCALAKE_UI flag
excalake_ui = os.environ.get("EXCALAKE_UI", "false").lower().strip() == "true"

@asynccontextmanager
async def lifespan(app: Starlette):
    global ACCESS_TOKEN
    if not ACCESS_TOKEN:
        ACCESS_TOKEN = str(uuid.uuid4())

    # Print high-fidelity startup banner when UI hosting is active
    if excalake_ui:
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
        print("✦ EXCALAKE ACTIVE WORKSPACE ACCESS TOKEN: ✦")
        print(f"  {ACCESS_TOKEN}")
        print("\n✦ QUICK CONNECT LINK (CLICK TO AUTO-UNLOCK WORKSPACE): ✦")
        print(f"  http://localhost:{p}/?token={ACCESS_TOKEN}")
        print("=" * 54 + "\n")
        
    import asyncio
    from cleanup_worker import start_ttl_cleanup_worker
    
    # Symmetrically spawn the background TTL cleanup task in Starlette's event loop
    cleanup_task = asyncio.create_task(start_ttl_cleanup_worker(default_ttl_minutes=30, check_interval_seconds=60))
    
    yield
    
    # Cancel the background cleanup task gracefully on server shutdown
    cleanup_task.cancel()
    try:
        await cleanup_task
    except asyncio.CancelledError:
        pass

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
    Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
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
