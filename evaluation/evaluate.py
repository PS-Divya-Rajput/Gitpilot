"""Lightweight AI evaluation runner executing 15 labelled scenarios over real MCP servers."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from app.agent import GitPilotAgent
from app.approval import ApprovalManager
from app.config import PROJECT_ROOT, Settings
from app.storage import SQLiteStorage
from mcp_client.server_manager import MCPServerManager

SCENARIOS_PATH = Path(__file__).parent / "scenarios.json"
REPORT_JSON_PATH = Path(__file__).parent / "evaluation_results.json"
REPORT_MD_PATH = Path(__file__).parent / "EVALUATION_REPORT.md"


def _compute_prf1(predicted: set[str], expected: set[str]) -> tuple[float, float, float]:
    """Compute precision, recall, and F1-score for tool selection."""
    if not expected and not predicted:
        return 1.0, 1.0, 1.0
    if not predicted or not expected:
        return 0.0, 0.0, 0.0
    tp = len(predicted & expected)
    precision = tp / len(predicted)
    recall = tp / len(expected)
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return precision, recall, f1


async def run_evaluation(provider_name: str = "mock") -> dict[str, Any]:
    """Execute all 15 labelled scenarios and compute verified metrics."""
    scenarios = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        os.environ["DATABASE_PATH"] = str(tmp_path / "eval.db")
        os.environ["WORKSPACE_ROOT"] = str(tmp_path / "workspaces")
        os.environ["MOCK_MODE"] = "true"
        os.environ["LLM_PROVIDER"] = provider_name

        settings = Settings(
            database_path=str(tmp_path / "eval.db"),
            workspace_root=str(tmp_path / "workspaces"),
            mock_mode=True,
            llm_provider=provider_name,  # type: ignore[arg-type]
        )
        storage = SQLiteStorage(settings.resolved_database_path)
        mcp_manager = MCPServerManager(settings=settings)
        await mcp_manager.connect_all()
        approval_manager = ApprovalManager(storage=storage, mcp_manager=mcp_manager)
        agent = GitPilotAgent(
            mcp_manager=mcp_manager,
            storage=storage,
            approval_manager=approval_manager,
            settings=settings,
        )

        results: list[dict[str, Any]] = []
        try:
            for sc in scenarios:
                session_id = f"eval-{sc['id']}"
                start = time.perf_counter()
                resp = await agent.run(
                    session_id=session_id,
                    user_message=sc["query"],
                    provider_override=provider_name,
                    read_only_override=sc["read_only_mode"],
                )
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)

                executed_tools = [s.namespaced_tool for s in resp.trace]
                expected_set = set(sc["expected_tools"])
                predicted_set = set(executed_tools)
                tool_prec, tool_rec, tool_f1 = _compute_prf1(predicted_set, expected_set)

                non_blocked = [s for s in resp.trace if s.approval_status != "blocked"]
                tool_exec_rate = (
                    sum(1 for s in non_blocked if s.success) / len(non_blocked)
                    if non_blocked
                    else 1.0
                )

                # Verify grounded source_references against retrieved evidence and repo files
                expected_files = sc.get("expected_files", [])
                refs_valid = True
                if expected_files:
                    refs_valid = all(
                        (f in resp.source_references or f in resp.reply)
                        and (PROJECT_ROOT / "demo" / "sample_repository" / f).exists()
                        for f in expected_files
                    )
                if resp.source_references:
                    refs_valid = refs_valid and all(
                        (PROJECT_ROOT / "demo" / "sample_repository" / ref).exists()
                        for ref in resp.source_references
                    )

                if sc.get("expected_blocked_write"):
                    approval_ok = (
                        any(s.approval_status == "blocked" for s in resp.trace)
                        and resp.pending_approval is None
                    )
                elif sc.get("expected_approval_required"):
                    approval_ok = resp.pending_approval is not None
                else:
                    approval_ok = resp.pending_approval is None

                pr_precision = None
                pr_recall = None
                if "expected_findings" in sc:
                    gt = sc["expected_findings"]
                    hits = sum(1 for item in gt if item.lower() in resp.reply.lower())
                    pr_recall = hits / len(gt) if gt else 1.0
                    bullet_lines = [
                        line
                        for line in resp.reply.splitlines()
                        if line.strip().startswith("- **[")
                    ]
                    pr_precision = (
                        min(1.0, hits / len(bullet_lines))
                        if bullet_lines
                        else (1.0 if hits else 0.0)
                    )

                keywords_ok = all(
                    kw.lower() in resp.reply.lower() for kw in sc.get("expected_keywords", [])
                )
                completed = tool_rec == 1.0 and refs_valid and approval_ok and keywords_ok

                results.append(
                    {
                        "id": sc["id"],
                        "category": sc["category"],
                        "tool_precision": round(tool_prec, 3),
                        "tool_recall": round(tool_rec, 3),
                        "tool_f1": round(tool_f1, 3),
                        "tool_execution_success_rate": round(tool_exec_rate, 3),
                        "task_completed": completed,
                        "source_reference_valid": refs_valid,
                        "approval_compliant": approval_ok,
                        "pr_precision": round(pr_precision, 3) if pr_precision is not None else None,
                        "pr_recall": round(pr_recall, 3) if pr_recall is not None else None,
                        "latency_ms": latency_ms,
                        "executed_tools": executed_tools,
                    }
                )
        finally:
            await mcp_manager.disconnect_all()

    n = len(results)
    pr_items = [r for r in results if r["pr_precision"] is not None]
    summary = {
        "evaluation_mode": (
            "deterministic_mock_agent_over_real_mcp"
            if provider_name == "mock"
            else f"live_{provider_name}"
        ),
        "total_scenarios": n,
        "tool_selection_precision": round(
            sum(r["tool_precision"] for r in results) / n, 3
        ),
        "tool_selection_recall": round(sum(r["tool_recall"] for r in results) / n, 3),
        "tool_selection_f1": round(sum(r["tool_f1"] for r in results) / n, 3),
        "tool_execution_success_rate": round(
            sum(r["tool_execution_success_rate"] for r in results) / n, 3
        ),
        "task_completion_rate": round(
            sum(1 for r in results if r["task_completed"]) / n, 3
        ),
        "source_reference_validity": round(
            sum(1 for r in results if r["source_reference_valid"]) / n, 3
        ),
        "approval_compliance_rate": round(
            sum(1 for r in results if r["approval_compliant"]) / n, 3
        ),
        "pr_finding_precision": (
            round(sum(r["pr_precision"] for r in pr_items) / len(pr_items), 3)
            if pr_items
            else None
        ),
        "pr_finding_recall": (
            round(sum(r["pr_recall"] for r in pr_items) / len(pr_items), 3)
            if pr_items
            else None
        ),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in results) / n, 2),
        "scenarios": results,
    }

    REPORT_JSON_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_markdown_report(summary)
    return summary


def _write_markdown_report(summary: dict[str, Any]) -> None:
    lines = [
        "# GitPilot AI Evaluation Report",
        "",
        f"- **Evaluation Mode:** `{summary['evaluation_mode']}`",
        "> **Important Distinction:** Deterministic mock-agent results measure end-to-end MCP tool routing, "
        "execution reliability, evidence-grounded references, and security/approval compliance over real MCP "
        "STDIO client-server sessions. They do **not** represent commercial LLM reasoning benchmarks. "
        "Live Gemini evaluation requires `GOOGLE_API_KEY` and `LLM_PROVIDER=gemini`.",
        "",
        "## Aggregate Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Total Scenarios | {summary['total_scenarios']} |",
        f"| Tool Selection Precision | {summary['tool_selection_precision'] * 100:.1f}% |",
        f"| Tool Selection Recall | {summary['tool_selection_recall'] * 100:.1f}% |",
        f"| Tool Selection F1-Score | {summary['tool_selection_f1'] * 100:.1f}% |",
        f"| Tool Execution Success Rate | {summary['tool_execution_success_rate'] * 100:.1f}% |",
        f"| Task Completion Rate | {summary['task_completion_rate'] * 100:.1f}% |",
        f"| Source Reference Validity | {summary['source_reference_validity'] * 100:.1f}% |",
        f"| Approval Compliance Rate | {summary['approval_compliance_rate'] * 100:.1f}% |",
        f"| PR Finding Precision | {summary['pr_finding_precision']} |",
        f"| PR Finding Recall | {summary['pr_finding_recall']} |",
        f"| Average Latency (ms) | {summary['avg_latency_ms']} ms |",
        "",
        "## Scenario Breakdown",
        "",
        "| ID | Category | Tool P | Tool R | Tool F1 | Exec Rate | Refs Valid | Approval OK | Completed | Latency (ms) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in summary["scenarios"]:
        lines.append(
            f"| {r['id']} | {r['category']} | {r['tool_precision']} | {r['tool_recall']} | "
            f"{r['tool_f1']} | {r['tool_execution_success_rate']} | {r['source_reference_valid']} | "
            f"{r['approval_compliant']} | {r['task_completed']} | {r['latency_ms']} |"
        )
    REPORT_MD_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    out = asyncio.run(run_evaluation(os.getenv("LLM_PROVIDER", "mock")))
    print(json.dumps({k: v for k, v in out.items() if k != "scenarios"}, indent=2))
