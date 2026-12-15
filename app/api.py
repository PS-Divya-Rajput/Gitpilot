"""FastAPI application and MCP Host lifecycle for GitPilot."""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.agent import GitPilotAgent
from app.approval import ApprovalError, ApprovalManager
from app.config import Settings, configure_logging, get_settings
from app.models import (
    ApprovalDecisionRequest,
    ApprovalRecord,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ExecutionTraceStep,
    MCPServerStatus,
    PromptGetRequest,
    RepoConnectRequest,
    RepoContext,
    ResourceReadRequest,
    ToolExecuteRequest,
    ToolExecuteResponse,
)
from app.storage import SQLiteStorage
from mcp_client.server_manager import MCPServerManager
from security.permissions import SENSITIVE_WRITE_TOOLS, is_read_only_active
from security.validation import (
    ValidationError,
    parse_github_repo_url,
    redact_secrets,
    validate_branch_or_ref,
)


class ReadOnlyToggleRequest(BaseModel):
    """Toggle READ_ONLY_MODE cleanly and synchronize MCP server processes."""

    read_only_mode: bool


def create_app(
    *,
    settings: Settings | None = None,
    connect_mcp_on_startup: bool = True,
) -> FastAPI:
    """Create and configure the GitPilot FastAPI host application."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    storage = SQLiteStorage(cfg.resolved_database_path)
    mcp_manager = MCPServerManager(settings=cfg)
    approval_manager = ApprovalManager(storage=storage, mcp_manager=mcp_manager)
    agent = GitPilotAgent(
        mcp_manager=mcp_manager,
        storage=storage,
        approval_manager=approval_manager,
        settings=cfg,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if connect_mcp_on_startup:
            await mcp_manager.connect_all()
        try:
            yield
        finally:
            await mcp_manager.disconnect_all()

    app = FastAPI(
        title="GitPilot MCP Host API",
        description="FastAPI backend and MCP Host orchestrating GitHub and Code Intelligence MCP servers.",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.storage = storage
    app.state.mcp_manager = mcp_manager
    app.state.approval_manager = approval_manager
    app.state.agent = agent

    # ------------------------------------------------------------------
    # Health & Readiness
    # ------------------------------------------------------------------
    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": cfg.app_name,
            "mock_mode": cfg.mock_mode,
            "llm_provider": cfg.llm_provider,
            "read_only_mode": is_read_only_active(cfg),
        }

    @app.get("/ready")
    async def ready() -> dict[str, Any]:
        statuses = await mcp_manager.list_all_statuses()
        all_connected = all(s.connected for s in statuses) and len(statuses) >= 2
        return {
            "ready": all_connected,
            "servers": [s.model_dump() for s in statuses],
            "discovered_tools": len(mcp_manager.registry.list_tools()),
        }

    # ------------------------------------------------------------------
    # Runtime Governance Settings
    # ------------------------------------------------------------------
    @app.get("/api/settings")
    async def get_runtime_settings() -> dict[str, Any]:
        return {
            "llm_provider": cfg.llm_provider,
            "llm_model": cfg.llm_model,
            "mock_mode": cfg.mock_mode,
            "mcp_transport": cfg.mcp_transport,
            "read_only_mode": is_read_only_active(cfg),
            "require_write_approval": cfg.require_write_approval,
            "has_google_api_key": bool(cfg.google_api_key),
            "has_github_token": bool(cfg.github_token),
        }

    @app.post("/api/settings/read-only")
    async def set_read_only_mode(req: ReadOnlyToggleRequest) -> dict[str, Any]:
        os.environ["READ_ONLY_MODE"] = "true" if req.read_only_mode else "false"
        if connect_mcp_on_startup:
            await mcp_manager.reconnect_all()
        storage.write_audit_log(
            "read_only_mode_changed",
            "user",
            {"read_only_mode": req.read_only_mode},
        )
        return {"read_only_mode": is_read_only_active(cfg)}

    # ------------------------------------------------------------------
    # Repository Connection & Context
    # ------------------------------------------------------------------
    @app.post("/api/repo/connect", response_model=RepoContext)
    async def connect_repository(req: RepoConnectRequest) -> RepoContext:
        try:
            normalized_url, owner, repo = parse_github_repo_url(req.repo_url)
            branch = validate_branch_or_ref(req.branch)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        metadata: dict[str, Any] = {}
        try:
            if mcp_manager.registry.get("github__get_repository_info"):
                metadata = await mcp_manager.call_tool(
                    "github__get_repository_info", {"owner": owner, "repo": repo}
                )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to fetch repo via MCP: {exc}") from exc

        ctx = RepoContext(
            session_id=req.session_id,
            repo_url=normalized_url,
            owner=owner,
            repo=repo,
            branch=branch,
            connected=True,
            metadata=metadata if isinstance(metadata, dict) else {},
        )
        storage.save_repo_context(ctx)
        return ctx

    @app.get("/api/repo/context/{session_id}", response_model=RepoContext | None)
    async def get_repo_context(session_id: str) -> RepoContext | None:
        return storage.get_repo_context(session_id)

    # ------------------------------------------------------------------
    # Chat & History
    # ------------------------------------------------------------------
    @app.post("/api/chat", response_model=ChatResponse)
    async def chat(req: ChatRequest) -> ChatResponse:
        try:
            return await agent.run(
                session_id=req.session_id,
                user_message=req.message,
                provider_override=req.llm_provider,
                read_only_override=req.read_only_mode,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Agent execution failed: {exc}") from exc

    @app.get("/api/sessions")
    async def list_sessions(limit: int = 30) -> list[dict[str, Any]]:
        return storage.list_sessions(limit=limit)

    @app.get("/api/sessions/{session_id}/history", response_model=list[ChatMessage])
    async def session_history(session_id: str, limit: int = 50) -> list[ChatMessage]:
        return storage.get_messages(session_id, limit=limit)

    @app.get("/api/audit-logs")
    async def list_audit_logs(limit: int = 50) -> list[dict[str, Any]]:
        return storage.list_audit_logs(limit=limit)

    @app.get("/api/traces/{session_id}", response_model=list[ExecutionTraceStep])
    async def session_traces(session_id: str, limit: int = 100) -> list[ExecutionTraceStep]:
        return storage.get_traces(session_id, limit=limit)

    # ------------------------------------------------------------------
    # MCP Explorer Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/mcp/status", response_model=list[MCPServerStatus])
    async def mcp_status() -> list[MCPServerStatus]:
        return await mcp_manager.list_all_statuses()

    @app.get("/api/mcp/tools")
    async def mcp_tools() -> list[dict[str, Any]]:
        return [
            {
                "namespaced_name": t.namespaced_name,
                "server_name": t.server_name,
                "tool_name": t.original_name,
                "description": t.description,
                "input_schema": t.input_schema,
                "requires_approval": t.namespaced_name in SENSITIVE_WRITE_TOOLS,
            }
            for t in mcp_manager.registry.list_tools()
        ]

    @app.post("/api/mcp/refresh")
    async def mcp_refresh() -> dict[str, Any]:
        await mcp_manager.refresh_tools()
        return {
            "refreshed": True,
            "discovered_tools": len(mcp_manager.registry.list_tools()),
        }

    @app.post("/api/mcp/tools/execute", response_model=ToolExecuteResponse)
    async def mcp_execute_tool_readonly(req: ToolExecuteRequest) -> ToolExecuteResponse:
        reg = mcp_manager.registry.get(req.namespaced_tool)
        if not reg:
            raise HTTPException(
                status_code=404, detail=f"Unknown MCP tool '{req.namespaced_tool}'."
            )
        if req.namespaced_tool in SENSITIVE_WRITE_TOOLS:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Tool '{req.namespaced_tool}' is a write-gated tool and cannot run in "
                    "the Read-Only Tool Playground. Use the chat & human approval workflow."
                ),
            )
        start = time.perf_counter()
        try:
            result = await mcp_manager.call_tool(req.namespaced_tool, req.arguments)
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            storage.write_audit_log(
                "tool_playground_executed",
                "reviewer",
                {"tool": req.namespaced_tool, "success": True, "duration_ms": duration_ms},
            )
            return ToolExecuteResponse(
                namespaced_tool=req.namespaced_tool,
                server_name=reg.server_name,
                tool_name=reg.original_name,
                success=True,
                duration_ms=duration_ms,
                result=result,
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
            err = redact_secrets(str(exc))
            storage.write_audit_log(
                "tool_playground_executed",
                "reviewer",
                {"tool": req.namespaced_tool, "success": False, "error": err},
            )
            return ToolExecuteResponse(
                namespaced_tool=req.namespaced_tool,
                server_name=reg.server_name,
                tool_name=reg.original_name,
                success=False,
                duration_ms=duration_ms,
                error=err,
            )

    @app.get("/api/mcp/resources")
    async def mcp_resources() -> dict[str, Any]:
        return await mcp_manager.list_all_resources()

    @app.post("/api/mcp/resources/read")
    async def mcp_read_resource(req: ResourceReadRequest) -> dict[str, Any]:
        try:
            return await mcp_manager.read_resource(req.server_name, req.uri)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/mcp/prompts")
    async def mcp_prompts() -> list[dict[str, Any]]:
        return await mcp_manager.list_all_prompts()

    @app.post("/api/mcp/prompts/get")
    async def mcp_get_prompt(req: PromptGetRequest) -> dict[str, Any]:
        try:
            return await mcp_manager.get_prompt(
                req.server_name, req.prompt_name, req.arguments
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Human-in-the-Loop Approvals
    # ------------------------------------------------------------------
    @app.get("/api/approvals", response_model=list[ApprovalRecord])
    async def list_approvals(session_id: str | None = None) -> list[ApprovalRecord]:
        return storage.list_approvals(session_id=session_id)

    @app.post("/api/approvals/{approval_id}/decision", response_model=ApprovalRecord)
    async def decide_approval(
        approval_id: str, req: ApprovalDecisionRequest
    ) -> ApprovalRecord:
        try:
            record = await approval_manager.decide(
                approval_id,
                req.decision,
                execute_immediately=req.execute_immediately,
                expected_session_id=req.session_id,
            )
            # Record trace step when approved write executes
            if record.status == "consumed":
                step = ExecutionTraceStep(
                    step_order=1,
                    server_name=record.namespaced_tool.split("__")[0],
                    tool_name=record.namespaced_tool.split("__")[-1],
                    namespaced_tool=record.namespaced_tool,
                    arguments=record.validated_arguments,
                    output_summary=record.execution_result or "Executed after human approval.",
                    duration_ms=0.0,
                    success=True,
                    approval_status="consumed",
                )
                storage.add_trace_steps(record.session_id, [step])
            return record
        except ApprovalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Approval execution failed: {exc}") from exc

    return app


app = create_app()
