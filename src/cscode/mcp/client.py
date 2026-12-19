"""MCP client over the stdio transport.

Messages are newline-delimited JSON-RPC, as the MCP specification requires
("Messages are delimited by newlines, and MUST NOT contain embedded
newlines"). Anything the server writes to stderr is logged and never treated
as protocol traffic.

A request never waits forever: it fails with MCPError when the server exits or
does not answer in time. There are three timeouts, as in OpenCode: startup
(``initialize``), catalog (discovery such as ``tools/list``) and execution (one
``tools/call``).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any, Final

from cscode.core.errors import CScodeError
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

#: The protocol revision CScode asks for; the server may answer with an older one.
MCP_PROTOCOL_VERSION: Final = "2025-06-18"
#: OpenCode's defaults (``core/src/mcp/client.ts``), in seconds.
DEFAULT_STARTUP_TIMEOUT: Final = 30.0
DEFAULT_CATALOG_TIMEOUT: Final = 30.0
DEFAULT_EXECUTION_TIMEOUT: Final = 12 * 60 * 60.0


class MCPError(CScodeError):
    """MCP client errors."""


class MCPClient:
    def __init__(
        self,
        server_command: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
        catalog_timeout: float = DEFAULT_CATALOG_TIMEOUT,
        execution_timeout: float = DEFAULT_EXECUTION_TIMEOUT,
        on_disconnect: Callable[[MCPClient, str], None] | None = None,
    ) -> None:
        self.server_command = server_command
        self._cwd = cwd
        self._env = env
        self._startup_timeout = startup_timeout
        self._catalog_timeout = catalog_timeout
        self._execution_timeout = execution_timeout
        self._on_disconnect = on_disconnect
        logger.info("MCPClient initialized: command=%s", server_command)
        self._process: asyncio.subprocess.Process | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader: asyncio.StreamReader | None = None
        self._request_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._ended = False
        self.server_info: dict[str, Any] = {}
        #: The protocol revision the server answered with, once connected.
        self.protocol_version: str = ""

    @property
    def is_connected(self) -> bool:
        return (
            not self._ended
            and self._process is not None
            and self._process.returncode is None
            and self._reader_task is not None
            and not self._reader_task.done()
        )

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    async def connect(self) -> None:
        if self.is_connected:
            logger.debug("connect: already connected")
            return
        logger.info("MCPClient.connect: starting server command=%s", self.server_command)
        self._ended = False
        self._pending.clear()
        try:
            self._process = await asyncio.create_subprocess_exec(
                *self.server_command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self._cwd,
                env={**_environment(), **self._env} if self._env is not None else None,
            )
        except FileNotFoundError as e:
            raise MCPError(f"Failed to start MCP server: {e}") from e
        except OSError as e:
            raise MCPError(f"Failed to start MCP server: {e}") from e

        assert self._process.stdin is not None
        assert self._process.stdout is not None
        self._writer = self._process.stdin
        self._reader = self._process.stdout
        self._reader_task = asyncio.create_task(self._read_loop())
        if self._process.stderr is not None:
            self._stderr_task = asyncio.create_task(self._drain(self._process.stderr, "stderr"))

        try:
            result = await self._request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    # A literal on purpose, not __version__: the version check reads it
                    # here (core/version.py; "版本号统一" in AGENTS.md, place 3).
                    "clientInfo": {"name": "cscode", "version": "0.4.0"},
                },
            )
            if not isinstance(result, dict) or not isinstance(result.get("protocolVersion"), str):
                # Anything can echo an id. Only an InitializeResult makes the command an MCP server.
                raise MCPError(
                    f"{self.server_command[0]} did not answer the MCP initialize request"
                )
            # The methods this client uses are the same in every revision, so a server on an
            # older one is accepted as it answers.
            self.protocol_version = str(result["protocolVersion"])
            server_info = result.get("serverInfo")
            self.server_info = dict(server_info) if isinstance(server_info, dict) else {}
            await self._notify("notifications/initialized", {})
        except BaseException:
            # connect() started the process, so it stops it when the handshake fails:
            # a server that could not be initialized must not be left running.
            await self.disconnect()
            raise
        logger.info(
            "MCPClient.connect: initialized server=%s protocol=%s",
            self.server_info.get("name", "?"),
            self.protocol_version,
        )

    async def disconnect(self) -> None:
        logger.info("MCPClient.disconnect")
        self._ended = True
        for task in (self._reader_task, self._stderr_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, MCPError):
                    pass
            if task is self._reader_task:
                self._reader_task = None
            else:
                self._stderr_task = None
        self._fail_pending("MCP client disconnected")

        if self._process is not None and self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=5)
            except TimeoutError:
                logger.warning("MCPClient.disconnect: timeout, killing process")
                self._process.kill()
            self._process = None
            self._writer = None
            self._reader = None

    async def ping(self) -> None:
        await self._request("ping", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        logger.debug("MCPClient.list_tools")
        result = await self._request("tools/list", {})
        tools = result.get("tools", []) if isinstance(result, dict) else []
        logger.debug("MCPClient.list_tools: count=%d", len(tools))
        return [dict(tool) for tool in tools]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        logger.info("MCPClient.call_tool: name=%s args_keys=%s", name, list(arguments.keys()))
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        # The result is returned as is, including `isError`: a tool that reports an
        # error is a valid response, unlike a JSON-RPC error (which raised above).
        return dict(result) if isinstance(result, dict) else {"content": []}

    async def list_resources(self) -> list[dict[str, Any]]:
        result = await self._request("resources/list", {})
        return (
            [dict(item) for item in result.get("resources", [])] if isinstance(result, dict) else []
        )

    async def list_resource_templates(self) -> list[dict[str, Any]]:
        result = await self._request("resources/templates/list", {})
        templates = result.get("resourceTemplates", []) if isinstance(result, dict) else []
        return [dict(item) for item in templates]

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        if not self.is_connected:
            raise MCPError("MCP client not connected")
        self._request_id += 1
        req_id = self._request_id
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        timeout = self._timeout_for(method)
        logger.debug("MCPClient._request: id=%d method=%s", req_id, method)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = future
        try:
            await self._send(msg)
            return await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError:
            timeout_msg = f"MCP request '{method}' timed out after {timeout:g}s"
            raise MCPError(timeout_msg) from None
        finally:
            self._pending.pop(req_id, None)

    def _timeout_for(self, method: str) -> float:
        """Which of the three timeouts governs ``method``."""
        if method == "initialize":
            return self._startup_timeout
        if method == "tools/call":
            return self._execution_timeout
        return self._catalog_timeout

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self.is_connected:
            raise MCPError("MCP client not connected")
        logger.debug("MCPClient._notify: method=%s", method)
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _send(self, msg: dict[str, Any]) -> None:
        if self._writer is None:
            raise MCPError("No transport available")
        # One message per line: compact separators keep newlines out of the body.
        async with self._write_lock:
            self._writer.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8"))
            await self._writer.drain()

    async def _read_loop(self) -> None:
        if self._reader is None:
            return
        try:
            while True:
                line = await self._reader.readline()
                if not line:
                    logger.warning("MCPClient._read_loop: server closed stdout")
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    # Not protocol traffic; stdout must only carry MCP messages.
                    logger.warning("MCPClient._read_loop: ignoring a non-JSON line on stdout")
                    continue
                if not isinstance(data, dict):
                    continue
                req_id = data.get("id")
                if "method" in data and req_id is None:
                    logger.debug("MCPClient._read_loop: notification method=%s", data.get("method"))
                    continue
                if "method" in data:
                    # A server-to-client request; not supported, so answer with an error
                    # instead of leaving the server waiting.
                    await self._send({"jsonrpc": "2.0", "id": req_id, "error": _unsupported()})
                    continue
                if req_id is None:
                    continue
                future = self._pending.pop(req_id, None)
                if future is None or future.done():
                    continue
                error = data.get("error")
                if error:
                    logger.error("MCPClient._read_loop: request id=%s error=%s", req_id, error)
                    future.set_exception(MCPError(_error_message(error)))
                else:
                    future.set_result(data.get("result", {}))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("MCPClient._read_loop: unexpected error")
        finally:
            self._ended = True
            self._fail_pending("MCP server exited")
            if self._on_disconnect is not None:
                try:
                    self._on_disconnect(self, "MCP server exited")
                except Exception:
                    # A broken callback must not break the transport loop.
                    logger.exception("MCPClient._read_loop: on_disconnect callback failed")

    async def _drain(self, stream: asyncio.StreamReader, label: str) -> None:
        try:
            while True:
                line = await stream.readline()
                if not line:
                    return
                logger.debug(
                    "MCP server %s: %s", label, line.decode("utf-8", errors="replace").rstrip()
                )
        except asyncio.CancelledError:
            raise

    def _fail_pending(self, reason: str) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(MCPError(reason))


def _environment() -> dict[str, str]:
    import os

    return dict(os.environ)


def _error_message(error: object) -> str:
    if isinstance(error, dict):
        return str(error.get("message", error))
    return str(error)


def _unsupported() -> dict[str, Any]:
    return {"code": -32601, "message": "Client does not support server-to-client requests"}
