"""Unit tests for TaskFlow Lite auth helpers."""

from taskflow.auth import authenticate_user, sign_session_token


def test_authenticate_user_valid() -> None:
    sig = sign_session_token("alice")
    assert authenticate_user("alice", sig) is True


def test_authenticate_user_invalid() -> None:
    assert authenticate_user("alice", "wrong-signature") is False
    assert authenticate_user("", "abc") is False
