"""Runtime set of MCP servers.

The manager owns one subprocess per configured local server, publishes each
server's tools into the agent's tool registry and reports every server's status
in OpenCode's ``Mcp.Server`` shape.

What follows OpenCode v2.5.1 (``core/src/mcp/index.ts``, ``lifecycle.ts``, ``resilience.ts``):

- Starting a server that fails is not an error to the caller: the outcome is
  the server's status, ``failed`` with the reason.
- A server that drops on its own keeps its tools listed and the next call
  reconnects (``Failed`` owns its retained tools).
- A server that is disconnected has no tools until it is connected again
  (``Disabled`` cannot carry retained tools).
- A server that failed is not retried on every call: the retries back off.
- A changed configuration is reconciled: what changed is replaced, what left
  is stopped, and the rest is not touched.
- The last tool list a server reported is saved, so a new process lists the
  tools before the server is connected.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from cscode.core.tool_registry import Scope, ToolRegistryV2
from cscode.mcp.client import (
    DEFAULT_CATALOG_TIMEOUT,
    DEFAULT_EXECUTION_TIMEOUT,
    DEFAULT_STARTUP_TIMEOUT,
    MCPClient,
    MCPError,
)
from cscode.mcp.store import McpToolStore
from cscode.mcp.tool import MCPTool, tool_name
from cscode.utils.logging import get_logger

logger = get_logger(__name__)

CONNECTED: Final = "connected"
PENDING: Final = "pending"
DISABLED: Final = "disabled"
FAILED: Final = "failed"

REMOTE_UNSUPPORTED: Final = "Remote MCP servers are not supported yet"

#: Wait before an automatic retry, after each failure in a row: 1s, 2s, 4s, ... up to 10s.
BACKOFF_SECONDS: Final = 1.0
MAX_BACKOFF_SECONDS: Final = 10.0


class MCPServerNotFoundError(MCPError):
    """No server of that name is configured."""

    def __init__(self, server: str) -> None:
        super().__init__(f"MCP server not found: {server}")
        self.server = server


@dataclass
class MCPServerEntry:
    name: str
    config: dict[str, Any]
    status: str = PENDING
    error: str = ""
    misconfigured: bool = False
    """The configuration is not a usable ``Mcp.ServerConfig``; ``error`` says what is wrong."""
    title: str = ""
    client: MCPClient | None = None
    connecting: asyncio.Task[None] | None = None
    """The attempt that is starting the server right now, if any."""
    failures: int = 0
    """Start attempts that failed in a row."""
    retry_at: float = 0.0
    """Monotonic time after which the next automatic attempt is due."""
    tools: list[dict[str, Any]] = field(default_factory=list)
    """The last tool list the server reported."""
    registered: set[str] = field(default_factory=set)
    """Registry names this server owns right now."""

    def to_server(self) -> dict[str, Any]:
        """OpenCode ``Mcp.Server``.

        ``status`` is the tagged union itself, an object such as
        ``{"status": "failed", "error": "..."}``, not a flat string with the
        error beside it: OpenCode's schema decodes it nested.
        """
        status: dict[str, Any] = {"status": self.status}
        if self.status == FAILED:
            status["error"] = self.error
        server: dict[str, Any] = {"name": self.name, "status": status}
        if self.status == CONNECTED and self.title:
            server["title"] = self.title
        return server


def validate_server_config(config: object) -> dict[str, Any]:
    """Check an OpenCode ``Mcp.ServerConfig`` and return it as a plain dict.

    Raises ValueError naming what is wrong, so the caller can report it: 400 on
    the API, ``failed`` for a server that comes from the configuration.
    """
    if not isinstance(config, dict):
        msg = "config must be an object with a 'type' of 'local' or 'remote'"
        raise ValueError(msg)
    kind = config.get("type")
    if kind == "local":
        command = config.get("command")
        if (
            not isinstance(command, list)
            or not command
            or not all(isinstance(part, str) for part in command)
        ):
            msg = "config.command must be a non-empty list of strings"
            raise ValueError(msg)
    elif kind == "remote":
        url = config.get("url")
        if not isinstance(url, str) or not url:
            msg = "config.url is required for a remote server"
            raise ValueError(msg)
    else:
        msg = f"Unsupported MCP server type {kind!r}: expected 'local' or 'remote'"
        raise ValueError(msg)
    return dict(config)


def _timeouts(
    config: Mapping[str, Any], defaults: Mapping[str, object] | None
) -> tuple[float, float, float]:
    """(startup, catalog, execution) for one server, in seconds.

    ``mcp.timeout`` comes first and the server's own ``timeout`` wins. Both are
    given in milliseconds, as in OpenCode; what is missing or not a positive
    number falls back to OpenCode's default.
    """
    own = config.get("timeout")
    merged: Mapping[str, object] = {**(defaults or {}), **(own if isinstance(own, dict) else {})}

    def seconds(key: str, fallback: float) -> float:
        value = merged.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return value / 1000
        return fallback

    return (
        seconds("startup", DEFAULT_STARTUP_TIMEOUT),
        seconds("catalog", DEFAULT_CATALOG_TIMEOUT),
        seconds("execution", DEFAULT_EXECUTION_TIMEOUT),
    )


def _catalog_item(server: str, item: dict[str, Any], uri_key: str) -> dict[str, Any]:
    """``Mcp.Resource`` / ``Mcp.ResourceTemplate``: optional fields are left out when absent."""
    entry: dict[str, Any] = {
        "server": server,
        "name": str(item.get("name", "")),
        uri_key: str(item.get(uri_key, "")),
    }
    for optional in ("description", "mimeType"):
        if item.get(optional) is not None:
            entry[optional] = str(item[optional])
    return entry


class MCPManager:
    def __init__(
        self,
        tool_registry: ToolRegistryV2 | None = None,
        store: McpToolStore | None = None,
        *,
        timeout: Mapping[str, object] | None = None,
    ) -> None:
        """``timeout`` is OpenCode's ``mcp.timeout``, in milliseconds; it is read once, at start."""
        self.tool_registry = tool_registry
        self.store = store
        self._timeouts_defaults = dict(timeout) if timeout else {}
        self._entries: dict[str, MCPServerEntry] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._closed = False
        self._configured: dict[str, object] = {}
        """The last configuration, by name: what ``reload`` compares against."""
        self._removed: set[str] = set()
        """Configured servers taken out at runtime. They stay out until the process restarts."""

    # ── lifecycle ────────────────────────────────────────────────────

    async def load(self, servers: Mapping[str, object]) -> None:
        """Register the configured servers. Nothing is connected until ``start``."""
        self._configured = {str(name): raw for name, raw in servers.items()}
        for name, raw in self._configured.items():
            await self._install(name, raw)

    async def reload(self, servers: Mapping[str, object]) -> None:
        """Bring the runtime set in line with a changed configuration (OpenCode's reconcile).

        A server whose configuration changed is replaced and started, and a server
        that left the configuration is stopped. Everything else is left alone, so
        saving an unrelated setting does not restart any server. Servers added at
        runtime stay, and servers removed at runtime stay removed.
        """
        if self._closed:
            return
        configured = {str(name): raw for name, raw in servers.items()}
        for name in list(self._entries):
            left = name not in configured and name in self._configured and name not in self._removed
            if not left:
                continue
            entry = self._entries.pop(name)
            await self._stop(entry)
            self._unregister(entry)
        for name, raw in configured.items():
            if name in self._removed:
                continue
            unchanged = (
                name in self._entries and name in self._configured and self._configured[name] == raw
            )
            if unchanged:
                continue
            previous = self._entries.get(name)
            if previous is not None:
                await self._stop(previous)
                self._unregister(previous)
            entry = await self._install(name, raw)
            if entry.status == PENDING:
                self._spawn(entry)
        self._configured = configured

    async def start(self) -> None:
        """Connect every server that is waiting to be started, each in the background."""
        if self._closed:
            return
        for entry in list(self._entries.values()):
            if entry.status == PENDING:
                self._spawn(entry)

    async def shutdown(self) -> None:
        """Stop every server and take their tools out of the registry."""
        self._closed = True
        attempts = list(self._tasks)
        for task in attempts:
            task.cancel()
        if attempts:
            await asyncio.gather(*attempts, return_exceptions=True)
        for entry in list(self._entries.values()):
            entry.connecting = None
            await self._close(entry)
            self._unregister(entry)

    # ── queries ───────────────────────────────────────────────────────

    def servers(self) -> list[dict[str, Any]]:
        """OpenCode ``Mcp.Server`` for every server, by name."""
        return [
            entry.to_server()
            for entry in sorted(self._entries.values(), key=lambda item: item.name)
        ]

    def entry(self, name: str) -> MCPServerEntry | None:
        return self._entries.get(name)

    async def resource_catalog(self) -> dict[str, Any]:
        """OpenCode ``Mcp.ResourceCatalog`` over the connected servers.

        A server that cannot list resources (most offer none) contributes nothing.
        """
        resources: list[dict[str, Any]] = []
        templates: list[dict[str, Any]] = []
        # A copy: servers can be added and removed while this waits on them.
        for entry in list(self._entries.values()):
            client = entry.client
            if client is None or not client.is_connected:
                continue
            try:
                listed = await client.list_resources()
                listed_templates = await client.list_resource_templates()
            except MCPError as e:
                logger.debug("MCP server %s lists no resources: %s", entry.name, e)
                continue
            resources.extend(_catalog_item(entry.name, item, "uri") for item in listed)
            templates.extend(
                _catalog_item(entry.name, item, "uriTemplate") for item in listed_templates
            )
        return {"resources": resources, "templates": templates}

    # ── mutations ────────────────────────────────────────────────────

    async def add(self, name: str, config: object) -> None:
        """Add or replace a server and connect it in the background.

        Raises ValueError when ``config`` is not an ``Mcp.ServerConfig``.
        """
        validated = validate_server_config(config)
        previous = self._entries.get(name)
        if previous is not None:
            await self._stop(previous)
            self._unregister(previous)
        # No saved list is reused: the server is about to report its own, and the
        # saved one may belong to whatever ran under this name before.
        entry = MCPServerEntry(name=name, config=validated)
        if validated.get("type") != "local":
            entry.status, entry.error = FAILED, REMOTE_UNSUPPORTED
        elif validated.get("disabled") is True:
            entry.status = DISABLED
        self._entries[name] = entry
        self._removed.discard(name)
        if entry.status == PENDING and not self._closed:
            self._spawn(entry)

    async def remove(self, name: str) -> None:
        """Stop a server and take it out of the runtime set.

        A server that comes from the configuration stays out until the process
        restarts; a configuration change does not bring it back.
        """
        entry = self._entries.pop(name, None)
        if entry is None:
            raise MCPServerNotFoundError(name)
        if name in self._configured:
            self._removed.add(name)
        await self._stop(entry)
        self._unregister(entry)

    async def connect(self, name: str) -> None:
        """Start the server, or restart it when it runs.

        Returns once the attempt has settled; the outcome is in the server's status.
        Unlike an automatic retry this is not held back by the backoff.
        """
        entry = self._require(name)
        await self._join(self._spawn(entry))

    async def disconnect(self, name: str) -> None:
        """Stop the server; its tools leave the registry until it is connected again."""
        entry = self._require(name)
        await self._stop(entry)
        entry.status = DISABLED
        self._unregister(entry)

    async def call_tool(self, name: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a tool, reconnecting first when the server is down."""
        entry = self._require(name)
        if entry.misconfigured:
            raise MCPError(f"MCP server '{name}' cannot start: {entry.error}")
        if entry.config.get("type") != "local":
            raise MCPError(REMOTE_UNSUPPORTED)
        if entry.status == DISABLED:
            raise MCPError(f"MCP server '{name}' is disabled")
        client = entry.client
        if client is None or not client.is_connected:
            # Dropped, or never started: the next call brings the server back. One
            # that just failed waits for its backoff instead of failing slowly again.
            starting = entry.connecting is not None and not entry.connecting.done()
            if not starting and time.monotonic() < entry.retry_at:
                wait = entry.retry_at - time.monotonic()
                reason = entry.error or "connection failed"
                raise MCPError(
                    f"MCP server '{name}' is not connected: {reason} (retrying in {math.ceil(wait)}s)"
                )
            await self._join(self._spawn(entry))
            client = entry.client
            if client is None or not client.is_connected:
                raise MCPError(
                    f"MCP server '{name}' is not connected: {entry.error or 'connection failed'}"
                )
        return await client.call_tool(tool, arguments)

    # ── internals: configuration ─────────────────────────────────────

    async def _install(self, name: str, raw: object) -> MCPServerEntry:
        """Put a server from the configuration into the runtime set, without connecting it.

        One that cannot be configured goes in as ``failed`` with the reason, rather
        than being dropped without a trace.
        """
        try:
            config = validate_server_config(raw)
            problem = ""
        except ValueError as e:
            config, problem = (dict(raw) if isinstance(raw, dict) else {}), str(e)
        entry = MCPServerEntry(name=name, config=config, error=problem, misconfigured=bool(problem))
        if problem:
            entry.status = FAILED
        elif config.get("type") != "local":
            # Known without trying: only a local server can be started.
            entry.status, entry.error = FAILED, REMOTE_UNSUPPORTED
        elif config.get("disabled") is True:
            entry.status = DISABLED
        else:
            entry.tools = await self._load_saved(name)
        self._entries[name] = entry
        # The saved list is listed before the server is connected.
        self._sync_registry(entry)
        return entry

    # ── internals: attempts ──────────────────────────────────────────

    def _spawn(self, entry: MCPServerEntry) -> asyncio.Task[None]:
        """Start ``entry`` in the background, unless an attempt is already running."""
        running = entry.connecting
        if running is not None and not running.done():
            return running
        task = asyncio.create_task(self._connect(entry))
        entry.connecting = task
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    @staticmethod
    async def _join(task: asyncio.Task[None]) -> None:
        """Wait for an attempt without adopting its cancellation: the status tells the outcome."""
        await asyncio.wait({task})

    def _finished(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        # _connect reports a server that fails to start in the entry's status;
        # an exception here is a bug in CScode itself.
        error = task.exception()
        if error is not None:
            logger.error("MCP connection attempt crashed: %s", error)

    async def _connect(self, entry: MCPServerEntry) -> None:
        """Start the server and publish its tools. The outcome is in ``entry.status``."""
        if self._closed or self._entries.get(entry.name) is not entry:
            return
        await self._close(entry)
        if entry.misconfigured or entry.config.get("type") != "local":
            # Known without trying: _install or add has put the reason in the entry.
            entry.status = FAILED
            return
        entry.status, entry.error = PENDING, ""
        client: MCPClient | None = None
        try:
            client = self._new_client(entry)
            await client.connect()
            tools = await client.list_tools()
        except MCPError as e:
            await self._drop(client)
            self._failed(entry, str(e))
            logger.warning("MCP server %s failed to connect: %s", entry.name, e)
            return
        except asyncio.CancelledError:
            # Stopped (removed, replaced or shut down) while starting: do not leave the process behind.
            await asyncio.shield(self._drop(client))
            raise
        except Exception as e:
            # A bug in CScode must not leave the server "pending" for good.
            await self._drop(client)
            self._failed(entry, f"{type(e).__name__}: {e}")
            logger.exception("Starting MCP server %s failed unexpectedly", entry.name)
            return
        if self._closed or self._entries.get(entry.name) is not entry:
            await self._drop(client)
            return
        assert client is not None  # the handshake succeeded on it
        entry.client = client
        entry.tools = tools
        entry.title = str(client.server_info.get("title") or "")
        entry.failures, entry.retry_at = 0, 0.0
        await self._save(entry)
        self._sync_registry(entry)
        if client.is_connected:
            # "connected" is reported last: it means the tools are out there. The
            # server may still have dropped while its list was being saved, and
            # _dropped has then already reported it.
            entry.status, entry.error = CONNECTED, ""
            logger.info("MCP server %s connected with %d tools", entry.name, len(tools))

    @staticmethod
    async def _drop(client: MCPClient | None) -> None:
        if client is not None:
            await client.disconnect()

    @staticmethod
    def _failed(entry: MCPServerEntry, reason: str) -> None:
        """Record a start that failed, and when the next automatic one is due."""
        entry.status, entry.error = FAILED, reason
        entry.failures += 1
        entry.retry_at = time.monotonic() + min(
            BACKOFF_SECONDS * 2 ** (entry.failures - 1), MAX_BACKOFF_SECONDS
        )

    async def _stop(self, entry: MCPServerEntry) -> None:
        """Stop ``entry``: cancel an attempt that is still starting it, then stop its process."""
        task, entry.connecting = entry.connecting, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._close(entry)

    # ── internals: one server ────────────────────────────────────────

    def _require(self, name: str) -> MCPServerEntry:
        entry = self._entries.get(name)
        if entry is None:
            raise MCPServerNotFoundError(name)
        return entry

    def _new_client(self, entry: MCPServerEntry) -> MCPClient:
        config = entry.config
        environment = config.get("environment")
        cwd = config.get("cwd")
        startup, catalog, execution = _timeouts(config, self._timeouts_defaults)
        return MCPClient(
            [str(part) for part in config["command"]],
            cwd=str(cwd) if cwd else None,
            # A variable given as null is left out, so the server inherits it rather than
            # receiving the text "None".
            env={str(k): str(v) for k, v in environment.items() if v is not None}
            if isinstance(environment, dict)
            else None,
            startup_timeout=startup,
            catalog_timeout=catalog,
            execution_timeout=execution,
            on_disconnect=lambda client, reason: self._dropped(entry, client, reason),
        )

    def _dropped(self, entry: MCPServerEntry, client: MCPClient, reason: str) -> None:
        """The server process went away on its own: report it and keep its tools listed.

        A client the manager has already let go of (a deliberate stop, or one that
        was replaced) reports nothing.
        """
        if entry.client is not client:
            return
        entry.status, entry.error = FAILED, reason
        logger.warning("MCP server %s dropped: %s (its tools stay listed)", entry.name, reason)

    async def _close(self, entry: MCPServerEntry) -> None:
        client, entry.client = entry.client, None
        entry.title = ""
        if client is not None:
            await client.disconnect()

    async def _save(self, entry: MCPServerEntry) -> None:
        if self.store is None:
            return
        try:
            await self.store.save(entry.name, entry.tools)
        except Exception:
            # The saved list only saves time on the next start; losing it must not
            # fail the connection.
            logger.exception("Could not save the tool list of MCP server %s", entry.name)

    async def _load_saved(self, name: str) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        try:
            return await self.store.load(name)
        except Exception:
            # Same as _save: the saved list is an optimization for startup.
            logger.exception("Could not read the saved tool list of MCP server %s", name)
            return []

    # ── internals: registry ──────────────────────────────────────────

    def _sync_registry(self, entry: MCPServerEntry) -> None:
        """Make the registry hold exactly the server's current tool list."""
        if self.tool_registry is None:
            return
        fresh = {
            tool_name(entry.name, name): definition
            for definition in entry.tools
            if (name := str(definition.get("name") or ""))
        }
        for name in entry.registered - fresh.keys():
            self.tool_registry.unregister(name)
        registered: set[str] = set()
        for name, definition in fresh.items():
            if name in entry.registered:
                # Ours: replace it, so a reconnected server is described by its latest list.
                self.tool_registry.unregister(name)
            elif self.tool_registry.get(name) is not None:
                # A built-in tool, or another server's: the first owner keeps the name.
                logger.warning(
                    "MCP tool %s of server %s is skipped: another tool has that name",
                    name,
                    entry.name,
                )
                continue
            self.tool_registry.register(
                name, MCPTool(entry.name, definition, self.call_tool), Scope.LOCATION
            )
            registered.add(name)
        entry.registered = registered

    def _unregister(self, entry: MCPServerEntry) -> None:
        if self.tool_registry is not None:
            for name in entry.registered:
                self.tool_registry.unregister(name)
        entry.registered = set()
