"""Application configuration and logging setup for GitPilot."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Typed environment-driven settings for GitPilot."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="GitPilot", alias="APP_NAME")
    app_env: str = Field(default="development", alias="APP_ENV")

    llm_provider: Literal["mock", "gemini"] = Field(default="mock", alias="LLM_PROVIDER")
    llm_model: str = Field(default="gemini-3.5-flash-lite", alias="LLM_MODEL")
    google_api_key: str = Field(default="", alias="GOOGLE_API_KEY")

    github_token: str = Field(default="", alias="GITHUB_TOKEN")

    mcp_transport: Literal["stdio", "streamable-http"] = Field(
        default="stdio", alias="MCP_TRANSPORT"
    )
    github_mcp_http_url: str = Field(
        default="http://127.0.0.1:8001/mcp", alias="GITHUB_MCP_HTTP_URL"
    )
    code_mcp_http_url: str = Field(
        default="http://127.0.0.1:8002/mcp", alias="CODE_MCP_HTTP_URL"
    )

    read_only_mode: bool = Field(default=True, alias="READ_ONLY_MODE")
    require_write_approval: bool = Field(default=True, alias="REQUIRE_WRITE_APPROVAL")
    docker_sandbox_enabled: bool = Field(default=True, alias="DOCKER_SANDBOX_ENABLED")
    docker_sandbox_image: str = Field(
        default="gitpilot-sandbox:latest", alias="DOCKER_SANDBOX_IMAGE"
    )
    allow_trusted_local_test_execution: bool = Field(
        default=False, alias="ALLOW_TRUSTED_LOCAL_TEST_EXECUTION"
    )

    max_agent_iterations: int = Field(default=8, ge=1, le=25, alias="MAX_AGENT_ITERATIONS")
    max_tool_calls: int = Field(default=15, ge=1, le=50, alias="MAX_TOOL_CALLS")
    tool_timeout_seconds: int = Field(default=60, ge=5, le=300, alias="TOOL_TIMEOUT_SECONDS")
    max_file_size_bytes: int = Field(default=262144, ge=1024, alias="MAX_FILE_SIZE_BYTES")
    max_output_chars: int = Field(default=24000, ge=1000, alias="MAX_OUTPUT_CHARS")

    database_path: str = Field(default="./gitpilot.db", alias="DATABASE_PATH")
    workspace_root: str = Field(default="./workspaces", alias="WORKSPACE_ROOT")
    api_host: str = Field(default="127.0.0.1", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")

    mock_mode: bool = Field(default=True, alias="MOCK_MODE")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    @property
    def resolved_database_path(self) -> Path:
        """Return an absolute Path to the SQLite database."""
        path = Path(self.database_path)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def resolved_workspace_root(self) -> Path:
        """Return an absolute Path to the isolated workspaces directory."""
        path = Path(self.workspace_root)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def mcp_config_path(self) -> Path:
        """Return the path to mcp_config.json."""
        return PROJECT_ROOT / "mcp_config.json"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()


def configure_logging(level: str | None = None) -> logging.Logger:
    """Configure application logging cleanly without exposing secrets."""
    settings = get_settings()
    resolved_level = getattr(logging, (level or settings.log_level).upper(), logging.INFO)
    logging.basicConfig(
        level=resolved_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    # Suppress noisy third-party loggers at INFO
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return logging.getLogger("gitpilot")
