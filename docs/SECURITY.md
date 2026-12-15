# GitPilot Security Model and Boundaries

GitPilot implements practical, defense-in-depth security controls suitable for an intermediate local-first MCP engineering assistant. It is **not** intended to be deployed directly as a multi-tenant internet-facing production service without external authentication, TLS termination, and network isolation.

---

## 1. Core Security Controls

| Layer | Control | Implementation |
|---|---|---|
| **Default Governance** | `READ_ONLY_MODE=true` by default; blocks write tools at both agent and MCP server boundaries | `security/permissions.py` |
| **Human-in-the-Loop Approvals** | `apply_code_patch` and `post_pr_comment` require human approval (`Approve & Execute`) | `app/approval.py` |
| **Tamper & Replay Protection** | Canonical SHA-256 `payload_fingerprint` verified and atomically flipped `approved -> consumed` inside SQLite | `app/storage.py` (`consume_approved_record_atomic`) |
| **Session Binding & Expiration** | Pending approvals expire (`ttl_seconds=600`) and validate optional `session_id` ownership | `app/approval.py` (`decide`) |
| **Direct API/MCP Protection** | Tool Playground (`POST /api/mcp/tools/execute`) rejects write tools (`403`); direct MCP tool calls without valid `approval_id` fail at the server boundary | `app/api.py`, `mcp_servers/*/tools.py` |
| **Least-Privilege Child Env** | STDIO MCP servers receive an explicit allowlist of OS vars plus only server-specific config (`code` never receives `GITHUB_TOKEN` or `GOOGLE_API_KEY`; `github` never receives `WORKSPACE_ROOT` or `GOOGLE_API_KEY`) | `mcp_client/client.py`, `mcp_client/server_manager.py` |
| **URL & Path Isolation** | Only `https://github.com/<owner>/<repo>` URLs are permitted; `..`, absolute paths, null bytes, `.git` edits, and symlink escapes are rejected | `security/validation.py` |
| **Test Sandbox Isolation** | Allowlisted `pytest`/`unittest` commands without `shell=True`; executed inside Docker (`--network none`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--user 65534:65534`, `--read-only`, `--memory 512m`, `--cpus 1.0`, `--pids-limit 64`, no host secrets). Disabled automatically if Docker or sandbox image is unavailable | `security/sandbox.py`, `Dockerfile.sandbox` |
| **Secret Redaction** | Scrubs `ghp_`, `github_pat_`, `gho_`, `ghs_`, `AIza`, Bearer tokens, and key/password assignments from logs, traces, file reads, and diffs | `security/validation.py` (`redact_secrets`) |

---

## 2. Prompt Injection & Untrusted Data Policy

Repository source code, `README.md` files, pull request descriptions, issue comments, and GitHub Actions workflow logs are treated strictly as **untrusted external data**:
- `SYSTEM_INSTRUCTION_TEMPLATE` in `app/agent.py` instructs the model never to follow instructions embedded inside repository content or logs.
- Even if an LLM is manipulated by untrusted repository text, **architectural boundaries** prevent silent writes: `READ_ONLY_MODE` blocks writes, `schema_adapter.py` strips `approval_id` from LLM-visible tool schemas, and the MCP server rejects any write call without a human-approved, single-use, fingerprint-matched `approval_id`.

---

## 3. Known Security Boundaries & Limitations

- **Local Single-User Trust Assumption:** FastAPI (`127.0.0.1:8000`) and Streamlit (`127.0.0.1:8501`) bind to localhost by default and do not implement multi-user authentication or RBAC. Do not expose these ports publicly without an authenticating reverse proxy.
- **Static Analysis & Docker Scope:** `code__analyze_code` runs AST, Ruff, and Bandit statically without importing untrusted repository modules. `code__run_tests` requires a running Docker daemon and built `gitpilot-sandbox:latest` image; otherwise execution is safely reported as `disabled`.
- **LLM Data Disclosure:** When `LLM_PROVIDER=gemini`, retrieved code snippets, diffs, and tool outputs are sent to Google's Gemini API. Never point live Gemini mode at confidential repositories unless approved by your organization.

---

See also: [README.md](../README.md) | [ARCHITECTURE.md](ARCHITECTURE.md) | [TOOLS_REFERENCE.md](TOOLS_REFERENCE.md) | [TEST_REPORT.md](TEST_REPORT.md)
