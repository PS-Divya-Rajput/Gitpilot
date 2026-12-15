# GitPilot MCP Tools Reference

GitPilot exposes **exactly 17 MCP tools** across two independent MCP servers (`gitpilot-github` and `gitpilot-code`). In the LLM tool registry, tools are namespaced as `<server>__<tool_name>`.

---

## Server 1: GitHub MCP Server (`github`, 10 Tools)

Implemented in `mcp_servers/github_server/tools.py` and `mcp_servers/github_server/github_api.py`.

### 1. `github__get_repository_info`
- **Purpose:** Retrieve repository metadata (owner, description, language, default branch, stars, forks, open issues).
- **Arguments:** `owner: str`, `repo: str`
- **Returns:** `{owner, name, full_name, description, language, default_branch, html_url, open_issues_count, stargazers_count, forks_count, private, mock_fixture}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app"}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError` on invalid owner/repo; `GitHubAPIError` (401/403/404/timeout).

### 2. `github__get_repository_tree`
- **Purpose:** Retrieve repository folder and file structure for a branch or commit ref.
- **Arguments:** `owner: str`, `repo: str`, `branch: str = "main"`, `recursive: bool = True`
- **Returns:** `{owner, repo, branch, truncated, total_entries, entries: [{path, type, size}]}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "branch": "main"}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError` on unsafe git ref; caps at 500 entries with `truncated: true`.

### 3. `github__get_file_content`
- **Purpose:** Retrieve file contents from a GitHub repository with size limits and secret redaction.
- **Arguments:** `owner: str`, `repo: str`, `path: str`, `ref: str = ""`
- **Returns:** `{path, ref, binary, size_bytes, truncated, content}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "path": "src/taskflow/auth.py"}`
- **Permissions:** Read-only.
- **Errors:** Rejects path traversal (`..`); 404 if file missing or path is a directory.

### 4. `github__list_pull_requests`
- **Purpose:** List pull requests with state filtering and pagination.
- **Arguments:** `owner: str`, `repo: str`, `state: str = "open"`, `page: int = 1`, `per_page: int = 20`
- **Returns:** `{owner, repo, state, page, count, pull_requests: [...]}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "state": "open"}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError` if `state` not in `open|closed|all`.

### 5. `github__get_pr_details`
- **Purpose:** Retrieve detailed PR metadata, branches, changed file count, additions/deletions, review status, and CI status.
- **Arguments:** `owner: str`, `repo: str`, `pr_number: int`
- **Returns:** `{number, title, body, state, author, base_branch, head_branch, changed_files, additions, deletions, review_status, ci_status, html_url}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": 5}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError` (`pr_number < 1`); `GitHubAPIError` (404).

### 6. `github__get_pr_diff`
- **Purpose:** Retrieve changed files and patches for a PR, marking `truncated: true` if output size limits are hit.
- **Arguments:** `owner: str`, `repo: str`, `pr_number: int`
- **Returns:** `{pr_number, file_count, truncated, files: [{filename, status, additions, deletions, patch}]}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": 5}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError`; `GitHubAPIError`.

### 7. `github__list_issues`
- **Purpose:** List repository issues with state filtering and pagination (explicitly filters out PRs).
- **Arguments:** `owner: str`, `repo: str`, `state: str = "open"`, `page: int = 1`, `per_page: int = 20`
- **Returns:** `{owner, repo, state, page, count, issues: [...]}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "state": "open"}`
- **Permissions:** Read-only.
- **Errors:** `ValidationError` on invalid state.

### 8. `github__get_issue_details`
- **Purpose:** Retrieve issue description, labels, state, and discussion comments.
- **Arguments:** `owner: str`, `repo: str`, `issue_number: int`
- **Returns:** `{number, title, state, user, labels, created_at, body, html_url, comments: [...]}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app", "issue_number": 12}`
- **Permissions:** Read-only.
- **Errors:** Rejects PR numbers passed as issues; `GitHubAPIError` (404).

### 9. `github__get_failed_workflow`
- **Purpose:** Retrieve the latest failed GitHub Actions workflow run (or specific `run_id`), failed jobs, and sanitized error log excerpts.
- **Arguments:** `owner: str`, `repo: str`, `run_id: int | None = None`
- **Returns:** `{found, run_id, name, head_branch, conclusion, jobs: [{name, failed_steps, log_excerpt}], untrusted_external_data: true}`
- **Example:** `{"owner": "gitpilot-demo", "repo": "sample-app"}`
- **Permissions:** Read-only.
- **Errors:** `GitHubAPIError` if `run_id` not found or API fails.

### 10. `github__post_pr_comment`
- **Purpose:** Post a review comment on a pull request.
- **Arguments:** `owner: str`, `repo: str`, `pr_number: int`, `body: str`, `approval_id: str = ""`
- **Returns:** `{posted: true, owner, repo, pr_number, comment_id, html_url, body_preview}`
- **Example:** Invoked strictly after backend approval via `/api/approvals/{approval_id}/decision`.
- **Permissions:** **Write-protected**. Requires `READ_ONLY_MODE=false`, valid `GITHUB_TOKEN` (in live mode), and a valid, unexpired, single-use `approval_id` whose SHA-256 fingerprint matches `{owner, repo, pr_number, body}`.
- **Errors:** `PermissionDeniedError` on read-only mode, missing token, missing/expired/replayed `approval_id`, or argument tampering.

