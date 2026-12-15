"""Pytest fixtures providing isolated temporary SQLite DB and workspaces."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.config import Settings, get_settings


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Provide isolated DATABASE_PATH and WORKSPACE_ROOT per test."""
    db_path = tmp_path / "test_gitpilot.db"
    ws_root = tmp_path / "workspaces"
    ws_root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("WORKSPACE_ROOT", str(ws_root))
    monkeypatch.setenv("MOCK_MODE", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("READ_ONLY_MODE", "true")
    monkeypatch.setenv("DOCKER_SANDBOX_ENABLED", "true")
    monkeypatch.setenv("ALLOW_TRUSTED_LOCAL_TEST_EXECUTION", "false")
    get_settings.cache_clear()
    settings = Settings()
    yield settings
    get_settings.cache_clear()
    # Ensure READ_ONLY_MODE defaults back cleanly
    os.environ["READ_ONLY_MODE"] = "true"
