"""GitPilot Streamlit User Interface."""

from __future__ import annotations

import importlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import streamlit as st

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

import frontend.api_client as _api_client_mod

importlib.reload(_api_client_mod)
GitPilotAPIClient = _api_client_mod.GitPilotAPIClient

st.set_page_config(
    page_title="GitPilot — MCP GitHub Assistant",
    page_icon="🧭",
    layout="wide",
)

API_BASE_URL = os.getenv("GITPILOT_API_URL", "http://127.0.0.1:8000")
client = GitPilotAPIClient(base_url=API_BASE_URL)

if "session_id" not in st.session_state:
    st.session_state["session_id"] = f"sess-{uuid.uuid4().hex[:8]}"
if "chat_turns" not in st.session_state:
    st.session_state["chat_turns"] = []
if "pending_prompt" not in st.session_state:
    st.session_state["pending_prompt"] = None

session_id: str = st.session_state["session_id"]

# ------------------------------------------------------------------
# Fetch live backend status safely
# ------------------------------------------------------------------
backend_error: str | None = None
runtime_settings: dict[str, Any] = {}
mcp_statuses: list[dict[str, Any]] = []
repo_ctx: dict[str, Any] | None = None

try:
    runtime_settings = client.get_settings()
    mcp_statuses = client.get_mcp_status()
    repo_ctx = client.get_repo_context(session_id)
except Exception as exc:
    backend_error = str(exc)

# ------------------------------------------------------------------
# Sidebar: Repository, Mode, Governance, and MCP Server Status
# ------------------------------------------------------------------
with st.sidebar:
    st.title("🧭 GitPilot")
    st.caption("MCP-Based Agentic GitHub Engineering Assistant")

    if backend_error:
        st.error(f"Backend unreachable at `{API_BASE_URL}`:\n{backend_error}")
        st.info("Start FastAPI with: `python -m app.main`")
    else:
        default_provider = runtime_settings.get("llm_provider", "mock")
        provider_choice = st.selectbox(
            "LLM Provider",
            options=["mock", "gemini"],
            index=0 if default_provider == "mock" else 1,
            help="Use 'mock' for deterministic offline MCP demonstrations without an API key.",
        )
        if provider_choice == "mock":
            st.warning("MOCK MODE ACTIVE — Deterministic mock LLM calling real MCP servers.")
        else:
            model_name = runtime_settings.get("llm_model", "gemini-3.5-flash-lite")
            has_key = runtime_settings.get("has_google_api_key", False)
            st.info(f"Gemini Mode (`{model_name}`) | API Key: {'Configured' if has_key else 'Missing'}")

        current_ro = bool(runtime_settings.get("read_only_mode", True))
        read_only_toggle = st.toggle(
            "Read-Only Mode",
            value=current_ro,
            help="Blocks sensitive write tools (PR comments & code patches) at the MCP server boundary.",
        )
        if read_only_toggle != current_ro:
            try:
                client.set_read_only_mode(read_only_toggle)
                st.rerun()
            except Exception as exc:
                st.error(f"Failed to update Read-Only Mode: {exc}")

        st.divider()
        st.subheader("Repository Connection")
        default_url = (repo_ctx or {}).get(
            "repo_url", "https://github.com/gitpilot-demo/sample-app"
        )
        default_branch = (repo_ctx or {}).get("branch", "main")
        repo_url_input = st.text_input("GitHub Repository URL", value=default_url)
        branch_input = st.text_input("Branch", value=default_branch)

        if st.button("Connect Repository", use_container_width=True):
            try:
                with st.spinner("Connecting via GitHub MCP Server..."):
                    ctx = client.connect_repo(session_id, repo_url_input, branch_input)
                    st.success(f"Connected: `{ctx['owner']}/{ctx['repo']}` (`{ctx['branch']}`)")
                    st.rerun()
            except Exception as exc:
                st.error(str(exc))

        if repo_ctx and repo_ctx.get("connected"):
            st.caption(
                f"Active: `{repo_ctx['owner']}/{repo_ctx['repo']}` @ `{repo_ctx['branch']}`"
            )
            if repo_ctx.get("workspace_id"):
                st.caption(f"Workspace: `{repo_ctx['workspace_id']}`")
        else:
            st.caption("Not connected yet (demo default activates on first query in Mock Mode).")

        st.divider()
        st.subheader("MCP Server Status")
        for s in mcp_statuses:
            badge = "🟢" if s["connected"] else "🔴"
            st.markdown(
                f"{badge} **{s['server_name']}** (`{s['transport']}`) — "
                f"{s['tools_count']} tools | {s['resources_count']}+{s['resource_templates_count']} res | {s['prompts_count']} prompts"
            )
            if s.get("error"):
                st.caption(f"Error: {s['error']}")

