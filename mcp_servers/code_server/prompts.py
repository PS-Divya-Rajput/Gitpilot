"""Reusable MCP prompts for the Code Intelligence MCP Server."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer


def register_code_prompts(server: MCPServer) -> None:
    """Register the plan_code_fix prompt."""

    @server.prompt(
        name="plan_code_fix",
        title="Plan Code Fix",
        description="Structured engineering prompt to inspect local workspace code, run static analysis, and propose a minimal verified patch.",
    )
    async def plan_code_fix(
        workspace_id: str, issue_summary: str, target_files: str = ""
    ) -> str:
        files_hint = f" Focus initially on: {target_files}." if target_files else ""
        return (
            f"Create an evidence-based fix plan in workspace `{workspace_id}` for:\n"
            f"{issue_summary}\n\n"
            f"Instructions:{files_hint}\n"
            "1. Search and read the affected files via `code__search_codebase` and `code__read_workspace_file`.\n"
            "2. Run `code__analyze_code` to surface AST, Ruff, and Bandit findings.\n"
            "3. Propose a minimal, targeted patch via `code__apply_code_patch` (which will pause for human approval).\n"
            "4. After approval and application, run `code__run_tests` and `code__get_git_diff`.\n"
            "5. Never fabricate file paths, line numbers, or test execution results."
        )
