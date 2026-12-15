"""JSON Schema -> LLM tool declaration adapters for MCP tools."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from google.genai import types as genai_types
from mcp import types as mcp_types


def sanitize_json_schema_for_llm(
    schema: dict[str, Any] | None,
    *,
    strip_fields: set[str] | None = None,
) -> dict[str, Any]:
    """Normalize an MCP tool inputSchema for LLM function-calling declarations.

    Strips server-only internal fields such as `approval_id` so the LLM cannot
    fabricate approval tokens; approvals are injected strictly by the backend
    after explicit human confirmation.
    """
    if not schema:
        return {"type": "object", "properties": {}}

    cleaned = deepcopy(schema)
    cleaned.pop("$schema", None)
    cleaned.pop("additionalProperties", None)

    props = cleaned.get("properties")
    if isinstance(props, dict) and strip_fields:
        for field_name in strip_fields:
            props.pop(field_name, None)

    req = cleaned.get("required")
    if isinstance(req, list) and strip_fields:
        cleaned["required"] = [r for r in req if r not in strip_fields]

    return cleaned


def mcp_tool_to_gemini_declaration(
    namespaced_name: str,
    tool: mcp_types.Tool,
) -> genai_types.FunctionDeclaration:
    """Convert an MCP Tool definition into a Google GenAI FunctionDeclaration."""
    schema = sanitize_json_schema_for_llm(
        tool.input_schema,
        strip_fields={"approval_id"},
    )
    return genai_types.FunctionDeclaration(
        name=namespaced_name,
        description=tool.description or f"MCP tool {namespaced_name}",
        parameters_json_schema=schema,
    )


def mcp_tool_to_generic_spec(
    namespaced_name: str,
    tool: mcp_types.Tool,
) -> dict[str, Any]:
    """Convert an MCP Tool into a provider-neutral function spec (usable for Gemini/OpenAI/Anthropic)."""
    return {
        "name": namespaced_name,
        "description": tool.description or f"MCP tool {namespaced_name}",
        "parameters": sanitize_json_schema_for_llm(
            tool.input_schema,
            strip_fields={"approval_id"},
        ),
    }
