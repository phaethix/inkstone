"""``inkstone mcp`` — serve the inkstone comic commands over MCP on stdio.

The subparser is registered here and wired into ``core.cli`` on the top-level
parser, so ``core.mcp`` stays optional: nothing imports this module unless the
command is run. stdout carries protocol lines only; diagnostics go to stderr.
"""

from __future__ import annotations

import argparse
import io
import sys

from core.mcp.server import McpServer, serve


def add_parser(sub) -> argparse.ArgumentParser:
    """Register the ``mcp`` subcommand on the top-level subparsers."""
    parser = sub.add_parser(
        "mcp",
        help="Serve inkstone comic tools over MCP (Model Context Protocol) on stdio",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Answer one request from stdin and exit (smoke test; default is the real loop)",
    )
    return parser


def run(args) -> int:
    """Start the stdio server (or answer one piped request with ``--once``)."""
    server = McpServer()
    if getattr(args, "once", False):
        return _run_once(server)
    serve(server, sys.stdin, sys.stdout)
    return 0


def _run_once(server: McpServer) -> int:
    """Handle the first non-empty stdin line through the real loop and exit."""
    line = sys.stdin.readline()
    while line and not line.strip():
        line = sys.stdin.readline()
    if not line:
        print("mcp --once: no request on stdin", file=sys.stderr)
        return 1
    serve(server, io.StringIO(line), sys.stdout)
    return 0
