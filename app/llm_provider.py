"""LLM provider abstraction with Gemini (google-genai) and Deterministic Mock implementations."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types as genai_types

from app.config import Settings, get_settings
from app.models import RepoContext
from security.validation import redact_secrets


@dataclass
class ToolCallRequest:
    """Provider-neutral representation of a requested tool invocation."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    """Provider-neutral response from a single LLM generation step."""

    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    provider: str = "mock"
    model: str = "deterministic-mock-v1"
    raw_content: Any | None = None


class BaseLLMProvider(ABC):
    """Extensible interface allowing future OpenAI or Anthropic providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Identifier for the active provider."""

    @abstractmethod
    async def generate(
        self,
        *,
        messages: list[dict[str, Any]],
        gemini_tools: list[genai_types.Tool],
        generic_tools: list[dict[str, Any]],
        system_instruction: str,
        repo_context: RepoContext | None = None,
    ) -> LLMResponse:
        """Generate either tool calls or a grounded final answer."""


class GeminiProvider(BaseLLMProvider):
    """Google GenAI SDK provider using configurable model identifier."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.google_api_key:
            raise ValueError(
                "GOOGLE_API_KEY is required when LLM_PROVIDER=gemini. "
                "Switch to Mock Mode or set GOOGLE_API_KEY in .env."
            )
        if not self.settings.llm_model:
            raise ValueError("LLM_MODEL must be configured in environment variables.")
        self.client = genai.Client(api_key=self.settings.google_api_key)

    @property
    def provider_name(self) -> str:
        return "gemini"

    async def generate(
        self,
        *,
        messages: list[dict[str, Any]],
        gemini_tools: list[genai_types.Tool],
        generic_tools: list[dict[str, Any]],
        system_instruction: str,
        repo_context: RepoContext | None = None,
    ) -> LLMResponse:
        contents: list[genai_types.Content] = []
        for msg in messages:
            role = msg["role"]
            if role == "user":
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[genai_types.Part.from_text(text=str(msg["content"]))],
                    )
                )
            elif role == "assistant_tool_calls":
                if msg.get("raw_content") is not None:
                    contents.append(msg["raw_content"])
                else:
                    parts = [
                        genai_types.Part.from_function_call(
                            name=tc["name"], args=tc["arguments"]
                        )
                        for tc in msg["tool_calls"]
                    ]
                    contents.append(genai_types.Content(role="model", parts=parts))
            elif role == "tool_result":
                contents.append(
                    genai_types.Content(
                        role="user",
                        parts=[
                            genai_types.Part.from_function_response(
                                name=msg["name"],
                                response={"result": msg["result"]},
                            )
                        ],
                    )
                )
            elif role == "assistant":
                contents.append(
                    genai_types.Content(
                        role="model",
                        parts=[genai_types.Part.from_text(text=str(msg["content"]))],
                    )
                )

        config = genai_types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=gemini_tools or None,
            temperature=0.2,
        )
        response = await self.client.aio.models.generate_content(
            model=self.settings.llm_model,
            contents=contents,
            config=config,
        )

        tool_calls: list[ToolCallRequest] = []
        text_parts: list[str] = []
        raw_content: Any | None = None
        if response.candidates:
            candidate = response.candidates[0]
            if candidate.content and candidate.content.parts:
                raw_content = candidate.content
                for part in candidate.content.parts:
                    if getattr(part, "function_call", None):
                        fc = part.function_call
                        tool_calls.append(
                            ToolCallRequest(
                                name=str(fc.name),
                                arguments=dict(fc.args or {}),
                            )
                        )
                    elif getattr(part, "text", None):
                        text_parts.append(part.text)

        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            provider=self.provider_name,
            model=self.settings.llm_model,
            raw_content=raw_content,
        )


