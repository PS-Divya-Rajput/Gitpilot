"""SQLite persistence for sessions, repository context, traces, and approvals."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.models import ApprovalRecord, ChatMessage, ExecutionTraceStep, RepoContext


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class SQLiteStorage:
    """Lightweight SQLite store shared across backend and MCP server boundaries."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        settings = get_settings()
        self.db_path = Path(db_path) if db_path else settings.resolved_database_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection with WAL mode and row factory."""
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        """Create required tables if they do not yet exist."""
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS repo_contexts (
                    session_id TEXT PRIMARY KEY,
                    repo_url TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    repo TEXT NOT NULL,
                    branch TEXT NOT NULL,
                    workspace_id TEXT,
                    connected INTEGER NOT NULL DEFAULT 1,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT 'mock',
                    trace_json TEXT NOT NULL DEFAULT '[]',
                    pending_approval_id TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS execution_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    step_order INTEGER NOT NULL,
                    server_name TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    namespaced_tool TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    output_summary TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    success INTEGER NOT NULL,
                    approval_status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    target_identity TEXT NOT NULL,
                    action TEXT NOT NULL,
                    namespaced_tool TEXT NOT NULL,
                    validated_arguments_json TEXT NOT NULL,
                    payload_fingerprint TEXT NOT NULL,
                    preview_text TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_at TEXT,
                    execution_result TEXT
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def save_repo_context(self, ctx: RepoContext) -> None:
        """Upsert repository context for a session."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO repo_contexts (
                    session_id, repo_url, owner, repo, branch, workspace_id,
                    connected, metadata_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    repo_url=excluded.repo_url,
                    owner=excluded.owner,
                    repo=excluded.repo,
                    branch=excluded.branch,
                    workspace_id=excluded.workspace_id,
                    connected=excluded.connected,
                    metadata_json=excluded.metadata_json,
                    updated_at=excluded.updated_at
                """,
                (
                    ctx.session_id,
                    ctx.repo_url,
                    ctx.owner,
                    ctx.repo,
                    ctx.branch,
                    ctx.workspace_id,
                    1 if ctx.connected else 0,
                    json.dumps(ctx.metadata),
                    utc_now().isoformat(),
                ),
            )

    def get_repo_context(self, session_id: str) -> RepoContext | None:
        """Fetch repository context for a session."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM repo_contexts WHERE session_id = ?", (session_id,)
            ).fetchone()
        if not row:
            return None
        return RepoContext(
            session_id=row["session_id"],
            repo_url=row["repo_url"],
            owner=row["owner"],
            repo=row["repo"],
            branch=row["branch"],
            workspace_id=row["workspace_id"],
            connected=bool(row["connected"]),
            metadata=json.loads(row["metadata_json"]),
        )

    def add_message(self, msg: ChatMessage) -> int:
        """Insert a chat message and return its row ID."""
        now_iso = (msg.created_at or utc_now()).isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (
                    session_id, role, content, provider, trace_json,
                    pending_approval_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg.session_id,
                    msg.role,
                    msg.content,
                    msg.provider,
                    json.dumps([s.model_dump() for s in msg.trace]),
                    msg.pending_approval_id,
                    now_iso,
                ),
            )
            return int(cur.lastrowid)

    def get_messages(self, session_id: str, limit: int = 50) -> list[ChatMessage]:
        """Return recent messages for a session in chronological order."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        messages = []
        for row in reversed(rows):
            trace_data = json.loads(row["trace_json"])
            messages.append(
                ChatMessage(
                    id=row["id"],
                    session_id=row["session_id"],
                    role=row["role"],
                    content=row["content"],
                    provider=row["provider"],
                    trace=[ExecutionTraceStep(**s) for s in trace_data],
                    pending_approval_id=row["pending_approval_id"],
                    created_at=datetime.fromisoformat(row["created_at"]),
                )
            )
        return messages

    def add_trace_steps(self, session_id: str, steps: list[ExecutionTraceStep]) -> None:
        """Persist execution trace steps for audit and API queries."""
        now_iso = utc_now().isoformat()
        with self.connect() as conn:
            for step in steps:
                conn.execute(
                    """
                    INSERT INTO execution_traces (
                        session_id, step_order, server_name, tool_name, namespaced_tool,
                        arguments_json, output_summary, duration_ms, success,
                        approval_status, error_message, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        step.step_order,
                        step.server_name,
                        step.tool_name,
                        step.namespaced_tool,
                        json.dumps(step.arguments),
                        step.output_summary,
                        step.duration_ms,
                        1 if step.success else 0,
                        step.approval_status,
                        step.error_message,
                        now_iso,
                    ),
                )

    def get_traces(self, session_id: str, limit: int = 100) -> list[ExecutionTraceStep]:
        """Return persisted trace steps for a session."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM execution_traces
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        return [
            ExecutionTraceStep(
                step_order=r["step_order"],
                server_name=r["server_name"],
                tool_name=r["tool_name"],
                namespaced_tool=r["namespaced_tool"],
                arguments=json.loads(r["arguments_json"]),
                output_summary=r["output_summary"],
                duration_ms=r["duration_ms"],
                success=bool(r["success"]),
                approval_status=r["approval_status"],
                error_message=r["error_message"],
            )
            for r in reversed(rows)
        ]

    def save_approval(self, record: ApprovalRecord) -> None:
        """Insert a new approval record."""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, session_id, target_identity, action, namespaced_tool,
                    validated_arguments_json, payload_fingerprint, preview_text,
                    status, created_at, expires_at, decided_at, execution_result
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.approval_id,
                    record.session_id,
                    record.target_identity,
                    record.action,
                    record.namespaced_tool,
                    json.dumps(record.validated_arguments, sort_keys=True),
                    record.payload_fingerprint,
                    record.preview_text,
                    record.status,
                    record.created_at.isoformat(),
                    record.expires_at.isoformat(),
                    record.decided_at.isoformat() if record.decided_at else None,
                    record.execution_result,
                ),
            )

    def get_approval(self, approval_id: str) -> ApprovalRecord | None:
        """Retrieve a single approval record by ID."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
        return self._row_to_approval(row) if row else None

    def list_approvals(self, session_id: str | None = None) -> list[ApprovalRecord]:
        """List approval records, optionally filtered by session_id."""
        with self.connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE session_id = ? ORDER BY created_at DESC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
        return [self._row_to_approval(r) for r in rows]

    def update_approval_status(
        self,
        approval_id: str,
        status: str,
        decided_at: datetime | None = None,
        execution_result: str | None = None,
    ) -> None:
        """Update approval status and optional decision/execution metadata."""
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET status = ?,
                    decided_at = COALESCE(?, decided_at),
                    execution_result = COALESCE(?, execution_result)
                WHERE approval_id = ?
                """,
                (
                    status,
                    decided_at.isoformat() if decided_at else None,
                    execution_result,
                    approval_id,
                ),
            )

    def consume_approved_record_atomic(
        self,
        *,
        approval_id: str,
        expected_action: str,
        expected_fingerprint: str,
    ) -> tuple[bool, str]:
        """Atomically validate and consume an approved record at the MCP server boundary."""
        now = utc_now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if not row:
                return False, f"Approval ID '{approval_id}' not found."
            if row["action"] != expected_action:
                return (
                    False,
                    f"Approval action mismatch: expected '{row['action']}', got '{expected_action}'.",
                )
            if row["status"] == "consumed":
                return False, "Approval replay rejected: approval_id has already been consumed."
            if row["status"] != "approved":
                return False, f"Approval is not active (current status: '{row['status']}')."
            expires_at = datetime.fromisoformat(row["expires_at"])
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if now >= expires_at:
                conn.execute(
                    "UPDATE approvals SET status = 'expired' WHERE approval_id = ?",
                    (approval_id,),
                )
                return False, "Approval expired before execution."
            if row["payload_fingerprint"] != expected_fingerprint:
                return (
                    False,
                    "Argument tampering rejected: payload fingerprint does not match approved arguments.",
                )
            conn.execute(
                "UPDATE approvals SET status = 'consumed' WHERE approval_id = ?",
                (approval_id,),
            )
            return True, "Approval verified and consumed."

    def write_audit_log(self, event_type: str, actor: str, details: dict[str, Any]) -> None:
        """Append a structured audit event."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO audit_logs (event_type, actor, details_json, created_at) VALUES (?, ?, ?, ?)",
                (event_type, actor, json.dumps(details), utc_now().isoformat()),
            )

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        """List persisted chat sessions ordered by most recent activity."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.session_id,
                       COUNT(*) AS message_count,
                       MAX(m.created_at) AS last_active,
                       COALESCE(r.repo_url, '') AS repo_url
                FROM messages m
                LEFT JOIN repo_contexts r ON r.session_id = m.session_id
                GROUP BY m.session_id
                ORDER BY last_active DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "message_count": r["message_count"],
                "last_active": r["last_active"],
                "repo_url": r["repo_url"],
            }
            for r in rows
        ]

    def list_audit_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return recent audit log entries in reverse chronological order."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, event_type, actor, details_json, created_at FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "event_type": r["event_type"],
                "actor": r["actor"],
                "details": json.loads(r["details_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    @staticmethod
    def _row_to_approval(row: sqlite3.Row) -> ApprovalRecord:
        return ApprovalRecord(
            approval_id=row["approval_id"],
            session_id=row["session_id"],
            target_identity=row["target_identity"],
            action=row["action"],
            namespaced_tool=row["namespaced_tool"],
            validated_arguments=json.loads(row["validated_arguments_json"]),
            payload_fingerprint=row["payload_fingerprint"],
            preview_text=row["preview_text"],
            status=row["status"],
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            decided_at=datetime.fromisoformat(row["decided_at"]) if row["decided_at"] else None,
            execution_result=row["execution_result"],
        )
