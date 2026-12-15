"""7 MCP tools for the Code Intelligence MCP Server."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.config import get_settings
from mcp_servers.code_server.workspace import WorkspaceManager
from security.permissions import PermissionDeniedError, enforce_write_permission
from security.validation import ValidationError, redact_secrets


def _run_sync(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Execute a workspace operation and surface domain errors via MCP ToolError."""
    try:
        return fn()
    except (ValidationError, PermissionDeniedError, FileNotFoundError, RuntimeError) as exc:
        raise ToolError(redact_secrets(str(exc))) from exc


def register_code_tools(server: MCPServer, manager: WorkspaceManager) -> None:
    """Register the exact 7 Code Intelligence MCP tools on the MCPServer instance."""

    @server.tool()
    async def clone_repository(repo_url: str, branch: str = "main") -> dict[str, Any]:
        """Clone an approved https://github.com repository into an isolated workspace and return its workspace_id."""
        return _run_sync(lambda: manager.clone_repository(repo_url, branch=branch))

    @server.tool()
    async def search_codebase(
        workspace_id: str,
        query: str,
        file_extension: str = "",
        max_results: int = 50,
    ) -> dict[str, Any]:
        """Search workspace files for keywords, function names, or classes and return file paths and line numbers."""
        return _run_sync(
            lambda: manager.search_codebase(
                workspace_id, query, file_extension=file_extension, max_results=max_results
            )
        )

    @server.tool()
    async def read_workspace_file(
        workspace_id: str,
        file_path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> dict[str, Any]:
        """Read a line range from a file inside the specified workspace with path-traversal protection."""
        return _run_sync(
            lambda: manager.read_workspace_file(
                workspace_id, file_path, start_line=start_line, end_line=end_line
            )
        )

    @server.tool()
    async def analyze_code(workspace_id: str, target_path: str = ".") -> dict[str, Any]:
        """Run Python AST, Ruff, and Bandit static analysis on the workspace and return structured findings."""
        return _run_sync(lambda: manager.analyze_code(workspace_id, target_path=target_path))

    @server.tool()
    async def apply_code_patch(
        workspace_id: str,
        file_path: str,
        original_snippet: str,
        replacement_snippet: str,
        approval_id: str = "",
    ) -> dict[str, Any]:
        """Apply a validated code patch inside a workspace. Requires READ_ONLY_MODE=false and server-verified approval_id."""
        settings = get_settings()
        try:
            enforce_write_permission(
                action="apply_code_patch",
                approval_id=approval_id,
                arguments={
                    "workspace_id": workspace_id.strip(),
                    "file_path": file_path.strip(),
                    "original_snippet": original_snippet,
                    "replacement_snippet": replacement_snippet,
                },
                require_github_token=False,
                settings=settings,
            )
        except (PermissionDeniedError, ValidationError) as exc:
            raise ToolError(redact_secrets(str(exc))) from exc
        return _run_sync(
            lambda: manager.apply_code_patch(
                workspace_id, file_path, original_snippet, replacement_snippet
            )
        )

    @server.tool()
    async def run_tests(
        workspace_id: str,
        test_target: str = "tests",
        test_command: str = "pytest -q",
    ) -> dict[str, Any]:
        """Run validated tests in an isolated sandbox (Docker when available; disabled for untrusted code otherwise)."""
        return _run_sync(
            lambda: manager.run_tests(
                workspace_id, test_target=test_target, test_command=test_command
            )
        )

    @server.tool()
    async def get_git_diff(workspace_id: str) -> dict[str, Any]:
        """Retrieve local workspace git diff, changed files, and additions/deletions summary."""
        return _run_sync(lambda: manager.get_git_diff(workspace_id))
