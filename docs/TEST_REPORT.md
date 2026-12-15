# GitPilot Test & Security Verification Report

This report records the **actual observed results** from running Ruff, Bandit, the MCP smoke test, the Pytest suite with `pytest-cov`, and the 15-scenario evaluation script in a clean Python 3.11.3 virtual environment configured with Mock Mode (`GOOGLE_API_KEY=` and `GITHUB_TOKEN=` empty). All checks are also wired into [GitHub Actions CI](../.github/workflows/ci.yml).

---

## 1. Automated Verification Summary

| Check | Command | Result |
|---|---|---|
| **Lint (`ruff`)** | `ruff check app mcp_client mcp_servers security frontend evaluation tests scripts` | **Passed** (0 errors) |
| **Security Scan (`bandit`)** | `bandit -r app mcp_client mcp_servers security -ll -q` | **Passed** (0 High / 0 Medium issues) |
| **MCP Smoke Test** | `python scripts/smoke_test.py` | **Passed** (2 servers, 17 tools, 2+2 resources, 5 prompts) |
| **Automated Test Suite** | `python -m pytest tests/ -v --cov=app --cov=mcp_client --cov=security --cov=mcp_servers --cov-report=term-missing` | **48 passed, 0 failed** (45.12s) |
| **AI Evaluation (Mock Agent)** | `python -m evaluation.evaluate` | **15/15 completed** (100.0%, Tool F1: 0.878) |

### Test Scope (Mocked vs. Real Integration)
- `tests/test_mcp.py` (6 tests) & `tests/test_end_to_end.py` (3 tests): **Real MCP protocol communication** (STDIO child processes + Streamable HTTP server) and real FastAPI `TestClient` orchestration.
- `tests/test_github_tools.py` (5 tests): Mocked external GitHub REST API responses via `httpx.MockTransport` plus in-process `create_github_server()` surface check.
- `tests/test_code_tools.py` (5 tests): Real local git workspace cloning, search, file reading, Python AST + Ruff + Bandit analysis, patching, and `git diff`; `run_tests` tested with Docker unavailable and missing sandbox image (`disabled`) plus Docker CLI hardening verification.
- `tests/test_agent.py` (5 tests): Schema adaptation, tool registry routing, iteration budget enforcement, repeated-call guard, and verified source-reference grounding.
- `tests/test_security.py` (24 tests): Read-only blocking, missing `approval_id`, replay prevention, argument tampering, expiration, session-binding mismatch, least-privilege child env isolation, URL/path traversal rejection, unsafe command rejection, prompt-injection containment, and secret redaction.

---

## 2. Code Coverage Results

| Module | Statements | Missed | Coverage |
|---|---|---|---|
| `app/models.py` | 101 | 0 | **100%** |
| `app/config.py` | 62 | 1 | **98%** |
| `mcp_client/tool_registry.py` | 34 | 1 | **97%** |
| `mcp_client/schema_adapter.py` | 24 | 1 | **96%** |
| `app/tracing.py` | 35 | 2 | **94%** |
| `mcp_client/server_manager.py` | 105 | 7 | **93%** |
| `app/approval.py` | 88 | 8 | **91%** |
| `mcp_client/client.py` | 164 | 17 | **90%** |
| `security/permissions.py` | 30 | 3 | **90%** |
| `app/agent.py` | 159 | 19 | **88%** |
| `mcp_servers/code_server/resources.py` | 13 | 2 | **85%** |
| `app/storage.py` | 118 | 23 | **81%** |
| `security/validation.py` | 102 | 19 | **81%** |
| `app/api.py` | 157 | 38 | **76%** |
| `mcp_servers/code_server/workspace.py` | 243 | 59 | **76%** |
| `app/llm_provider.py` | 238 | 63 | **74%** |
| **Total (measured packages)** | **2245** | **511** | **77%** |

*(Note: `mcp_servers/github_server/*.py` executes inside separate STDIO child processes during integration tests, so its subprocess lines are not aggregated into the parent process coverage trace.)*

---

## 3. AI Evaluation Summary (Deterministic Mock Agent over Real MCP)

See [../evaluation/EVALUATION_REPORT.md](../evaluation/EVALUATION_REPORT.md) for the full 15-scenario breakdown:
- **Tool Selection Precision / Recall / F1:** `80.6%` / `100.0%` / `87.8%`
- **Tool Execution Success Rate:** `100.0%`
- **Task Completion Rate:** `100.0%` (15/15)
- **Source Reference Validity:** `100.0%`
- **Approval Compliance Rate:** `100.0%`
- **PR Finding Precision / Recall:** `0.834` / `1.000`
- **Average Latency:** `160.45 ms`

> **Important Distinction:** These evaluation metrics reflect the deterministic `MockLLMProvider` running over **real MCP STDIO sessions**, not live commercial LLM reasoning benchmarks.

---

## 4. Verification Scope & Unverified Live Integrations

- **Live Gemini (Read-Only):** Verified interactively against public repo `octocat/Hello-World` using `gemini-3.5-flash-lite` (4 MCP tool calls across `github` and `code` servers), though not included in the offline automated evaluation run.
- **Live Authenticated GitHub Writes (`post_pr_comment`):** Not verified live (no `GITHUB_TOKEN` configured; verified via mocked HTTPX transport and demo fixtures).
- **Live Docker Container Execution:** Docker CLI is present on the host, while the Docker daemon was not running during testing (`disabled` fallback and hardened `build_docker_command` arguments were verified instead).

---

See also: [README.md](../README.md) | [EVALUATION_REPORT.md](../evaluation/EVALUATION_REPORT.md) | [SECURITY.md](SECURITY.md)
