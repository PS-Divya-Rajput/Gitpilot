"""Entrypoint for the GitPilot Code Intelligence MCP Server (STDIO or Streamable HTTP)."""

from __future__ import annotations

import argparse

from mcp.server.mcpserver import MCPServer

from app.config import get_settings
from mcp_servers.code_server.prompts import register_code_prompts
from mcp_servers.code_server.resources import register_code_resources
from mcp_servers.code_server.tools import register_code_tools
from mcp_servers.code_server.workspace import WorkspaceManager


def create_code_server() -> MCPServer:
    """Construct and wire the Code Intelligence MCPServer with 7 tools, 2 resources, and 1 prompt."""
    settings = get_settings()
    server = MCPServer(
        name="gitpilot-code",
        title="GitPilot Code Intelligence MCP Server",
        description="MCP server providing isolated local git workspaces, code search, AST/Ruff/Bandit analysis, approval-gated patching, and sandboxed test execution.",
        version="1.0.0",
    )
    manager = WorkspaceManager(settings=settings)
    register_code_tools(server, manager)
    register_code_resources(server, manager)
    register_code_prompts(server)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run GitPilot Code Intelligence MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()

    server = create_code_server()
    if args.transport == "streamable-http":
        server.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
