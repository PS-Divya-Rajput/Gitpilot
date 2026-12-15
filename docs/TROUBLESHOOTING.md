# GitPilot Troubleshooting Guide

Common setup and runtime issues when running or reviewing GitPilot locally.

---

### 1. Streamlit Shows `Backend unreachable at http://127.0.0.1:8000`
- **Cause:** The FastAPI MCP Host backend (`python -m app.main`) is not running yet, or is still initializing both STDIO MCP servers (which takes ~3–5 seconds on startup).
- **Fix:** Start FastAPI in Terminal 1 (`python -m app.main`), wait for `Uvicorn running on http://127.0.0.1:8000`, verify `http://127.0.0.1:8000/ready` returns `ready: true`, then refresh Streamlit.

### 2. `Port 8000` or `Port 8501` Already in Use
- **Windows (PowerShell):**
  ```powershell
  Get-NetTCPConnection -LocalPort 8000,8501 -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
  ```
- **Linux / macOS:**
  ```bash
  lsof -ti :8000,:8501 | xargs -r kill -9
  ```

### 3. `404` or `403 Rate Limit` Connecting a Repository
- **If testing the built-in demo (`https://github.com/gitpilot-demo/sample-app`):** This resolves to local `demo/` fixtures automatically regardless of `MOCK_MODE`.
- **If connecting a real GitHub repo:** Ensure `MOCK_MODE=false` in `.env`, verify the **Branch** field matches the repo's actual branch (`main` vs `master`), and set `GITHUB_TOKEN` in `.env` if you hit GitHub's 60 req/hr unauthenticated rate limit or are inspecting a private repository. Restart `python -m app.main` after editing `.env`.

### 4. Gemini Model `404 NOT_FOUND` or Missing `GOOGLE_API_KEY`
- **Offline / No API Key:** Set `LLM_PROVIDER=mock` and `MOCK_MODE=true` in `.env` (or choose `mock` in the Streamlit sidebar) to run complete real-MCP workflows offline.
- **Live Gemini:** Set `LLM_PROVIDER=gemini`, `LLM_MODEL=gemini-3.5-flash-lite` (or another `generateContent`-capable model from Google AI Studio), and a valid `GOOGLE_API_KEY` in `.env`, then restart `python -m app.main`.

### 5. Write Actions (`apply_code_patch`, `post_pr_comment`) Are Blocked
- **Cause:** `READ_ONLY_MODE` is enabled by default.
- **Fix:** Toggle **Read-Only Mode** OFF in the Streamlit sidebar (which automatically restarts the MCP servers with `READ_ONLY_MODE=false`), then review and click **Approve & Execute** in the Approval Panel.

### 6. `code__run_tests` Returns `status: "disabled"`
- **Cause:** Either the Docker daemon is not running on your machine, or the sandbox image (`gitpilot-sandbox:latest`) has not been built yet. GitPilot refuses to execute untrusted repository tests directly on the host.
- **Fix (if Docker is installed and running):**
  ```bash
  docker build -f Dockerfile.sandbox -t gitpilot-sandbox:latest .
  ```

### 7. Edits to `.env` or `frontend/api_client.py` Don't Take Effect
- Always restart `python -m app.main` after changing `.env`, `app/`, `mcp_client/`, `mcp_servers/`, or `security/`.
- Refresh the browser (or restart `streamlit run frontend/streamlit_app.py`) after changing `frontend/`.

---

See also: [README.md](../README.md) | [DEMO_GUIDE.md](DEMO_GUIDE.md) | [SECURITY.md](SECURITY.md)
