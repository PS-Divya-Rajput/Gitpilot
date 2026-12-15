"""Quick offline smoke test verifying MCP servers, 17 tools, 4 resources, and 5 prompts."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Settings
from mcp_client.server_manager import MCPServerManager


async def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        os.environ["MOCK_MODE"] = "true"
        os.environ["READ_ONLY_MODE"] = "true"
        settings = Settings(
            database_path=str(tmp_path / "smoke.db"),
            workspace_root=str(tmp_path / "workspaces"),
            mock_mode=True,
            llm_provider="mock",
            read_only_mode=True,
        )
        mgr = MCPServerManager(settings=settings)
        await mgr.connect_all()
        try:
            statuses = await mgr.list_all_statuses()
            tools = mgr.registry.list_tools()
            res = await mgr.list_all_resources()
            prompts = await mgr.list_all_prompts()

            assert len(statuses) == 2 and all(s.connected for s in statuses), statuses
            assert len(tools) == 17, f"Expected 17 tools, got {len(tools)}"
            assert len(res["resources"]) == 2 and len(res["resource_templates"]) == 2, res
            assert len(prompts) == 5, prompts

            info = await mgr.call_tool(
                "github__get_repository_info",
                {"owner": "gitpilot-demo", "repo": "sample-app"},
            )
            assert info["full_name"] == "gitpilot-demo/sample-app"

            readme = await mgr.read_resource(
                "github", "repo://gitpilot-demo/sample-app/readme"
            )
            assert "TaskFlow Lite" in readme["contents"][0]["text"]

            print("GitPilot MCP Smoke Test PASSED:")
            print(f"  - Connected servers: {[s.server_name for s in statuses]}")
            print(f"  - Discovered tools: {len(tools)}")
            print(f"  - Resources + templates: {len(res['resources'])} + {len(res['resource_templates'])}")
            print(f"  - Prompts: {len(prompts)}")
        finally:
            await mgr.disconnect_all()


if __name__ == "__main__":
    asyncio.run(main())
