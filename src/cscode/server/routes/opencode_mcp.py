"""OpenCode-dialect MCP routes (``server.mcp`` protocol group).

Wire shape follows OpenCode v2.5.1 ``protocol/src/groups/mcp.ts`` and
``server/src/handlers/mcp.ts``:

- ``GET /mcp`` and ``GET /mcp/resource`` answer ``{location, data}``
  (``Location.response``).
- Mutations return 204.
- An unknown server is ``McpServerNotFoundError {server, message}`` (404).
- A config that is not an ``Mcp.ServerConfig`` is ``InvalidRequestError`` (400).
- A server that fails to start is not an HTTP error: ``add`` returns before the
  server is connected, and the outcome shows in its status from ``GET /mcp``.
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Response

from cscode.mcp.manager import MCPManager, MCPServerNotFoundError
from cscode.server.errors import ApiError
from cscode.server.state import state

oc_mcp_router = APIRouter(prefix="/api", tags=["opencode-mcp"])

_NO_CONTENT = 204


def _manager() -> MCPManager:
    manager = state.mcp_manager
    if manager is None:
        raise ApiError(503, "ServiceUnavailableError", "Server not initialized")
    return manager


def _location(data: Any) -> dict[str, Any]:
    """``Location.response``: the result next to the location it was computed for."""
    return {"location": {"directory": os.getcwd()}, "data": data}


def _not_found(error: MCPServerNotFoundError) -> ApiError:
    return ApiError(404, "McpServerNotFoundError", str(error), server=error.server)


def _no_content() -> Response:
    return Response(status_code=_NO_CONTENT)


@oc_mcp_router.get("/mcp")
async def list_mcp_servers() -> dict[str, Any]:
    return _location(_manager().servers())


@oc_mcp_router.put("/experimental/mcp/{server}")
async def add_mcp_server(server: str, body: dict[str, Any]) -> Response:
    try:
        await _manager().add(server, body.get("config"))
    except ValueError as e:
        raise ApiError(400, "InvalidRequestError", str(e), kind="Payload", field="config") from e
    return _no_content()


@oc_mcp_router.delete("/experimental/mcp/{server}")
async def remove_mcp_server(server: str) -> Response:
    try:
        await _manager().remove(server)
    except MCPServerNotFoundError as e:
        raise _not_found(e) from e
    return _no_content()


@oc_mcp_router.post("/experimental/mcp/{server}/connect")
async def connect_mcp_server(server: str) -> Response:
    try:
        await _manager().connect(server)
    except MCPServerNotFoundError as e:
        raise _not_found(e) from e
    return _no_content()


@oc_mcp_router.post("/experimental/mcp/{server}/disconnect")
async def disconnect_mcp_server(server: str) -> Response:
    try:
        await _manager().disconnect(server)
    except MCPServerNotFoundError as e:
        raise _not_found(e) from e
    return _no_content()


@oc_mcp_router.get("/mcp/resource")
async def mcp_resource_catalog() -> dict[str, Any]:
    return _location(await _manager().resource_catalog())
