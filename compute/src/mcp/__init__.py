import sys, os
for p in sys.path:
    cand = os.path.join(p, "mcp")
    if os.path.exists(cand) and "site-packages" in p:
        if cand not in __path__:
            __path__.append(cand)

from .server import mcp
from . import tools

mcp_http_app = mcp.streamable_http_app()
mcp_sse_app = mcp.sse_app()

__all__ = ["mcp", "mcp_http_app", "mcp_sse_app", "tools"]
