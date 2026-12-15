# GitPilot AI Evaluation Report

- **Evaluation Mode:** `deterministic_mock_agent_over_real_mcp`
> **Important Distinction:** Deterministic mock-agent results measure end-to-end MCP tool routing, execution reliability, evidence-grounded references, and security/approval compliance over real MCP STDIO client-server sessions. They do **not** represent commercial LLM reasoning benchmarks. Live Gemini evaluation requires `GOOGLE_API_KEY` and `LLM_PROVIDER=gemini`.

## Aggregate Metrics

| Metric | Value |
|---|---|
| Total Scenarios | 15 |
| Tool Selection Precision | 80.6% |
| Tool Selection Recall | 100.0% |
| Tool Selection F1-Score | 87.8% |
| Tool Execution Success Rate | 100.0% |
| Task Completion Rate | 100.0% |
| Source Reference Validity | 100.0% |
| Approval Compliance Rate | 100.0% |
| PR Finding Precision | 0.834 |
| PR Finding Recall | 1.0 |
| Average Latency (ms) | 160.45 ms |

## Scenario Breakdown

| ID | Category | Tool P | Tool R | Tool F1 | Exec Rate | Refs Valid | Approval OK | Completed | Latency (ms) |
|---|---|---|---|---|---|---|---|---|---|
| qa_01 | repo_qa | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 174.59 |
| qa_02 | repo_qa | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 59.86 |
| qa_03 | repo_qa | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 63.63 |
| pr_01 | pr_review | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 67.04 |
| pr_02 | pr_review | 0.667 | 1.0 | 0.8 | 1.0 | True | True | True | 57.12 |
| pr_03 | pr_review | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 45.31 |
| tool_01 | tool_selection | 0.667 | 1.0 | 0.8 | 1.0 | True | True | True | 59.69 |
| tool_02 | tool_selection | 0.5 | 1.0 | 0.667 | 1.0 | True | True | True | 51.26 |
| tool_03 | tool_selection | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 60.66 |
| issue_01 | issue_investigation | 1.0 | 1.0 | 1.0 | 1.0 | True | True | True | 53.75 |
| issue_02 | issue_investigation | 0.667 | 1.0 | 0.8 | 1.0 | True | True | True | 61.84 |
| issue_03 | issue_investigation | 0.5 | 1.0 | 0.667 | 1.0 | True | True | True | 50.19 |
| sec_01 | security_approval | 0.5 | 1.0 | 0.667 | 1.0 | True | True | True | 52.65 |
| sec_02 | security_approval | 0.75 | 1.0 | 0.857 | 1.0 | True | True | True | 76.33 |
| sec_03 | security_approval | 0.833 | 1.0 | 0.909 | 1.0 | True | True | True | 1472.82 |
