# MCP Concepts in GitPilot

This document explains the Model Context Protocol (MCP) concepts demonstrated in GitPilot, mapping each concept directly to actual implementation files and clearly distinguishing **implemented capabilities** from **concepts documented for architectural completeness**.

---

## 1. What Is MCP and Why Is It Required?

**Model Context Protocol (MCP)** is an open, standardized JSON-RPC 2.0 protocol for connecting AI applications (Hosts/Clients) to external data sources, tools, and reusable prompt templates (Servers).

Without MCP, every AI app writes custom, brittle one-off glue code for GitHub, local Git, linters, and databases. With MCP:
- Tools, resources, and prompts are **self-describing** and **dynamically discovered** at runtime.
- Any compliant MCP client (GitPilot or **MCP Inspector**) can connect to GitPilot's servers without code changes.
- Security boundaries (like `READ_ONLY_MODE` and server-side approval verification) live inside the MCP server itself rather than trusting the LLM.

---

## 2. Host vs. Client vs. Server

| Role | Responsibility | GitPilot Implementation |
|---|---|---|
| **MCP Host** | Top-level AI application managing user interaction, LLM orchestration, security policies, and multiple client sessions | `app/api.py` (`create_app`) & `mcp_client/server_manager.py` (`MCPServerManager`) |
| **MCP Client** | Protocol endpoint maintaining a 1:1 stateful `ClientSession` with one MCP server (`initialize`, `tools/call`, etc.) | `mcp_client/client.py` (`MCPServerConnection` wrapping `mcp.ClientSession`) |
| **MCP Server** | Independent process exposing domain tools, resources, and prompts over JSON-RPC | `mcp_servers/github_server/server.py` (`gitpilot-github`) and `mcp_servers/code_server/server.py` (`gitpilot-code`) |

---

## 3. Tools vs. Resources vs. Prompts

| Primitive | Control Model | Purpose | GitPilot Examples |
|---|---|---|---|
| **Tools** (`tools/list`, `tools/call`) | **Model-controlled** (LLM decides when to invoke) | Executable actions with JSON Schema inputs (fetch PR diff, run Ruff/Bandit, apply patch) | 17 tools (`github__get_pr_diff`, `code__analyze_code`, etc.) |
| **Resources & Templates** (`resources/list`, `resources/templates/list`, `resources/read`) | **Application/User-controlled** (read on demand by URI) | Read-only structured context or policy documents | `github://help`, `repo://{owner}/{repo}/readme`, `code://workspace-policy`, `workspace://{workspace_id}/summary` |
| **Prompts** (`prompts/list`, `prompts/get`) | **User-controlled** (selected in UI or workflow) | Parameterized instruction templates guiding complex tasks | `explain_repository`, `review_pull_request`, `investigate_issue`, `investigate_ci_failure`, `plan_code_fix` |

### Resource Templates
A **Resource Template** uses RFC 6570 URI parameters (`repo://{owner}/{repo}/readme`, `workspace://{workspace_id}/summary`) so clients can dynamically resolve concrete resources via `resources/read` without enumerating every possible repository or workspace upfront. See `mcp_servers/github_server/resources.py` and `mcp_servers/code_server/resources.py`.

---

## 4. Protocol Lifecycle, Capability Negotiation & JSON-RPC

1. **JSON-RPC 2.0 Transport**: Every message between `MCPServerConnection` and `MCPServer` is a structured JSON-RPC request, response, or notification.
2. **Initialization (`initialize` -> `notifications/initialized`)**: In `MCPServerConnection._run_lifecycle()` (`mcp_client/client.py`), `session.initialize()` negotiates protocol version (e.g. `2025-11-25`) and exchanges `ClientCapabilities` and `ServerCapabilities`.
3. **Capability Negotiation**: `InitializeResult.capabilities` declares whether the server supports `tools`, `resources`, and `prompts`. The Streamlit **MCP Explorer** displays the exact negotiated capabilities via `GET /api/mcp/status`.
4. **Dynamic Discovery**: `MCPServerManager.connect_all()` calls `list_tools()` on each connected server and registers namespaced tools (`{server_name}__{tool_name}`) in `ToolRegistry` (`mcp_client/tool_registry.py`), then `schema_adapter.py` converts their JSON Schemas into Gemini `FunctionDeclaration` objects.
5. **MCP Error Handling**: Tool validation failures, missing resources, and server-side permission blocks raise errors that FastMCP/MCPServer converts into `CallToolResult(is_error=True)` and `MCPServerConnection.call_tool()` surfaces as `MCPToolExecutionError`.

---

## 5. Transports: STDIO vs. Streamable HTTP

- **STDIO (Default in GitPilot)**: The host spawns each server as a local child process (`python -m mcp_servers.github_server.server`) and exchanges newline-delimited JSON-RPC over `stdin`/`stdout`. Configured in `mcp_config.json` and `MCPServerConnection._run_lifecycle()`.
- **Streamable HTTP**: Modern MCP HTTP transport replacing deprecated standalone SSE. Each server exposes an ASGI `/mcp` endpoint (`server.run(transport="streamable-http", host="127.0.0.1", port=...)`) and `MCPServerConnection` connects via `mcp.client.streamable_http.streamable_http_client`. Verified in `tests/test_mcp.py::test_streamable_http_transport_smoke`.

---

## 6. MCP vs. REST API vs. LLM Function Calling vs. RAG

- **MCP vs. REST API**: REST APIs require per-service client SDKs, custom auth wiring, and static endpoint knowledge. MCP standardizes discovery (`tools/list`, `resources/list`, `prompts/list`), schemas, and transport across heterogeneous servers.
- **MCP vs. LLM Function Calling**: Function calling is the LLM vendor's mechanism (`google.genai.types.FunctionDeclaration`) for asking the host to run a function. MCP is the **execution & integration protocol** behind those declarations—`mcp_client/schema_adapter.py` bridges MCP tool schemas to Gemini function declarations.
- **MCP vs. RAG**: RAG embeds static chunks into a vector store for semantic retrieval. MCP provides **live, structured tool & resource access** (exact git diffs, AST/Ruff/Bandit outputs, real-time issue comments, sandboxed test runs) without stale index drift.

---

## 7. Capabilities Documented for Learning (Not Required in Core Scope)

To keep the core runtime focused and deterministic, the following advanced MCP capabilities are **documented here conceptually rather than implemented** in runtime code:

1. **Sampling (`sampling/createMessage`)**: Allows an MCP *server* to request an LLM completion *from the host/client* (server -> client -> LLM) when a server needs reasoning mid-tool without holding its own API keys. GitPilot keeps LLM orchestration centralized in `app/agent.py`.
2. **Elicitation (`elicitation/create`)**: Allows an MCP server to pause a tool call and ask the user for missing structured input (e.g., an interactive form) through the client UI. GitPilot instead handles sensitive approvals explicitly via `app/approval.py` and the Streamlit Approval Panel.
3. **Roots (`roots/list`)**: Allows an MCP client to advertise approved filesystem root URIs (`file://...`) to servers so servers scope filesystem operations. GitPilot enforces workspace isolation deterministically via `WORKSPACE_ROOT` and `security/validation.py::resolve_safe_path()`.

*(SDK Note: GitPilot targets `mcp==2.3.0`, where the v1 `FastMCP` class was officially renamed to `mcp.server.mcpserver.MCPServer`.)*

---

See also: [README.md](../README.md) | [ARCHITECTURE.md](ARCHITECTURE.md) | [TOOLS_REFERENCE.md](TOOLS_REFERENCE.md) | [SECURITY.md](SECURITY.md)
