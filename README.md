# GitPilot — MCP-Based AI Assistant for GitHub & Code Intelligence

GitPilot is a modular, security-first engineering assistant built on the **Model Context Protocol (MCP)**. It connects a **Streamlit** UI and **FastAPI** MCP Host to two independent MCP servers—a **GitHub MCP Server** (`gitpilot-github`) and a **Code Intelligence MCP Server** (`gitpilot-code`)—to inspect repositories, review pull requests, investigate issues and CI failures, analyze code statically, and apply human-approved local fixes.

GitPilot runs in **Mock Mode by default** (`LLM_PROVIDER=mock`, `MOCK_MODE=true`), allowing reviewers to install and run the full end-to-end system over **real MCP STDIO sessions** without any external API keys.

---

## Key Features

- **Repository Intelligence & Q&A:** Grounded explanations of repository structure and source files using verified MCP tool outputs.
- **Pull Request Review:** Structured inspection of PR metadata, diffs (with explicit truncation flags), severity-grouped findings, and missing test suggestions.
- **Issue & CI Failure Investigation:** Root-cause analysis for GitHub issues and failed GitHub Actions logs while treating external text as untrusted data.
- **Controlled Local Fixes:** Isolated repository cloning, Python `ast`/`ruff`/`bandit` static analysis, unified diff previews, human-in-the-loop approval gates, and Docker-sandboxed test execution.
- **MCP Explorer & Tool Playground:** Live view of negotiated server capabilities, schemas for all 17 tools, direct read-only tool invocation over `ClientSession`, plus interactive Resource and Prompt inspection.
- **Transparent Execution & Audit:** Real-time execution traces (server, sanitized arguments, latency, approval status) and SQLite-persisted session history and audit logs.

---

## Technology Stack

| Layer | Technologies |
|---|---|
| **Protocol & SDK** | Official MCP Python SDK `mcp==2.3.0` (`MCPServer`, `ClientSession`), JSON-RPC 2.0 |
| **Transports** | **STDIO** (default) and **Streamable HTTP** (`127.0.0.1:8001/mcp`, `8002/mcp`) |
| **Backend / MCP Host** | Python 3.11+, FastAPI, Uvicorn, Pydantic v2, `pydantic-settings`, SQLite |
| **Frontend** | Streamlit, HTTPX |
| **LLM Providers** | Deterministic `MockLLMProvider` (default, offline) + `GeminiProvider` (`google-genai`) |
| **Code Analysis & Git** | Python `ast`, `ruff`, `bandit`, controlled `git` subprocesses |
| **Test Sandbox** | Hardened Docker runner ([Dockerfile.sandbox](Dockerfile.sandbox): `--network none`, `--cap-drop=ALL`, `--read-only`) |

---

## Architecture

All GitHub and local workspace operations flow exclusively through MCP—neither the Streamlit UI nor the FastAPI agent bypasses `MCPServerManager` to touch external APIs or cloned repositories directly.