if backend_error:
    st.stop()


def render_execution_trace(trace: list[dict[str, Any]]) -> None:
    """Render an expandable MCP Execution Trace panel for a response."""
    if not trace:
        return
    with st.expander(f"🔍 MCP Execution Trace ({len(trace)} steps)", expanded=False):
        for step in trace:
            icon = "✅" if step.get("success") else "❌"
            approval = step.get("approval_status", "not_required")
            st.markdown(
                f"**{step['step_order']}. `{step['namespaced_tool']}`** "
                f"({icon} server=`{step['server_name']}`, {step['duration_ms']} ms, approval=`{approval}`)"
            )
            col1, col2 = st.columns(2)
            with col1:
                st.caption("Sanitized Arguments")
                st.json(step.get("arguments", {}))
            with col2:
                st.caption("Output Summary")
                st.code(step.get("output_summary", ""), language="text")
            if step.get("error_message"):
                st.error(step["error_message"])


def render_approval_card(approval: dict[str, Any], key_prefix: str) -> None:
    """Render human-in-the-loop approval preview and Approve/Reject actions."""
    st.markdown("---")
    st.subheader(f"🛡️ Human Approval Required: `{approval['approval_id']}`")
    st.caption(
        f"Tool: `{approval['namespaced_tool']}` | Target: `{approval['target_identity']}` | "
        f"Status: `{approval['status']}`"
    )
    st.markdown(approval.get("preview_text", ""))

    if approval.get("status") == "pending":
        c1, c2 = st.columns(2)
        with c1:
            if st.button("✅ Approve & Execute", key=f"{key_prefix}_approve", use_container_width=True):
                try:
                    updated = client.decide_approval(
                        approval["approval_id"],
                        "approve",
                        execute_immediately=True,
                        session_id=approval.get("session_id"),
                    )
                    st.success(f"Executed! Status: `{updated['status']}`")
                    if updated.get("execution_result"):
                        st.code(updated["execution_result"], language="json")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        with c2:
            if st.button("🚫 Reject", key=f"{key_prefix}_reject", use_container_width=True):
                try:
                    updated = client.decide_approval(
                        approval["approval_id"],
                        "reject",
                        execute_immediately=False,
                        session_id=approval.get("session_id"),
                    )
                    st.warning(f"Approval `{updated['approval_id']}` rejected.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
    elif approval.get("execution_result"):
        st.caption("Execution Result")
        st.code(approval["execution_result"], language="json")


# ------------------------------------------------------------------
# Main Workspace Tabs
# ------------------------------------------------------------------
tab_chat, tab_explorer, tab_approvals = st.tabs(
    ["💬 Chat & Workflows", "🔌 MCP Explorer", "🛡️ Approvals & Audit"]
)

with tab_chat:
    st.caption("Suggested Example Queries:")
    examples = [
        "Explain this repository and where authentication is implemented.",
        "Review PR #5 and identify bugs, security issues and missing test cases.",
        "Investigate issue #12 and explain how to fix it.",
        "Why did the latest GitHub Actions workflow fail?",
        "Fix the validation bug mentioned in issue #12 and run the required tests.",
        "Review PR #5 and publish the review comment on the pull request.",
    ]
    cols = st.columns(3)
    for idx, query in enumerate(examples):
        if cols[idx % 3].button(query, key=f"ex_{idx}", use_container_width=True):
            st.session_state["pending_prompt"] = query

    # Display conversation history
    for idx, turn in enumerate(st.session_state["chat_turns"]):
        with st.chat_message("user"):
            st.markdown(turn["user"])
        with st.chat_message("assistant"):
            resp = turn["response"]
            if resp.get("mock_mode"):
                st.caption("Mode: Deterministic Mock Provider (Real MCP Execution)")
            st.markdown(resp.get("reply", ""))
            if resp.get("source_references"):
                st.caption(
                    "Referenced Files: "
                    + " ".join(f"`{ref}`" for ref in resp["source_references"])
                )
            render_execution_trace(resp.get("trace", []))
            if resp.get("pending_approval"):
                # Refresh latest approval status from backend
                ap_id = resp["pending_approval"]["approval_id"]
                all_aps = {a["approval_id"]: a for a in client.list_approvals(session_id)}
                latest_ap = all_aps.get(ap_id, resp["pending_approval"])
                render_approval_card(latest_ap, key_prefix=f"turn_{idx}_{ap_id}")

    user_input = st.chat_input("Ask GitPilot about the connected repository, PRs, issues, CI, or fixes...")
    prompt_to_run = st.session_state.pop("pending_prompt", None) or user_input

    if prompt_to_run:
        with st.chat_message("user"):
            st.markdown(prompt_to_run)
        with st.chat_message("assistant"):
            try:
                with st.spinner("Executing MCP tool-calling workflow..."):
                    resp = client.chat(
                        session_id=session_id,
                        message=prompt_to_run,
                        llm_provider=provider_choice,
                        read_only_mode=read_only_toggle,
                    )
                st.session_state["chat_turns"].append(
                    {"user": prompt_to_run, "response": resp}
                )
                st.rerun()
            except Exception as exc:
                st.error(f"Execution failed: {exc}")

with tab_explorer:
    hdr_col, btn_col = st.columns([4, 1])
    with hdr_col:
        st.subheader("Connected MCP Servers & Negotiated Capabilities")
    with btn_col:
        if st.button("🔄 Refresh Capabilities", use_container_width=True):
            try:
                ref = client.refresh_mcp_tools()
                st.success(f"Refreshed ({ref['discovered_tools']} tools)")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    for s in mcp_statuses:
        with st.expander(
            f"Server: {s['server_name']} ({s['transport']}) — {'Connected' if s['connected'] else 'Disconnected'}",
            expanded=True,
        ):
            st.json(
                {
                    "protocol_version": s.get("protocol_version"),
                    "server_info": s.get("server_info"),
                    "capabilities": s.get("capabilities"),
                }
            )

    st.info(
        "**Implemented MCP Capabilities:** `tools`, `resources`, `resource_templates`, `prompts`, "
        "`STDIO`, `Streamable HTTP`.  \n"
        "**Documented Only (Not Implemented in v1):** `Sampling`, `Elicitation`, `Roots`."
    )

    tools = client.get_mcp_tools()
    st.subheader(f"Discovered MCP Tools ({len(tools)} Total)")
    for t in tools:
        gate_label = " 🔒 [Approval-Gated Write]" if t.get("requires_approval") else ""
        with st.expander(f"`{t['namespaced_name']}`{gate_label} — {t['description'][:85]}"):
            st.markdown(f"**Server:** `{t['server_name']}` | **Original Name:** `{t['tool_name']}`")
            st.markdown(t["description"])
            st.json(t["input_schema"])

    st.divider()
    st.subheader("🧪 Read-Only Tool Playground (Direct MCP Execution)")
    st.caption(
        "Invoke any read-only MCP tool directly through `ClientSession` without calling the LLM. "
        "Write-gated tools (`post_pr_comment`, `apply_code_patch`) are blocked here and require human approval."
    )
    readonly_tools = [t for t in tools if not t.get("requires_approval")]
    if readonly_tools:
        tool_map = {t["namespaced_name"]: t for t in readonly_tools}
        default_playground_args: dict[str, dict[str, Any]] = {
            "github__get_repository_info": {"owner": "gitpilot-demo", "repo": "sample-app"},
            "github__get_repository_tree": {"owner": "gitpilot-demo", "repo": "sample-app", "branch": "main"},
            "github__get_file_content": {"owner": "gitpilot-demo", "repo": "sample-app", "path": "README.md"},
            "github__list_pull_requests": {"owner": "gitpilot-demo", "repo": "sample-app", "state": "open"},
            "github__get_pr_details": {"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": 5},
            "github__get_pr_diff": {"owner": "gitpilot-demo", "repo": "sample-app", "pr_number": 5},
            "github__list_issues": {"owner": "gitpilot-demo", "repo": "sample-app", "state": "open"},
            "github__get_issue_details": {"owner": "gitpilot-demo", "repo": "sample-app", "issue_number": 12},
            "github__get_failed_workflow": {"owner": "gitpilot-demo", "repo": "sample-app"},
            "code__clone_repository": {"repo_url": "https://github.com/gitpilot-demo/sample-app", "branch": "main"},
        }
        selected_tool = st.selectbox("Select Read-Only MCP Tool", options=list(tool_map.keys()))
        preset = default_playground_args.get(
            selected_tool,
            {
                k: ""
                for k in tool_map[selected_tool].get("input_schema", {}).get("required", [])
            },
        )
        with st.form("tool_playground_form"):
            playground_args_str = st.text_area(
                "Tool Arguments (JSON)",
                value=json.dumps(preset, indent=2),
                height=110,
            )
            if st.form_submit_button("Execute Tool via MCP Client"):
                try:
                    parsed = json.loads(playground_args_str) if playground_args_str.strip() else {}
                    pg_res = client.execute_mcp_tool(selected_tool, parsed)
                    if pg_res.get("success"):
                        st.success(
                            f"`{pg_res['namespaced_tool']}` succeeded on server `{pg_res['server_name']}` "
                            f"in {pg_res['duration_ms']} ms"
                        )
                        st.json(pg_res.get("result"))
                    else:
                        st.error(
                            f"`{pg_res['namespaced_tool']}` failed ({pg_res['duration_ms']} ms): "
                            f"{pg_res.get('error')}"
                        )
                except Exception as exc:
                    st.error(str(exc))

    st.divider()

    st.subheader("MCP Resources & Resource Templates")
    res_data = client.get_mcp_resources()
    c_res, c_tpl = st.columns(2)
    with c_res:
        st.markdown("**Static Resources**")
        for r in res_data.get("resources", []):
            st.markdown(f"- `{r['uri']}` (`{r['server_name']}`): {r['description']}")
    with c_tpl:
        st.markdown("**Resource Templates**")
        for tpl in res_data.get("resource_templates", []):
            st.markdown(f"- `{tpl['uri_template']}` (`{tpl['server_name']}`): {tpl['description']}")

    with st.form("read_resource_form"):
        st.markdown("**Read MCP Resource via Protocol (`resources/read`)**")
        res_server = st.selectbox("Server", options=["github", "code"])
        res_uri = st.text_input(
            "Resource URI",
            value="github://help",
            help="Examples: github://help, code://workspace-policy, repo://gitpilot-demo/sample-app/readme",
        )
        if st.form_submit_button("Read Resource"):
            try:
                res_out = client.read_mcp_resource(res_server, res_uri)
                for item in res_out.get("contents", []):
                    st.caption(f"URI: `{item['uri']}` | MIME: `{item['mime_type']}`")
                    st.code(item["text"])
            except Exception as exc:
                st.error(str(exc))

    st.subheader("MCP Prompts (5 Expected)")
    prompts = client.get_mcp_prompts()
    for p in prompts:
        st.markdown(
            f"- **`{p['name']}`** (`{p['server_name']}`): {p['description']} "
            f"| Args: `{[a['name'] for a in p.get('arguments', [])]}`"
        )

    if prompts:
        with st.form("get_prompt_form"):
            st.markdown("**Retrieve MCP Prompt via Protocol (`prompts/get`)**")
            prompt_options = {f"{p['server_name']}:{p['name']}": p for p in prompts}
            selected_key = st.selectbox("Prompt", options=list(prompt_options.keys()))
            selected_prompt = prompt_options[selected_key]
            args_json = st.text_input(
                "Arguments (JSON)",
                value=json.dumps(
                    {a["name"]: "gitpilot-demo" if a["name"] == "owner" else ("sample-app" if a["name"] == "repo" else "5") for a in selected_prompt.get("arguments", [])}
                ),
            )
            if st.form_submit_button("Retrieve Prompt"):
                try:
                    parsed_args = json.loads(args_json) if args_json.strip() else {}
                    p_out = client.get_mcp_prompt(
                        selected_prompt["server_name"],
                        selected_prompt["name"],
                        {str(k): str(v) for k, v in parsed_args.items()},
                    )
                    for msg in p_out.get("messages", []):
                        st.caption(f"Role: `{msg['role']}`")
                        st.markdown(msg["text"])
                except Exception as exc:
                    st.error(str(exc))

with tab_approvals:
    st.subheader("Approval Queue")
    approvals = client.list_approvals(session_id=None)
    if not approvals:
        st.info(
            "No approval requests recorded yet. Proposals appear here when Read-Only Mode is OFF "
            "and you request a code patch or PR comment."
        )
    else:
        for idx, ap in enumerate(approvals):
            with st.expander(
                f"`{ap['approval_id']}` | {ap['action']} | {ap['target_identity']} | Status: **{ap['status']}**",
                expanded=(ap["status"] == "pending"),
            ):
                st.caption(f"Fingerprint: `{ap['payload_fingerprint']}` | Expires: `{ap['expires_at']}`")
                render_approval_card(ap, key_prefix=f"audit_{idx}_{ap['approval_id']}")

    st.divider()
    st.subheader("Previous Sessions & Responses (SQLite History)")
    sessions = client.list_sessions()
    if not sessions:
        st.info("No past Q&A sessions recorded yet.")
    else:
        session_labels = {
            f"{s['session_id']} ({s['message_count']} msgs | {s.get('repo_url') or 'no repo'} | {s['last_active'][:19]})": s["session_id"]
            for s in sessions
        }
        chosen_label = st.selectbox("Select Session to Inspect", options=list(session_labels.keys()))
        chosen_sid = session_labels[chosen_label]
        past_msgs = client.get_history(chosen_sid)
        for m in past_msgs:
            with st.chat_message(m["role"]):
                st.caption(f"{m.get('created_at', '')[:19]} | provider=`{m.get('provider', 'mock')}`")
                st.markdown(m["content"])
                if m.get("trace"):
                    render_execution_trace(m["trace"])

    st.divider()
    st.subheader("Security & Execution Audit Log")
    audit_entries = client.list_audit_logs()
    if not audit_entries:
        st.info("No audit log events recorded yet.")
    else:
        st.dataframe(
            [
                {
                    "id": e["id"],
                    "timestamp": e["created_at"][:19],
                    "event_type": e["event_type"],
                    "actor": e["actor"],
                    "details": json.dumps(e["details"]),
                }
                for e in audit_entries
            ],
            use_container_width=True,
            hide_index=True,
        )
