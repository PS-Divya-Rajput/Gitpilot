"""Isolated local workspace management, static analysis, patching, and git diff helpers."""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT, Settings, get_settings
from security.sandbox import run_tests_isolated
from security.validation import (
    ValidationError,
    parse_github_repo_url,
    redact_secrets,
    resolve_safe_path,
    truncate_output,
    validate_branch_or_ref,
    validate_patch_request,
)

WORKSPACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")
SAMPLE_REPO_DIR = PROJECT_ROOT / "demo" / "sample_repository"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "node_modules"}


class WorkspaceManager:
    """Manages isolated local repository workspaces inside WORKSPACE_ROOT."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.root = self.settings.resolved_workspace_root

    def get_workspace_dir(self, workspace_id: str) -> Path:
        """Validate workspace_id and return its resolved directory."""
        ws_id = workspace_id.strip()
        if not WORKSPACE_ID_RE.match(ws_id):
            raise ValidationError(f"Invalid workspace_id '{workspace_id}'.")
        ws_dir = (self.root / ws_id).resolve()
        if not ws_dir.is_relative_to(self.root.resolve()):
            raise ValidationError("Workspace path escapes WORKSPACE_ROOT.")
        if not ws_dir.is_dir():
            raise FileNotFoundError(f"Workspace '{ws_id}' does not exist.")
        return ws_dir

    def clone_repository(self, repo_url: str, branch: str = "main") -> dict[str, Any]:
        """Clone an approved GitHub repository into a new isolated workspace."""
        normalized_url, owner, repo = parse_github_repo_url(repo_url)
        safe_branch = validate_branch_or_ref(branch)
        safe_slug = re.sub(r"[^A-Za-z0-9_-]", "-", f"{owner}-{repo}")[:40]
        workspace_id = f"ws_{safe_slug}_{uuid.uuid4().hex[:8]}"
        target_dir = (self.root / workspace_id).resolve()

        if owner == "gitpilot-demo" and repo == "sample-app":
            shutil.copytree(SAMPLE_REPO_DIR, target_dir)
            self._init_local_git_repo(target_dir, safe_branch)
            file_count = sum(1 for p in target_dir.rglob("*") if p.is_file() and ".git" not in p.parts)
            return {
                "workspace_id": workspace_id,
                "repo_url": normalized_url,
                "branch": safe_branch,
                "file_count": file_count,
                "mock_fixture": True,
            }

        cmd = [
            "git",
            "clone",
            "--depth",
            "1",
            "--branch",
            safe_branch,
            normalized_url,
            str(target_dir),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.settings.tool_timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            raise RuntimeError(
                f"git clone failed: {redact_secrets((proc.stderr or proc.stdout).strip())}"
            )
        file_count = sum(1 for p in target_dir.rglob("*") if p.is_file() and ".git" not in p.parts)
        return {
            "workspace_id": workspace_id,
            "repo_url": normalized_url,
            "branch": safe_branch,
            "file_count": file_count,
            "mock_fixture": False,
        }

    @staticmethod
    def _init_local_git_repo(target_dir: Path, branch: str) -> None:
        env = {**os.environ, "GIT_AUTHOR_NAME": "GitPilot Demo", "GIT_AUTHOR_EMAIL": "demo@gitpilot.local", "GIT_COMMITTER_NAME": "GitPilot Demo", "GIT_COMMITTER_EMAIL": "demo@gitpilot.local"}
        subprocess.run(["git", "init", "-b", branch], cwd=str(target_dir), env=env, capture_output=True, check=False)
        subprocess.run(["git", "add", "."], cwd=str(target_dir), env=env, capture_output=True, check=False)
        subprocess.run(["git", "commit", "-m", "Initial demo snapshot"], cwd=str(target_dir), env=env, capture_output=True, check=False)

    def search_codebase(
        self,
        workspace_id: str,
        query: str,
        file_extension: str = "",
        max_results: int = 50,
    ) -> dict[str, Any]:
        """Search workspace files for a keyword or pattern."""
        ws_dir = self.get_workspace_dir(workspace_id)
        needle = query.strip()
        if not needle:
            raise ValidationError("Search query cannot be empty.")
        max_results = max(1, min(max_results, 100))
        ext_filter = file_extension.strip().lower()
        if ext_filter and not ext_filter.startswith("."):
            ext_filter = f".{ext_filter}"

        matches: list[dict[str, Any]] = []
        lowered = needle.lower()

        for path in sorted(ws_dir.rglob("*")):
            if any(part in SKIP_DIRS for part in path.parts) or not path.is_file():
                continue
            if ext_filter and path.suffix.lower() != ext_filter:
                continue
            if path.stat().st_size > self.settings.max_file_size_bytes:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            rel = str(path.relative_to(ws_dir)).replace("\\", "/")
            for idx, line in enumerate(content.splitlines(), start=1):
                if lowered in line.lower():
                    matches.append(
                        {
                            "file": rel,
                            "line": idx,
                            "snippet": redact_secrets(line.strip()[:240]),
                        }
                    )
                    if len(matches) >= max_results:
                        return {
                            "workspace_id": workspace_id,
                            "query": needle,
                            "match_count": len(matches),
                            "truncated": True,
                            "matches": matches,
                        }

        return {
            "workspace_id": workspace_id,
            "query": needle,
            "match_count": len(matches),
            "truncated": False,
            "matches": matches,
        }

    def read_workspace_file(
        self,
        workspace_id: str,
        file_path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> dict[str, Any]:
        """Read a range of lines from a file inside the workspace."""
        ws_dir = self.get_workspace_dir(workspace_id)
        target = resolve_safe_path(ws_dir, file_path)
        if not target.is_file():
            raise FileNotFoundError(f"File '{file_path}' not found in workspace '{workspace_id}'.")
        size_bytes = target.stat().st_size
        if size_bytes > self.settings.max_file_size_bytes:
            raise ValidationError(
                f"File '{file_path}' ({size_bytes} bytes) exceeds max file size ({self.settings.max_file_size_bytes} bytes)."
            )
        text = target.read_text(encoding="utf-8")
        lines = text.splitlines()
        total_lines = len(lines)
        start = max(1, start_line)
        end = min(total_lines, max(start, end_line))
        numbered = [
            f"{i}: {redact_secrets(lines[i - 1])}" for i in range(start, end + 1)
        ]
        joined = truncate_output("\n".join(numbered), self.settings.max_output_chars)
        return {
            "workspace_id": workspace_id,
            "file_path": str(target.relative_to(ws_dir)).replace("\\", "/"),
            "start_line": start,
            "end_line": end,
            "total_lines": total_lines,
            "truncated": end < total_lines or "[TRUNCATED:" in joined,
            "content": joined,
        }

    def analyze_code(self, workspace_id: str, target_path: str = ".") -> dict[str, Any]:
        """Run Python AST checks, Ruff, and Bandit on the workspace."""
        ws_dir = self.get_workspace_dir(workspace_id)
        target = ws_dir if target_path.strip() in {"", "."} else resolve_safe_path(ws_dir, target_path)

        findings: list[dict[str, Any]] = []
        py_files = (
            [target]
            if target.is_file() and target.suffix == ".py"
            else [
                p
                for p in sorted(target.rglob("*.py"))
                if not any(part in SKIP_DIRS for part in p.parts)
            ]
        )

        # 1. Python AST structural checks
        for py_file in py_files:
            findings.extend(self._analyze_python_ast(ws_dir, py_file))

        # 2. Ruff lint/bug checks
        ruff_findings, ruff_status = self._run_ruff(ws_dir, target)
        findings.extend(ruff_findings)

        # 3. Bandit security checks
        bandit_findings, bandit_status = self._run_bandit(ws_dir, target)
        findings.extend(bandit_findings)

        severity_counts = {"high": 0, "medium": 0, "low": 0, "info": 0}
        for f in findings:
            sev = f.get("severity", "info").lower()
            severity_counts[sev] = severity_counts.get(sev, 0) + 1

        return {
            "workspace_id": workspace_id,
            "target_path": target_path,
            "python_files_scanned": len(py_files),
            "tools_executed": {
                "ast": "ok",
                "ruff": ruff_status,
                "bandit": bandit_status,
            },
            "total_findings": len(findings),
            "severity_counts": severity_counts,
            "findings": findings[:100],
            "truncated": len(findings) > 100,
        }

    @staticmethod
    def _analyze_python_ast(ws_dir: Path, py_file: Path) -> list[dict[str, Any]]:
        rel = str(py_file.relative_to(ws_dir)).replace("\\", "/")
        results: list[dict[str, Any]] = []
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
        except SyntaxError as exc:
            return [
                {
                    "file": rel,
                    "line": exc.lineno or 1,
                    "severity": "high",
                    "tool": "ast",
                    "code": "AST001",
                    "message": f"SyntaxError: {exc.msg}",
                }
            ]

        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                results.append(
                    {
                        "file": rel,
                        "line": node.lineno,
                        "severity": "medium",
                        "tool": "ast",
                        "code": "AST002",
                        "message": "Bare 'except:' catches SystemExit and KeyboardInterrupt.",
                    }
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                results.append(
                    {
                        "file": rel,
                        "line": node.lineno,
                        "severity": "high",
                        "tool": "ast",
                        "code": "AST003",
                        "message": f"Dangerous dynamic code execution via '{node.func.id}()'.",
                    }
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for default in node.args.defaults + node.args.kw_defaults:
                    if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                        results.append(
                            {
                                "file": rel,
                                "line": node.lineno,
                                "severity": "medium",
                                "tool": "ast",
                                "code": "AST004",
                                "message": f"Mutable default argument in function '{node.name}'.",
                            }
                        )
        return results

    @staticmethod
    def _run_ruff(ws_dir: Path, target: Path) -> tuple[list[dict[str, Any]], str]:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "ruff", "check", "--output-format", "json", str(target)],
                cwd=str(ws_dir),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            raw = proc.stdout.strip()
            if not raw:
                return [], "ok"
            items = json.loads(raw)
            findings = []
            for item in items:
                fpath = Path(item.get("filename", ""))
                try:
                    rel = str(fpath.resolve().relative_to(ws_dir.resolve())).replace("\\", "/")
                except ValueError:
                    rel = item.get("filename", "")
                code = item.get("code", "RUFF")
                sev = "medium" if str(code).startswith(("S", "B", "F")) else "low"
                findings.append(
                    {
                        "file": rel,
                        "line": item.get("location", {}).get("row", 1),
                        "severity": sev,
                        "tool": "ruff",
                        "code": code,
                        "message": item.get("message", ""),
                    }
                )
            return findings, "ok"
        except Exception as exc:
            return [], f"unavailable ({exc})"

    @staticmethod
    def _run_bandit(ws_dir: Path, target: Path) -> tuple[list[dict[str, Any]], str]:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "bandit", "-r", "-f", "json", "-q", str(target)],
                cwd=str(ws_dir),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            raw = proc.stdout.strip()
            if not raw:
                return [], "ok"
            data = json.loads(raw)
            findings = []
            for item in data.get("results", []):
                fpath = Path(item.get("filename", ""))
                try:
                    rel = str(fpath.resolve().relative_to(ws_dir.resolve())).replace("\\", "/")
                except ValueError:
                    rel = item.get("filename", "")
                sev = str(item.get("issue_severity", "LOW")).lower()
                findings.append(
                    {
                        "file": rel,
                        "line": item.get("line_number", 1),
                        "severity": sev,
                        "tool": "bandit",
                        "code": item.get("test_id", "B000"),
                        "message": item.get("issue_text", ""),
                    }
                )
            return findings, "ok"
        except Exception as exc:
            return [], f"unavailable ({exc})"

    def preview_code_patch(
        self,
        workspace_id: str,
        file_path: str,
        original_snippet: str,
        replacement_snippet: str,
    ) -> str:
        """Compute a unified diff preview for human approval without mutating disk."""
        ws_dir = self.get_workspace_dir(workspace_id)
        target = validate_patch_request(ws_dir, file_path, original_snippet, replacement_snippet)
        rel = str(target.relative_to(ws_dir)).replace("\\", "/")
        if target.exists():
            current = target.read_text(encoding="utf-8")
            if original_snippet not in current:
                raise ValidationError(
                    f"original_snippet was not found in '{rel}'. Cannot build patch."
                )
            if current.count(original_snippet) > 1:
                raise ValidationError(
                    f"original_snippet matched multiple locations in '{rel}'. Provide more context."
                )
            updated = current.replace(original_snippet, replacement_snippet, 1)
        else:
            if original_snippet:
                raise FileNotFoundError(f"File '{rel}' does not exist.")
            current = ""
            updated = replacement_snippet

        diff_lines = difflib.unified_diff(
            current.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
        return "".join(diff_lines)

    def apply_code_patch(
        self,
        workspace_id: str,
        file_path: str,
        original_snippet: str,
        replacement_snippet: str,
    ) -> dict[str, Any]:
        """Apply a validated code patch inside the workspace (must be approval-verified first)."""
        ws_dir = self.get_workspace_dir(workspace_id)
        target = validate_patch_request(ws_dir, file_path, original_snippet, replacement_snippet)
        rel = str(target.relative_to(ws_dir)).replace("\\", "/")

        if target.exists():
            current = target.read_text(encoding="utf-8")
            if original_snippet not in current:
                raise ValidationError(f"original_snippet not found in '{rel}'.")
            if current.count(original_snippet) > 1:
                raise ValidationError(f"original_snippet is ambiguous in '{rel}'.")
            updated = current.replace(original_snippet, replacement_snippet, 1)
        else:
            if original_snippet:
                raise FileNotFoundError(f"File '{rel}' not found.")
            target.parent.mkdir(parents=True, exist_ok=True)
            current = ""
            updated = replacement_snippet

        target.write_text(updated, encoding="utf-8")
        diff_text = "".join(
            difflib.unified_diff(
                current.splitlines(keepends=True),
                updated.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
        )
        return {
            "applied": True,
            "workspace_id": workspace_id,
            "file_path": rel,
            "unified_diff": truncate_output(diff_text, 8000),
        }

    def run_tests(
        self,
        workspace_id: str,
        test_target: str = "tests",
        test_command: str = "pytest -q",
    ) -> dict[str, Any]:
        """Execute approved tests in isolated Docker environment if available."""
        ws_dir = self.get_workspace_dir(workspace_id)
        result = run_tests_isolated(
            ws_dir,
            test_target=test_target,
            test_command=test_command,
            timeout_seconds=self.settings.tool_timeout_seconds,
            settings=self.settings,
        )
        return {"workspace_id": workspace_id, **result}

    def get_git_diff(self, workspace_id: str) -> dict[str, Any]:
        """Retrieve actual git diff, changed files, and additions/deletions summary."""
        ws_dir = self.get_workspace_dir(workspace_id)
        diff_proc = subprocess.run(
            ["git", "diff"],
            cwd=str(ws_dir),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        numstat_proc = subprocess.run(
            ["git", "diff", "--numstat"],
            cwd=str(ws_dir),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        status_proc = subprocess.run(
            ["git", "status", "--short"],
            cwd=str(ws_dir),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

        additions = 0
        deletions = 0
        changed_files: list[str] = []
        for line in numstat_proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                add_s, del_s, fname = parts
                if add_s.isdigit():
                    additions += int(add_s)
                if del_s.isdigit():
                    deletions += int(del_s)
                changed_files.append(fname)

        raw_diff = redact_secrets(diff_proc.stdout)
        safe_diff = truncate_output(raw_diff, self.settings.max_output_chars)
        return {
            "workspace_id": workspace_id,
            "changed_files": changed_files,
            "status_short": status_proc.stdout.strip(),
            "additions": additions,
            "deletions": deletions,
            "truncated": len(safe_diff) < len(raw_diff),
            "unified_diff": safe_diff,
        }

    def get_workspace_summary(self, workspace_id: str) -> dict[str, Any]:
        """Return workspace structure and summary metadata for MCP resource reading."""
        ws_dir = self.get_workspace_dir(workspace_id)
        files = [
            str(p.relative_to(ws_dir)).replace("\\", "/")
            for p in sorted(ws_dir.rglob("*"))
            if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)
        ]
        diff_info = self.get_git_diff(workspace_id)
        return {
            "workspace_id": workspace_id,
            "file_count": len(files),
            "files": files[:200],
            "modified_files": diff_info["changed_files"],
            "has_local_changes": bool(diff_info["changed_files"] or diff_info["status_short"]),
        }
