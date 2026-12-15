# GitPilot System Architecture

GitPilot is an intermediate-complexity, modular MCP-based agentic AI assistant built with **FastAPI**, **Streamlit**, **Google GenAI SDK**, and the **Official MCP Python SDK (`mcp==2.3.0`)**.

All repository intelligence, pull request inspection, static analysis, patching, and test execution flow strictly through the **Model Context Protocol (MCP)**—neither the Streamlit UI nor the FastAPI agent bypasses MCP to touch GitHub or local workspaces directly.

## 1. Overall System Architecture

```mermaid
flowchart TD
    User["Developer / User"] --> UI["Streamlit Frontend (frontend/streamlit_app.py)"]
    UI -->|HTTPX REST API| API["FastAPI Backend & MCP Host (app/api.py)"]
    API --> Agent["AI Agent Loop (app/agent.py)"]
    Agent --> LLM["LLM Provider: Gemini or Deterministic Mock (app/llm_provider.py)"]
    Agent --> Approval["Approval Manager (app/approval.py)"]
    Agent --> SQLite[("SQLite Store: gitpilot.db")]
    Agent --> HostMgr["MCP Server Manager & Tool Registry (mcp_client/server_manager.py)"]
    HostMgr -->|ClientSession 1: STDIO / Streamable HTTP| GH["GitHub MCP Server (mcp_servers/github_server/server.py)"]
    HostMgr -->|ClientSession 2: STDIO / Streamable HTTP| Code["Code Intelligence MCP Server (mcp_servers/code_server/server.py)"]
    GH --> GHAPI["GitHub REST API / Demo Fixtures"]
    Code --> WS["Isolated Local Workspaces (AST / Ruff / Bandit / Git / Docker)"]
    GH -.->|Shared Approval Boundary| SQLite
    Code -.->|Shared Approval Boundary| SQLite
```

## 2. MCP Client-Server Communication

GitPilot uses `mcp.ClientSession` over **STDIO** by default (`mcp_config.json`) and also supports **Streamable HTTP** (`127.0.0.1:8001/mcp` and `127.0.0.1:8002/mcp`).

```mermaid
sequenceDiagram
    participant Host as MCPServerManager (Host)
    participant C1 as ClientSession (github)
    participant S1 as GitHub MCPServer (STDIO)
    participant C2 as ClientSession (code)
    participant S2 as Code MCPServer (STDIO)

    Host->>C1: Spawn subprocess & open stdio_client
    C1->>S1: JSON-RPC initialize
    S1-->>C1: InitializeResult (capabilities, server_info)
    C1->>S1: notifications/initialized
    C1->>S1: tools/list, resources/list, resources/templates/list, prompts/list
    S1-->>C1: 10 tools, 2 resources/templates, 4 prompts

    Host->>C2: Spawn subprocess & open stdio_client
    C2->>S2: JSON-RPC initialize
    S2-->>C2: InitializeResult (capabilities, server_info)
    C2->>S2: notifications/initialized
    C2->>S2: tools/list, resources/list, resources/templates/list, prompts/list
    S2-->>C2: 7 tools, 2 resources/templates, 1 prompt

    Host->>Host: Register 17 namespaced tools (github__*, code__*)
```

## 3. Agent Tool-Calling Execution Loop

```mermaid
flowchart TD
    Q["User Natural Language Query"] --> Load["Load RepoContext & Conversation History"]
    Load --> Disc["Discover MCP Tools from ToolRegistry"]
    Disc --> Adapt["Convert JSON Schemas -> Gemini FunctionDeclarations (strip approval_id)"]
    Adapt --> LLM["Call LLM Provider (Gemini or Mock)"]
    LLM --> CheckTC{"Tool Calls Returned?"}
    CheckTC -- No --> Final["Redact Secrets, Extract Refs, Save Trace & Reply"]
    CheckTC -- Yes --> Guard{"Iteration/Call Budget & Duplicate Check"}
    Guard --> Sens{"Sensitive Write Tool?"}
    Sens -- Yes --> RO{"READ_ONLY_MODE?"}
    RO -- Yes --> Block["Block & Return Policy Error to LLM"]
    RO -- No --> Stage["Stage PendingApproval with SHA-256 Fingerprint & Pause"]
    Sens -- No --> Exec["Execute via MCPServerManager.call_tool()"]
    Exec --> Trace["Record ExecutionTraceStep (server, args, ms, status)"]
    Block --> LLM
    Trace --> LLM
```

## 4. Pull Request Review Workflow

```mermaid
sequenceDiagram
    participant U as Developer
    participant A as GitPilotAgent
    participant G as GitHub MCP Server
    participant AP as ApprovalManager

    U->>A: "Review PR #5 and identify bugs, security issues, and missing tests"
    A->>G: tools/call get_pr_details(owner, repo, 5)
    G-->>A: PR metadata, branches, CI & review status
    A->>G: tools/call get_pr_diff(owner, repo, 5)
    G-->>A: Changed files & unified patches (with truncation flag)
    A->>G: tools/call get_file_content(owner, repo, changed_files)
    G-->>A: Source context (secrets redacted)
    A-->>U: Structured review grouped by severity + Execution Trace
    opt User requests publishing PR comment
        U->>A: "Publish review comment on PR #5"
        A->>AP: Create PendingApproval (preview + fingerprint)
        AP-->>U: Pause & display comment in Approval Panel
        U->>AP: Click Approve (with READ_ONLY_MODE=false)
        AP->>G: tools/call post_pr_comment(..., approval_id)
        G-->>AP: Verify & consume approval atomically -> Post comment
    end
```

## 5. Human-in-the-Loop Approval Workflow

```mermaid
stateDiagram-v2
    [*] --> Pending: Agent stages write tool (SHA-256 fingerprint)
    Pending --> Approved: User clicks Approve
    Pending --> Rejected: User clicks Reject
    Pending --> Cancelled: User cancels
    Pending --> Expired: TTL elapsed before decision
    Approved --> Consumed: MCP server verifies READ_ONLY_MODE=false,\nfingerprint match, and consumes atomically
    Consumed --> [*]: Write executed (replay blocked)
    Rejected --> [*]
    Cancelled --> [*]
    Expired --> [*]
```

---

See also: [README.md](../README.md) | [MCP_CONCEPTS.md](MCP_CONCEPTS.md) | [TOOLS_REFERENCE.md](TOOLS_REFERENCE.md) | [SECURITY.md](SECURITY.md)
