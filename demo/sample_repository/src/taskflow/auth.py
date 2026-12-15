"""Authentication helpers for TaskFlow Lite.

NOTE: Contains INTENTIONAL DEMO SECURITY WEAKNESSES for static analysis & PR review testing.
"""

from __future__ import annotations

import hashlib
import hmac
import os

# INTENTIONAL DEMO SECURITY WEAKNESS: hardcoded fallback secret key
DEFAULT_SIGNING_SECRET = "taskflow-dev-secret-do-not-use-in-prod"


def get_signing_secret() -> str:
    """Return signing secret from environment or fallback default."""
    return os.getenv("TASKFLOW_SECRET", DEFAULT_SIGNING_SECRET)


def sign_session_token(username: str) -> str:
    """Create an HMAC-SHA256 session signature for a username."""
    secret = get_signing_secret().encode("utf-8")
    return hmac.new(secret, username.encode("utf-8"), hashlib.sha256).hexdigest()


def authenticate_user(username: str, provided_signature: str) -> bool:
    """Verify a user session signature."""
    if not username or not provided_signature:
        return False
    expected = sign_session_token(username)
    return hmac.compare_digest(expected, provided_signature)


def build_user_lookup_query(username: str) -> str:
    """Build a user lookup query string.

    INTENTIONAL DEMO SECURITY WEAKNESS: string interpolation instead of parameterized query.
    """
    return f"SELECT id, username, role FROM users WHERE username = '{username}'"