```mermaid
flowchart TD
    User["Reviewer / Developer"] --> UI["Streamlit Frontend (frontend/streamlit_app.py)"]
    UI -->|HTTPX REST API| API["FastAPI Backend & MCP Host (app/api.py)"]
    API --> Agent["Tool-Calling Agent Loop (app/agent.py)"]
    Agent --> LLM["LLM Provider: Mock or Gemini (app/llm_provider.py)"]
    Agent --> Approval["Approval Manager (app/approval.py)"]
    Agent --> DB[("SQLite Store: gitpilot.db")]
    Agent --> Mgr["MCPServerManager & ToolRegistry (mcp_client/)"]
    Mgr -->|ClientSession 1: STDIO / Streamable HTTP| GH["GitHub MCP Server: 10 tools"]
    Mgr -->|ClientSession 2: STDIO / Streamable HTTP| Code["Code Intelligence MCP Server: 7 tools"]
    GH --> GHAPI["GitHub REST API / Demo Fixtures"]
    Code --> WS["Isolated Workspaces (AST / Ruff / Bandit / Git / Docker)"]
    GH -.->|Shared Approval Boundary| DB
    Code -.->|Shared Approval Boundary| DB
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for sequence diagrams of the MCP handshake, agent loop, PR review flow, and approval state machine.

---

## MCP Concepts Implemented

- **MCP Host (`app/api.py`, `mcp_client/server_manager.py`):** Manages server lifecycles, discovers capabilities dynamically, enforces read-only/approval policies, and hosts the agent loop.
- **MCP Clients (`mcp_client/client.py`):** Maintain independent 1:1 `ClientSession` instances over **STDIO** or **Streamable HTTP** with least-privilege child process environments.
- **MCP Servers (`mcp_servers/github_server/`, `mcp_servers/code_server/`):** Standalone `MCPServer` processes that validate inputs and enforce approval boundaries independently of the host.
- **Implemented vs. Documented-Only Capabilities:** Tools (`17`), Resources & Resource Templates (`2 + 2`), Prompts (`5`), STDIO, and Streamable HTTP are implemented and verified. **Sampling**, **Elicitation**, and **Roots** are documented conceptually in [docs/MCP_CONCEPTS.md](docs/MCP_CONCEPTS.md) rather than implemented in runtime code.

---

## MCP Primitives Inventory

### 17 MCP Tools

Tools are dynamically registered in `ToolRegistry` as `<server>__<tool_name>` (10 GitHub + 7 Code Intelligence). See [docs/TOOLS_REFERENCE.md](docs/TOOLS_REFERENCE.md) for argument schemas and return payloads.

| Server | Category | Tools |
|---|---|---|
| `github` (10) | Repository | `github__get_repository_info`, `github__get_repository_tree`, `github__get_file_content` |
| `github` (10) | Pull Requests | `github__list_pull_requests`, `github__get_pr_details`, `github__get_pr_diff` |
| `github` (10) | Issues & CI | `github__list_issues` *(excludes PRs)*, `github__get_issue_details`, `github__get_failed_workflow` |
| `github` (10) | Controlled Write | `github__post_pr_comment` *(requires `READ_ONLY_MODE=false`, `GITHUB_TOKEN`, and `approval_id`)* |
| `code` (7) | Workspaces | `code__clone_repository`, `code__search_codebase`, `code__read_workspace_file`, `code__get_git_diff` |
| `code` (7) | Static Analysis | `code__analyze_code` *(Python `ast` + `ruff` + `bandit`)* |
| `code` (7) | Controlled Write & Test | `code__apply_code_patch` *(approval-gated)*, `code__run_tests` *(Docker-isolated)* |

### 4 Resources & Resource Templates

| Server | URI / Template | Kind | Purpose |
|---|---|---|---|
| `github` | `github://help` | Static Resource | Server capabilities, tools list, and security notes |
| `github` | `repo://{owner}/{repo}/readme` | Resource Template | Live README retrieval for a repository |
| `code` | `code://workspace-policy` | Static Resource | Workspace isolation, approval, and sandbox policies |
| `code` | `workspace://{workspace_id}/summary` | Resource Template | File inventory and local git diff status for a workspace |

### 5 Prompts

| Server | Prompt Name | Arguments | Purpose |
|---|---|---|---|
| `github` | `explain_repository` | `owner`, `repo`, `focus` | Grounded repository walkthrough |
| `github` | `review_pull_request` | `owner`, `repo`, `pr_number` | Evidence-based PR security and quality review |
| `github` | `investigate_issue` | `owner`, `repo`, `issue_number` | Root-cause analysis and fix planning for an issue |
| `github` | `investigate_ci_failure` | `owner`, `repo`, `run_id` | Safe diagnosis of failed GitHub Actions logs |
| `code` | `plan_code_fix` | `workspace_id`, `issue_summary`, `target_files` | Workspace search, static analysis, and minimal patch plan |

---

## Installation

**Prerequisites:** Python 3.11+ and `git` on `PATH` (optional: Docker for sandboxed `code__run_tests`, Node.js/`npx` for MCP Inspector).

**Windows (PowerShell):**
```powershell
git clone <your-repo-url>
cd GitPilot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

**Linux / macOS (Bash):**
```bash
git clone <your-repo-url>
cd GitPilot
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

*(Use `pip install -r requirements.txt` if you do not need `pytest` tooling.)*

**Optional Docker Test Sandbox Image:**
```bash
docker build -f Dockerfile.sandbox -t gitpilot-sandbox:latest .
```

---

## Configuration (Mock Default & Optional Live Mode)

### Default Mock Mode (Zero API Keys Required)

[.env.example](.env.example) is configured for immediate offline evaluation:

```env
LLM_PROVIDER=mock
MOCK_MODE=true
READ_ONLY_MODE=true
REQUIRE_WRITE_APPROVAL=true
MCP_TRANSPORT=stdio
GOOGLE_API_KEY=
GITHUB_TOKEN=
```

