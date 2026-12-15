"""Tests for GitHub MCP tools using mocked external HTTPX responses (no live GitHub calls)."""

from __future__ import annotations

import base64

import httpx
import pytest

from app.config import Settings
from mcp_servers.github_server.github_api import GitHubAPIClient, GitHubAPIError


def _make_mock_client(handler, settings: Settings) -> GitHubAPIClient:
    settings_live = settings.model_copy(update={"mock_mode": False, "github_token": "ghp_test_token_1234567890123456"})
    transport = httpx.MockTransport(handler)
    return GitHubAPIClient(settings=settings_live, transport=transport)


async def test_github_get_repo_and_file(isolated_env: Settings) -> None:
    encoded = base64.b64encode(b"token = 'ghp_12345678901234567890123456'\nprint('ok')\n").decode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/octo/demo":
            return httpx.Response(
                200,
                json={
                    "name": "demo",
                    "full_name": "octo/demo",
                    "owner": {"login": "octo"},
                    "description": "Demo repo",
                    "language": "Python",
                    "default_branch": "main",
                    "html_url": "https://github.com/octo/demo",
                    "open_issues_count": 4,
                    "stargazers_count": 10,
                    "forks_count": 2,
                },
            )
        if request.url.path == "/repos/octo/demo/contents/app.py":
            return httpx.Response(200, json={"encoding": "base64", "content": encoded})
        return httpx.Response(404, json={"message": "Not Found"})

    client = _make_mock_client(handler, isolated_env)
    info = await client.get_repository_info("octo", "demo")
    assert info["full_name"] == "octo/demo"
    assert info["stargazers_count"] == 10

    file_res = await client.get_file_content("octo", "demo", "app.py")
    assert "[REDACTED_GITHUB_TOKEN]" in file_res["content"]
    assert "ghp_1234567890" not in file_res["content"]


async def test_github_pr_details_and_truncated_diff(isolated_env: Settings) -> None:
    long_patch = "@@ -1,1 +1,1 @@\n+" + ("x" * 2000)
    small_settings = isolated_env.model_copy(update={"max_output_chars": 1000})

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/repos/octo/demo/pulls/7":
            return httpx.Response(
                200,
                json={
                    "number": 7,
                    "title": "Fix bug",
                    "body": "Details",
                    "state": "open",
                    "user": {"login": "alice"},
                    "base": {"ref": "main"},
                    "head": {"ref": "fix/bug", "sha": "abc123"},
                    "changed_files": 2,
                    "additions": 10,
                    "deletions": 2,
                    "html_url": "https://github.com/octo/demo/pull/7",
                },
            )
        if p == "/repos/octo/demo/pulls/7/reviews":
            return httpx.Response(200, json=[{"state": "CHANGES_REQUESTED"}])
        if p == "/repos/octo/demo/commits/abc123/status":
            return httpx.Response(200, json={"state": "failure"})
        if p == "/repos/octo/demo/pulls/7/files":
            return httpx.Response(
                200,
                json=[
                    {"filename": "a.py", "status": "modified", "additions": 10, "deletions": 0, "patch": long_patch},
                    {"filename": "b.py", "status": "modified", "additions": 5, "deletions": 1, "patch": "small"},
                ],
            )
        return httpx.Response(404)

    client = _make_mock_client(handler, small_settings)
    details = await client.get_pr_details("octo", "demo", 7)
    assert details["review_status"] == "CHANGES_REQUESTED"
    assert details["ci_status"] == "failure"

    diff = await client.get_pr_diff("octo", "demo", 7)
    assert diff["truncated"] is True


async def test_github_issues_exclude_prs_and_workflow_failure(isolated_env: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.path
        if p == "/repos/octo/demo/issues":
            return httpx.Response(
                200,
                json=[
                    {"number": 1, "title": "Real Issue", "state": "open", "labels": [{"name": "bug"}]},
                    {"number": 2, "title": "Actually a PR", "state": "open", "pull_request": {"url": "..."}},
                ],
            )
        if p == "/repos/octo/demo/actions/runs":
            return httpx.Response(
                200,
                json={"workflow_runs": [{"id": 55, "name": "CI", "conclusion": "failure", "head_branch": "main", "head_sha": "deadbeef"}]},
            )
        if p == "/repos/octo/demo/actions/runs/55/jobs":
            return httpx.Response(
                200,
                json={"jobs": [{"id": 88, "name": "pytest", "conclusion": "failure", "steps": [{"name": "Run tests", "conclusion": "failure"}]}]},
            )
        if p == "/repos/octo/demo/actions/jobs/88/logs":
            return httpx.Response(200, text="FAILED tests/test_app.py::test_x - AssertionError")
        return httpx.Response(404)

    client = _make_mock_client(handler, isolated_env)
    issues = await client.list_issues("octo", "demo")
    assert issues["count"] == 1
    assert issues["issues"][0]["number"] == 1

    wf = await client.get_failed_workflow("octo", "demo")
    assert wf["found"] is True
    assert wf["untrusted_external_data"] is True
    assert "AssertionError" in wf["jobs"][0]["log_excerpt"]


async def test_github_auth_rate_limit_and_timeout_errors(isolated_env: Settings) -> None:
    def auth_err(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    def rate_err(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"}, json={"message": "Rate limit"})

    def timeout_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(GitHubAPIError, match="401"):
        await _make_mock_client(auth_err, isolated_env).get_repository_info("octo", "demo")

    with pytest.raises(GitHubAPIError, match="rate limit"):
        await _make_mock_client(rate_err, isolated_env).get_repository_info("octo", "demo")

    with pytest.raises(GitHubAPIError, match="timed out"):
        await _make_mock_client(timeout_err, isolated_env).get_repository_info("octo", "demo")


async def test_github_server_registration_surface(isolated_env: Settings) -> None:
    from mcp_servers.github_server.server import create_github_server

    srv = create_github_server()
    tools = await srv.list_tools()
    resources = await srv.list_resources()
    templates = await srv.list_resource_templates()
    prompts = await srv.list_prompts()
    assert len(tools) == 10
    assert len(resources) == 1
    assert len(templates) == 1
    assert len(prompts) == 4