class MockLLMProvider(BaseLLMProvider):
    """Deterministic multi-step tool-calling mock provider for offline testing and demos.

    Executes real MCP tools via the agent loop and synthesizes answers strictly from
    observed MCP tool results.
    """

    @property
    def provider_name(self) -> str:
        return "mock"

    async def generate(
        self,
        *,
        messages: list[dict[str, Any]],
        gemini_tools: list[genai_types.Tool],
        generic_tools: list[dict[str, Any]],
        system_instruction: str,
        repo_context: RepoContext | None = None,
    ) -> LLMResponse:
        latest_user = ""
        for m in reversed(messages):
            if m["role"] == "user":
                latest_user = str(m["content"])
                break

        # Collect tool results observed in the current turn (since the last user message)
        last_user_idx = -1
        for i, m in enumerate(messages):
            if m["role"] == "user":
                last_user_idx = i
        turn_results: list[tuple[str, Any]] = [
            (m["name"], m["result"])
            for m in messages[last_user_idx + 1 :]
            if m["role"] == "tool_result"
        ]
        called_names = [name for name, _ in turn_results]
        available_names = {t["name"] for t in generic_tools}

        owner = repo_context.owner if repo_context else "gitpilot-demo"
        repo = repo_context.repo if repo_context else "sample-app"
        branch = repo_context.branch if repo_context else "main"
        repo_url = repo_context.repo_url if repo_context else f"https://github.com/{owner}/{repo}"
        workspace_id = repo_context.workspace_id if repo_context else None

        q = latest_user.lower()

        # Detect explicit post-comment intent
        pr_match = re.search(r"pr\s*#?(\d+)|pull\s*request\s*#?(\d+)", q)
        pr_num = int(pr_match.group(1) or pr_match.group(2)) if pr_match else 5

        issue_match = re.search(r"issue\s*#?(\d+)", q)
        issue_num = int(issue_match.group(1)) if issue_match else 12

        # ------------------------------------------------------------------
        # Workflow 5: Controlled Development Task (fix / patch / tests)
        # ------------------------------------------------------------------
        is_explain_or_investigate = "explain how to" in q or "investigate" in q
        if (
            not is_explain_or_investigate
            and any(k in q for k in ("fix ", "patch", "repair", "apply"))
            and ("bug" in q or "issue" in q or "validation" in q or "test" in q)
        ):
            return self._step_controlled_fix(
                owner=owner,
                repo=repo,
                branch=branch,
                repo_url=repo_url,
                issue_num=issue_num,
                workspace_id=workspace_id,
                turn_results=turn_results,
                called_names=called_names,
                available_names=available_names,
            )

        # ------------------------------------------------------------------
        # Workflow 2: Pull Request Review (+ optional publish PR comment)
        # ------------------------------------------------------------------
        if any(k in q for k in ("pull request", "review pr", "pr #", "pr ")) or pr_match:
            return self._step_pr_review(
                owner=owner,
                repo=repo,
                pr_num=pr_num,
                publish_requested=any(k in q for k in ("post", "publish", "submit comment")),
                turn_results=turn_results,
                called_names=called_names,
                available_names=available_names,
            )

        # ------------------------------------------------------------------
        # Workflow 4: CI/CD Failure Investigation
        # ------------------------------------------------------------------
        if any(k in q for k in ("workflow", "github actions", "ci ", "ci/", "pipeline", "action fail")):
            return self._step_ci_investigation(
                owner=owner,
                repo=repo,
                turn_results=turn_results,
                called_names=called_names,
                available_names=available_names,
            )

        # ------------------------------------------------------------------
        # Workflow 3: Issue Investigation
        # ------------------------------------------------------------------
        if "issue" in q or issue_match:
            return self._step_issue_investigation(
                owner=owner,
                repo=repo,
                branch=branch,
                issue_num=issue_num,
                turn_results=turn_results,
                called_names=called_names,
                available_names=available_names,
            )

        # ------------------------------------------------------------------
        # Workflow 1: Repository Intelligence and Q&A (default)
        # ------------------------------------------------------------------
        return self._step_repo_qa(
            query=q,
            owner=owner,
            repo=repo,
            branch=branch,
            turn_results=turn_results,
            called_names=called_names,
            available_names=available_names,
        )

    def _step_repo_qa(
        self,
        *,
        query: str,
        owner: str,
        repo: str,
        branch: str,
        turn_results: list[tuple[str, Any]],
        called_names: list[str],
        available_names: set[str],
    ) -> LLMResponse:
        if "github__get_repository_info" not in called_names and "github__get_repository_info" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("github__get_repository_info", {"owner": owner, "repo": repo}),
                    ToolCallRequest("github__get_repository_tree", {"owner": owner, "repo": repo, "branch": branch}),
                ],
                provider=self.provider_name,
            )

        tree_result = self._find_result(turn_results, "github__get_repository_tree")
        if "github__get_file_content" not in called_names and "github__get_file_content" in available_names:
            target_files = self._pick_files_for_query(query, tree_result)
            if target_files:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest(
                            "github__get_file_content",
                            {"owner": owner, "repo": repo, "path": p, "ref": branch},
                        )
                        for p in target_files[:3]
                    ],
                    provider=self.provider_name,
                )

        info = self._find_result(turn_results, "github__get_repository_info") or {}
        files_read = [r for name, r in turn_results if name == "github__get_file_content" and isinstance(r, dict)]
        tree_entries = (tree_result or {}).get("entries", [])
        file_paths = [e["path"] for e in tree_entries if e.get("type") == "blob"]

        lines = [
            f"### Repository Overview: `{info.get('full_name', f'{owner}/{repo}')}`",
            f"- **Description:** {info.get('description', 'N/A')}",
            f"- **Primary Language:** {info.get('language', 'Unknown')}",
            f"- **Default Branch:** `{info.get('default_branch', branch)}` | **Open Issues:** {info.get('open_issues_count', 0)}",
            "",
            "### Observed Structure",
            "Files discovered via `github__get_repository_tree`: "
            + ", ".join(f"`{p}`" for p in file_paths[:15]),
            "",
            "### Source Code Evidence",
        ]
        for f in files_read:
            path = f.get("path", "unknown")
            snippet = redact_secrets(str(f.get("content", ""))).strip()
            preview = "\n".join(snippet.splitlines()[:25])
            lines.append(f"#### `{path}`\n```python\n{preview}\n```")

        if any(k in query for k in ("auth", "login", "token", "secret")):
            lines.append(
                "\n**Authentication Summary:** Authentication and HMAC session signing are implemented in `src/taskflow/auth.py` (`sign_session_token`, `authenticate_user`, `get_signing_secret`)."
            )
        lines.append("\n*(Generated by Deterministic Mock Provider using real MCP tool outputs.)*")
        return LLMResponse(text="\n".join(lines), provider=self.provider_name)

    def _step_pr_review(
        self,
        *,
        owner: str,
        repo: str,
        pr_num: int,
        publish_requested: bool,
        turn_results: list[tuple[str, Any]],
        called_names: list[str],
        available_names: set[str],
    ) -> LLMResponse:
        if "github__get_pr_details" not in called_names and "github__get_pr_details" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("github__get_pr_details", {"owner": owner, "repo": repo, "pr_number": pr_num}),
                    ToolCallRequest("github__get_pr_diff", {"owner": owner, "repo": repo, "pr_number": pr_num}),
                ],
                provider=self.provider_name,
            )

        diff_res = self._find_result(turn_results, "github__get_pr_diff") or {}
        if "github__get_file_content" not in called_names and "github__get_file_content" in available_names:
            changed_paths = [f.get("filename") for f in diff_res.get("files", []) if f.get("filename")]
            if changed_paths:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest("github__get_file_content", {"owner": owner, "repo": repo, "path": p})
                        for p in changed_paths[:2]
                    ],
                    provider=self.provider_name,
                )

        pr_info = self._find_result(turn_results, "github__get_pr_details") or {}
        files = diff_res.get("files", [])
        diff_blob = "\n".join(f.get("patch", "") for f in files)

        findings_md: list[str] = []
        if "SELECT" in diff_blob and "{username}" in diff_blob:
            findings_md.append(
                "- **[HIGH] SQL Injection Risk (`src/taskflow/auth.py`)**: `build_user_lookup_query` interpolates `username` directly into an SQL query string. Use parameterized queries."
            )
        if "DEFAULT_SIGNING_SECRET" in diff_blob:
            findings_md.append(
                "- **[MEDIUM] Hardcoded Fallback Secret (`src/taskflow/auth.py`)**: `DEFAULT_SIGNING_SECRET` provides a static secret literal when `TASKFLOW_SECRET` is unset."
            )
        if 'payload["title"]' in diff_blob:
            findings_md.append(
                "- **[MEDIUM] Unhandled KeyError / Empty Title (`src/taskflow/api.py`)**: `create_task_handler` accesses `payload[\"title\"]` directly without checking presence or non-empty string."
            )

        review_body = "\n".join(
            [
                f"### PR #{pr_num} Review: {pr_info.get('title', '')}",
                f"- **Author:** `{pr_info.get('author', 'unknown')}` | **Branches:** `{pr_info.get('head_branch', '')}` -> `{pr_info.get('base_branch', '')}`",
                f"- **Stats:** {pr_info.get('changed_files', len(files))} files (`+{pr_info.get('additions', 0)}` / `-{pr_info.get('deletions', 0)}`) | **Review:** `{pr_info.get('review_status', 'UNKNOWN')}` | **CI:** `{pr_info.get('ci_status', 'unknown')}`",
                "",
                "#### Important Changes",
                *[f"- `{f.get('filename')}` ({f.get('status')})" for f in files],
                "",
                "#### Findings Grouped by Severity",
                *(findings_md or ["- No critical issues detected in inspected diff."]),
                "",
                "#### Missing Tests",
                "- Add unit tests covering `src/taskflow/api.py::create_task_handler` (missing title, invalid priority, invalid email) and `build_user_lookup_query`.",
                "",
                "#### Review Limitations",
                f"- Diff truncated: `{diff_res.get('truncated', False)}`. Findings are based strictly on retrieved PR diff and inspected source files.",
            ]
        )

        if publish_requested and "github__post_pr_comment" not in called_names and "github__post_pr_comment" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(
                        "github__post_pr_comment",
                        {
                            "owner": owner,
                            "repo": repo,
                            "pr_number": pr_num,
                            "body": review_body,
                        },
                    )
                ],
                provider=self.provider_name,
            )

        return LLMResponse(text=review_body, provider=self.provider_name)

    def _step_issue_investigation(
        self,
        *,
        owner: str,
        repo: str,
        branch: str,
        issue_num: int,
        turn_results: list[tuple[str, Any]],
        called_names: list[str],
        available_names: set[str],
    ) -> LLMResponse:
        if "github__get_issue_details" not in called_names and "github__get_issue_details" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("github__get_issue_details", {"owner": owner, "repo": repo, "issue_number": issue_num}),
                    ToolCallRequest("github__get_repository_tree", {"owner": owner, "repo": repo, "branch": branch}),
                ],
                provider=self.provider_name,
            )

        if "github__get_file_content" not in called_names and "github__get_file_content" in available_names:
            tree = self._find_result(turn_results, "github__get_repository_tree") or {}
            paths = [e["path"] for e in tree.get("entries", []) if e.get("type") == "blob"]
            targets = [p for p in paths if "validator" in p or "api" in p][:2]
            if targets:
                return LLMResponse(
                    tool_calls=[
                        ToolCallRequest("github__get_file_content", {"owner": owner, "repo": repo, "path": p, "ref": branch})
                        for p in targets
                    ],
                    provider=self.provider_name,
                )

        issue = self._find_result(turn_results, "github__get_issue_details") or {}
        files_read = [r for n, r in turn_results if n == "github__get_file_content" and isinstance(r, dict)]
        root_cause = "Inspect referenced module for validation logic."
        for f in files_read:
            if "priority >= 1 or priority <= 5" in str(f.get("content", "")):
                root_cause = (
                    f"Confirmed in `{f['path']}`: `validate_priority` uses `return priority >= 1 or priority <= 5`, "
                    "which evaluates to `True` for every integer because `or` should be `and`."
                )

        text = "\n".join(
            [
                f"### Issue #{issue_num} Investigation: {issue.get('title', '')}",
                f"- **State:** `{issue.get('state', 'open')}` | **Labels:** {', '.join(issue.get('labels', []))}",
                f"- **Reported Problem:** {issue.get('body', '')}",
                "",
                "#### Confirmed Root Cause",
                f"- {root_cause}",
                "",
                "#### Implementation Plan",
                "1. Clone repository into an isolated workspace via `code__clone_repository`.",
                "2. Replace `priority >= 1 or priority <= 5` with `1 <= priority <= 5` (i.e. `priority >= 1 and priority <= 5`) in `src/taskflow/validator.py`.",
                "3. Run `tests/test_validator.py` via sandboxed `code__run_tests` and verify `code__get_git_diff`.",
                "",
                "#### Assumptions vs Confirmed Facts",
                "- **Confirmed:** Issue metadata, comments, and `src/taskflow/validator.py` source read directly via MCP.",
                "- **Assumption:** No external callers depend on invalid priority values returning `True`.",
            ]
        )
        return LLMResponse(text=text, provider=self.provider_name)

    def _step_ci_investigation(
        self,
        *,
        owner: str,
        repo: str,
        turn_results: list[tuple[str, Any]],
        called_names: list[str],
        available_names: set[str],
    ) -> LLMResponse:
        if "github__get_failed_workflow" not in called_names and "github__get_failed_workflow" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("github__get_failed_workflow", {"owner": owner, "repo": repo})
                ],
                provider=self.provider_name,
            )

        wf = self._find_result(turn_results, "github__get_failed_workflow") or {}
        if "github__get_file_content" not in called_names and "github__get_file_content" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("github__get_file_content", {"owner": owner, "repo": repo, "path": "src/taskflow/validator.py"})
                ],
                provider=self.provider_name,
            )

        jobs = wf.get("jobs", [])
        job_lines = []
        for j in jobs:
            job_lines.append(
                f"- **Job:** `{j.get('name')}` (`{j.get('conclusion')}`)\n"
                f"  - Failed steps: {', '.join(j.get('failed_steps', []))}\n"
                f"  - Log excerpt (treated as untrusted data):\n```text\n{j.get('log_excerpt', '')}\n```"
            )

        text = "\n".join(
            [
                f"### CI/CD Failure Investigation: {wf.get('name', 'Workflow')} (Run #{wf.get('run_id', 'N/A')})",
                f"- **Branch:** `{wf.get('head_branch', '')}` | **Conclusion:** `{wf.get('conclusion', '')}`",
                *job_lines,
                "",
                "#### Likely Error & Recommended Fix",
                "- `tests/test_validator.py::test_validate_priority_rejects_out_of_range` failed because `validate_priority(0)` returned `True`.",
                "- Fix `src/taskflow/validator.py`: change `priority >= 1 or priority <= 5` to `priority >= 1 and priority <= 5`.",
                "- Verification: re-run `pytest tests/test_validator.py` inside isolated test runner.",
            ]
        )
        return LLMResponse(text=text, provider=self.provider_name)

    def _step_controlled_fix(
        self,
        *,
        owner: str,
        repo: str,
        branch: str,
        repo_url: str,
        issue_num: int,
        workspace_id: str | None,
        turn_results: list[tuple[str, Any]],
        called_names: list[str],
        available_names: set[str],
    ) -> LLMResponse:
        if "github__get_issue_details" not in called_names and "github__get_issue_details" in available_names:
            calls = [
                ToolCallRequest("github__get_issue_details", {"owner": owner, "repo": repo, "issue_number": issue_num})
            ]
            if not workspace_id and "code__clone_repository" in available_names:
                calls.append(ToolCallRequest("code__clone_repository", {"repo_url": repo_url, "branch": branch}))
            return LLMResponse(tool_calls=calls, provider=self.provider_name)

        clone_res = self._find_result(turn_results, "code__clone_repository")
        active_ws = (clone_res or {}).get("workspace_id") or workspace_id
        if not active_ws and "code__clone_repository" in available_names:
            return LLMResponse(
                tool_calls=[ToolCallRequest("code__clone_repository", {"repo_url": repo_url, "branch": branch})],
                provider=self.provider_name,
            )

        if active_ws and "code__search_codebase" not in called_names and "code__search_codebase" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("code__search_codebase", {"workspace_id": active_ws, "query": "validate_priority"}),
                    ToolCallRequest("code__analyze_code", {"workspace_id": active_ws, "target_path": "src"}),
                ],
                provider=self.provider_name,
            )

        if active_ws and "code__read_workspace_file" not in called_names and "code__read_workspace_file" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(
                        "code__read_workspace_file",
                        {"workspace_id": active_ws, "file_path": "src/taskflow/validator.py", "start_line": 1, "end_line": 40},
                    )
                ],
                provider=self.provider_name,
            )

        if active_ws and "code__apply_code_patch" not in called_names and "code__apply_code_patch" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest(
                        "code__apply_code_patch",
                        {
                            "workspace_id": active_ws,
                            "file_path": "src/taskflow/validator.py",
                            "original_snippet": "    # INTENTIONAL DEMO BUG (Issue #12): 'or' should be 'and'\n    return priority >= 1 or priority <= 5",
                            "replacement_snippet": "    return priority >= 1 and priority <= 5",
                        },
                    )
                ],
                provider=self.provider_name,
            )

        if active_ws and "code__run_tests" not in called_names and "code__run_tests" in available_names:
            return LLMResponse(
                tool_calls=[
                    ToolCallRequest("code__run_tests", {"workspace_id": active_ws, "test_target": "tests"}),
                    ToolCallRequest("code__get_git_diff", {"workspace_id": active_ws}),
                ],
                provider=self.provider_name,
            )

        test_res = self._find_result(turn_results, "code__run_tests") or {}
        diff_res = self._find_result(turn_results, "code__get_git_diff") or {}
        analysis_res = self._find_result(turn_results, "code__analyze_code") or {}
        return LLMResponse(
            text="\n".join(
                [
                    f"### Controlled Fix Execution Report (`{active_ws}`)",
                    f"- **Static Analysis Findings:** {analysis_res.get('total_findings', 0)} findings across {analysis_res.get('python_files_scanned', 0)} files",
                    f"- **Test Runner Status:** `{test_res.get('status', 'unknown')}` (isolation: `{test_res.get('isolation', 'none')}`)",
                    f"- **Test Output:** {test_res.get('output', 'N/A')}",
                    f"- **Local Git Diff:** {len(diff_res.get('changed_files', []))} changed files (`+{diff_res.get('additions', 0)}` / `-{diff_res.get('deletions', 0)}`)",
                ]
            ),
            provider=self.provider_name,
        )

    @staticmethod
    def _find_result(turn_results: list[tuple[str, Any]], tool_name: str) -> Any:
        for name, res in turn_results:
            if name == tool_name:
                return res
        return None

    @staticmethod
    def _pick_files_for_query(query: str, tree_result: Any) -> list[str]:
        if not isinstance(tree_result, dict):
            return ["README.md"]
        blobs = [e["path"] for e in tree_result.get("entries", []) if e.get("type") == "blob"]
        picks: list[str] = []
        if "README.md" in blobs:
            picks.append("README.md")
        if any(k in query for k in ("auth", "login", "token", "secret")):
            picks.extend(p for p in blobs if "auth" in p)
        if any(k in query for k in ("valid", "priority", "email")):
            picks.extend(p for p in blobs if "validator" in p)
        if any(k in query for k in ("api", "handler", "endpoint")):
            picks.extend(p for p in blobs if "api" in p)
        if len(picks) <= 1:
            picks.extend(p for p in blobs if p.endswith(".py") and "test" not in p)
        # Preserve order without duplicates
        seen: set[str] = set()
        unique: list[str] = []
        for p in picks:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return unique[:3]


def create_llm_provider(provider_name: str | None = None, settings: Settings | None = None) -> BaseLLMProvider:
    """Factory returning the configured LLM provider."""
    cfg = settings or get_settings()
    choice = (provider_name or cfg.llm_provider).lower()
    if choice == "gemini":
        return GeminiProvider(cfg)
    if choice == "mock":
        return MockLLMProvider()
    raise ValueError(f"Unsupported LLM provider '{choice}'. Expected 'mock' or 'gemini'.")
