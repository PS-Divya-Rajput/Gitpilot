"""Safe test command validation and Docker-based isolated test execution."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from security.validation import (
    ValidationError,
    redact_secrets,
    resolve_safe_path,
    truncate_output,
)

FORBIDDEN_SHELL_TOKENS = (";", "&&", "||", "|", ">", "<", "`", "$(", "${", "\n", "\r")
ALLOWED_COMMAND_PREFIXES: tuple[tuple[str, ...], ...] = (
    ("pytest",),
    ("python", "-m", "pytest"),
    ("python3", "-m", "pytest"),
    ("python", "-m", "unittest"),
    ("python3", "-m", "unittest"),
)
FORBIDDEN_FLAGS = {"-c", "--eval", "--exec"}


def validate_test_command(test_command: str, test_target: str, workspace_dir: Path) -> list[str]:
    """Validate and parse an approved test command without invoking a shell."""
    raw = test_command.strip()
    if not raw:
        raise ValidationError("Test command cannot be empty.")
    for token in FORBIDDEN_SHELL_TOKENS:
        if token in raw or token in test_target:
            raise ValidationError(f"Unsafe shell metacharacter '{token}' rejected.")

    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        raise ValidationError(f"Malformed test command: {exc}") from exc

    if not parts:
        raise ValidationError("Test command cannot be empty.")

    matched_prefix = any(
        tuple(parts[: len(prefix)]) == prefix for prefix in ALLOWED_COMMAND_PREFIXES
    )
    if not matched_prefix:
        raise ValidationError(
            f"Disallowed test command '{parts[0]}'. Only pytest and python -m pytest/unittest are allowed."
        )

    for arg in parts:
        if arg in FORBIDDEN_FLAGS or arg.startswith("-c"):
            raise ValidationError(f"Disallowed command flag '{arg}'.")

    # Validate target path stays inside workspace
    safe_target = "."
    if test_target and test_target.strip() != ".":
        resolved = resolve_safe_path(workspace_dir, test_target.strip())
        safe_target = str(resolved.relative_to(workspace_dir.resolve())).replace("\\", "/")

    # Append target if not already present
    if safe_target != "." and safe_target not in parts:
        parts.append(safe_target)

    return parts


def is_docker_available(timeout_seconds: float = 4.0) -> bool:
    """Check whether the Docker CLI and daemon are available."""
    if not shutil.which("docker"):
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode == 0 and bool(proc.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def is_docker_image_available(image: str, timeout_seconds: float = 4.0) -> bool:
    """Check whether the configured Docker sandbox image exists locally."""
    if not shutil.which("docker"):
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build_docker_command(
    workspace_dir: Path,
    test_args: list[str],
    image: str = "gitpilot-sandbox:latest",
) -> list[str]:
    """Construct a hardened Docker command with no network, dropped caps, resource limits, and no host secrets."""
    resolved_ws = str(workspace_dir.resolve())
    normalized_args = (
        ["python", "-m", *test_args] if test_args and test_args[0] == "pytest" else test_args
    )
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "65534:65534",
        "--memory",
        "512m",
        "--cpus",
        "1.0",
        "--pids-limit",
        "64",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",  # nosec B108
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "HOME=/tmp",
        "-v",
        f"{resolved_ws}:/workspace:ro",
        "-w",
        "/workspace",
        image,
        *normalized_args,
    ]


def run_tests_isolated(
    workspace_dir: Path,
    test_target: str = "tests",
    test_command: str = "pytest -q",
    timeout_seconds: int = 60,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute validated tests inside Docker isolation, or disable execution if unavailable."""
    cfg = settings or get_settings()
    validated_args = validate_test_command(test_command, test_target, workspace_dir)

    docker_ready = cfg.docker_sandbox_enabled and is_docker_available()
    if docker_ready:
        image = cfg.docker_sandbox_image
        if not is_docker_image_available(image):
            return {
                "status": "disabled",
                "isolation": "docker_image_missing",
                "passed": 0,
                "failed": 0,
                "duration_seconds": 0.0,
                "command": " ".join(validated_args),
                "output": (
                    f"Docker sandbox image '{image}' is not built locally. "
                    "Build it with: docker build -f Dockerfile.sandbox -t gitpilot-sandbox:latest ."
                ),
            }
        docker_cmd = build_docker_command(workspace_dir, validated_args, image=image)
        return _execute_subprocess(
            cmd=docker_cmd,
            cwd=workspace_dir,
            timeout_seconds=timeout_seconds,
            isolation="docker",
        )

    if cfg.allow_trusted_local_test_execution:
        # Only permitted when explicitly opted-in via environment for trusted local demos
        local_cmd = (
            ["python", "-m", *validated_args]
            if validated_args[0] == "pytest"
            else validated_args
        )
        return _execute_subprocess(
            cmd=local_cmd,
            cwd=workspace_dir,
            timeout_seconds=timeout_seconds,
            isolation="trusted_local_opt_in",
        )

    return {
        "status": "disabled",
        "isolation": "none",
        "passed": 0,
        "failed": 0,
        "duration_seconds": 0.0,
        "command": " ".join(validated_args),
        "output": (
            "Test execution is DISABLED because Docker isolation is unavailable "
            "(Docker daemon is not running or disabled). Untrusted repository code "
            "is not executed directly on the host."
        ),
    }


def _execute_subprocess(
    *,
    cmd: list[str],
    cwd: Path,
    timeout_seconds: int,
    isolation: str,
) -> dict[str, Any]:
    start = time.perf_counter()
    # Minimal sanitized environment — never pass GITHUB_TOKEN or GOOGLE_API_KEY
    safe_env = {
        "PATH": "",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    import os

    if "PATH" in os.environ:
        safe_env["PATH"] = os.environ["PATH"]
    if "SYSTEMROOT" in os.environ:
        safe_env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        duration = round(time.perf_counter() - start, 3)
        combined = redact_secrets((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else ""))
        passed, failed = _parse_pytest_counts(combined)
        return {
            "status": "passed" if proc.returncode == 0 else "failed",
            "isolation": isolation,
            "returncode": proc.returncode,
            "passed": passed,
            "failed": failed,
            "duration_seconds": duration,
            "command": " ".join(cmd),
            "output": truncate_output(combined.strip(), max_chars=8000),
        }
    except subprocess.TimeoutExpired:
        duration = round(time.perf_counter() - start, 3)
        return {
            "status": "timeout",
            "isolation": isolation,
            "passed": 0,
            "failed": 0,
            "duration_seconds": duration,
            "command": " ".join(cmd),
            "output": f"Test execution timed out after {timeout_seconds}s.",
        }


def _parse_pytest_counts(output: str) -> tuple[int, int]:
    import re

    passed_match = re.search(r"(\d+)\s+passed", output)
    failed_match = re.search(r"(\d+)\s+failed", output)
    passed = int(passed_match.group(1)) if passed_match else 0
    failed = int(failed_match.group(1)) if failed_match else 0
    return passed, failed
