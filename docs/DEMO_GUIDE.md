# GitPilot Walkthrough & Demonstration Guide

This guide walks step-by-step through GitPilot's core workflows using the built-in offline **Mock Mode** (requiring zero API keys) or optional live Gemini mode.

---

## Setup

After completing [installation](../README.md#installation) (keeping `MOCK_MODE=true` and `LLM_PROVIDER=mock` in `.env` for offline demo, or setting `GOOGLE_API_KEY` + `LLM_PROVIDER=gemini` for live Gemini mode):

1. Start the FastAPI MCP Host backend (Terminal 1):
   ```powershell
   python -m app.main
   ```
   Verify readiness at `http://127.0.0.1:8000/ready` (or Swagger UI at `http://127.0.0.1:8000/docs`).
2. Start the Streamlit frontend (Terminal 2):
   ```powershell
   streamlit run frontend/streamlit_app.py
   ```

---

## Interactive Workflow Walkthrough

### Step 1: Application Startup & Sidebar Overview
- Show the **Streamlit UI** sidebar:
  - Note `MOCK MODE ACTIVE` badge (deterministic mock LLM calling **real** MCP servers) or switch to `gemini` if API key is configured.
  - Note **Read-Only Mode** is ON by default (`READ_ONLY_MODE=true`).
  - Point out **MCP Server Status**: `github` (10 tools, 1+1 resources, 4 prompts) and `code` (7 tools, 1+1 resources, 1 prompt), both connected over **STDIO**.

![Main Dashboard](images/dashboard.png)

### Step 2: Repository Connection
- Enter `https://github.com/gitpilot-demo/sample-app` and branch `main`.
- Click **Connect Repository** -> backend invokes `github__get_repository_info` via MCP and binds context to the session.

### Step 3: Two Independent MCP Servers, Tool Discovery & Tool Playground
- Open the **MCP Explorer** tab.
- Expand **Connected MCP Servers & Negotiated Capabilities** (`protocol_version`, `tools`, `resources`, `prompts`) and click **Refresh Capabilities** to trigger dynamic re-discovery.
- Scroll **Discovered MCP Tools**: show all **17 tools** (`github__*` and `code__*`) and expand one JSON `input_schema`. Explain that `approval_id` is stripped by `mcp_client/schema_adapter.py` before sending declarations to the LLM.
- In **🧪 Read-Only Tool Playground**, select `github__get_repository_info` and click **Execute Tool via MCP Client** to invoke a tool over `ClientSession` independently of the LLM (and note that write-gated tools are blocked there with `403`).

![MCP Explorer](images/mcp_explorer.png)

![Read-Only Tool Playground](images/tool_playground.png)

### Step 4: MCP Resource & Prompt Retrieval
- In **MCP Explorer**, read static resource `code://workspace-policy` via `resources/read`.
- Read resource template `repo://gitpilot-demo/sample-app/readme` via `resources/read` to show live README retrieval.
- Select prompt `review_pull_request` with `{"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": "5"}` and click **Retrieve Prompt** (`prompts/get`) to show how Prompts differ from Tools and Resources.

### Step 5: Workflow 1 — Repository Q&A
- Switch to **Chat & Workflows** tab.
- Click: *"Explain this repository and where authentication is implemented."*
- Highlight the verified file references (`README.md`, `src/taskflow/auth.py`) and expand **MCP Execution Trace** showing `github__get_repository_info` -> `github__get_repository_tree` -> `github__get_file_content` with timings.

### Step 6: Workflow 2 — Pull Request Review & Multiple Tool Calls
- Click: *"Review PR #5 and identify bugs, security issues and missing test cases."*
- Show the multi-step trace (`get_pr_details` -> `get_pr_diff` -> `get_file_content`).
- Show severity-grouped findings: SQL Injection (`build_user_lookup_query`), hardcoded `DEFAULT_SIGNING_SECRET`, unhandled `KeyError`, and missing API tests.

![PR Review & Execution Trace](images/pr_review_trace.png)

### Step 7: Workflows 3 & 4 — Issue & CI Failure Investigation
- Run *"Investigate issue #12 and explain how to fix it."* -> identifies `priority >= 1 or priority <= 5` bug in `src/taskflow/validator.py`.
- Run *"Why did the latest GitHub Actions workflow fail?"* -> inspects run `#1042` logs safely as untrusted data.

### Step 8: Human-in-the-Loop Approval & Controlled Fix
- First, demonstrate **Read-Only Mode protection**: with Read-Only ON, ask *"Review PR #5 and publish the review comment on the pull request."* -> show trace step `blocked`!
- Next, toggle **Read-Only Mode OFF** in the sidebar.
- Click *"Fix the validation bug mentioned in issue #12 and run the required tests."*
- Show the multi-server trace (`github__get_issue_details` -> `code__clone_repository` -> `code__search_codebase` -> `code__analyze_code` -> `code__read_workspace_file`), then pause at `code__apply_code_patch`!
- Inspect the **Approval Panel** unified diff (`or` -> `and`), click **Approve & Execute**, and show `status: consumed` and `"applied": true`.

![Human-in-the-Loop Approval Workflow](images/approval_workflow.png)

### Step 9: MCP Inspector Interoperability
- Open Terminal 3 and run MCP Inspector directly against either server (no GitPilot frontend required):
  ```powershell
  npx @modelcontextprotocol/inspector python -m mcp_servers.github_server.server
  ```
  or for the Code Intelligence server:
  ```powershell
  npx @modelcontextprotocol/inspector python -m mcp_servers.code_server.server
  ```
- In the Inspector UI:
  1. Click **Connect** (STDIO).
  2. Inspect **Tools** (10 on GitHub / 7 on Code), run `get_repository_info`.
  3. Inspect **Resources** & **Resource Templates**, read `github://help`.
  4. Inspect **Prompts**, retrieve `review_pull_request`.
  5. Attempt `post_pr_comment` without a valid `approval_id` -> demonstrate server-side rejection!

### Step 10: Test & Evaluation Results
- Show [TEST_REPORT.md](TEST_REPORT.md) and [EVALUATION_REPORT.md](../evaluation/EVALUATION_REPORT.md) generated from actual runs.
- Return to [README.md](../README.md) for the full project overview.
