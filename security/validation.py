"""Input validation, path traversal prevention, secret redaction, and fingerprinting."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlparse

GITHUB_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,120}$")

SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED_GITHUB_PAT]"),
    (re.compile(r"gho_[A-Za-z0-9]{20,}"), "[REDACTED_GITHUB_OAUTH]"),
    (re.compile(r"ghs_[A-Za-z0-9]{20,}"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{25,}"), "[REDACTED_GOOGLE_API_KEY]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?([A-Za-z0-9._\-/+=]{8,})['\"]?"),
        r"\1=[REDACTED]",
    ),
]


class ValidationError(ValueError):
    """Raised when an input fails security validation."""


def parse_github_repo_url(repo_url: str) -> tuple[str, str, str]:
    """Validate and normalize a GitHub repository URL into (normalized_url, owner, repo).

    Only HTTPS GitHub URLs (`https://github.com/<owner>/<repo>`) or `owner/repo` shorthand
    are permitted. Rejects `file://`, `http://`, SSH URLs, local paths, and embedded credentials.
    """
    raw = repo_url.strip()
    if not raw or "\x00" in raw:
        raise ValidationError("Repository URL must be a non-empty string without null bytes.")

    # Allow owner/repo shorthand
    if "/" in raw and "://" not in raw and not raw.startswith(("/", "\\", ".", "~")):
        parts = raw.rstrip("/").removesuffix(".git").split("/")
        if len(parts) == 2 and all(GITHUB_NAME_RE.match(p) for p in parts):
            owner, repo = parts
            if owner in {".", ".."} or repo in {".", ".."}:
                raise ValidationError("Invalid repository owner or name.")
            return f"https://github.com/{owner}/{repo}", owner, repo

    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValidationError(
            f"Unsupported repository scheme '{parsed.scheme or 'none'}'. Only https://github.com URLs are allowed."
        )
    if parsed.netloc.lower() != "github.com":
        raise ValidationError(
            f"Unsupported repository host '{parsed.netloc}'. Only github.com is allowed."
        )
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValidationError("Repository URL must not contain credentials, query strings, or fragments.")

    path_parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(path_parts) != 2:
        raise ValidationError("Repository URL must follow https://github.com/<owner>/<repo>.")

    owner = path_parts[0]
    repo = path_parts[1].removesuffix(".git")
    if not GITHUB_NAME_RE.match(owner) or not GITHUB_NAME_RE.match(repo):
        raise ValidationError("Repository owner or name contains invalid characters.")
    if owner in {".", ".."} or repo in {".", ".."}:
        raise ValidationError("Path traversal segments are not allowed in repository URL.")

    return f"https://github.com/{owner}/{repo}", owner, repo


def validate_branch_or_ref(ref: str) -> str:
    """Validate a git branch, tag, or commit SHA."""
    cleaned = ref.strip()
    if not cleaned:
        raise ValidationError("Branch or ref cannot be empty.")
    if ".." in cleaned or cleaned.startswith("-") or "\\" in cleaned or "\x00" in cleaned:
        raise ValidationError(f"Unsafe git ref '{ref}'.")
    if not BRANCH_NAME_RE.match(cleaned):
        raise ValidationError(f"Invalid git ref format '{ref}'.")
    return cleaned


def resolve_safe_path(workspace_dir: Path, relative_path: str) -> Path:
    """Resolve a relative path inside a workspace, preventing traversal and symlink escapes."""
    if "\x00" in relative_path:
        raise ValidationError("Null byte detected in file path.")
    cleaned = relative_path.strip()
    if not cleaned:
        raise ValidationError("File path cannot be empty.")
    candidate_rel = Path(cleaned)
    posix_candidate = PurePosixPath(cleaned)
    win_candidate = PureWindowsPath(cleaned)
    if (
        candidate_rel.is_absolute()
        or posix_candidate.is_absolute()
        or win_candidate.is_absolute()
        or bool(win_candidate.drive)
        or bool(win_candidate.root)
    ):
        raise ValidationError(f"Absolute paths are forbidden: '{relative_path}'.")
    if ".." in candidate_rel.parts or ".." in posix_candidate.parts or ".." in win_candidate.parts:
        raise ValidationError(f"Path traversal ('..') is forbidden: '{relative_path}'.")

    root_resolved = workspace_dir.resolve()

    # Check intermediate path components for symlinks pointing outside workspace
    current = root_resolved
    for part in candidate_rel.parts:
        current = current / part
        if current.is_symlink():
            link_target = current.resolve()
            if not _is_within(link_target, root_resolved):
                raise ValidationError(
                    f"Symlink escape rejected for path '{relative_path}'."
                )

    target_resolved = (root_resolved / candidate_rel).resolve()
    if not _is_within(target_resolved, root_resolved):
        raise ValidationError(f"Path '{relative_path}' resolves outside workspace boundary.")
    return target_resolved


def _is_within(target: Path, root: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def validate_patch_request(
    workspace_dir: Path,
    file_path: str,
    original_snippet: str,
    replacement_snippet: str,
    max_bytes: int = 100_000,
) -> Path:
    """Validate a proposed code patch target and payload before approval or execution."""
    if file_path.startswith(".git/") or file_path == ".git" or "/.git/" in file_path.replace("\\", "/"):
        raise ValidationError("Modifying .git metadata is forbidden.")
    target = resolve_safe_path(workspace_dir, file_path)
    if len(replacement_snippet.encode("utf-8")) > max_bytes:
        raise ValidationError(f"Patch payload exceeds maximum allowed size ({max_bytes} bytes).")
    if original_snippet == replacement_snippet:
        raise ValidationError("Replacement snippet is identical to original snippet.")
    return target


def compute_payload_fingerprint(action: str, arguments: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint for exact approval binding."""
    canonical = json.dumps({"action": action, "arguments": arguments}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def redact_secrets(text: str) -> str:
    """Redact common API tokens, GitHub PATs, and secret assignments from text."""
    if not text:
        return text
    redacted = text
    for pattern, replacement in SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def truncate_output(text: str, max_chars: int = 24000) -> str:
    """Truncate text cleanly while explicitly signaling truncation."""
    if len(text) <= max_chars:
        return text
    omitted = len(text) - max_chars
    return f"{text[:max_chars]}\n\n[TRUNCATED: {omitted} additional characters omitted]"
