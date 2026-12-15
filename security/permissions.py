"""Permission enforcement and server-side approval boundary checks."""

from __future__ import annotations

import os
from typing import Any

from app.config import Settings, get_settings
from app.storage import SQLiteStorage
from security.validation import compute_payload_fingerprint

SENSITIVE_WRITE_TOOLS: dict[str, str] = {
    "github__post_pr_comment": "post_pr_comment",
    "code__apply_code_patch": "apply_code_patch",
    "post_pr_comment": "post_pr_comment",
    "apply_code_patch": "apply_code_patch",
}


class PermissionDeniedError(PermissionError):
    """Raised when an operation violates read-only mode, token, or approval policy."""


def is_read_only_active(settings: Settings | None = None) -> bool:
    """Check whether read-only mode is active (environment takes live precedence)."""
    env_val = os.getenv("READ_ONLY_MODE")
    if env_val is not None:
        return env_val.strip().lower() in {"1", "true", "yes", "on"}
    cfg = settings or get_settings()
    return cfg.read_only_mode


def enforce_write_permission(
    *,
    action: str,
    approval_id: str,
    arguments: dict[str, Any],
    require_github_token: bool = False,
    settings: Settings | None = None,
    storage: SQLiteStorage | None = None,
) -> str:
    """Enforce read-only mode, auth, and atomic single-use server-side approval."""
    cfg = settings or get_settings()
    if is_read_only_active(cfg):
        raise PermissionDeniedError(
            f"READ_ONLY_MODE is enabled; write action '{action}' is blocked."
        )

    if require_github_token and not cfg.mock_mode and not (os.getenv("GITHUB_TOKEN") or cfg.github_token):
        raise PermissionDeniedError(
            "Valid GITHUB_TOKEN authentication is required to post pull request comments."
        )

    if not approval_id or not approval_id.strip():
        raise PermissionDeniedError(
            f"APPROVAL_REQUIRED: Explicit human approval_id is required to execute '{action}'."
        )

    store = storage or SQLiteStorage(cfg.resolved_database_path)
    fingerprint = compute_payload_fingerprint(action, arguments)
    ok, reason = store.consume_approved_record_atomic(
        approval_id=approval_id.strip(),
        expected_action=action,
        expected_fingerprint=fingerprint,
    )
    if not ok:
        store.write_audit_log(
            "approval_rejected_at_boundary",
            "mcp_server",
            {"action": action, "approval_id": approval_id, "reason": reason},
        )
        raise PermissionDeniedError(reason)

    store.write_audit_log(
        "approval_consumed_at_boundary",
        "mcp_server",
        {"action": action, "approval_id": approval_id, "fingerprint": fingerprint},
    )
    return reason
