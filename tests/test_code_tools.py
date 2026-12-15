"""Tests for Code Intelligence MCP Server workspace tools and static analysis."""

from __future__ import annotations

from unittest.mock import patch

from app.approval import ApprovalManager
from app.config import Settings
from app.storage import SQLiteStorage
from mcp_servers.code_server.workspace import WorkspaceManager
from security.permissions import enforce_write_permission


def test_clone_search_read_and_analyze_demo_repo(isolated_env: Settings) -> None:
    ws_mgr = WorkspaceManager(settings=isolated_env)
    cloned = ws_mgr.clone_repository("https://github.com/gitpilot-demo/sample-app", branch="main")
    ws_id = cloned["workspace_id"]
    assert cloned["file_count"] >= 6

    search = ws_mgr.search_codebase(ws_id, "validate_priority")
    assert search["match_count"] >= 2
    assert any(m["file"] == "src/taskflow/validator.py" for m in search["matches"])

    file_content = ws_mgr.read_workspace_file(ws_id, "src/taskflow/validator.py", 1, 30)
    assert "priority >= 1 or priority <= 5" in file_content["content"]

    analysis = ws_mgr.analyze_code(ws_id, "src")
    assert analysis["python_files_scanned"] >= 3
    assert analysis["tools_executed"]["ast"] == "ok"
    # Bandit should detect SQL string formatting (B608) or hardcoded secret in auth.py
    assert analysis["total_findings"] >= 1


async def test_approved_patch_and_git_diff(
    isolated_env: Settings, monkeypatch
) -> None:
    ws_mgr = WorkspaceManager(settings=isolated_env)
    ws_id = ws_mgr.clone_repository("https://github.com/gitpilot-demo/sample-app")["workspace_id"]

    monkeypatch.setenv("READ_ONLY_MODE", "false")
    storage = SQLiteStorage(isolated_env.resolved_database_path)
    apr_mgr = ApprovalManager(storage=storage)
    args = {
        "workspace_id": ws_id,
        "file_path": "src/taskflow/validator.py",
        "original_snippet": "    # INTENTIONAL DEMO BUG (Issue #12): 'or' should be 'and'\n    return priority >= 1 or priority <= 5",
        "replacement_snippet": "    return priority >= 1 and priority <= 5",
    }
    rec = apr_mgr.create_pending_approval(
        session_id="s1",
        namespaced_tool="code__apply_code_patch",
        arguments=args,
    )
    assert "-    return priority >= 1 or priority <= 5" in rec.preview_text

    # Approve without immediate execution, then verify boundary consumption
    await apr_mgr.decide(rec.approval_id, "approve", execute_immediately=False)
    enforce_write_permission(
        action="apply_code_patch",
        approval_id=rec.approval_id,
        arguments=args,
        settings=isolated_env,
        storage=storage,
    )
    applied = ws_mgr.apply_code_patch(**args)
    assert applied["applied"] is True

    diff = ws_mgr.get_git_diff(ws_id)
    assert "src/taskflow/validator.py" in diff["changed_files"]
    assert diff["additions"] >= 1
    assert diff["deletions"] >= 1


def test_run_tests_disabled_without_docker(isolated_env: Settings) -> None:
    ws_mgr = WorkspaceManager(settings=isolated_env)
    ws_id = ws_mgr.clone_repository("https://github.com/gitpilot-demo/sample-app")["workspace_id"]

    with patch("security.sandbox.is_docker_available", return_value=False):
        res = ws_mgr.run_tests(ws_id, test_target="tests", test_command="pytest -q")
    assert res["status"] == "disabled"
    assert "DISABLED" in res["output"]


def test_docker_command_builder_hardening(isolated_env: Settings) -> None:
    from security.sandbox import build_docker_command

    ws_mgr = WorkspaceManager(settings=isolated_env)
    ws_id = ws_mgr.clone_repository("https://github.com/gitpilot-demo/sample-app")["workspace_id"]
    ws_dir = ws_mgr.get_workspace_dir(ws_id)
    cmd = build_docker_command(ws_dir, ["pytest", "-q", "tests"])
    assert "--network" in cmd and "none" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop" in cmd and "ALL" in cmd
    assert "--security-opt" in cmd and "no-new-privileges" in cmd
    assert "--user" in cmd and "65534:65534" in cmd
    assert "--pids-limit" in cmd
    assert "--memory" in cmd
    assert cmd[-4:] == ["python", "-m", "pytest", "-q"] or "pytest" in cmd


def test_run_tests_disabled_when_sandbox_image_missing(isolated_env: Settings) -> None:
    ws_mgr = WorkspaceManager(settings=isolated_env)
    ws_id = ws_mgr.clone_repository("https://github.com/gitpilot-demo/sample-app")["workspace_id"]

    with (
        patch("security.sandbox.is_docker_available", return_value=True),
        patch("security.sandbox.is_docker_image_available", return_value=False),
    ):
        res = ws_mgr.run_tests(ws_id, test_target="tests", test_command="pytest -q")
    assert res["status"] == "disabled"
    assert res["isolation"] == "docker_image_missing"
    assert "Dockerfile.sandbox" in res["output"]


