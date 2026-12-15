"""MCP resources and resource templates for the Code Intelligence MCP Server."""

from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer

from mcp_servers.code_server.workspace import WorkspaceManager


def register_code_resources(server: MCPServer, manager: WorkspaceManager) -> None:
    """Register static resource code://workspace-policy and template workspace://{workspace_id}/summary."""

    @server.resource(
        "code://workspace-policy",
        name="workspace_security_policy",
        title="Code Workspace Security Policy",
        description="Supported workspace operations, path-isolation rules, approval requirements, and test sandboxing policy.",
        mime_type="application/json",
    )
    async def workspace_policy() -> str:
        policy = {
            "server": "gitpilot-code",
            "supported_tools": [
                "clone_repository",
                "search_codebase",
                "read_workspace_file",
                "analyze_code",
                "apply_code_patch",
                "run_tests",
                "get_git_diff",
            ],
            "security_restrictions": [
                "Only https://github.com/<owner>/<repo> URLs are permitted for cloning.",
                "Path traversal ('..'), absolute paths, null bytes, and symlink escapes are blocked.",
                "apply_code_patch requires READ_ONLY_MODE=false and a single-use server-validated approval_id.",
                "Arbitrary shell commands are rejected; only allowlisted pytest/unittest commands are accepted.",
                "Tests execute inside Docker (--network none, memory/CPU/PID limits, no host credentials); if Docker is unavailable, untrusted test execution is disabled.",
            ],
            "local_only_policy": "No remote branch creation, remote commits, or git push in v1.",
        }
        return json.dumps(policy, indent=2)

    @server.resource(
        "workspace://{workspace_id}/summary",
        name="workspace_summary",
        title="Workspace Summary",
        description="Retrieve file inventory and local git modification status for a workspace.",
        mime_type="application/json",
    )
    async def workspace_summary(workspace_id: str) -> str:
        summary = manager.get_workspace_summary(workspace_id)
        return json.dumps(summary, indent=2)
