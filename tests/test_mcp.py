"""Real MCP protocol integration tests (STDIO, Streamable HTTP, discovery, resources, prompts)."""

from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn

from app.config import Settings
from mcp_client.client import MCPServerConnection, MCPToolExecutionError, ServerConfig
from mcp_client.server_manager import MCPServerManager
from mcp_servers.code_server.server import create_code_server


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.integration
async def test_stdio_two_servers_discovery_and_capabilities(isolated_env: Settings) -> None:
    """Verify both independent MCP servers connect via STDIO and expose 17 tools, 4 resources, 5 prompts."""
    mgr = MCPServerManager(settings=isolated_env)
    await mgr.connect_all()
    try:
        statuses = await mgr.list_all_statuses()
        assert len(statuses) == 2
        assert all(s.connected for s in statuses)
        by_name = {s.server_name: s for s in statuses}
        assert by_name["github"].tools_count == 10
        assert by_name["code"].tools_count == 7
        assert "tools" in by_name["github"].capabilities
        assert "resources" in by_name["github"].capabilities
        assert "prompts" in by_name["github"].capabilities

        tools = mgr.registry.list_tools()
        assert len(tools) == 17
        assert mgr.registry.get("github__get_repository_info") is not None
        assert mgr.registry.get("code__analyze_code") is not None
    finally:
        await mgr.disconnect_all()


@pytest.mark.integration
async def test_stdio_tool_execution_and_error_handling(isolated_env: Settings) -> None:
    """Verify real tools/call succeeds on valid args and raises MCPToolExecutionError on invalid args."""
    mgr = MCPServerManager(settings=isolated_env)
    await mgr.connect_all()
    try:
        repo = await mgr.call_tool(
            "github__get_repository_info",
            {"owner": "gitpilot-demo", "repo": "sample-app"},
        )
        assert repo["full_name"] == "gitpilot-demo/sample-app"
        assert repo["language"] == "Python"

        with pytest.raises(MCPToolExecutionError):
            await mgr.call_tool(
                "github__get_file_content",
                {"owner": "gitpilot-demo", "repo": "sample-app", "path": "nonexistent_file.py"},
            )
    finally:
        await mgr.disconnect_all()


@pytest.mark.integration
async def test_stdio_resources_templates_and_missing_resource(isolated_env: Settings) -> None:
    """Verify resources/list, resources/templates/list, resources/read, and missing resource errors."""
    mgr = MCPServerManager(settings=isolated_env)
    await mgr.connect_all()
    try:
        res_catalog = await mgr.list_all_resources()
        static_uris = {r["uri"] for r in res_catalog["resources"]}
        template_uris = {t["uri_template"] for t in res_catalog["resource_templates"]}
        assert "github://help" in static_uris
        assert "code://workspace-policy" in static_uris
        assert "repo://{owner}/{repo}/readme" in template_uris
        assert "workspace://{workspace_id}/summary" in template_uris

        help_doc = await mgr.read_resource("github", "github://help")
        assert "gitpilot-github" in help_doc["contents"][0]["text"]

        readme_doc = await mgr.read_resource(
            "github", "repo://gitpilot-demo/sample-app/readme"
        )
        assert "TaskFlow Lite" in readme_doc["contents"][0]["text"]

        with pytest.raises(Exception):
            await mgr.read_resource("code", "workspace://missing_ws_999/summary")
    finally:
        await mgr.disconnect_all()


@pytest.mark.integration
async def test_stdio_prompts_list_and_get(isolated_env: Settings) -> None:
    """Verify prompts/list returns all 5 prompts and prompts/get returns instructions."""
    mgr = MCPServerManager(settings=isolated_env)
    await mgr.connect_all()
    try:
        prompts = await mgr.list_all_prompts()
        names = {p["name"] for p in prompts}
        assert names == {
            "explain_repository",
            "review_pull_request",
            "investigate_issue",
            "investigate_ci_failure",
            "plan_code_fix",
        }

        pr_prompt = await mgr.get_prompt(
            "github",
            "review_pull_request",
            {"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": "5"},
        )
        text = pr_prompt["messages"][0]["text"]
        assert "Functional correctness" in text
        assert "Security vulnerabilities" in text

        fix_prompt = await mgr.get_prompt(
            "code",
            "plan_code_fix",
            {"workspace_id": "ws_demo", "issue_summary": "Fix priority bug"},
        )
        assert "code__apply_code_patch" in fix_prompt["messages"][0]["text"]
    finally:
        await mgr.disconnect_all()


@pytest.mark.integration
async def test_streamable_http_transport_smoke(isolated_env: Settings) -> None:
    """Verify Streamable HTTP transport works end-to-end with the official SDK."""
    port = _find_free_port()
    code_srv = create_code_server()
    asgi_app = code_srv.streamable_http_app(streamable_http_path="/mcp")
    config = uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # Wait briefly for local HTTP server bind
    deadline = time.time() + 5.0
    while not server.started and time.time() < deadline:
        time.sleep(0.05)

    conn = MCPServerConnection(
        ServerConfig(
            name="code-http",
            transport="streamable-http",
            http_url=f"http://127.0.0.1:{port}/mcp",
            timeout_seconds=10.0,
        )
    )
    try:
        await conn.connect()
        assert conn.connected is True
        tools = await conn.list_tools()
        assert len(tools) == 7
        policy = await conn.read_resource("code://workspace-policy")
        assert "gitpilot-code" in policy["contents"][0]["text"]
    finally:
        await conn.disconnect()
        server.should_exit = True
        thread.join(timeout=3.0)


@pytest.mark.integration
async def test_connection_failure_handling() -> None:
    """Verify unreachable or invalid MCP server fails cleanly without hanging."""
    bad_conn = MCPServerConnection(
        ServerConfig(
            name="broken-http",
            transport="streamable-http",
            http_url="http://127.0.0.1:59999/mcp",
            timeout_seconds=3.0,
        )
    )
    with pytest.raises(ConnectionError):
        await bad_conn.connect()
    assert bad_conn.connected is False
