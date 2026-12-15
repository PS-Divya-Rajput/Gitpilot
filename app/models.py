"""Shared Pydantic domain, API, MCP, and security models for GitPilot."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class RepoContext(BaseModel):
    """Repository context bound to a user session."""

    session_id: str
    repo_url: str
    owner: str
    repo: str
    branch: str = "main"
    workspace_id: str | None = None
    connected: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutionTraceStep(BaseModel):
    """Single observed MCP tool or lifecycle event in an agent turn."""

    step_order: int
    server_name: str
    tool_name: str
    namespaced_tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    output_summary: str = ""
    duration_ms: float = 0.0
    success: bool = True
    approval_status: Literal[
        "not_required", "pending", "approved", "rejected", "consumed", "blocked"
    ] = "not_required"
    error_message: str | None = None


class ApprovalRecord(BaseModel):
    """Server-enforced human-in-the-loop approval record."""

    approval_id: str
    session_id: str
    target_identity: str
    action: Literal["apply_code_patch", "post_pr_comment"]
    namespaced_tool: str
    validated_arguments: dict[str, Any]
    payload_fingerprint: str
    preview_text: str
    status: Literal["pending", "approved", "rejected", "expired", "cancelled", "consumed"] = (
        "pending"
    )
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None = None
    execution_result: str | None = None


class ChatMessage(BaseModel):
    """Persisted chat turn."""

    id: int | None = None
    session_id: str
    role: Literal["user", "assistant", "system"]
    content: str
    provider: str = "mock"
    trace: list[ExecutionTraceStep] = Field(default_factory=list)
    pending_approval_id: str | None = None
    created_at: datetime | None = None


class ChatRequest(BaseModel):
    """Incoming chat request."""

    session_id: str = Field(default="default", min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8000)
    llm_provider: Literal["mock", "gemini"] | None = None
    read_only_mode: bool | None = None


class ChatResponse(BaseModel):
    """Structured chat response returned by FastAPI."""

    session_id: str
    reply: str
    provider: str
    mock_mode: bool
    read_only_mode: bool
    trace: list[ExecutionTraceStep] = Field(default_factory=list)
    pending_approval: ApprovalRecord | None = None
    source_references: list[str] = Field(default_factory=list)
    iterations_used: int = 0
    tool_calls_used: int = 0


class RepoConnectRequest(BaseModel):
    """Connect a GitHub repository to a session."""

    session_id: str = Field(default="default", min_length=1, max_length=128)
    repo_url: str = Field(min_length=1, max_length=500)
    branch: str = Field(default="main", min_length=1, max_length=128)


class ApprovalDecisionRequest(BaseModel):
    """Approve, reject, or cancel a pending sensitive operation."""

    decision: Literal["approve", "reject", "cancel"]
    execute_immediately: bool = True
    session_id: str | None = None


class ResourceReadRequest(BaseModel):
    """Read an MCP resource via a specific connected server."""

    server_name: str
    uri: str


class PromptGetRequest(BaseModel):
    """Retrieve an MCP prompt via a specific connected server."""

    server_name: str
    prompt_name: str
    arguments: dict[str, str] = Field(default_factory=dict)


class ToolExecuteRequest(BaseModel):
    """Execute a read-only MCP tool directly through the MCP client."""

    namespaced_tool: str = Field(min_length=1, max_length=200)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolExecuteResponse(BaseModel):
    """Result from direct read-only MCP tool execution."""

    namespaced_tool: str
    server_name: str
    tool_name: str
    success: bool
    duration_ms: float
    result: Any = None
    error: str | None = None


class MCPServerStatus(BaseModel):
    """Live MCP server connection metadata and negotiated capabilities."""

    server_name: str
    transport: str
    connected: bool
    protocol_version: str | None = None
    server_info: dict[str, Any] = Field(default_factory=dict)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    tools_count: int = 0
    resources_count: int = 0
    resource_templates_count: int = 0
    prompts_count: int = 0
    error: str | None = None
