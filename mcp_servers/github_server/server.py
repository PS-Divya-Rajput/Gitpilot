"""Entrypoint for the GitPilot GitHub MCP Server (STDIO or Streamable HTTP)."""

from __future__ import annotations

import argparse

from mcp.server.mcpserver import MCPServer

from app.config import get_settings
from mcp_servers.github_server.github_api import GitHubAPIClient
from mcp_servers.github_server.prompts import register_github_prompts
from mcp_servers.github_server.resources import register_github_resources
from mcp_servers.github_server.tools import register_github_tools


def create_github_server() -> MCPServer:
    """Construct and wire the GitHub MCPServer with 10 tools, 2 resources, and 4 prompts."""
    settings = get_settings()
    server = MCPServer(
        name="gitpilot-github",
        title="GitPilot GitHub MCP Server",
        description="MCP server providing GitHub repository intelligence, PR/issue inspection, CI logs, and approval-gated PR commenting.",
        version="1.0.0",
    )
    api_client = GitHubAPIClient(settings=settings)
    register_github_tools(server, api_client)
    register_github_resources(server, api_client)
    register_github_prompts(server)
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run GitPilot GitHub MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()

    server = create_github_server()
    if args.transport == "streamable-http":
        server.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
