# TaskFlow Lite (GitPilot Sample Repository)

TaskFlow Lite is a compact Python utility library for validating task payloads,
authenticating API users, and dispatching lightweight task workflows.

> **Note:** This repository is an intentionally flawed demonstration codebase
> included with GitPilot for offline MCP demonstration, static analysis, PR review,
> issue investigation, and controlled bug-fix evaluation.

## Modules

- `src/taskflow/auth.py`: Token verification and user lookup helpers
- `src/taskflow/validator.py`: Task priority and email input validation
- `src/taskflow/api.py`: Request handler entrypoints
- `tests/`: Unit test suite (`pytest`)
