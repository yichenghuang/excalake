import sys, os
for p in sys.path:
    cand = os.path.join(p, 'mcp', 'server')
    if os.path.exists(cand) and 'site-packages' in p:
        __path__ = [cand]
        break

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

mcp = FastMCP(
    "Excalake-MCP",
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
)

if __name__ == "__main__":
    from . import tools  # noqa: F401
    mcp.run()

