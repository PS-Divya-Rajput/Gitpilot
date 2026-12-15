"""End-to-end tests exercising FastAPI + real STDIO MCP servers across all 5 workflows."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import Settings


@pytest.mark.e2e
def test_e2e_repo_qa_pr_review_and_issue_investigation(isolated_env: Settings) -> None:
    app = create_app(settings=isolated_env, connect_mcp_on_startup=True)
    with TestClient(app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert ready.json()["discovered_tools"] == 17

        # Connect repository
        conn = client.post(
            "/api/repo/connect",
            json={
                "session_id": "e2e-1",
                "repo_url": "https://github.com/gitpilot-demo/sample-app",
                "branch": "main",
            },
        )
        assert conn.status_code == 200
        assert conn.json()["owner"] == "gitpilot-demo"

        # Workflow 1: Repository Q&A
        qa = client.post(
            "/api/chat",
            json={
                "session_id": "e2e-1",
                "message": "Explain this repository and where authentication is implemented.",
                "llm_provider": "mock",
            },
        )
        assert qa.status_code == 200
        qa_data = qa.json()
        assert "src/taskflow/auth.py" in qa_data["reply"]
        assert any(s["namespaced_tool"] == "github__get_repository_info" for s in qa_data["trace"])

        # Workflow 2: PR Review
        pr = client.post(
            "/api/chat",
            json={
                "session_id": "e2e-1",
                "message": "Review PR #5 and identify bugs, security issues and missing test cases.",
                "llm_provider": "mock",
            },
        )
        assert pr.status_code == 200
        pr_data = pr.json()
        assert "SQL Injection" in pr_data["reply"]
        assert any(s["namespaced_tool"] == "github__get_pr_diff" for s in pr_data["trace"])

        # Workflow 3: Issue Investigation
        iss = client.post(
            "/api/chat",
            json={
                "session_id": "e2e-1",
                "message": "Investigate issue #12 and explain how to fix it.",
                "llm_provider": "mock",
            },
        )
        assert iss.status_code == 200
        assert "validate_priority" in iss.json()["reply"]


@pytest.mark.e2e
def test_e2e_controlled_fix_approval_and_rejection(isolated_env: Settings) -> None:
    app = create_app(settings=isolated_env, connect_mcp_on_startup=True)
    with TestClient(app) as client:
        # Disable Read-Only Mode cleanly via API (restarts MCP servers with READ_ONLY_MODE=false)
        toggle = client.post("/api/settings/read-only", json={"read_only_mode": False})
        assert toggle.status_code == 200
        assert toggle.json()["read_only_mode"] is False

        # Workflow 5: Controlled Development Task pauses at apply_code_patch for human approval
        fix_resp = client.post(
            "/api/chat",
            json={
                "session_id": "e2e-fix",
                "message": "Fix the validation bug mentioned in issue #12 and run the required tests.",
                "llm_provider": "mock",
                "read_only_mode": False,
            },
        )
        assert fix_resp.status_code == 200
        data = fix_resp.json()
        assert data["pending_approval"] is not None
        approval_id = data["pending_approval"]["approval_id"]
        assert "diff" in data["pending_approval"]["preview_text"]

        # Approve and execute through real MCP code server
        dec = client.post(
            f"/api/approvals/{approval_id}/decision",
            json={"decision": "approve", "execute_immediately": True},
        )
        assert dec.status_code == 200
        dec_data = dec.json()
        assert dec_data["status"] == "consumed"
        assert '"applied": true' in dec_data["execution_result"]

        # Also test rejecting a proposed PR comment
        pr_comment = client.post(
            "/api/chat",
            json={
                "session_id": "e2e-reject",
                "message": "Review PR #5 and post the review comment on the pull request.",
                "llm_provider": "mock",
                "read_only_mode": False,
            },
        )
        assert pr_comment.status_code == 200
        apr2 = pr_comment.json()["pending_approval"]["approval_id"]
        rej = client.post(
            f"/api/approvals/{apr2}/decision",
            json={"decision": "reject", "execute_immediately": False},
        )
        assert rej.status_code == 200
        assert rej.json()["status"] == "rejected"


@pytest.mark.e2e
def test_e2e_tool_playground_and_capability_refresh(isolated_env: Settings) -> None:
    app = create_app(settings=isolated_env, connect_mcp_on_startup=True)
    with TestClient(app) as client:
        ref = client.post("/api/mcp/refresh")
        assert ref.status_code == 200
        assert ref.json()["discovered_tools"] == 17

        # Read-only tool succeeds directly through MCP ClientSession
        ok_exec = client.post(
            "/api/mcp/tools/execute",
            json={
                "namespaced_tool": "github__get_repository_info",
                "arguments": {"owner": "gitpilot-demo", "repo": "sample-app"},
            },
        )
        assert ok_exec.status_code == 200
        body = ok_exec.json()
        assert body["success"] is True
        assert body["result"]["full_name"] == "gitpilot-demo/sample-app"

        # Sensitive write tools are rejected in Read-Only Tool Playground (403)
        for blocked_tool in ("github__post_pr_comment", "code__apply_code_patch"):
            blocked = client.post(
                "/api/mcp/tools/execute",
                json={"namespaced_tool": blocked_tool, "arguments": {}},
            )
            assert blocked.status_code == 403

