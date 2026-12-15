"""Human-in-the-loop approval manager with payload fingerprinting and MCP execution."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any

from app.models import ApprovalRecord
from app.storage import SQLiteStorage, utc_now
from mcp_client.server_manager import MCPServerManager
from mcp_servers.code_server.workspace import WorkspaceManager
from security.permissions import SENSITIVE_WRITE_TOOLS, is_read_only_active
from security.validation import (
    compute_payload_fingerprint,
    redact_secrets,
    truncate_output,
)


class ApprovalError(RuntimeError):
    """Raised when an approval request or decision is invalid."""


class ApprovalManager:
    """Creates, persists, validates, and executes approved sensitive MCP actions."""

    def __init__(
        self,
        storage: SQLiteStorage,
        mcp_manager: MCPServerManager | None = None,
        ttl_seconds: int = 600,
    ) -> None:
        self.storage = storage
        self.mcp_manager = mcp_manager
        self.ttl_seconds = ttl_seconds

    def create_pending_approval(
        self,
        *,
        session_id: str,
        namespaced_tool: str,
        arguments: dict[str, Any],
    ) -> ApprovalRecord:
        """Create and persist a pending approval with exact payload fingerprint and preview."""
        if namespaced_tool not in SENSITIVE_WRITE_TOOLS:
            raise ApprovalError(f"Tool '{namespaced_tool}' does not require approval.")
        action = SENSITIVE_WRITE_TOOLS[namespaced_tool]

        normalized_args, target_identity, preview = self._prepare_action_metadata(
            action, arguments
        )
        fingerprint = compute_payload_fingerprint(action, normalized_args)
        now = utc_now()
        record = ApprovalRecord(
            approval_id=f"apr_{uuid.uuid4().hex[:12]}",
            session_id=session_id,
            target_identity=target_identity,
            action=action,  # type: ignore[arg-type]
            namespaced_tool=namespaced_tool,
            validated_arguments=normalized_args,
            payload_fingerprint=fingerprint,
            preview_text=preview,
            status="pending",
            created_at=now,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
        )
        self.storage.save_approval(record)
        self.storage.write_audit_log(
            "approval_created",
            "agent",
            {
                "approval_id": record.approval_id,
                "session_id": session_id,
                "action": action,
                "target": target_identity,
                "fingerprint": fingerprint,
            },
        )
        return record

    def _prepare_action_metadata(
        self, action: str, arguments: dict[str, Any]
    ) -> tuple[dict[str, Any], str, str]:
        if action == "post_pr_comment":
            owner = str(arguments["owner"]).strip()
            repo = str(arguments["repo"]).strip().removesuffix(".git")
            pr_number = int(arguments["pr_number"])
            body = str(arguments["body"])
            normalized = {
                "owner": owner,
                "repo": repo,
                "pr_number": pr_number,
                "body": body,
            }
            target = f"{owner}/{repo}#PR-{pr_number}"
            preview = (
                f"Action: Post Pull Request Comment\n"
                f"Target: {target}\n\n"
                f"--- Comment Body ---\n{truncate_output(redact_secrets(body), 4000)}"
            )
            return normalized, target, preview

        if action == "apply_code_patch":
            workspace_id = str(arguments["workspace_id"]).strip()
            file_path = str(arguments["file_path"]).strip()
            original_snippet = str(arguments["original_snippet"])
            replacement_snippet = str(arguments["replacement_snippet"])
            normalized = {
                "workspace_id": workspace_id,
                "file_path": file_path,
                "original_snippet": original_snippet,
                "replacement_snippet": replacement_snippet,
            }
            ws_mgr = WorkspaceManager()
            diff_preview = ws_mgr.preview_code_patch(
                workspace_id, file_path, original_snippet, replacement_snippet
            )
            target = f"{workspace_id}:{file_path}"
            preview = (
                f"Action: Apply Local Code Patch\n"
                f"Target: {target}\n\n"
                f"```diff\n{truncate_output(diff_preview, 4000)}\n```"
            )
            return normalized, target, preview

        raise ApprovalError(f"Unsupported sensitive action '{action}'.")

    async def decide(
        self,
        approval_id: str,
        decision: str,
        *,
        execute_immediately: bool = True,
        expected_session_id: str | None = None,
    ) -> ApprovalRecord:
        """Apply human decision (approve, reject, cancel) and optionally execute via MCP."""
        record = self.storage.get_approval(approval_id)
        if not record:
            raise ApprovalError(f"Approval '{approval_id}' not found.")
        if expected_session_id is not None and record.session_id != expected_session_id:
            raise ApprovalError(
                f"Session binding mismatch for approval '{approval_id}'."
            )

        now = utc_now()
        exp = record.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=now.tzinfo)
        if record.status == "pending" and now >= exp:
            self.storage.update_approval_status(approval_id, "expired", decided_at=now)
            raise ApprovalError(f"Approval '{approval_id}' has expired.")

        if record.status != "pending":
            raise ApprovalError(
                f"Approval '{approval_id}' is already '{record.status}' and cannot be modified."
            )

        if decision in {"reject", "cancel"}:
            new_status = "rejected" if decision == "reject" else "cancelled"
            self.storage.update_approval_status(approval_id, new_status, decided_at=now)
            self.storage.write_audit_log(
                f"approval_{new_status}",
                "human",
                {"approval_id": approval_id, "action": record.action},
            )
            updated = self.storage.get_approval(approval_id)
            assert updated is not None
            return updated

        if decision != "approve":
            raise ApprovalError(f"Unsupported decision '{decision}'.")

        self.storage.update_approval_status(approval_id, "approved", decided_at=now)
        self.storage.write_audit_log(
            "approval_approved",
            "human",
            {"approval_id": approval_id, "action": record.action},
        )

        if execute_immediately:
            if is_read_only_active():
                raise ApprovalError(
                    "Approval recorded, but READ_ONLY_MODE is currently enabled. "
                    "Disable Read-Only Mode in the sidebar before executing write operations."
                )
            if not self.mcp_manager:
                raise ApprovalError("MCPServerManager is not attached to execute approved action.")

            call_args = {**record.validated_arguments, "approval_id": approval_id}
            result = await self.mcp_manager.call_tool(record.namespaced_tool, call_args)
            result_str = json.dumps(result, indent=2) if isinstance(result, (dict, list)) else str(result)
            self.storage.update_approval_status(
                approval_id,
                "consumed",
                execution_result=truncate_output(redact_secrets(result_str), 4000),
            )

        updated = self.storage.get_approval(approval_id)
        assert updated is not None
        return updated
