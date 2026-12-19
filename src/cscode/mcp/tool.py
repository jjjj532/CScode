"""MCP tools as members of the agent's tool registry.

Each tool of a connected MCP server becomes one ``MCPTool``. The name the
model sees follows OpenCode's ``effectiveName``: ``<server>_<tool>`` with both
parts normalized. The JSON Schema comes from the server and is passed to the
model unchanged; the registry only checks that the arguments are an object.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from cscode.mcp.client import MCPError
from cscode.schema.tool import ToolDefinition
from cscode.tools2.base import Tool, ToolResult

#: Calls ``tool`` on ``server`` with ``arguments`` and returns the raw `tools/call` result.
ToolCaller = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]

_INVALID_NAME_CHARS: Final = re.compile(r"[^a-zA-Z0-9_-]")
_EMPTY_SCHEMA: Final[dict[str, Any]] = {"type": "object", "properties": {}}
_NO_ERROR_TEXT: Final = "MCP tool returned an error"


def normalize_name(name: str) -> str:
    """OpenCode ``normalizedName``: every character outside ``[a-zA-Z0-9_-]`` becomes ``_``."""
    return _INVALID_NAME_CHARS.sub("_", name)


def tool_name(server: str, tool: str) -> str:
    """The name the model sees: OpenCode ``effectiveName`` of a tool namespaced by its server."""
    return f"{normalize_name(server)}_{normalize_name(tool)}"


def result_text(result: dict[str, Any]) -> str:
    """Text parts of a `tools/call` result joined by newlines; other parts as JSON.

    CScode hands tool results to the model as one string, so an image or
    resource part cannot be passed on as content. It is kept as JSON rather
    than dropped.
    """
    parts: list[str] = []
    for part in result.get("content") or []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            parts.append(str(part.get("text", "")))
        else:
            parts.append(json.dumps(part, ensure_ascii=False))
    return "\n".join(parts)


class MCPToolInput(BaseModel):
    """Arguments for an MCP tool.

    The real schema belongs to the server and is sent to the model as is, so
    nothing more specific can be validated here.
    """

    model_config = ConfigDict(extra="allow")


class MCPOutput(BaseModel):
    text: str

    def __str__(self) -> str:
        # The agent hands `str(result.data)` to the model.
        return self.text


class MCPTool(Tool[MCPToolInput, MCPOutput]):
    input_schema = MCPToolInput
    output_schema = MCPOutput

    def __init__(self, server: str, definition: dict[str, Any], call: ToolCaller) -> None:
        self.server = server
        self.tool_name = str(definition.get("name", ""))
        self.name = tool_name(server, self.tool_name)
        self.description = str(definition.get("description", ""))
        schema = definition.get("inputSchema")
        self._schema: dict[str, Any] = (
            dict(schema) if isinstance(schema, dict) else dict(_EMPTY_SCHEMA)
        )
        self._call = call

    def to_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name=self.name, description=self.description, input_schema=self._schema
        )

    async def execute(self, input: MCPToolInput) -> ToolResult[MCPOutput]:
        metadata = {"mcp_server": self.server, "mcp_tool": self.tool_name}
        try:
            result = await self._call(self.server, self.tool_name, input.model_dump())
        except MCPError as e:
            # The server could not be reached or answered with a protocol error: a failed
            # result for the model, not a server-side exception.
            return ToolResult(
                success=False, error=f"MCP server '{self.server}': {e}", metadata=metadata
            )
        text = result_text(result)
        if result.get("isError") is True:
            return ToolResult(
                success=False, error=text.strip() or _NO_ERROR_TEXT, metadata=metadata
            )
        return ToolResult(success=True, data=MCPOutput(text=text), metadata=metadata)