In this mode, `MockLLMProvider` drives real MCP STDIO sessions against the built-in offline sample repository (`demo/sample_repository/`, **TaskFlow Lite**) and fixtures (`demo/fixtures/`).

### Optional Live Gemini & GitHub Mode

Edit `.env` and restart `python -m app.main`:

```env
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.5-flash-lite
GOOGLE_API_KEY=<your_google_ai_studio_key>
GITHUB_TOKEN=<your_fine_grained_github_pat>
MOCK_MODE=false
```

> **Data Disclosure Notice:** When `LLM_PROVIDER=gemini`, retrieved repository excerpts, diffs, and tool outputs are sent to the configured Gemini model. API credentials are never transmitted to the LLM or child `code` MCP processes.

---

## Startup Instructions

### 1. Optional Pre-Flight Smoke Test
```bash
python scripts/smoke_test.py
```
Expected output: `GitPilot MCP Smoke Test PASSED` with `['github', 'code']`, `17` tools, `2 + 2` resources/templates, and `5` prompts.

### 2. Start Backend & Frontend

**Terminal 1 — FastAPI Backend & MCP Host (`http://127.0.0.1:8000`):**
```bash
python -m app.main
```
Wait for `Uvicorn running on http://127.0.0.1:8000` and verify `http://127.0.0.1:8000/ready` returns `"ready": true` and `"discovered_tools": 17` (OpenAPI docs at `http://127.0.0.1:8000/docs`).

**Terminal 2 — Streamlit Frontend (`http://localhost:8501`):**
```bash
streamlit run frontend/streamlit_app.py
```
Open **http://localhost:8501** in your browser.

### 3. Optional Standalone MCP Server & Inspector Usage

```bash
# Inspect either server directly via official MCP Inspector
npx @modelcontextprotocol/inspector python -m mcp_servers.github_server.server
npx @modelcontextprotocol/inspector python -m mcp_servers.code_server.server

# Run over Streamable HTTP (127.0.0.1 only)
python -m mcp_servers.github_server.server --transport streamable-http --host 127.0.0.1 --port 8001
python -m mcp_servers.code_server.server --transport streamable-http --host 127.0.0.1 --port 8002
```

---

## Example Queries

Connect `https://github.com/gitpilot-demo/sample-app` (branch `main`) in the sidebar (or send a query directly in Mock Mode, which binds the demo repository automatically):

1. `Explain this repository and where authentication is implemented.`
2. `Review PR #5 and identify bugs, security issues and missing test cases.`
3. `Investigate issue #12 and explain how to fix it.`
4. `Why did the latest GitHub Actions workflow fail?`
5. *(Toggle **Read-Only Mode** OFF in the sidebar)* `Fix the validation bug mentioned in issue #12 and run the required tests.` — pauses at `code__apply_code_patch` with a unified diff preview for **Approve & Execute**.

You can also run read-only MCP tools directly without the LLM in **MCP Explorer → Read-Only Tool Playground**.

---

## Screenshots

| Main Dashboard (Mock Mode) | PR Review & MCP Execution Trace |
|---|---|
| ![Dashboard](docs/images/dashboard.png) | ![PR Review Trace](docs/images/pr_review_trace.png) |

| MCP Explorer & Negotiated Capabilities | Read-Only Tool Playground |
|---|---|
| ![MCP Explorer](docs/images/mcp_explorer.png) | ![Tool Playground](docs/images/tool_playground.png) |

| Human-in-the-Loop Patch Approval |
|---|
| ![Approval Workflow](docs/images/approval_workflow.png) |

---

## Testing, Security Scan & Evaluation

```bash
# 1. Lint & static security scan
ruff check app mcp_client mcp_servers security frontend evaluation tests scripts
bandit -r app mcp_client mcp_servers security -ll -q

# 2. MCP protocol smoke test
python scripts/smoke_test.py

# 3. Full test suite with coverage
python -m pytest tests/ -v --cov=app --cov=mcp_client --cov=security --cov=mcp_servers --cov-report=term-missing

# 4. 15-scenario deterministic mock evaluation over real MCP STDIO
python -m evaluation.evaluate
```

**Observed Offline Verification Results:**
- **Tests:** `48 passed, 0 failed` (`77%` measured coverage across `app`, `mcp_client`, `security`, and `mcp_servers`).
- **Lint & SAST:** `0` Ruff errors; `0` Bandit High/Medium findings.
- **Evaluation (`MockLLMProvider` over real MCP STDIO):** `15/15` scenarios completed (`100.0%` tool recall, `87.8%` tool F1, `100.0%` approval compliance, `100.0%` source reference validity).

