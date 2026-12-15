"""Async GitHub REST API client with deterministic offline demo fixture support."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx

from app.config import PROJECT_ROOT, Settings, get_settings
from security.validation import (
    GITHUB_NAME_RE,
    ValidationError,
    redact_secrets,
    truncate_output,
    validate_branch_or_ref,
)

FIXTURES_DIR = PROJECT_ROOT / "demo" / "fixtures"
SAMPLE_REPO_DIR = PROJECT_ROOT / "demo" / "sample_repository"


class GitHubAPIError(RuntimeError):
    """Normalized GitHub API error with HTTP status context."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class GitHubAPIClient:
    """Async GitHub REST API v3 client with mock fixture support."""

    def __init__(
        self,
        settings: Settings | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.base_url = "https://api.github.com"
        self.transport = transport

    @staticmethod
    def _validate_owner_repo(owner: str, repo: str) -> tuple[str, str]:
        o = owner.strip()
        r = repo.strip().removesuffix(".git")
        if not GITHUB_NAME_RE.match(o) or not GITHUB_NAME_RE.match(r) or o in {".", ".."} or r in {".", ".."}:
            raise ValidationError(f"Invalid GitHub owner/repo: '{owner}/{repo}'.")
        return o, r

    def _is_demo_mock(self, owner: str, repo: str) -> bool:
        if self.transport is not None:
            return False
        if owner == "gitpilot-demo" and repo == "sample-app":
            return True
        return self.settings.mock_mode and not self.settings.github_token

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "GitPilot-MCP-Server/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.settings.github_token:
            headers["Authorization"] = f"Bearer {self.settings.github_token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        accept_override: str | None = None,
    ) -> httpx.Response:
        headers = self._build_headers()
        if accept_override:
            headers["Accept"] = accept_override

        timeout = httpx.Timeout(self.settings.tool_timeout_seconds)
        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=self.transport,
            follow_redirects=True,
        ) as client:
            try:
                response = await client.request(
                    method, path, params=params, json=json_body
                )
            except httpx.TimeoutException as exc:
                raise GitHubAPIError(
                    f"GitHub API request timed out after {self.settings.tool_timeout_seconds}s: {path}"
                ) from exc
            except httpx.HTTPError as exc:
                raise GitHubAPIError(f"GitHub API network error: {exc}") from exc

        if response.status_code == 401:
            raise GitHubAPIError(
                "GitHub authentication failed (401 Unauthorized). Check GITHUB_TOKEN.",
                status_code=401,
            )
        if response.status_code == 403:
            remaining = response.headers.get("X-RateLimit-Remaining", "")
            if remaining == "0":
                raise GitHubAPIError(
                    "GitHub API rate limit exceeded (403).",
                    status_code=403,
                )
            raise GitHubAPIError(
                f"GitHub API access forbidden (403): {redact_secrets(response.text[:300])}",
                status_code=403,
            )
        if response.status_code == 404:
            raise GitHubAPIError(f"GitHub resource not found (404): {path}", status_code=404)
        if response.status_code == 429:
            raise GitHubAPIError("GitHub API rate limit hit (429 Too Many Requests).", status_code=429)
        if response.status_code >= 400:
            raise GitHubAPIError(
                f"GitHub API error ({response.status_code}): {redact_secrets(response.text[:300])}",
                status_code=response.status_code,
            )
        return response

    # ------------------------------------------------------------------
    # Repository Endpoints
    # ------------------------------------------------------------------
    async def get_repository_info(self, owner: str, repo: str) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if self._is_demo_mock(owner, repo) and self.transport is None:
            data = json.loads((FIXTURES_DIR / "repo_info.json").read_text(encoding="utf-8"))
            data["owner"] = owner
            data["name"] = repo
            data["full_name"] = f"{owner}/{repo}"
            data["mock_fixture"] = True
            return data

        resp = await self._request("GET", f"/repos/{owner}/{repo}")
        raw = resp.json()
        return {
            "owner": raw.get("owner", {}).get("login", owner),
            "name": raw.get("name", repo),
            "full_name": raw.get("full_name", f"{owner}/{repo}"),
            "description": raw.get("description") or "",
            "language": raw.get("language") or "Unknown",
            "default_branch": raw.get("default_branch", "main"),
            "html_url": raw.get("html_url", f"https://github.com/{owner}/{repo}"),
            "open_issues_count": raw.get("open_issues_count", 0),
            "stargazers_count": raw.get("stargazers_count", 0),
            "forks_count": raw.get("forks_count", 0),
            "private": raw.get("private", False),
            "mock_fixture": False,
        }

    async def get_repository_tree(
        self, owner: str, repo: str, branch: str = "main", recursive: bool = True
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        branch = validate_branch_or_ref(branch)

        if self._is_demo_mock(owner, repo) and self.transport is None:
            entries: list[dict[str, Any]] = []
            for p in sorted(SAMPLE_REPO_DIR.rglob("*")):
                if "__pycache__" in p.parts or ".pytest_cache" in p.parts:
                    continue
                rel = str(p.relative_to(SAMPLE_REPO_DIR)).replace("\\", "/")
                entries.append(
                    {
                        "path": rel,
                        "type": "tree" if p.is_dir() else "blob",
                        "size": p.stat().st_size if p.is_file() else 0,
                    }
                )
            return {
                "owner": owner,
                "repo": repo,
                "branch": branch,
                "truncated": False,
                "total_entries": len(entries),
                "entries": entries,
                "mock_fixture": True,
            }

        params = {"recursive": "1"} if recursive else None
        resp = await self._request("GET", f"/repos/{owner}/{repo}/git/trees/{branch}", params=params)
        raw = resp.json()
        tree_items = raw.get("tree", [])
        max_entries = 500
        truncated = bool(raw.get("truncated", False)) or len(tree_items) > max_entries
        entries = [
            {
                "path": item.get("path", ""),
                "type": item.get("type", "blob"),
                "size": item.get("size", 0),
            }
            for item in tree_items[:max_entries]
        ]
        return {
            "owner": owner,
            "repo": repo,
            "branch": branch,
            "truncated": truncated,
            "total_entries": len(tree_items),
            "entries": entries,
            "mock_fixture": False,
        }

    async def get_file_content(
        self, owner: str, repo: str, path: str, ref: str = ""
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        clean_path = path.strip().lstrip("/")
        if not clean_path or ".." in Path(clean_path).parts or "\x00" in clean_path:
            raise ValidationError(f"Invalid repository file path: '{path}'.")
        if ref:
            ref = validate_branch_or_ref(ref)

        if self._is_demo_mock(owner, repo) and self.transport is None:
            target = (SAMPLE_REPO_DIR / clean_path).resolve()
            if not target.is_relative_to(SAMPLE_REPO_DIR.resolve()) or not target.is_file():
                raise GitHubAPIError(f"File '{clean_path}' not found in demo repository.", status_code=404)
            raw_bytes = target.read_bytes()
            return self._format_file_payload(clean_path, ref or "main", raw_bytes, mock=True)

        params = {"ref": ref} if ref else None
        resp = await self._request("GET", f"/repos/{owner}/{repo}/contents/{clean_path}", params=params)
        data = resp.json()
        if isinstance(data, list):
            raise ValidationError(f"Path '{clean_path}' is a directory, not a file.")
        if data.get("encoding") == "base64" and "content" in data:
            raw_bytes = base64.b64decode(data["content"])
        else:
            raw_bytes = str(data.get("content", "")).encode("utf-8")
        return self._format_file_payload(clean_path, ref or "default", raw_bytes, mock=False)

    def _format_file_payload(
        self, path: str, ref: str, raw_bytes: bytes, *, mock: bool
    ) -> dict[str, Any]:
        max_bytes = self.settings.max_file_size_bytes
        truncated = len(raw_bytes) > max_bytes
        sliced = raw_bytes[:max_bytes]
        try:
            text = sliced.decode("utf-8")
        except UnicodeDecodeError:
            return {
                "path": path,
                "ref": ref,
                "binary": True,
                "size_bytes": len(raw_bytes),
                "truncated": truncated,
                "content": "[Binary file omitted]",
                "mock_fixture": mock,
            }
        safe_text = truncate_output(redact_secrets(text), self.settings.max_output_chars)
        return {
            "path": path,
            "ref": ref,
            "binary": False,
            "size_bytes": len(raw_bytes),
            "truncated": truncated or len(safe_text) < len(text),
            "content": safe_text,
            "mock_fixture": mock,
        }

    # ------------------------------------------------------------------
    # Pull Request Endpoints
    # ------------------------------------------------------------------
    async def list_pull_requests(
        self, owner: str, repo: str, state: str = "open", page: int = 1, per_page: int = 20
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if state not in {"open", "closed", "all"}:
            raise ValidationError("state must be one of: open, closed, all.")
        page = max(1, page)
        per_page = max(1, min(per_page, 50))

        if self._is_demo_mock(owner, repo) and self.transport is None:
            prs = json.loads((FIXTURES_DIR / "pull_requests.json").read_text(encoding="utf-8"))
            filtered = [p for p in prs if state == "all" or p["state"] == state]
            start = (page - 1) * per_page
            sliced = filtered[start : start + per_page]
            return {
                "owner": owner,
                "repo": repo,
                "state": state,
                "page": page,
                "count": len(sliced),
                "pull_requests": [
                    {
                        "number": p["number"],
                        "title": p["title"],
                        "state": p["state"],
                        "user": p["user"],
                        "base_branch": p["base_branch"],
                        "head_branch": p["head_branch"],
                        "created_at": p["created_at"],
                        "html_url": p["html_url"],
                    }
                    for p in sliced
                ],
                "mock_fixture": True,
            }

        resp = await self._request(
            "GET",
            f"/repos/{owner}/{repo}/pulls",
            params={"state": state, "page": page, "per_page": per_page},
        )
        items = resp.json()
        return {
            "owner": owner,
            "repo": repo,
            "state": state,
            "page": page,
            "count": len(items),
            "pull_requests": [
                {
                    "number": pr["number"],
                    "title": pr["title"],
                    "state": pr["state"],
                    "user": pr.get("user", {}).get("login", "unknown"),
                    "base_branch": pr.get("base", {}).get("ref", ""),
                    "head_branch": pr.get("head", {}).get("ref", ""),
                    "created_at": pr.get("created_at", ""),
                    "html_url": pr.get("html_url", ""),
                }
                for pr in items
            ],
            "mock_fixture": False,
        }

    async def get_pr_details(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if pr_number < 1:
            raise ValidationError("pr_number must be >= 1.")

        if self._is_demo_mock(owner, repo) and self.transport is None:
            prs = json.loads((FIXTURES_DIR / "pull_requests.json").read_text(encoding="utf-8"))
            match = next((p for p in prs if p["number"] == pr_number), None)
            if not match:
                raise GitHubAPIError(f"Pull request #{pr_number} not found.", status_code=404)
            return {
                "number": match["number"],
                "title": match["title"],
                "body": match["body"],
                "state": match["state"],
                "author": match["user"],
                "base_branch": match["base_branch"],
                "head_branch": match["head_branch"],
                "changed_files": match["changed_files"],
                "additions": match["additions"],
                "deletions": match["deletions"],
                "review_status": match["review_status"],
                "ci_status": match["ci_status"],
                "html_url": match["html_url"],
                "mock_fixture": True,
            }

        pr_resp = await self._request("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")
        pr = pr_resp.json()
        # Fetch review summary & combined commit status best-effort
        review_status = "UNKNOWN"
        try:
            rev_resp = await self._request("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews")
            reviews = rev_resp.json()
            review_status = (
                reviews[-1].get("state", "COMMENTED") if reviews else "PENDING_REVIEW"
            )
        except GitHubAPIError:
            pass

        ci_status = "unknown"
        head_sha = pr.get("head", {}).get("sha")
        if head_sha:
            try:
                status_resp = await self._request(
                    "GET", f"/repos/{owner}/{repo}/commits/{head_sha}/status"
                )
                ci_status = status_resp.json().get("state", "unknown")
            except GitHubAPIError:
                pass

        return {
            "number": pr["number"],
            "title": pr.get("title", ""),
            "body": redact_secrets(truncate_output(pr.get("body") or "", 4000)),
            "state": pr.get("state", "open"),
            "author": pr.get("user", {}).get("login", "unknown"),
            "base_branch": pr.get("base", {}).get("ref", ""),
            "head_branch": pr.get("head", {}).get("ref", ""),
            "changed_files": pr.get("changed_files", 0),
            "additions": pr.get("additions", 0),
            "deletions": pr.get("deletions", 0),
            "review_status": review_status,
            "ci_status": ci_status,
            "html_url": pr.get("html_url", ""),
            "mock_fixture": False,
        }

    async def get_pr_diff(self, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if pr_number < 1:
            raise ValidationError("pr_number must be >= 1.")

        if self._is_demo_mock(owner, repo) and self.transport is None:
            prs = json.loads((FIXTURES_DIR / "pull_requests.json").read_text(encoding="utf-8"))
            match = next((p for p in prs if p["number"] == pr_number), None)
            if not match:
                raise GitHubAPIError(f"Pull request #{pr_number} not found.", status_code=404)
            return {
                "pr_number": pr_number,
                "file_count": len(match["files"]),
                "truncated": False,
                "files": match["files"],
                "mock_fixture": True,
            }

        resp = await self._request(
            "GET", f"/repos/{owner}/{repo}/pulls/{pr_number}/files", params={"per_page": 100}
        )
        raw_files = resp.json()
        max_chars = self.settings.max_output_chars
        used_chars = 0
        truncated = False
        files_out: list[dict[str, Any]] = []
        for f in raw_files:
            patch = redact_secrets(f.get("patch") or "")
            if not patch and f.get("changes", 0) > 0:
                truncated = True
            if used_chars + len(patch) > max_chars:
                remaining = max(0, max_chars - used_chars)
                patch = truncate_output(patch, remaining)
                truncated = True
            used_chars += len(patch)
            files_out.append(
                {
                    "filename": f.get("filename", ""),
                    "status": f.get("status", "modified"),
                    "additions": f.get("additions", 0),
                    "deletions": f.get("deletions", 0),
                    "patch": patch,
                    "patch_truncated": truncated,
                }
            )
            if truncated and used_chars >= max_chars:
                break

        if len(files_out) < len(raw_files):
            truncated = True

        return {
            "pr_number": pr_number,
            "file_count": len(raw_files),
            "returned_files": len(files_out),
            "truncated": truncated,
            "files": files_out,
            "mock_fixture": False,
        }

    # ------------------------------------------------------------------
    # Issue Endpoints
    # ------------------------------------------------------------------
    async def list_issues(
        self, owner: str, repo: str, state: str = "open", page: int = 1, per_page: int = 20
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if state not in {"open", "closed", "all"}:
            raise ValidationError("state must be one of: open, closed, all.")
        page = max(1, page)
        per_page = max(1, min(per_page, 50))

        if self._is_demo_mock(owner, repo) and self.transport is None:
            issues = json.loads((FIXTURES_DIR / "issues.json").read_text(encoding="utf-8"))
            filtered = [i for i in issues if state == "all" or i["state"] == state]
            start = (page - 1) * per_page
            sliced = filtered[start : start + per_page]
            return {
                "owner": owner,
                "repo": repo,
                "state": state,
                "page": page,
                "count": len(sliced),
                "issues": [
                    {
                        "number": i["number"],
                        "title": i["title"],
                        "state": i["state"],
                        "user": i["user"],
                        "labels": i["labels"],
                        "created_at": i["created_at"],
                        "html_url": i["html_url"],
                    }
                    for i in sliced
                ],
                "mock_fixture": True,
            }

        resp = await self._request(
            "GET",
            f"/repos/{owner}/{repo}/issues",
            params={"state": state, "page": page, "per_page": per_page},
        )
        # GitHub's /issues endpoint returns both issues and PRs; filter out PRs explicitly
        only_issues = [item for item in resp.json() if "pull_request" not in item]
        return {
            "owner": owner,
            "repo": repo,
            "state": state,
            "page": page,
            "count": len(only_issues),
            "issues": [
                {
                    "number": item["number"],
                    "title": item.get("title", ""),
                    "state": item.get("state", "open"),
                    "user": item.get("user", {}).get("login", "unknown"),
                    "labels": [lbl.get("name", "") for lbl in item.get("labels", [])],
                    "created_at": item.get("created_at", ""),
                    "html_url": item.get("html_url", ""),
                }
                for item in only_issues
            ],
            "mock_fixture": False,
        }

    async def get_issue_details(self, owner: str, repo: str, issue_number: int) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if issue_number < 1:
            raise ValidationError("issue_number must be >= 1.")

        if self._is_demo_mock(owner, repo) and self.transport is None:
            issues = json.loads((FIXTURES_DIR / "issues.json").read_text(encoding="utf-8"))
            match = next((i for i in issues if i["number"] == issue_number), None)
            if not match:
                raise GitHubAPIError(f"Issue #{issue_number} not found.", status_code=404)
            return {**match, "mock_fixture": True}

        issue_resp = await self._request("GET", f"/repos/{owner}/{repo}/issues/{issue_number}")
        issue = issue_resp.json()
        if "pull_request" in issue:
            raise ValidationError(f"#{issue_number} is a Pull Request, not an issue.")

        comments_resp = await self._request(
            "GET", f"/repos/{owner}/{repo}/issues/{issue_number}/comments", params={"per_page": 20}
        )
        comments = [
            {
                "user": c.get("user", {}).get("login", "unknown"),
                "created_at": c.get("created_at", ""),
                "body": redact_secrets(truncate_output(c.get("body") or "", 2000)),
            }
            for c in comments_resp.json()
        ]
        return {
            "number": issue["number"],
            "title": issue.get("title", ""),
            "state": issue.get("state", "open"),
            "user": issue.get("user", {}).get("login", "unknown"),
            "labels": [lbl.get("name", "") for lbl in issue.get("labels", [])],
            "created_at": issue.get("created_at", ""),
            "body": redact_secrets(truncate_output(issue.get("body") or "", 4000)),
            "html_url": issue.get("html_url", ""),
            "comments": comments,
            "mock_fixture": False,
        }

    # ------------------------------------------------------------------
    # CI/CD Workflow Endpoints
    # ------------------------------------------------------------------
    async def get_failed_workflow(
        self, owner: str, repo: str, run_id: int | None = None
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)

        if self._is_demo_mock(owner, repo) and self.transport is None:
            runs = json.loads((FIXTURES_DIR / "workflows.json").read_text(encoding="utf-8"))
            if run_id is not None:
                match = next((r for r in runs if r["run_id"] == run_id), None)
                if not match:
                    raise GitHubAPIError(f"Workflow run {run_id} not found.", status_code=404)
                return {**match, "untrusted_external_data": True, "mock_fixture": True}
            failed = next((r for r in runs if r["conclusion"] == "failure"), None)
            if not failed:
                return {"found": False, "message": "No failed workflow runs found.", "mock_fixture": True}
            return {**failed, "found": True, "untrusted_external_data": True, "mock_fixture": True}

        if run_id is not None:
            run_resp = await self._request("GET", f"/repos/{owner}/{repo}/actions/runs/{run_id}")
            target_run = run_resp.json()
        else:
            runs_resp = await self._request(
                "GET",
                f"/repos/{owner}/{repo}/actions/runs",
                params={"status": "failure", "per_page": 5},
            )
            runs = runs_resp.json().get("workflow_runs", [])
            if not runs:
                return {"found": False, "message": "No failed workflow runs found.", "mock_fixture": False}
            target_run = runs[0]

        resolved_run_id = target_run["id"]
        jobs_resp = await self._request(
            "GET", f"/repos/{owner}/{repo}/actions/runs/{resolved_run_id}/jobs"
        )
        jobs = jobs_resp.json().get("jobs", [])
        failed_jobs = []
        for job in jobs:
            if job.get("conclusion") == "failure" or len(jobs) == 1:
                failed_steps = [
                    s.get("name", "")
                    for s in job.get("steps", [])
                    if s.get("conclusion") == "failure"
                ]
                log_excerpt = await self._fetch_job_logs_best_effort(owner, repo, job["id"])
                failed_jobs.append(
                    {
                        "id": job["id"],
                        "name": job.get("name", ""),
                        "status": job.get("status", ""),
                        "conclusion": job.get("conclusion", ""),
                        "started_at": job.get("started_at", ""),
                        "completed_at": job.get("completed_at", ""),
                        "failed_steps": failed_steps,
                        "log_excerpt": log_excerpt,
                    }
                )

        return {
            "found": True,
            "run_id": resolved_run_id,
            "name": target_run.get("name", ""),
            "head_branch": target_run.get("head_branch", ""),
            "head_sha": target_run.get("head_sha", ""),
            "status": target_run.get("status", ""),
            "conclusion": target_run.get("conclusion", ""),
            "created_at": target_run.get("created_at", ""),
            "html_url": target_run.get("html_url", ""),
            "jobs": failed_jobs,
            "untrusted_external_data": True,
            "mock_fixture": False,
        }

    async def _fetch_job_logs_best_effort(self, owner: str, repo: str, job_id: int) -> str:
        try:
            resp = await self._request(
                "GET", f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs"
            )
            return truncate_output(redact_secrets(resp.text), max_chars=4000)
        except GitHubAPIError as exc:
            return f"[Job logs unavailable: {exc}]"

    # ------------------------------------------------------------------
    # Write Endpoint (only reached after server-side approval check)
    # ------------------------------------------------------------------
    async def post_pr_comment(
        self, owner: str, repo: str, pr_number: int, body: str
    ) -> dict[str, Any]:
        owner, repo = self._validate_owner_repo(owner, repo)
        if pr_number < 1:
            raise ValidationError("pr_number must be >= 1.")
        if not body.strip():
            raise ValidationError("Comment body cannot be empty.")

        if self._is_demo_mock(owner, repo) and self.transport is None:
            return {
                "posted": True,
                "mock_fixture": True,
                "owner": owner,
                "repo": repo,
                "pr_number": pr_number,
                "comment_id": 99001,
                "html_url": f"https://github.com/{owner}/{repo}/pull/{pr_number}#issuecomment-99001",
                "body_preview": truncate_output(redact_secrets(body), 300),
            }

        resp = await self._request(
            "POST",
            f"/repos/{owner}/{repo}/issues/{pr_number}/comments",
            json_body={"body": body},
        )
        created = resp.json()
        return {
            "posted": True,
            "mock_fixture": False,
            "owner": owner,
            "repo": repo,
            "pr_number": pr_number,
            "comment_id": created.get("id"),
            "html_url": created.get("html_url", ""),
            "body_preview": truncate_output(redact_secrets(body), 300),
        }
