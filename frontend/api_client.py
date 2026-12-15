"""HTTPX client communicating exclusively with the GitPilot FastAPI MCP Host."""

from __future__ import annotations

import contextlib
from typing import Any

import httpx


class GitPilotAPIClient:
    """Thin REST client used by the Streamlit UI (never bypasses FastAPI/MCP)."""

    def __init__(self, base_url: str = "http://127.0.0.1:8000", timeout: float = 90.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> Any:
        with httpx.Client(base_url=self.base_url, timeout=self.timeout) as client:
            resp = client.request(method, path, json=json_body)
            if resp.status_code >= 400:
                detail = resp.text
                with contextlib.suppress(Exception):
                    detail = resp.json().get("detail", detail)
                raise RuntimeError(f"API error ({resp.status_code}): {detail}")
            return resp.json()

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def get_settings(self) -> dict[str, Any]:
        return self._request("GET", "/api/settings")

    def set_read_only_mode(self, read_only_mode: bool) -> dict[str, Any]:
        return self._request("POST", "/api/settings/read-only", {"read_only_mode": read_only_mode})

    def connect_repo(self, session_id: str, repo_url: str, branch: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/repo/connect",
            {"session_id": session_id, "repo_url": repo_url, "branch": branch},
        )

    def get_repo_context(self, session_id: str) -> dict[str, Any] | None:
        return self._request("GET", f"/api/repo/context/{session_id}")

    def chat(
        self,
        *,
        session_id: str,
        message: str,
        llm_provider: str,
        read_only_mode: bool,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/chat",
            {
                "session_id": session_id,
                "message": message,
                "llm_provider": llm_provider,
                "read_only_mode": read_only_mode,
            },
        )

    def list_sessions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/sessions")

    def get_history(self, session_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/api/sessions/{session_id}/history")

    def list_audit_logs(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/audit-logs")

    def get_traces(self, session_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/api/traces/{session_id}")

    def get_mcp_status(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/mcp/status")

    def get_mcp_tools(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/mcp/tools")

    def refresh_mcp_tools(self) -> dict[str, Any]:
        return self._request("POST", "/api/mcp/refresh")

    def execute_mcp_tool(
        self, namespaced_tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/mcp/tools/execute",
            {"namespaced_tool": namespaced_tool, "arguments": arguments},
        )

    def get_mcp_resources(self) -> dict[str, Any]:
        return self._request("GET", "/api/mcp/resources")

    def read_mcp_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        return self._request(
            "POST", "/api/mcp/resources/read", {"server_name": server_name, "uri": uri}
        )

    def get_mcp_prompts(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/mcp/prompts")

    def get_mcp_prompt(
        self, server_name: str, prompt_name: str, arguments: dict[str, str]
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/mcp/prompts/get",
            {"server_name": server_name, "prompt_name": prompt_name, "arguments": arguments},
        )

    def list_approvals(self, session_id: str | None = None) -> list[dict[str, Any]]:
        suffix = f"?session_id={session_id}" if session_id else ""
        return self._request("GET", f"/api/approvals{suffix}")

    def decide_approval(
        self,
        approval_id: str,
        decision: str,
        execute_immediately: bool = True,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "decision": decision,
            "execute_immediately": execute_immediately,
        }
        if session_id is not None:
            payload["session_id"] = session_id
        return self._request(
            "POST",
            f"/api/approvals/{approval_id}/decision",
            payload,
        )
