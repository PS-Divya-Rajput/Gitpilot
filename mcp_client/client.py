"""Genuine MCP ClientSession wrapper supporting STDIO and Streamable HTTP transports."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from app.config import PROJECT_ROOT
from app.models import MCPServerStatus

logger = logging.getLogger("gitpilot.mcp_client")

SAFE_INHERITED_ENV_VARS = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "VIRTUAL_ENV",
    "PYTHONPATH",
)


@dataclass
class ServerConfig:
    """Configuration for a single MCP server connection."""

    name: str
    transport: str = "stdio"
    command: str = sys.executable
    args: list[str] = field(default_factory=list)
    http_url: str = ""
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: float = 60.0


class MCPToolExecutionError(RuntimeError):
    """Raised when an MCP tool call returns an error or protocol failure."""


class MCPServerConnection:
    """Manages an independent ClientSession with task-safe async lifecycle."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.session: ClientSession | None = None
        self.init_result: types.InitializeResult | None = None
        self.connected: bool = False
        self.last_error: str | None = None

        self._runner_task: asyncio.Task[None] | None = None
        self._ready_event: asyncio.Event | None = None
        self._stop_event: asyncio.Event | None = None

    async def connect(self) -> None:
        """Open transport, perform MCP initialize/initialized handshake, and negotiate capabilities."""
        if self.connected and self.session is not None:
            return
        self._ready_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self.last_error = None
        self._runner_task = asyncio.create_task(
            self._run_lifecycle(), name=f"mcp-conn-{self.config.name}"
        )
        try:
            await asyncio.wait_for(
                self._ready_event.wait(), timeout=self.config.timeout_seconds
            )
        except TimeoutError as exc:
            self.last_error = (
                f"Timed out connecting to MCP server '{self.config.name}' "
                f"after {self.config.timeout_seconds}s"
            )
            await self.disconnect()
            raise ConnectionError(self.last_error) from exc
        if self.last_error:
            await self.disconnect()
            raise ConnectionError(
                f"Failed to connect to MCP server '{self.config.name}': {self.last_error}"
            )

    async def _run_lifecycle(self) -> None:
        assert self._ready_event is not None and self._stop_event is not None
        stack = AsyncExitStack()
        try:
            if self.config.transport == "streamable-http":
                streams = await stack.enter_async_context(
                    streamable_http_client(self.config.http_url)
                )
                read_stream, write_stream = streams[0], streams[1]
            else:
                merged_env = {
                    k: os.environ[k]
                    for k in SAFE_INHERITED_ENV_VARS
                    if k in os.environ
                }
                merged_env.update(self.config.env)
                # Ensure project root is importable for module invocations
                existing_pp = merged_env.get("PYTHONPATH", "")
                merged_env["PYTHONPATH"] = (
                    f"{PROJECT_ROOT}{os.pathsep}{existing_pp}"
                    if existing_pp
                    else str(PROJECT_ROOT)
                )
                params = StdioServerParameters(
                    command=self.config.command,
                    args=self.config.args,
                    env=merged_env,
                    cwd=str(PROJECT_ROOT),
                )
                read_stream, write_stream = await stack.enter_async_context(
                    stdio_client(params)
                )

            session = await stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            init_res = await asyncio.wait_for(
                session.initialize(), timeout=self.config.timeout_seconds
            )
            self.session = session
            self.init_result = init_res
            self.connected = True
            logger.info(
                "Connected MCP server '%s' via %s (protocol=%s)",
                self.config.name,
                self.config.transport,
                init_res.protocol_version,
            )
            self._ready_event.set()
            await self._stop_event.wait()
        except BaseException as exc:
            self.last_error = str(exc) or exc.__class__.__name__
            self.connected = False
            self.session = None
            logger.warning("MCP server '%s' connection error: %s", self.config.name, self.last_error)
            self._ready_event.set()
        finally:
            self.connected = False
            self.session = None
            self._ready_event.set()
            try:
                await stack.aclose()
            except BaseException as exc:
                logger.debug("Ignoring exit stack close error on '%s': %s", self.config.name, exc)

    async def disconnect(self) -> None:
        """Gracefully shut down the MCP session and transport."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._runner_task is not None:
            try:
                await asyncio.wait_for(self._runner_task, timeout=5.0)
            except BaseException:
                if not self._runner_task.done():
                    self._runner_task.cancel()
            self._runner_task = None
        self.connected = False
        self.session = None

    def _require_session(self) -> ClientSession:
        if not self.connected or self.session is None:
            raise ConnectionError(f"MCP server '{self.config.name}' is not connected.")
        return self.session

    async def list_tools(self) -> list[types.Tool]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.list_tools(), timeout=self.config.timeout_seconds
        )
        return list(res.tools)

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        session = self._require_session()
        result = await asyncio.wait_for(
            session.call_tool(tool_name, arguments=arguments),
            timeout=self.config.timeout_seconds,
        )
        text_parts: list[str] = []
        for item in getattr(result, "content", []) or []:
            if hasattr(item, "text") and item.text is not None:
                text_parts.append(item.text)
            else:
                text_parts.append(str(item))
        combined_text = "\n".join(text_parts).strip()

        if getattr(result, "is_error", False):
            raise MCPToolExecutionError(combined_text or f"Tool '{tool_name}' failed.")

        structured = getattr(result, "structured_content", None)
        if structured is not None:
            return structured

        if combined_text:
            try:
                return json.loads(combined_text)
            except json.JSONDecodeError:
                return {"text": combined_text}
        return {}

    async def list_resources(self) -> list[types.Resource]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.list_resources(), timeout=self.config.timeout_seconds
        )
        return list(res.resources)

    async def list_resource_templates(self) -> list[types.ResourceTemplate]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.list_resource_templates(), timeout=self.config.timeout_seconds
        )
        return list(res.resource_templates)

    async def read_resource(self, uri: str) -> dict[str, Any]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.read_resource(uri), timeout=self.config.timeout_seconds
        )
        contents = []
        for item in getattr(res, "contents", []) or []:
            contents.append(
                {
                    "uri": str(getattr(item, "uri", uri)),
                    "mime_type": getattr(item, "mime_type", "text/plain"),
                    "text": getattr(item, "text", str(item)),
                }
            )
        return {"uri": uri, "contents": contents}

    async def list_prompts(self) -> list[types.Prompt]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.list_prompts(), timeout=self.config.timeout_seconds
        )
        return list(res.prompts)

    async def get_prompt(
        self, name: str, arguments: dict[str, str] | None = None
    ) -> dict[str, Any]:
        session = self._require_session()
        res = await asyncio.wait_for(
            session.get_prompt(name, arguments=arguments or {}),
            timeout=self.config.timeout_seconds,
        )
        messages = []
        for msg in getattr(res, "messages", []) or []:
            content = getattr(msg, "content", None)
            text = getattr(content, "text", str(content)) if content else ""
            messages.append({"role": getattr(msg, "role", "user"), "text": text})
        return {
            "name": name,
            "description": getattr(res, "description", ""),
            "messages": messages,
        }

    async def get_status(self) -> MCPServerStatus:
        """Inspect live connection state, capabilities, and counts."""
        if not self.connected or self.session is None or self.init_result is None:
            return MCPServerStatus(
                server_name=self.config.name,
                transport=self.config.transport,
                connected=False,
                error=self.last_error or "Disconnected",
            )
        tools = await self.list_tools()
        resources = await self.list_resources()
        templates = await self.list_resource_templates()
        prompts = await self.list_prompts()
        caps = self.init_result.capabilities.model_dump(exclude_none=True)
        info = (
            self.init_result.server_info.model_dump(exclude_none=True)
            if self.init_result.server_info
            else {}
        )
        return MCPServerStatus(
            server_name=self.config.name,
            transport=self.config.transport,
            connected=True,
            protocol_version=self.init_result.protocol_version,
            server_info=info,
            capabilities=caps,
            tools_count=len(tools),
            resources_count=len(resources),
            resource_templates_count=len(templates),
            prompts_count=len(prompts),
        )
