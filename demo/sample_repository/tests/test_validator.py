"""Unit tests for TaskFlow Lite validator."""

from taskflow.validator import validate_email, validate_priority


def test_validate_priority_valid_range() -> None:
    assert validate_priority(1) is True
    assert validate_priority(3) is True
    assert validate_priority(5) is True


def test_validate_priority_rejects_out_of_range() -> None:
    assert validate_priority(0) is False
    assert validate_priority(-2) is False
    assert validate_priority(99) is False


def test_validate_priority_rejects_bool() -> None:
    assert validate_priority(True) is False


def test_validate_email() -> None:
    assert validate_email("dev@example.com") is True
    assert validate_email("bad-email") is False
