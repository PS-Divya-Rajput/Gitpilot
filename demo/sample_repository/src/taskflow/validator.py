"""Input validation utilities for TaskFlow Lite.

NOTE: Contains an INTENTIONAL DEMO LOGICAL BUG for Issue #12 investigation and patching.
"""

from __future__ import annotations


def validate_priority(priority: int) -> bool:
    """Validate that task priority is an integer between 1 and 5 inclusive."""
    if isinstance(priority, bool) or not isinstance(priority, int):
        return False
    # INTENTIONAL DEMO BUG (Issue #12): 'or' should be 'and'
    return priority >= 1 or priority <= 5


def validate_email(email: str) -> bool:
    """Perform basic email format validation."""
    if not isinstance(email, str):
        return False
    cleaned = email.strip()
    if "@" not in cleaned or " " in cleaned:
        return False
    local, _, domain = cleaned.partition("@")
    return bool(local) and "." in domain and not domain.startswith(".") and not domain.endswith(".")
