"""Tests for AI Agent tool routing, iteration caps, schema adaptation, and mock provider."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from mcp import types as mcp_types

from app.agent import GitPilotAgent
from app.approval import ApprovalManager
from app.config import Settings
from app.llm_provider import BaseLLMProvider, LLMResponse, ToolCallRequest
from app.storage import SQLiteStorage
from mcp_client.schema_adapter import mcp_tool_to_gemini_declaration
from mcp_client.server_manager import MCPServerManager
from mcp_client.tool_registry import ToolRegistry


def test_schema_adapter_strips_approval_id_for_llm() -> None:
    tool = mcp_types.Tool(
        name="post_pr_comment",
        description="Post PR comment",
        input_schema={
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "pr_number": {"type": "integer"},
                "body": {"type": "string"},
                "approval_id": {"type": "string"},
            },
            "required": ["owner", "repo", "pr_number", "body"],
        },
    )
    decl = mcp_tool_to_gemini_declaration("github__post_pr_comment", tool)
    assert decl.name == "github__post_pr_comment"
    props = decl.parameters_json_schema["properties"]
    assert "approval_id" not in props
    assert "body" in props


def test_tool_registry_routing_and_gemini_conversion() -> None:
    reg = ToolRegistry()
    reg.register_server_tools(
        "github",
        [mcp_types.Tool(name="get_repository_info", description="Info", input_schema={"type": "object", "properties": {}})],
    )
    reg.register_server_tools(
        "code",
        [mcp_types.Tool(name="analyze_code", description="Analyze", input_schema={"type": "object", "properties": {}})],
    )
    assert reg.get("github__get_repository_info").server_name == "github"
    assert reg.get("code__analyze_code").server_name == "code"
    gemini_tools = reg.to_gemini_tools()
    assert len(gemini_tools) == 1
    assert len(gemini_tools[0].function_declarations) == 2


async def test_agent_max_iteration_enforcement(isolated_env: Settings, monkeypatch) -> None:
    """Verify agent stops cleanly when LLM keeps requesting distinct tools past max_agent_iterations."""
    capped_settings = isolated_env.model_copy(update={"max_agent_iterations": 2})
    storage = SQLiteStorage(capped_settings.resolved_database_path)

    reg = ToolRegistry()
    reg.register_server_tools(
        "github",
        [mcp_types.Tool(name="get_file_content", description="Read", input_schema={"type": "object", "properties": {}})],
    )

    mgr = MCPServerManager(settings=capped_settings)
    mgr.registry = reg
    mgr.call_tool = AsyncMock(return_value={"path": "a.py", "content": "ok"})  # type: ignore[method-assign]
    apr_mgr = ApprovalManager(storage=storage, mcp_manager=mgr)
    agent = GitPilotAgent(
        mcp_manager=mgr,
        storage=storage,
        approval_manager=apr_mgr,
        settings=capped_settings,
    )

    class InfiniteToolProvider(BaseLLMProvider):
        def __init__(self) -> None:
            self.counter = 0

        @property
        def provider_name(self) -> str:
            return "mock"

        async def generate(self, **kwargs: Any) -> LLMResponse:
            self.counter += 1
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(
                        "github__get_file_content",
                        {"owner": "a", "repo": "b", "path": f"f{self.counter}.py"},
                    )
                ]
            )

    monkeypatch.setattr("app.agent.create_llm_provider", lambda *a, **kw: InfiniteToolProvider())
    resp = await agent.run(session_id="cap-test", user_message="Keep reading files")
    assert resp.iterations_used == 2
    assert "maximum agent iterations" in resp.reply.lower()
    assert len(resp.trace) == 2


async def test_agent_repeated_call_guard(isolated_env: Settings, monkeypatch) -> None:
    """Verify identical repeated tool calls are deduplicated and do not loop."""
    storage = SQLiteStorage(isolated_env.resolved_database_path)
    reg = ToolRegistry()
    reg.register_server_tools(
        "github",
        [mcp_types.Tool(name="get_repository_info", description="Info", input_schema={"type": "object", "properties": {}})],
    )
    mgr = MCPServerManager(settings=isolated_env)
    mgr.registry = reg
    call_mock = AsyncMock(return_value={"full_name": "gitpilot-demo/sample-app"})
    mgr.call_tool = call_mock  # type: ignore[method-assign]
    agent = GitPilotAgent(
        mcp_manager=mgr,
        storage=storage,
        approval_manager=ApprovalManager(storage=storage, mcp_manager=mgr),
        settings=isolated_env,
    )

    class DuplicateToolProvider(BaseLLMProvider):
        def __init__(self) -> None:
            self.step = 0

        @property
        def provider_name(self) -> str:
            return "mock"

        async def generate(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step <= 2:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest(
                            "github__get_repository_info",
                            {"owner": "gitpilot-demo", "repo": "sample-app"},
                        )
                    ]
                )
            return LLMResponse(text="Done after deduplication.")

    monkeypatch.setattr("app.agent.create_llm_provider", lambda *a, **kw: DuplicateToolProvider())
    resp = await agent.run(session_id="dup-test", user_message="Explain repo")
    assert call_mock.await_count == 1
    assert "Done after deduplication" in resp.reply


async def test_source_references_grounded_to_observed_tool_results(
    isolated_env: Settings, monkeypatch
) -> None:
    """Hallucinated filenames in LLM output must be excluded from grounded source_references."""
    storage = SQLiteStorage(isolated_env.resolved_database_path)
    reg = ToolRegistry()
    reg.register_server_tools(
        "github",
        [mcp_types.Tool(name="get_file_content", description="Read", input_schema={"type": "object", "properties": {}})],
    )
    mgr = MCPServerManager(settings=isolated_env)
    mgr.registry = reg
    mgr.call_tool = AsyncMock(  # type: ignore[method-assign]
        return_value={"path": "src/taskflow/auth.py", "content": "def authenticate_user(): pass"}
    )
    agent = GitPilotAgent(
        mcp_manager=mgr,
        storage=storage,
        approval_manager=ApprovalManager(storage=storage, mcp_manager=mgr),
        settings=isolated_env,
    )

    class HallucinatingRefProvider(BaseLLMProvider):
        def __init__(self) -> None:
            self.step = 0

        @property
        def provider_name(self) -> str:
            return "mock"

        async def generate(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest(
                            "github__get_file_content",
                            {"owner": "gitpilot-demo", "repo": "sample-app", "path": "src/taskflow/auth.py"},
                        )
                    ]
                )
            return LLMResponse(
                text="Checked `src/taskflow/auth.py` and `fabricated/nonexistent_module.py`."
            )

    monkeypatch.setattr("app.agent.create_llm_provider", lambda *a, **kw: HallucinatingRefProvider())
    resp = await agent.run(session_id="ground-test", user_message="Inspect auth")
    assert "src/taskflow/auth.py" in resp.source_references
    assert "fabricated/nonexistent_module.py" not in resp.source_references