---

## Server 2: Code Intelligence MCP Server (`code`, 7 Tools)

Implemented in `mcp_servers/code_server/tools.py` and `mcp_servers/code_server/workspace.py`.

### 11. `code__clone_repository`
- **Purpose:** Clone an approved `https://github.com/<owner>/<repo>` repository into an isolated local workspace.
- **Arguments:** `repo_url: str`, `branch: str = "main"`
- **Returns:** `{workspace_id, repo_url, branch, file_count, mock_fixture}`
- **Example:** `{"repo_url": "https://github.com/gitpilot-demo/sample-app", "branch": "main"}`
- **Permissions:** Local workspace creation inside `WORKSPACE_ROOT`.
- **Errors:** `ValidationError` for `file://`, `http://`, non-GitHub hosts, or embedded credentials.

### 12. `code__search_codebase`
- **Purpose:** Search workspace files for keywords, functions, or patterns.
- **Arguments:** `workspace_id: str`, `query: str`, `file_extension: str = ""`, `max_results: int = 50`
- **Returns:** `{workspace_id, query, match_count, truncated, matches: [{file, line, snippet}]}`
- **Example:** `{"workspace_id": "ws_gitpilot-demo-sample-app_12ab34cd", "query": "validate_priority"}`
- **Permissions:** Read-only inside workspace.
- **Errors:** `ValidationError` on empty query or invalid `workspace_id`.

### 13. `code__read_workspace_file`
- **Purpose:** Read a line range from a file inside a workspace.
- **Arguments:** `workspace_id: str`, `file_path: str`, `start_line: int = 1`, `end_line: int = 200`
- **Returns:** `{workspace_id, file_path, start_line, end_line, total_lines, truncated, content}`
- **Example:** `{"workspace_id": "ws_...", "file_path": "src/taskflow/validator.py", "start_line": 1, "end_line": 40}`
- **Permissions:** Read-only inside workspace.
- **Errors:** `ValidationError` on `..`, absolute paths, or symlink escapes; `FileNotFoundError`.

### 14. `code__analyze_code`
- **Purpose:** Perform real static analysis using Python `ast`, `ruff`, and `bandit`.
- **Arguments:** `workspace_id: str`, `target_path: str = "."`
- **Returns:** `{workspace_id, python_files_scanned, tools_executed, total_findings, severity_counts, findings: [{file, line, severity, tool, code, message}]}`
- **Example:** `{"workspace_id": "ws_...", "target_path": "src"}`
- **Permissions:** Read-only inside workspace.
- **Errors:** `ValidationError` on invalid `target_path`.

### 15. `code__apply_code_patch`
- **Purpose:** Apply a validated targeted code replacement in an approved local workspace.
- **Arguments:** `workspace_id: str`, `file_path: str`, `original_snippet: str`, `replacement_snippet: str`, `approval_id: str = ""`
- **Returns:** `{applied: true, workspace_id, file_path, unified_diff}`
- **Example:** Invoked strictly after human approval of the unified diff preview.
- **Permissions:** **Write-protected**. Requires `READ_ONLY_MODE=false`, `.git` protection, path boundary validation, and single-use `approval_id` fingerprint match.
- **Errors:** `PermissionDeniedError` on read-only mode, replay, expiration, or tampered patch; `ValidationError` on ambiguous/missing `original_snippet`.

### 16. `code__run_tests`
- **Purpose:** Execute allowlisted test commands (`pytest`, `python -m pytest`, `unittest`) inside an isolated Docker container (`gitpilot-sandbox:latest` via `Dockerfile.sandbox`, with `--network none`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--user 65534:65534`, `--memory 512m`, `--cpus 1.0`, `--pids-limit 64`, no credentials).
- **Arguments:** `workspace_id: str`, `test_target: str = "tests"`, `test_command: str = "pytest -q"`
- **Returns:** `{workspace_id, status, isolation, passed, failed, duration_seconds, command, output}`
- **Example:** `{"workspace_id": "ws_...", "test_target": "tests", "test_command": "pytest -q"}`
- **Permissions:** Rejects arbitrary shell commands and metacharacters. If the Docker daemon or sandbox image is unavailable, returns `status: "disabled"` rather than running untrusted code directly on the host.
- **Errors:** `ValidationError` on disallowed commands/flags/shell operators.

### 17. `code__get_git_diff`
- **Purpose:** Inspect local git modifications in a workspace.
- **Arguments:** `workspace_id: str`
- **Returns:** `{workspace_id, changed_files, status_short, additions, deletions, truncated, unified_diff}`
- **Example:** `{"workspace_id": "ws_..."}`
- **Permissions:** Read-only inside workspace.
- **Errors:** `FileNotFoundError` if workspace does not exist.

---

See also: [README.md](../README.md) | [MCP_CONCEPTS.md](MCP_CONCEPTS.md) | [SECURITY.md](SECURITY.md)
