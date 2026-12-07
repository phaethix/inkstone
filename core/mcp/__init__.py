"""MCP (Model Context Protocol) surface over the inkstone comic CLI.

Optional and dependency-free: ``inkstone mcp`` publishes the existing comic
commands as MCP tools over stdio instead of reimplementing them.
"""

from core.mcp.server import McpServer, serve

__all__ = ["McpServer", "serve"]