See [docs/TEST_REPORT.md](docs/TEST_REPORT.md) and [evaluation/EVALUATION_REPORT.md](evaluation/EVALUATION_REPORT.md) for full details and live-integration scope.

---

## Security

- **Read-Only by Default:** `READ_ONLY_MODE=true` blocks `github__post_pr_comment` and `code__apply_code_patch` at both the agent and MCP server boundaries.
- **Single-Use Fingerprinted Approvals:** Write calls stage a `PendingApproval` in SQLite with a canonical SHA-256 `payload_fingerprint`, `600s` TTL, optional `session_id` binding, and atomic `approved -> consumed` transition to prevent tampering and replay.
- **Least-Privilege Subprocess Isolation:** STDIO MCP servers inherit an allowlisted environment (`code` never receives `GITHUB_TOKEN` or `GOOGLE_API_KEY`; `github` never receives `WORKSPACE_ROOT` or `GOOGLE_API_KEY`).
- **Input & Path Validation:** Restricts clone targets to `https://github.com/<owner>/<repo>`, blocks `..`/absolute/null-byte/symlink escapes and `.git` edits, and scrubs token patterns (`ghp_`, `github_pat_`, `AIza`, Bearer tokens) via `redact_secrets`.
- **Docker Test Isolation:** `code__run_tests` executes allowlisted `pytest`/`unittest` commands inside Docker (`--network none`, `--cap-drop=ALL`, `--read-only`, resource limits) and safely returns `status: "disabled"` if Docker or the sandbox image is unavailable.

See [docs/SECURITY.md](docs/SECURITY.md) for the complete security boundary reference.

---

## Known Limitations

- **Patch Scope:** `code__apply_code_patch` performs targeted single-file snippet replacement rather than multi-file atomic transactions.
- **Local-Only Git Changes:** Workspace modifications stay local; remote commits, branch pushes, and PR creation are not implemented.
- **Docker Requirement for Live Tests:** `code__run_tests` requires a running Docker daemon and built `gitpilot-sandbox:latest` image (returns `status: "disabled"` otherwise).
- **MCP Scope:** Sampling, Elicitation, and Roots are documented conceptually in [docs/MCP_CONCEPTS.md](docs/MCP_CONCEPTS.md) rather than implemented in runtime code.

---

## Project Structure

```text
GitPilot/
├── app/                     # FastAPI MCP host, agent loop, LLM providers, approvals, SQLite store
├── mcp_client/              # ClientSession lifecycle, ServerManager, ToolRegistry, SchemaAdapter
├── mcp_servers/
│   ├── github_server/       # 10 GitHub MCP tools, 2 resources/templates, 4 prompts
│   └── code_server/         # 7 Code Intelligence MCP tools, 2 resources/templates, 1 prompt
├── security/                # Input/path validation, write permissions, Docker sandbox runner
├── frontend/                # Streamlit UI (Chat & Workflows, MCP Explorer, Approvals & Audit)
├── demo/                    # Offline sample repository (TaskFlow Lite) and GitHub/CI fixtures
├── evaluation/              # 15-scenario evaluation suite and generated reports
├── scripts/                 # Offline MCP protocol smoke test (smoke_test.py)
├── tests/                   # Unit, MCP protocol, security, and end-to-end tests (48 tests)
├── docs/                    # Architecture, MCP concepts, tools, security, demo, test & troubleshooting docs
├── workspaces/              # Isolated local workspace clones (gitignored, .gitkeep preserved)
├── .github/workflows/ci.yml # GitHub Actions CI workflow (Python 3.11 & 3.12)
├── Dockerfile.sandbox       # Hardened Docker test-runner image
├── mcp_config.json          # STDIO / Streamable HTTP MCP server registry
└── .env.example             # Default offline/mock environment template
```

---

## Documentation Index

- [Architecture & Sequence Diagrams](docs/ARCHITECTURE.md)
- [MCP Concepts & Implementation Mapping](docs/MCP_CONCEPTS.md)
- [17 MCP Tools Reference](docs/TOOLS_REFERENCE.md)
- [Security Model & Boundaries](docs/SECURITY.md)
- [Demo Walkthrough Guide](docs/DEMO_GUIDE.md)
- [Test & Verification Report](docs/TEST_REPORT.md)
- [Evaluation Report](evaluation/EVALUATION_REPORT.md)
- [Troubleshooting Guide](docs/TROUBLESHOOTING.md)
