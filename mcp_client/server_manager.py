"""MCP Server Manager coordinating multiple independent MCP client sessions."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.models import MCPServerStatus
from mcp_client.client import MCPServerConnection, ServerConfig
from mcp_client.tool_registry import ToolRegistry


class MCPServerManager:
    """Host-side manager that connects to all configured MCP servers and routes protocol calls."""

    def __init__(
        self,
        settings: Settings | None = None,
        config_path: Path | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.config_path = config_path or self.settings.mcp_config_path
        self.connections: dict[str, MCPServerConnection] = {}
        self.registry = ToolRegistry()

    def _build_env_overrides(self, server_name: str) -> dict[str, str]:
        """Propagate least-privilege configuration to each child STDIO MCP server."""
        read_only = (
            "true"
            if os.getenv("READ_ONLY_MODE", str(self.settings.read_only_mode)).lower()
            in {"1", "true", "yes", "on"}
            else "false"
        )
        shared = {
            "DATABASE_PATH": str(self.settings.resolved_database_path),
            "READ_ONLY_MODE": read_only,
            "MOCK_MODE": "true" if self.settings.mock_mode else "false",
            "TOOL_TIMEOUT_SECONDS": str(self.settings.tool_timeout_seconds),
            "MAX_FILE_SIZE_BYTES": str(self.settings.max_file_size_bytes),
            "MAX_OUTPUT_CHARS": str(self.settings.max_output_chars),
            "LOG_LEVEL": self.settings.log_level,
        }
        if server_name == "github":
            return {
                **shared,
                "GITHUB_TOKEN": os.getenv("GITHUB_TOKEN", self.settings.github_token),
            }
        if server_name == "code":
            return {
                **shared,
                "WORKSPACE_ROOT": str(self.settings.resolved_workspace_root),
                "DOCKER_SANDBOX_ENABLED": (
                    "true" if self.settings.docker_sandbox_enabled else "false"
                ),
                "DOCKER_SANDBOX_IMAGE": self.settings.docker_sandbox_image,
                "ALLOW_TRUSTED_LOCAL_TEST_EXECUTION": (
                    "true" if self.settings.allow_trusted_local_test_execution else "false"
                ),
            }
        return shared

    def load_server_configs(self) -> list[ServerConfig]:
        """Parse mcp_config.json and apply active transport settings."""
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        servers_dict = raw.get("mcpServers", {})
        configs: list[ServerConfig] = []

        for name, entry in servers_dict.items():
            transport = self.settings.mcp_transport or entry.get("transport", "stdio")
            cmd = entry.get("command", sys.executable)
            if cmd == "python":
                cmd = sys.executable
            http_url = entry.get("httpUrl", "")
            if name == "github" and self.settings.github_mcp_http_url:
                http_url = self.settings.github_mcp_http_url
            elif name == "code" and self.settings.code_mcp_http_url:
                http_url = self.settings.code_mcp_http_url

            configs.append(
                ServerConfig(
                    name=name,
                    transport=transport,
                    command=cmd,
                    args=list(entry.get("args", [])),
                    http_url=http_url,
                    env=self._build_env_overrides(name),
                    timeout_seconds=float(self.settings.tool_timeout_seconds),
                )
            )
        return configs

    async def connect_all(self) -> None:
        """Connect to all configured MCP servers and populate the dynamic tool registry."""
        self.registry.clear()
        for cfg in self.load_server_configs():
            conn = MCPServerConnection(cfg)
            self.connections[cfg.name] = conn
            try:
                await conn.connect()
                tools = await conn.list_tools()
                self.registry.register_server_tools(cfg.name, tools)
            except Exception as exc:
                conn.last_error = str(exc)

    async def refresh_tools(self) -> None:
        """Re-discover tools from all currently connected MCP servers."""
        self.registry.clear()
        for name, conn in self.connections.items():
            if conn.connected:
                tools = await conn.list_tools()
                self.registry.register_server_tools(name, tools)

    async def reconnect_all(self) -> None:
        """Gracefully shut down and reconnect all MCP servers (e.g., after toggling READ_ONLY_MODE)."""
        await self.disconnect_all()
        await self.connect_all()

    async def disconnect_all(self) -> None:
        """Shut down all active MCP server connections."""
        for conn in self.connections.values():
            await conn.disconnect()

    def get_connection(self, server_name: str) -> MCPServerConnection:
        conn = self.connections.get(server_name)
        if not conn:
            raise KeyError(f"Unknown MCP server '{server_name}'.")
        return conn

    async def call_tool(self, namespaced_tool: str, arguments: dict[str, Any]) -> Any:
        """Route a namespaced tool call to the owning MCP server session."""
        reg = self.registry.get(namespaced_tool)
        if not reg:
            raise KeyError(f"Tool '{namespaced_tool}' is not registered.")
        conn = self.get_connection(reg.server_name)
        return await conn.call_tool(reg.original_name, arguments)

    async def list_all_statuses(self) -> list[MCPServerStatus]:
        statuses: list[MCPServerStatus] = []
        for conn in self.connections.values():
            statuses.append(await conn.get_status())
        return statuses

    async def list_all_resources(self) -> dict[str, Any]:
        resources: list[dict[str, Any]] = []
        templates: list[dict[str, Any]] = []
        for name, conn in self.connections.items():
            if not conn.connected:
                continue
            for r in await conn.list_resources():
                resources.append(
                    {
                        "server_name": name,
                        "uri": str(r.uri),
                        "name": r.name,
                        "description": r.description or "",
                        "mime_type": r.mime_type or "text/plain",
                    }
                )
            for t in await conn.list_resource_templates():
                templates.append(
                    {
                        "server_name": name,
                        "uri_template": t.uri_template,
                        "name": t.name,
                        "description": t.description or "",
                        "mime_type": t.mime_type or "text/plain",
                    }
                )
        return {"resources": resources, "resource_templates": templates}

    async def read_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        conn = self.get_connection(server_name)
        return await conn.read_resource(uri)

    async def list_all_prompts(self) -> list[dict[str, Any]]:
        prompts: list[dict[str, Any]] = []
        for name, conn in self.connections.items():
            if not conn.connected:
                continue
            for p in await conn.list_prompts():
                args = [
                    {
                        "name": a.name,
                        "description": a.description or "",
                        "required": bool(a.required),
                    }
                    for a in (p.arguments or [])
                ]
                prompts.append(
                    {
                        "server_name": name,
                        "name": p.name,
                        "description": p.description or "",
                        "arguments": args,
                    }
                )
        return prompts

    async def get_prompt(
        self, server_name: str, prompt_name: str, arguments: dict[str, str] | None = None
    ) -> dict[str, Any]:
        conn = self.get_connection(server_name)
        return await conn.get_prompt(prompt_name, arguments=arguments)
