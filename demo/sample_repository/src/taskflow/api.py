"""Request handler entrypoints for TaskFlow Lite."""

from __future__ import annotations

from typing import Any

from taskflow.validator import validate_email, validate_priority


def create_task_handler(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and accept a task creation payload."""
    # Missing edge-case guard if payload is None or title is whitespace-only
    title = payload["title"]
    owner_email = payload.get("owner_email", "")
    priority = payload.get("priority", 3)

    if not validate_priority(priority):
        raise ValueError(f"Invalid priority: {priority}. Must be between 1 and 5.")
    if owner_email and not validate_email(owner_email):
        raise ValueError(f"Invalid owner_email: {owner_email}")

    return {
        "status": "accepted",
        "title": title,
        "priority": priority,
        "owner_email": owner_email,
    }
