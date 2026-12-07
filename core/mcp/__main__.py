"""``python -m core.mcp`` — start the stdio server without the CLI wiring."""

from __future__ import annotations

import sys

from core.mcp.server import McpServer, serve

if __name__ == "__main__":
    serve(McpServer(), sys.stdin, sys.stdout)
