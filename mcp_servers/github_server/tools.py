"""10 MCP tools for the GitHub MCP Server."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.config import get_settings
from mcp_servers.github_server.github_api import GitHubAPIClient, GitHubAPIError
from security.permissions import PermissionDeniedError, enforce_write_permission
from security.validation import ValidationError, redact_secrets


async def _run_tool(coro: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    """Execute a GitHub tool coroutine and surface domain errors via MCP ToolError."""
    try:
        return await coro
    except (GitHubAPIError, ValidationError, PermissionDeniedError) as exc:
        raise ToolError(redact_secrets(str(exc))) from exc


def register_github_tools(server: MCPServer, api: GitHubAPIClient) -> None:
    """Register the exact 10 GitHub MCP tools on the MCPServer instance."""

    @server.tool()
    async def get_repository_info(owner: str, repo: str) -> dict[str, Any]:
        """Retrieve GitHub repository metadata (description, language, default branch, stars, forks, open issues)."""
        return await _run_tool(api.get_repository_info(owner, repo))

    @server.tool()
    async def get_repository_tree(
        owner: str, repo: str, branch: str = "main", recursive: bool = True
    ) -> dict[str, Any]:
        """Retrieve repository folder and file tree structure for a branch or commit ref."""
        return await _run_tool(api.get_repository_tree(owner, repo, branch=branch, recursive=recursive))

    @server.tool()
    async def get_file_content(
        owner: str, repo: str, path: str, ref: str = ""
    ) -> dict[str, Any]:
        """Retrieve file contents from a GitHub repository with size limits and secret redaction."""
        return await _run_tool(api.get_file_content(owner, repo, path, ref=ref))

    @server.tool()
    async def list_pull_requests(
        owner: str, repo: str, state: str = "open", page: int = 1, per_page: int = 20
    ) -> dict[str, Any]:
        """List pull requests in a repository with state filtering ('open', 'closed', 'all') and pagination."""
        return await _run_tool(
            api.list_pull_requests(owner, repo, state=state, page=page, per_page=per_page)
        )

    @server.tool()
    async def get_pr_details(owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        """Retrieve detailed pull request metadata, author, branches, review status, CI status, and diff stats."""
        return await _run_tool(api.get_pr_details(owner, repo, pr_number))

    @server.tool()
    async def get_pr_diff(owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        """Retrieve changed files and code diffs for a pull request, flagging truncation if oversized."""
        return await _run_tool(api.get_pr_diff(owner, repo, pr_number))

    @server.tool()
    async def list_issues(
        owner: str, repo: str, state: str = "open", page: int = 1, per_page: int = 20
    ) -> dict[str, Any]:
        """List repository issues (excluding pull requests) with state filtering and pagination."""
        return await _run_tool(
            api.list_issues(owner, repo, state=state, page=page, per_page=per_page)
        )

    @server.tool()
    async def get_issue_details(owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        """Retrieve issue title, description, labels, state, and discussion comments."""
        return await _run_tool(api.get_issue_details(owner, repo, issue_number))

    @server.tool()
    async def get_failed_workflow(
        owner: str, repo: str, run_id: int | None = None
    ) -> dict[str, Any]:
        """Retrieve the latest failed GitHub Actions workflow run (or specified run_id), failed jobs, and error logs."""
        return await _run_tool(api.get_failed_workflow(owner, repo, run_id=run_id))

    @server.tool()
    async def post_pr_comment(
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        approval_id: str = "",
    ) -> dict[str, Any]:
        """Post a review comment on a pull request. Requires READ_ONLY_MODE=false and server-verified approval_id."""
        settings = get_settings()
        try:
            enforce_write_permission(
                action="post_pr_comment",
                approval_id=approval_id,
                arguments={
                    "owner": owner.strip(),
                    "repo": repo.strip().removesuffix(".git"),
                    "pr_number": int(pr_number),
                    "body": body,
                },
                require_github_token=True,
                settings=settings,
            )
        except (PermissionDeniedError, ValidationError) as exc:
            raise ToolError(redact_secrets(str(exc))) from exc
        return await _run_tool(api.post_pr_comment(owner, repo, pr_number, body))
