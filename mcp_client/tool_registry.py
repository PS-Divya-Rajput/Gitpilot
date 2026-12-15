"""Dynamic MCP tool registry with namespaced routing across multiple servers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from google.genai import types as genai_types
from mcp import types as mcp_types

from mcp_client.schema_adapter import (
    mcp_tool_to_gemini_declaration,
    mcp_tool_to_generic_spec,
)


@dataclass
class RegisteredTool:
    """Maps a namespaced LLM-facing tool name back to its owning MCP server."""

    namespaced_name: str
    server_name: str
    original_name: str
    description: str
    input_schema: dict[str, Any]
    mcp_tool: mcp_types.Tool


class ToolRegistry:
    """Central registry of dynamically discovered MCP tools."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def clear(self) -> None:
        self._tools.clear()

    def register_server_tools(self, server_name: str, tools: list[mcp_types.Tool]) -> None:
        """Register all tools discovered from a connected MCP server."""
        for tool in tools:
            namespaced = f"{server_name}__{tool.name}"
            self._tools[namespaced] = RegisteredTool(
                namespaced_name=namespaced,
                server_name=server_name,
                original_name=tool.name,
                description=tool.description or "",
                input_schema=dict(tool.input_schema or {}),
                mcp_tool=tool,
            )

    def get(self, namespaced_name: str) -> RegisteredTool | None:
        return self._tools.get(namespaced_name)

    def list_tools(self) -> list[RegisteredTool]:
        return list(self._tools.values())

    def to_gemini_tools(self) -> list[genai_types.Tool]:
        """Build a Google GenAI Tool list containing all discovered FunctionDeclarations."""
        if not self._tools:
            return []
        declarations = [
            mcp_tool_to_gemini_declaration(reg.namespaced_name, reg.mcp_tool)
            for reg in self._tools.values()
        ]
        return [genai_types.Tool(function_declarations=declarations)]

    def to_generic_specs(self) -> list[dict[str, Any]]:
        """Return provider-neutral tool specifications."""
        return [
            mcp_tool_to_generic_spec(reg.namespaced_name, reg.mcp_tool)
            for reg in self._tools.values()
        ]
