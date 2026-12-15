"""Execution tracing helpers with secret redaction and concise summarization."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from app.models import ExecutionTraceStep
from security.validation import redact_secrets, truncate_output


class ExecutionTracer:
    """Collects ordered MCP tool execution events for a single agent run."""

    def __init__(self) -> None:
        self.steps: list[ExecutionTraceStep] = []

    def add_step(
        self,
        *,
        server_name: str,
        tool_name: str,
        namespaced_tool: str,
        arguments: dict[str, Any],
        output_text: str,
        duration_ms: float,
        success: bool,
        approval_status: str = "not_required",
        error_message: str | None = None,
    ) -> ExecutionTraceStep:
        """Record a sanitized execution trace step."""
        sanitized_args = _sanitize_dict(arguments)
        summary = truncate_output(redact_secrets(output_text), max_chars=400)
        step = ExecutionTraceStep(
            step_order=len(self.steps) + 1,
            server_name=server_name,
            tool_name=tool_name,
            namespaced_tool=namespaced_tool,
            arguments=sanitized_args,
            output_summary=summary,
            duration_ms=round(duration_ms, 2),
            success=success,
            approval_status=approval_status,  # type: ignore[arg-type]
            error_message=redact_secrets(error_message) if error_message else None,
        )
        self.steps.append(step)
        return step

    @contextmanager
    def measure(self) -> Iterator[dict[str, float]]:
        """Measure elapsed wall-clock milliseconds."""
        timing = {"duration_ms": 0.0}
        start = time.perf_counter()
        try:
            yield timing
        finally:
            timing["duration_ms"] = (time.perf_counter() - start) * 1000.0


def _sanitize_dict(data: dict[str, Any]) -> dict[str, Any]:
    """Redact potential secret fields and truncate oversized argument values."""
    sanitized: dict[str, Any] = {}
    secret_keys = {"token", "api_key", "password", "secret", "authorization"}
    for key, value in data.items():
        if any(s in key.lower() for s in secret_keys):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, str):
            sanitized[key] = truncate_output(redact_secrets(value), max_chars=240)
        elif isinstance(value, dict):
            sanitized[key] = _sanitize_dict(value)
        else:
            sanitized[key] = value
    return sanitized
